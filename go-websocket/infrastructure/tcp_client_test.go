package infrastructure

import (
	"bufio"
	"github.com/segmentio/ksuid"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"net"
	"testing"
	"time"
)

// connectedTCPClient returns a TCPClient for the server side of a live TCP
// connection, together with the peer talking to it.
func connectedTCPClient(t *testing.T, id string) (*TCPClient, *net.TCPConn) {
	t.Helper()

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = listener.Close()
	})

	peerConn, err := CreateTCPConnection(listener.Addr().String())
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = peerConn.Close()
	})

	serverConn, err := listener.Accept()
	require.NoError(t, err)

	require.NoError(t, peerConn.SetDeadline(time.Now().Add(10*time.Second)))

	return NewTCPClient(id, serverConn.(*net.TCPConn)), peerConn
}

func TestCreateTCPConnection(t *testing.T) {
	t.Run("returns ErrCannotResolveAddress for a malformed address", func(t *testing.T) {
		conn, err := CreateTCPConnection("not-an-address")

		assert.Nil(t, conn)
		assert.Equal(t, ErrCannotResolveAddress, err)
	})

	t.Run("returns ErrCannotCreateTCPConnection when nothing is listening", func(t *testing.T) {
		conn, err := CreateTCPConnection(freeAddress(t))

		assert.Nil(t, conn)
		assert.Equal(t, ErrCannotCreateTCPConnection, err)
	})
}

func TestTCPClientLifecycle(t *testing.T) {
	var (
		id                  = ksuid.New().String()
		tcpClient, peerConn = connectedTCPClient(t, id)
		ch                  = make(DataChannel, 1)
		peer                = bufio.NewReadWriter(bufio.NewReader(peerConn), bufio.NewWriter(peerConn))
	)

	assert.Equal(t, id, tcpClient.GetID())
	assert.Same(t, DefaultTCPHub, tcpClient.GetHub())
	assert.Same(t, tcpClient, DefaultTCPHub.Get(id), "NewTCPClient registers itself on the hub")
	assert.False(t, tcpClient.IsStarted())
	assert.False(t, tcpClient.IsShutdown())

	tcpClient.AddListener(ch)
	tcpClient.Start()

	assert.True(t, tcpClient.IsStarted())

	_, err := peer.Write([]byte("ping\n"))
	require.NoError(t, err)
	require.NoError(t, peer.Flush())

	assert.Equal(t, "ping", string(receive(t, ch)), "readPump strips the trailing newline")

	written, err := tcpClient.Write([]byte("pong"))
	require.NoError(t, err)
	assert.Equal(t, len("pong\n"), written, "Write appends the newline delimiter")
	require.NoError(t, tcpClient.Flush())

	data, err := peer.ReadBytes('\n')
	require.NoError(t, err)
	assert.Equal(t, "pong\n", string(data))

	tcpClient.Shutdown()

	assert.True(t, tcpClient.IsShutdown())
	require.Eventually(
		t,
		func() bool { return DefaultTCPHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"gracefulShutdown removes the client from its hub",
	)
}

func TestTCPClientReadPumpBatchesBufferedLines(t *testing.T) {
	var (
		id                  = ksuid.New().String()
		tcpClient, peerConn = connectedTCPClient(t, id)
		ch                  = make(DataChannel, 3)
	)

	tcpClient.AddListener(ch)
	tcpClient.Start()

	// one write, so the three lines reach the read buffer together and the
	// drain loop can take the last two without another syscall
	_, err := peerConn.Write([]byte("one\ntwo\nthree\n"))
	require.NoError(t, err)

	assert.Equal(t, "one", string(receive(t, ch)))
	assert.Equal(t, "two", string(receive(t, ch)))
	assert.Equal(t, "three", string(receive(t, ch)), "a batch arrives in the order it was read")

	tcpClient.Shutdown()

	require.Eventually(
		t,
		func() bool { return DefaultTCPHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"the client has to leave the shared hub behind for the next test",
	)
}

func TestTCPClientReadPumpDropsIncompleteTrailingLine(t *testing.T) {
	var (
		id                  = ksuid.New().String()
		tcpClient, peerConn = connectedTCPClient(t, id)
		ch                  = make(DataChannel, 2)
		awaitReadFail       = awaitLog(t, "tcp read fail")
	)

	tcpClient.AddListener(ch)
	tcpClient.Start()

	// a complete line and a fragment in one write: the drain loop finds the
	// buffer non-empty but no newline in it, and the closed peer makes that
	// read fail rather than wait for the rest of the line
	_, err := peerConn.Write([]byte("complete\nfragment"))
	require.NoError(t, err)
	require.NoError(t, peerConn.Close())

	assert.Equal(t, "complete", string(receive(t, ch)))

	awaitReadFail()

	assert.Empty(t, ch, "a fragment with no newline is never delivered")

	require.Eventually(
		t,
		func() bool { return DefaultTCPHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"readPump shuts the client down once the peer is gone",
	)
}

func TestTCPClientShutdownWithBrokenTransport(t *testing.T) {
	var (
		id             = ksuid.New().String()
		tcpClient, _   = connectedTCPClient(t, id)
		awaitFlushFail = awaitLog(t, "fail to flush TCP")
		awaitCloseFail = awaitLog(t, "fail to close TCP connection")
	)

	// buffer a write so the shutdown flush has something to fail on
	_, err := tcpClient.Write([]byte("pong"))
	require.NoError(t, err)
	require.NoError(t, tcpClient.conn.Close())

	tcpClient.Shutdown()

	awaitFlushFail()
	awaitCloseFail()

	require.Eventually(
		t,
		func() bool { return DefaultTCPHub.Get(id) == nil },
		5*time.Second,
		5*time.Millisecond,
		"gracefulShutdown still unregisters the client when the connection is broken",
	)
}
