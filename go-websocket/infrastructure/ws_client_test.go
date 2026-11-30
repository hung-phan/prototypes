package infrastructure

import (
	"github.com/gorilla/websocket"
	"github.com/segmentio/ksuid"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// connectedWSClient returns a WSClient for the server side of a live websocket
// connection, together with the peer talking to it.
func connectedWSClient(t *testing.T, id string) (*WSClient, *websocket.Conn) {
	t.Helper()

	var (
		upgrader = websocket.Upgrader{
			CheckOrigin: func(r *http.Request) bool {
				return true
			},
		}
		connCh = make(chan *websocket.Conn, 1)
		server = httptest.NewServer(http.HandlerFunc(
			func(w http.ResponseWriter, r *http.Request) {
				conn, err := upgrader.Upgrade(w, r, nil)

				if err != nil {
					return
				}

				connCh <- conn
			},
		))
	)

	t.Cleanup(server.Close)

	peerConn, _, err := websocket.DefaultDialer.Dial(
		"ws"+strings.TrimPrefix(server.URL, "http"),
		nil,
	)
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = peerConn.Close()
	})

	require.NoError(t, peerConn.SetReadDeadline(time.Now().Add(10*time.Second)))

	return NewWSClient(id, <-connCh), peerConn
}

func TestWSClientLifecycle(t *testing.T) {
	var (
		id             = ksuid.New().String()
		wsClient, peer = connectedWSClient(t, id)
		ch             = make(DataChannel, 1)
	)

	assert.Equal(t, id, wsClient.GetID())
	assert.Same(t, DefaultWSHub, wsClient.GetHub())
	assert.Same(t, wsClient, DefaultWSHub.Get(id), "NewWSClient registers itself on the hub")
	assert.False(t, wsClient.IsStarted())
	assert.False(t, wsClient.IsShutdown())

	wsClient.AddListener(ch)
	wsClient.Start()

	assert.True(t, wsClient.IsStarted())

	require.NoError(t, peer.WriteMessage(websocket.TextMessage, []byte("ping")))

	assert.Equal(t, "ping", string(receive(t, ch)))

	written, err := wsClient.Write([]byte("pong"))
	require.NoError(t, err)
	assert.Equal(t, len("pong"), written)
	assert.NoError(t, wsClient.Flush(), "Flush is a no-op for websockets")

	messageType, data, err := peer.ReadMessage()
	require.NoError(t, err)
	assert.Equal(t, websocket.TextMessage, messageType)
	assert.Equal(t, "pong", string(data))

	wsClient.Shutdown()

	assert.True(t, wsClient.IsShutdown())
	require.Eventually(
		t,
		func() bool { return DefaultWSHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"gracefulShutdown removes the client from its hub",
	)
}

func TestWSClientWriteAndShutdownWithBrokenTransport(t *testing.T) {
	var (
		id             = ksuid.New().String()
		wsClient, _    = connectedWSClient(t, id)
		awaitWriteFail = awaitLog(t, "fail to send close signal")
		awaitCloseFail = awaitLog(t, "fail to close WebSocket connection")
	)

	require.NoError(t, wsClient.conn.NetConn().Close())

	written, err := wsClient.Write([]byte("pong"))
	assert.Zero(t, written)
	assert.Error(t, err, "Write reports the failure instead of pretending to have sent the data")

	wsClient.Shutdown()

	awaitWriteFail()
	awaitCloseFail()

	require.Eventually(
		t,
		func() bool { return DefaultWSHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"gracefulShutdown still unregisters the client when the connection is broken",
	)
}

func TestWSClientReadPumpUnexpectedClose(t *testing.T) {
	var (
		id             = ksuid.New().String()
		wsClient, peer = connectedWSClient(t, id)
		awaitReadFail  = awaitLog(t, "ws read fail")
	)

	wsClient.Start()

	// a server error is genuinely unexpected; a normal or going-away close is not
	require.NoError(t, peer.WriteMessage(
		websocket.CloseMessage,
		websocket.FormatCloseMessage(websocket.CloseInternalServerErr, ""),
	))

	awaitReadFail()

	require.Eventually(
		t,
		func() bool { return DefaultWSHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"readPump shuts the client down when the peer closes the connection",
	)
	assert.True(t, wsClient.IsShutdown())
}

// Regression: CloseNormalClosure was missing from readPump's expected codes, so a
// client disconnecting cleanly was logged as a read failure.
func TestWSClientReadPumpNormalCloseIsNotLogged(t *testing.T) {
	var (
		id             = ksuid.New().String()
		wsClient, peer = connectedWSClient(t, id)
		before         = observedLogs.FilterMessage("ws read fail").Len()
	)

	wsClient.Start()

	require.NoError(t, peer.WriteMessage(
		websocket.CloseMessage,
		websocket.FormatCloseMessage(websocket.CloseNormalClosure, ""),
	))

	require.Eventually(
		t,
		func() bool { return DefaultWSHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"readPump still shuts the client down",
	)

	assert.Equal(
		t,
		before,
		observedLogs.FilterMessage("ws read fail").Len(),
		"a clean disconnect is not a read failure",
	)
}
