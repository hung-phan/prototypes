package infrastructure

import (
	"github.com/gorilla/mux"
	"github.com/gorilla/websocket"
	"github.com/segmentio/ksuid"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.uber.org/zap"
	"math/rand"
	"net"
	"net/http"
	"sync"
	"testing"
	"time"
)

func TestStartHTTPServer(t *testing.T) {
	var (
		jitter = func() {
			time.Sleep(time.Duration(rand.Intn(200)) * time.Millisecond)
		}
	)

	t.Run("test StartHTTPServer", func(t *testing.T) {
		var (
			router            = mux.NewRouter()
			wg                = &sync.WaitGroup{}
			httpStopSignal    = make(chan bool)
			webSocketUpgrader = websocket.Upgrader{
				CheckOrigin: func(r *http.Request) bool {
					return true
				},
			}
			wsConnectionHandler = func(client Client) {
				ch := make(DataChannel)

				client.AddListener(ch)

				go func() {
					for data := range ch {
						_, _ = client.Write(data)

						client.RemoveListener(ch)

						close(ch)
					}
				}()

				client.Start()
			}
		)

		router.HandleFunc(
			"/ws",
			func(w http.ResponseWriter, r *http.Request) {
				conn, err := webSocketUpgrader.Upgrade(w, r, nil)

				if err != nil {
					Log.Fatal("websocket upgrade fail", zap.Error(err))
					return
				}

				go wsConnectionHandler(NewWSClient(
					ksuid.New().String(),
					conn,
				))
			},
		)

		go StartHTTPServer(
			"localhost:3000",
			httpStopSignal,
			wg,
			router,
		)

		// wait for server to start
		jitter()

		httpStopSignal <- true
		wg.Wait()
	})
}

func TestStartHTTPServerWithAddressInUse(t *testing.T) {
	busy, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = busy.Close()
	})

	var (
		wg             = &sync.WaitGroup{}
		httpStopSignal = make(chan bool)
		awaitStartFail = awaitLog(t, "failed to start HTTP server:")
	)

	go StartHTTPServer(busy.Addr().String(), httpStopSignal, wg, mux.NewRouter())

	awaitStartFail()

	httpStopSignal <- true

	// the caller must not be left waiting just because the bind failed
	awaitWaitGroup(t, wg)
}

func TestStartHTTPServerShutsDownWebSocketClients(t *testing.T) {
	var (
		id             = ksuid.New().String()
		wsClient, _    = connectedWSClient(t, id)
		wg             = &sync.WaitGroup{}
		httpStopSignal = make(chan bool)
		address        = freeAddress(t)
	)

	go StartHTTPServer(address, httpStopSignal, wg, mux.NewRouter())

	awaitListeningSocket(t, address)

	httpStopSignal <- true

	awaitWaitGroup(t, wg)

	assert.True(t, wsClient.IsShutdown(), "shutdown closes every client on DefaultWSHub")
	require.Eventually(
		t,
		func() bool { return DefaultWSHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
	)
}
