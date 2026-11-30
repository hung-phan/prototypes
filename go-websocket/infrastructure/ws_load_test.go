package infrastructure

// Connection capacity measurements for the websocket side: StartHTTPServer plus
// WSClient. Both peers of every connection live in this process, so a connection
// costs two file descriptors, and the load test sizes itself against
// RLIMIT_NOFILE rather than assuming the box it runs on.
//
// Verified on a 32 CPU host: the load test table (16, 200 and 1000 connections)
// under -race -count=2 and without -race, LOAD_TEST_CONNECTIONS=4000 once
// without -race, and the benchmarks at -benchtime=1x and -benchtime=100x. The
// 1000 case takes under half a second, so the table stays in a plain go test
// run. The real numbers are meant to be taken without -race, which distorts
// them badly.

import (
	"bytes"
	"fmt"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/gorilla/mux"
	"github.com/gorilla/websocket"
	"github.com/segmentio/ksuid"
	"github.com/stretchr/testify/require"
	"go.uber.org/zap"
)

const (
	// wsIDQueryParam lets the dialer pick the id the server registers it under, so
	// that a test can look its own connection up on DefaultWSHub.
	wsIDQueryParam = "id"

	// wsReadyMessage is the first frame the echo route sends. The peer reading it
	// is proof that the hub registration behind it has already happened, which is
	// cheaper and more precise than polling the hub.
	wsReadyMessage = "ready"

	// wsIOTimeout bounds every dial, read and write. It sits below the 10s budget
	// of awaitWaitGroup so that a stalled connection reports itself before the
	// fan-in waiting on it gives up.
	wsIOTimeout = 5 * time.Second

	// wsEchoIdleCheck is how often an idle echo loop looks at whether its client
	// has gone away. Same trick as application.NewConnectionHandler: a listener has
	// no other way to learn its client is shut down, and without it every closed
	// connection would leave a goroutine parked for the rest of the run.
	wsEchoIdleCheck = 50 * time.Millisecond

	// wsShortModeConnections is the largest load case that still runs under -short.
	wsShortModeConnections = 200

	// wsConnectionsEnv replaces the load test table with a single count, for
	// capacity runs that are too slow to belong in go test ./...
	wsConnectionsEnv = "LOAD_TEST_CONNECTIONS"

	// wsDescriptorShare is the share of RLIMIT_NOFILE the load test is willing to
	// hold open, so that the rest of the run still has descriptors to work with.
	wsDescriptorShare = 0.4
)

// wsDialer replaces websocket.DefaultDialer only to cap the handshake: the
// default 45s would outlive the test that is waiting on it.
var wsDialer = &websocket.Dialer{HandshakeTimeout: wsIOTimeout}

// wsEchoRouter is the minimal equivalent of application.CreateRouter, which this
// package cannot import: it upgrades /ws, registers a WSClient on DefaultWSHub
// and echoes back whatever the peer sends.
func wsEchoRouter() *mux.Router {
	var (
		upgrader = websocket.Upgrader{
			CheckOrigin: func(r *http.Request) bool {
				return true
			},
		}
		router = mux.NewRouter()
	)

	router.HandleFunc(
		"/ws",
		func(w http.ResponseWriter, r *http.Request) {
			conn, err := upgrader.Upgrade(w, r, nil)

			if err != nil {
				Log.Debug("websocket upgrade fail", zap.Error(err))
				return
			}

			client := NewWSClient(r.URL.Query().Get(wsIDQueryParam), conn)

			// sent before the echo loop starts, so it cannot interleave with an echo
			if _, err := client.Write([]byte(wsReadyMessage)); err != nil {
				Log.Debug("websocket ready write fail", zap.Error(err))

				client.Shutdown()

				return
			}

			wsEchoHandler(client)
		},
	)

	return router
}

// wsEchoHandler writes everything the client broadcasts back to its peer. It is
// application.NewConnectionHandler without the health check probe, which would
// only add traffic a capacity measurement has to account for.
func wsEchoHandler(client Client) {
	ch := make(DataChannel)

	client.AddListener(ch)

	go func() {
		// unregister rather than close: broadcastToChannel parks a goroutine per
		// listener on the send, and closing under a parked sender panics
		defer client.RemoveListener(ch)

		for {
			select {
			case data := <-ch:
				if _, err := client.Write(data); err != nil {
					return
				}

				// a no-op for websockets, kept for symmetry with the TCP handler
				if err := client.Flush(); err != nil {
					return
				}

			case <-time.After(wsEchoIdleCheck):
				if client.IsShutdown() {
					return
				}
			}
		}
	}()

	client.Start()
}

// wsTestServer starts the echo router on a free address through StartHTTPServer
// and returns the websocket URL, the prefix its clients are registered under, and
// a function that stops the server and waits for it to return. The server is
// stopped at cleanup if the caller has not stopped it, and the cleanup also
// checks that it left nothing of this run behind on DefaultWSHub.
func wsTestServer(tb testing.TB) (url string, prefix string, stop func()) {
	var (
		address    = freeAddress(tb)
		stopSignal = make(chan bool)
		wg         = &sync.WaitGroup{}
		stopOnce   = &sync.Once{}
	)

	go StartHTTPServer(address, stopSignal, wg, wsEchoRouter())

	awaitListeningSocket(tb, address)

	prefix = ksuid.New().String()

	stop = func() {
		stopOnce.Do(func() {
			stopSignal <- true

			awaitWaitGroup(tb, wg)
		})
	}

	tb.Cleanup(func() {
		// Deregister first, stop second. ClientHub.ExecuteAll holds the hub lock
		// while it calls Shutdown on every client, and a client already inside
		// gracefulShutdown holds its own lock while waiting for that same hub lock in
		// Del: hub lock then client lock against client lock then hub lock. Stopping
		// the server while a peer has just gone away deadlocks it for good, and the
		// hub is a singleton, so everything after it blocks too. Letting the
		// connections this run closed finish deregistering leaves ExecuteAll nothing
		// to walk.
		wsAwaitDeregistered(tb, prefix)

		stop()
	})

	return "ws://" + address + "/ws", prefix, stop
}

// wsID names the connection at index for a given run.
func wsID(prefix string, index int) string {
	return prefix + "-" + strconv.Itoa(index)
}

// wsOpen dials the echo route and waits until the server has registered the
// connection. It returns the error instead of failing the test, because it is
// also called from b.RunParallel goroutines, where FailNow is not allowed.
func wsOpen(url string, id string) (*websocket.Conn, error) {
	conn, _, err := wsDialer.Dial(url+"?"+wsIDQueryParam+"="+id, nil)

	if err != nil {
		return nil, err
	}

	if err := wsAwaitReady(conn, id); err != nil {
		_ = conn.Close()

		return nil, err
	}

	return conn, nil
}

// wsAwaitReady waits for the ready frame and checks that the client it announces
// is on DefaultWSHub.
func wsAwaitReady(conn *websocket.Conn, id string) error {
	if err := conn.SetReadDeadline(time.Now().Add(wsIOTimeout)); err != nil {
		return err
	}

	_, data, err := conn.ReadMessage()

	if err != nil {
		return fmt.Errorf("read the ready frame of %s: %w", id, err)
	}

	if string(data) != wsReadyMessage {
		return fmt.Errorf("first frame of %s is %q, want %q", id, data, wsReadyMessage)
	}

	if DefaultWSHub.Get(id) == nil {
		return fmt.Errorf("%s is not registered on DefaultWSHub", id)
	}

	return nil
}

// wsRoundTrip sends message and waits for the echo of it. Every call sets fresh
// deadlines, so a server that stops answering fails its caller instead of
// hanging the run.
func wsRoundTrip(conn *websocket.Conn, message []byte) error {
	if err := conn.SetWriteDeadline(time.Now().Add(wsIOTimeout)); err != nil {
		return err
	}

	if err := conn.WriteMessage(websocket.TextMessage, message); err != nil {
		return err
	}

	if err := conn.SetReadDeadline(time.Now().Add(wsIOTimeout)); err != nil {
		return err
	}

	_, data, err := conn.ReadMessage()

	if err != nil {
		return err
	}

	// bytes.Equal rather than require.Equal: this runs inside a timed loop, and
	// boxing the payloads for testify would allocate on every message
	if !bytes.Equal(data, message) {
		return fmt.Errorf("echo returned %q, want %q", data, message)
	}

	return nil
}

// wsRegisteredCount counts the clients on DefaultWSHub that belong to one run.
// It reads the hub's map under the hub's own lock because ClientHub cannot
// enumerate its keys, and filters by prefix because the hub is a package
// singleton that other tests register on too.
func wsRegisteredCount(prefix string) int {
	DefaultWSHub.rwMutex.RLock()
	defer DefaultWSHub.rwMutex.RUnlock()

	count := 0

	for id := range DefaultWSHub.clients {
		if strings.HasPrefix(id, prefix) {
			count++
		}
	}

	return count
}

// wsAwaitDeregistered waits until nothing from this run is left on DefaultWSHub.
// Shutdown unregisters from a goroutine, so this is the only safe moment to
// claim the hub is clean.
func wsAwaitDeregistered(tb testing.TB, prefix string) {
	tb.Helper()

	require.Eventually(
		tb,
		func() bool { return wsRegisteredCount(prefix) == 0 },
		10*time.Second,
		10*time.Millisecond,
		"clients of this run are still registered on DefaultWSHub",
	)
}

// wsConnectionBudget returns how many connections this process can hold open at
// once: wsDescriptorShare of RLIMIT_NOFILE, halved because both peers of a
// connection live here. The limit read here is the one the process really has,
// which is the hard limit: the Go runtime raises the soft limit to it at startup,
// so a low ulimit -n in the calling shell does not show up.
func wsConnectionBudget(tb testing.TB) (budget int, limit uint64) {
	var rlimit syscall.Rlimit

	require.NoError(tb, syscall.Getrlimit(syscall.RLIMIT_NOFILE, &rlimit))

	share := float64(rlimit.Cur) * wsDescriptorShare / 2

	// RLIM_INFINITY would overflow an int, and no test needs more than this anyway
	if share > float64(1<<31) {
		share = float64(1 << 31)
	}

	return int(share), rlimit.Cur
}

// BenchmarkWSConnectionEstablishment measures one full upgrade: dial, handshake,
// and the hub registration that the ready frame confirms. The connection is
// closed in the same iteration, so the cost of tearing the dialer side down is
// included.
func BenchmarkWSConnectionEstablishment(b *testing.B) {
	url, prefix, _ := wsTestServer(b)

	b.ReportAllocs()

	for i := 0; b.Loop(); i++ {
		conn, err := wsOpen(url, wsID(prefix, i))
		require.NoError(b, err)
		require.NoError(b, conn.Close())
	}
}

// BenchmarkWSMessageThroughput measures one echo round trip on an established
// connection. The connection is set up before the timer starts, so this is the
// per-message cost, not the per-connection one.
func BenchmarkWSMessageThroughput(b *testing.B) {
	var (
		url, prefix, _ = wsTestServer(b)
		message        = []byte("benchmark message")
	)

	conn, err := wsOpen(url, wsID(prefix, 0))
	require.NoError(b, err)

	b.Cleanup(func() {
		_ = conn.Close()
	})

	b.SetBytes(int64(len(message)))
	b.ReportAllocs()

	for b.Loop() {
		require.NoError(b, wsRoundTrip(conn, message))
	}
}

// BenchmarkWSConcurrentConnections measures the same upgrade as
// BenchmarkWSConnectionEstablishment with GOMAXPROCS goroutines dialing at once,
// so that the two numbers together show how the upgrade path scales. Give it a
// real -benchtime: at a few iterations per goroutine the number is mostly the
// cold start of the goroutines themselves.
func BenchmarkWSConcurrentConnections(b *testing.B) {
	var (
		url, prefix, _ = wsTestServer(b)
		next           atomic.Int64
	)

	b.ReportAllocs()
	b.ResetTimer()

	b.RunParallel(func(pb *testing.PB) {
		for pb.Next() {
			conn, err := wsOpen(url, wsID(prefix, int(next.Add(1))))

			// Error not FailNow: FailNow off the benchmark goroutine is not allowed
			if err != nil {
				b.Error(err)

				return
			}

			if err := conn.Close(); err != nil {
				b.Error(err)

				return
			}
		}
	})
}

// TestWSConnectionLoad holds many websocket connections open at once and checks
// that every one of them upgraded, registered on DefaultWSHub and echoed its
// own id back, and that stopping the server deregisters all of them.
func TestWSConnectionLoad(t *testing.T) {
	counts := []int{16, 200, 1000}

	if override := os.Getenv(wsConnectionsEnv); override != "" {
		counts = nil

		for field := range strings.SplitSeq(override, ",") {
			count, err := strconv.Atoi(strings.TrimSpace(field))
			require.NoError(t, err, "%s must be a comma separated list of integers", wsConnectionsEnv)
			require.Positive(t, count, "%s must be positive", wsConnectionsEnv)

			counts = append(counts, count)
		}
	}

	budget, limit := wsConnectionBudget(t)

	for _, connections := range counts {
		t.Run(fmt.Sprintf("%d connections", connections), func(t *testing.T) {
			if connections > budget {
				t.Skipf(
					"%d connections need more than %.0f%% of the %d descriptor limit",
					connections,
					wsDescriptorShare*100,
					limit,
				)
			}

			if connections > wsShortModeConnections && testing.Short() {
				t.Skipf("%d connections is more than -short should spend", connections)
			}

			var (
				url, prefix, stop = wsTestServer(t)
				conns             = make([]*websocket.Conn, connections)
				failures          = make([]error, connections)
				wg                = &sync.WaitGroup{}
			)

			t.Cleanup(func() {
				for _, conn := range conns {
					if conn != nil {
						_ = conn.Close()
					}
				}
			})

			for i := range connections {

				wg.Go(func() {

					conn, err := wsOpen(url, wsID(prefix, i))

					if err != nil {
						failures[i] = err

						return
					}

					conns[i] = conn

					// the id as payload: an echo on the wrong connection is a failure too
					failures[i] = wsRoundTrip(conn, []byte(wsID(prefix, i)))
				})
			}

			awaitWaitGroup(t, wg)

			for i, err := range failures {
				require.NoError(t, err, "connection %d", i)
			}

			require.Equal(
				t,
				connections,
				wsRegisteredCount(prefix),
				"every live connection is registered on DefaultWSHub",
			)

			stop()

			wsAwaitDeregistered(t, prefix)
		})
	}
}
