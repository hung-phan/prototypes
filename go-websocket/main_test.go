package main

import (
	"github.com/stretchr/testify/require"
	"net"
	"os"
	"syscall"
	"testing"
	"time"
)

// freeAddress returns a loopback address that nothing is listening on.
func freeAddress(t *testing.T) string {
	t.Helper()

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)

	address := listener.Addr().String()
	require.NoError(t, listener.Close())

	return address
}

func accepting(address string) bool {
	conn, err := net.DialTimeout("tcp", address, time.Second)

	if err != nil {
		return false
	}

	return conn.Close() == nil
}

func TestRun(t *testing.T) {
	var (
		httpAddress = freeAddress(t)
		tcpAddress  = freeAddress(t)
		stopSignal  = make(chan os.Signal, 1)
		stopped     = make(chan struct{})
	)

	go func() {
		run(httpAddress, tcpAddress, stopSignal)
		close(stopped)
	}()

	// both servers have to be up first: run hands them the stop over unbuffered
	// channels, so a send that arrives before a server selects on it is lost
	require.Eventually(
		t,
		func() bool { return accepting(httpAddress) && accepting(tcpAddress) },
		10*time.Second,
		10*time.Millisecond,
		"the HTTP and TCP servers never started accepting",
	)

	stopSignal <- syscall.SIGTERM

	select {
	case <-stopped:
	case <-time.After(30 * time.Second):
		require.FailNow(t, "run did not return after the stop signal")
	}

	require.Eventually(
		t,
		func() bool { return !accepting(httpAddress) && !accepting(tcpAddress) },
		10*time.Second,
		10*time.Millisecond,
		"run returned while a server was still accepting connections",
	)
}
