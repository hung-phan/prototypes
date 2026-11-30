package infrastructure

import (
	"bufio"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"io"
	"math/rand"
	"net"
	"sync"
	"syscall"
	"testing"
	"time"
)

func TestStartTCPServer(t *testing.T) {
	var (
		assertInstance = assert.New(t)
		jitter         = func() {
			time.Sleep(time.Duration(rand.Intn(1000)) * time.Millisecond)
		}
	)

	t.Run("test StartTCPServer", func(t *testing.T) {
		var (
			wg            = &sync.WaitGroup{}
			tcpStopSignal = make(chan bool)
			msg           = "Message"
			// drained before the test ends so the accept loop cannot still be
			// logging while a later test holds that message in a log gate
			awaitAcceptFail = awaitLog(t, "failed to accept new connection request:")
			assertError     = func(err error) {
				if err != nil {
					assertInstance.Fail(err.Error())
				}
			}
			tcpConnectionHandler = func(client Client) {
				ch := make(DataChannel)

				client.AddListener(ch)

				go func() {
					for data := range ch {
						_, err := client.Write(data)
						assertError(err)

						err = client.Flush()
						assertError(err)

						client.RemoveListener(ch)
						close(ch)
					}
				}()

				client.Start()
			}
		)

		go StartTCPServer(
			"localhost:3001",
			tcpStopSignal,
			wg,
			tcpConnectionHandler,
		)

		// wait for server to start
		jitter()

		tcpConn, err := CreateTCPConnection("localhost:3001")
		assertError(err)

		rw := bufio.NewReadWriter(bufio.NewReader(tcpConn), bufio.NewWriter(tcpConn))

		_, err = rw.Write([]byte(msg + "\n"))
		assertError(err)

		err = rw.Flush()
		assertError(err)

		data, err := rw.ReadBytes('\n')
		assertError(err)

		assert.Equal(t, string(data[:len(data)-1]), msg)

		tcpStopSignal <- true
		wg.Wait()

		awaitAcceptFail()
	})
}

func TestStartTCPServerWithAddressInUse(t *testing.T) {
	busy, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = busy.Close()
	})

	var (
		wg             = &sync.WaitGroup{}
		tcpStopSignal  = make(chan bool)
		awaitStartFail = awaitLog(t, "failed to start TCP server:")
	)

	go StartTCPServer(busy.Addr().String(), tcpStopSignal, wg, func(Client) {})

	awaitStartFail()

	// the caller must not be left waiting on a server that never started
	awaitWaitGroup(t, wg)
}

func TestStartTCPServerWithBrokenListener(t *testing.T) {
	var (
		wg            = &sync.WaitGroup{}
		tcpStopSignal = make(chan bool)
		address       = freeAddress(t)
		// the accept loop holds a reference to the listener while it sits in
		// Accept, and a Close that races that reference reports no error, so the
		// loop has to be parked in its error log before the server shuts down
		gate           = holdLog(t, "failed to accept new connection request:")
		awaitCloseFail = awaitLog(t, "failed to close TCP server:")
	)

	go StartTCPServer(address, tcpStopSignal, wg, func(Client) {})

	fd := awaitListeningSocket(t, address)

	// take the socket away from the listener: shutdown kicks the accept loop out
	// of Accept, close makes the server's own Close of it fail
	// shortcut: the freed descriptor number could be reused before the server
	// closes it; swap this for an injected listener if that ever flakes
	require.NoError(t, syscall.Shutdown(fd, syscall.SHUT_RDWR))

	gate.AwaitEntered(t)

	require.NoError(t, syscall.Close(fd))

	tcpStopSignal <- true

	awaitCloseFail()

	gate.Release()

	// a listener that cannot be closed must not stop the caller from moving on
	awaitWaitGroup(t, wg)
}

func TestStartTCPServerBacksOffAfterAcceptError(t *testing.T) {
	const acceptFailure = "failed to accept new connection request:"

	var (
		wg              = &sync.WaitGroup{}
		tcpStopSignal   = make(chan bool)
		address         = freeAddress(t)
		awaitAcceptFail = awaitLog(t, acceptFailure)
	)

	go StartTCPServer(address, tcpStopSignal, wg, func(Client) {})

	fd := awaitListeningSocket(t, address)

	// shutting the listening socket down fails every Accept while the server
	// is still running, which is the error path that has to back off instead
	// of returning
	// shortcut: the same descriptor trick as TestStartTCPServerWithBrokenListener,
	// swap both for an injected listener if that ever flakes
	require.NoError(t, syscall.Shutdown(fd, syscall.SHUT_RDWR))

	awaitAcceptFail()

	awaitRetry := awaitLog(t, acceptFailure)

	// a second failure can only come from the loop coming back around, so the
	// backoff did not give up on a listener that is still open
	awaitRetry()

	// park the spinning loop in its own log, so that it cannot still be
	// logging into a later test's gate once this test returns
	gate := holdLog(t, acceptFailure)

	gate.AwaitEntered(t)

	tcpStopSignal <- true

	awaitWaitGroup(t, wg)

	// released only now: the loop finds done closed and returns without
	// logging again
	gate.Release()
}

func TestStartTCPServerClosesConnectionAcceptedDuringShutdown(t *testing.T) {
	var (
		wg            = &sync.WaitGroup{}
		tcpStopSignal = make(chan bool)
		address       = freeAddress(t)
	)

	go StartTCPServer(address, tcpStopSignal, wg, func(Client) {
		assert.Fail(t, "a connection accepted during shutdown must not be served")
	})

	// the hub lock parks the server inside ExecuteAll, which holds it between
	// taking the stop signal and closing done - the only window in which a
	// connection can be accepted with nobody left to serve it
	DefaultTCPHub.rwMutex.Lock()

	tcpStopSignal <- true

	conn, err := CreateTCPConnection(address)
	require.NoError(t, err)

	t.Cleanup(func() {
		_ = conn.Close()
	})

	awaitAcceptedConnection(t, conn.LocalAddr().(*net.TCPAddr).Port)

	DefaultTCPHub.rwMutex.Unlock()

	awaitWaitGroup(t, wg)

	require.NoError(t, conn.SetReadDeadline(time.Now().Add(10*time.Second)))

	_, err = conn.Read(make([]byte, 1))

	// a FIN, not the reset a connection left in the listener's queue gets, and
	// not the wait the accept loop used to leave it in
	assert.Equal(t, io.EOF, err, "the connection has to be closed by the accept loop itself")
}

// awaitAcceptedConnection blocks until this process holds a socket connected to
// peerPort. The accept loop logs nothing when it takes a connection out of the
// kernel's queue, and that descriptor is the only trace that it has.
func awaitAcceptedConnection(t *testing.T, peerPort int) {
	t.Helper()

	require.Eventually(
		t,
		func() bool { return hasConnectionFrom(peerPort) },
		10*time.Second,
		5*time.Millisecond,
		"nothing accepted the connection from port %d", peerPort,
	)
}

func hasConnectionFrom(port int) bool {
	for fd := 3; fd < 1024; fd++ {
		name, err := syscall.Getpeername(fd)

		if err != nil {
			continue
		}

		switch addr := name.(type) {
		case *syscall.SockaddrInet4:
			if addr.Port == port {
				return true
			}
		case *syscall.SockaddrInet6:
			if addr.Port == port {
				return true
			}
		}
	}

	return false
}
