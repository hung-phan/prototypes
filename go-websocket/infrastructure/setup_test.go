package infrastructure

import (
	"github.com/stretchr/testify/require"
	"go.uber.org/zap"
	"go.uber.org/zap/zapcore"
	"go.uber.org/zap/zaptest/observer"
	"net"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

// observedLogs captures everything the package logs, so that tests can wait for
// an error path instead of guessing. It is installed once, before any test
// goroutine exists, because Log is read from goroutines that outlive their test
// and swapping it mid-run would race.
var observedLogs *observer.ObservedLogs

func TestMain(m *testing.M) {
	core, logs := observer.New(zap.DebugLevel)

	Log = zap.New(core, zap.Hooks(func(entry zapcore.Entry) error {
		if gate := activeLogGate.Load(); gate != nil {
			gate.hold(entry)
		}

		return nil
	}))
	observedLogs = logs

	os.Exit(m.Run())
}

// logGate parks every goroutine that logs a given message. Pausing a background
// loop inside one of its own log calls is the only handle a test has on where
// that loop is, which the accept loop's error path needs.
type logGate struct {
	message   string
	entered   chan struct{}
	release   chan struct{}
	enterOnce sync.Once
	closeOnce sync.Once
}

var activeLogGate atomic.Pointer[logGate]

func (g *logGate) hold(entry zapcore.Entry) {
	if entry.Message != g.message {
		return
	}

	g.enterOnce.Do(func() { close(g.entered) })

	<-g.release
}

// AwaitEntered blocks until the gate is holding a goroutine.
func (g *logGate) AwaitEntered(t *testing.T) {
	t.Helper()

	select {
	case <-g.entered:
	case <-time.After(10 * time.Second):
		require.FailNow(t, "nothing logged "+g.message)
	}
}

func (g *logGate) Release() {
	g.closeOnce.Do(func() {
		activeLogGate.Store(nil)
		close(g.release)
	})
}

// holdLog parks goroutines logging message until the gate is released.
func holdLog(t *testing.T, message string) *logGate {
	t.Helper()

	gate := &logGate{
		message: message,
		entered: make(chan struct{}),
		release: make(chan struct{}),
	}

	require.True(t, activeLogGate.CompareAndSwap(nil, gate), "a log gate is already installed")

	t.Cleanup(gate.Release)

	return gate
}

// awaitLog returns a function that blocks until message has been logged once
// more than it had been when awaitLog was called.
func awaitLog(t *testing.T, message string) func() {
	t.Helper()

	before := observedLogs.FilterMessage(message).Len()

	return func() {
		t.Helper()

		require.Eventually(
			t,
			func() bool { return observedLogs.FilterMessage(message).Len() > before },
			10*time.Second,
			5*time.Millisecond,
			"expected %q to be logged", message,
		)
	}
}

// awaitWaitGroup fails the test instead of hanging forever when a server never
// releases the WaitGroup its caller is waiting on.
func awaitWaitGroup(t testing.TB, wg *sync.WaitGroup) {
	t.Helper()

	done := make(chan struct{})

	go func() {
		wg.Wait()
		close(done)
	}()

	// generous: tearing down tens of thousands of load-test connections takes a while,
	// and a timeout here reports as a hang rather than as a capacity limit
	select {
	case <-done:
	case <-time.After(2 * time.Minute):
		require.FailNow(t, "timed out waiting for the server to finish")
	}
}

// freeAddress returns a loopback address that nothing is listening on.
func freeAddress(t testing.TB) string {
	t.Helper()

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)

	address := listener.Addr().String()
	require.NoError(t, listener.Close())

	return address
}

// awaitListeningSocket blocks until this process has a socket listening on
// address and returns its file descriptor.
func awaitListeningSocket(t testing.TB, address string) int {
	t.Helper()

	_, port, err := net.SplitHostPort(address)
	require.NoError(t, err)

	portNumber, err := strconv.Atoi(port)
	require.NoError(t, err)

	fd := -1

	require.Eventually(
		t,
		func() bool {
			fd = findListeningSocket(portNumber)

			return fd != -1
		},
		10*time.Second,
		5*time.Millisecond,
		"nothing is listening on %s", address,
	)

	return fd
}

func findListeningSocket(port int) int {
	for fd := 3; fd < 1024; fd++ {
		name, err := syscall.Getsockname(fd)

		if err != nil {
			continue
		}

		switch addr := name.(type) {
		case *syscall.SockaddrInet4:
			if addr.Port != port {
				continue
			}
		case *syscall.SockaddrInet6:
			if addr.Port != port {
				continue
			}
		default:
			continue
		}

		if listening, err := syscall.GetsockoptInt(
			fd,
			syscall.SOL_SOCKET,
			syscall.SO_ACCEPTCONN,
		); err != nil || listening == 0 {
			continue
		}

		return fd
	}

	return -1
}
