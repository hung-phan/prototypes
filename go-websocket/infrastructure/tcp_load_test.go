package infrastructure

// TCP connection capacity. The benchmarks separate the three costs that get
// conflated when people say "connections per second": accepting and registering
// a connection, moving a message over an established one, and doing the former
// while the runtime is already busy.
//
// Take real numbers serially, never under -race:
//
//	go test -run XXX -bench 'TCP' -benchtime=5s -count=5 ./infrastructure/...
//	LOAD_TEST_CONNECTIONS=1000,5000 go test -timeout 20m -run TestTCPConnectionLoad -v ./infrastructure/...
//
// Verified here at small scale only, so that a measurement run is not competing
// with a correctness run: TestTCPConnectionLoad at 1, 10, 50 and 200 (the
// default table, 0.34s in total), at 1 and 10 under -short, at 500 through
// LOAD_TEST_CONNECTIONS (0.35s), and with the descriptor gate tripped by
// ulimit -H -n 300, which skips the 200 case. All three benchmarks were run at
// -benchtime=1x and -benchtime=100x, each also under -race.

import (
	"bufio"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"net"
	"os"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"
)

const tcpLoadTimeout = 30 * time.Second

// tcpTestServer is a StartTCPServer running an echo handler, plus the one hook a
// capacity test needs: every client the server registers is announced on
// registered, so a caller can tell accepted from served without sleeping.
type tcpTestServer struct {
	address    string
	registered chan Client
	stopSignal chan bool
	wg         *sync.WaitGroup
	done       chan struct{}
	stopOnce   sync.Once
}

// tcpStartTestServer starts an echo server on a free loopback port. buffer is
// how many registrations may go unread before a handler has to wait for one.
func tcpStartTestServer(tb testing.TB, buffer int) *tcpTestServer {
	tb.Helper()

	server := &tcpTestServer{
		address:    freeAddress(tb),
		registered: make(chan Client, buffer),
		stopSignal: make(chan bool),
		wg:         &sync.WaitGroup{},
		done:       make(chan struct{}),
	}

	go StartTCPServer(server.address, server.stopSignal, server.wg, server.echo)

	awaitListeningSocket(tb, server.address)

	tb.Cleanup(func() { server.stop(tb) })

	return server
}

// echo is the minimal ClientHandler this file measures against. application's
// ConnectionHandler cannot be used here, because that package imports this one.
func (server *tcpTestServer) echo(client Client) {
	ch := make(DataChannel)

	client.AddListener(ch)

	go func() {
		for {
			select {
			case data := <-ch:
				if _, err := client.Write(data); err != nil {
					return
				}

				// TCPClient buffers: an unflushed echo never reaches the peer
				if err := client.Flush(); err != nil {
					return
				}

			case <-server.done:
				return
			}
		}
	}()

	client.Start()

	select {
	case server.registered <- client:
	case <-server.done:
	}
}

// stop shuts the server down through its own stop signal, so that callers
// exercise the real shutdown path. Safe to call twice: Cleanup calls it again.
func (server *tcpTestServer) stop(tb testing.TB) {
	tb.Helper()

	server.stopOnce.Do(func() {
		server.stopSignal <- true

		awaitWaitGroup(tb, server.wg)

		// release the echo goroutines still parked on their listener channel
		close(server.done)
	})
}

// tcpDial opens one connection and waits until the server has registered and
// started its end of it, so that a measurement after this point is not paying
// for handler startup. No read deadline: a benchmark can run for minutes, and
// go test -timeout already catches a hang.
func tcpDial(tb testing.TB, server *tcpTestServer) *net.TCPConn {
	tb.Helper()

	conn, err := CreateTCPConnection(server.address)
	require.NoError(tb, err)

	tb.Cleanup(func() { _ = conn.Close() })

	select {
	case <-server.registered:
	case <-time.After(tcpLoadTimeout):
		require.FailNow(tb, "the server never registered the connection")
	}

	return conn
}

// tcpAwaitRegistrations collects count registrations and returns their client
// ids. The announcements are not correlated to a particular peer, which is
// enough: the server emits exactly one per connection it registers.
func tcpAwaitRegistrations(tb testing.TB, server *tcpTestServer, count int) []string {
	tb.Helper()

	var (
		ids      = make([]string, 0, count)
		deadline = time.After(tcpLoadTimeout)
	)

	for len(ids) < count {
		select {
		case client := <-server.registered:
			ids = append(ids, client.GetID())

		case <-deadline:
			require.FailNowf(
				tb,
				"timed out waiting for connections to register",
				"only %d of %d connections reached the hub", len(ids), count,
			)
		}
	}

	return ids
}

// tcpRoundTrip writes one line and waits for the echo of it. It reports through
// assert, not require, because it runs on its own goroutine.
func tcpRoundTrip(t *testing.T, conn *net.TCPConn, message string) {
	rw := bufio.NewReadWriter(bufio.NewReader(conn), bufio.NewWriter(conn))

	if _, err := rw.WriteString(message + "\n"); !assert.NoError(t, err) {
		return
	}

	if err := rw.Flush(); !assert.NoError(t, err) {
		return
	}

	data, err := rw.ReadBytes('\n')

	if !assert.NoError(t, err) {
		return
	}

	assert.Equal(t, message, string(data[:len(data)-1]))
}

// tcpConnectionBudget is how many simultaneous connections this process may
// hold. Both ends live here, so every connection costs two descriptors, and the
// run must leave the rest of the table to the toolchain and the other tests:
// it claims at most 40% of the soft limit. Note that the Go runtime raises the
// soft limit to the hard limit before main, so on a host with a generous hard
// limit this reports the hard limit however low the shell's ulimit -n is.
func tcpConnectionBudget(tb testing.TB) int {
	tb.Helper()

	var limit syscall.Rlimit

	require.NoError(tb, syscall.Getrlimit(syscall.RLIMIT_NOFILE, &limit))

	// RLIM_INFINITY would overflow the conversion to int
	return int(min(limit.Cur, 1<<20)) * 40 / 100 / 2
}

// tcpLoadConnectionCounts is the table TestTCPConnectionLoad walks. The
// defaults keep a plain go test run under a second; anything larger is opt in:
//
//	LOAD_TEST_CONNECTIONS=1000,5000 go test -run TestTCPConnectionLoad ./infrastructure/...
func tcpLoadConnectionCounts(t *testing.T) []int {
	t.Helper()

	if value := os.Getenv("LOAD_TEST_CONNECTIONS"); value != "" {
		var counts []int

		for field := range strings.SplitSeq(value, ",") {
			count, err := strconv.Atoi(strings.TrimSpace(field))
			require.NoError(t, err, "LOAD_TEST_CONNECTIONS must be a comma separated list of integers")

			counts = append(counts, count)
		}

		return counts
	}

	if testing.Short() {
		return []int{1, 10}
	}

	return []int{1, 10, 50, 200}
}

// BenchmarkTCPConnectionEstablishment measures dial, accept, hub registration
// and handler start, one connection per iteration.
func BenchmarkTCPConnectionEstablishment(b *testing.B) {
	server := tcpStartTestServer(b, 1)

	for b.Loop() {
		conn, err := CreateTCPConnection(server.address)

		if err != nil {
			b.Fatal(err)
		}

		// without this, closing tens of thousands of connections fills the
		// ephemeral port range with TIME_WAIT entries and the dial starts
		// failing part way through a long -benchtime; the cost is that teardown
		// is measured as an RST rather than a FIN
		if err := conn.SetLinger(0); err != nil {
			b.Fatal(err)
		}

		<-server.registered

		if err := conn.Close(); err != nil {
			b.Fatal(err)
		}
	}

	server.stop(b)
}

// BenchmarkTCPMessageThroughput measures one round trip over an established
// connection, which is the per-message cost with no connect cost in it.
func BenchmarkTCPMessageThroughput(b *testing.B) {
	var (
		server  = tcpStartTestServer(b, 1)
		conn    = tcpDial(b, server)
		rw      = bufio.NewReadWriter(bufio.NewReader(conn), bufio.NewWriter(conn))
		message = []byte("ping\n")
	)

	b.SetBytes(int64(len(message)))

	for b.Loop() {
		if _, err := rw.Write(message); err != nil {
			b.Fatal(err)
		}

		if err := rw.Flush(); err != nil {
			b.Fatal(err)
		}

		if _, err := rw.ReadBytes('\n'); err != nil {
			b.Fatal(err)
		}
	}

	server.stop(b)
}

// BenchmarkTCPConcurrentConnections is BenchmarkTCPConnectionEstablishment with
// GOMAXPROCS peers dialling at once, which is what shows up the server's single
// accept loop.
func BenchmarkTCPConcurrentConnections(b *testing.B) {
	// more registrations outstanding than any plausible parallelism, so a
	// handler never waits for a reader
	server := tcpStartTestServer(b, 1024)

	b.RunParallel(func(pb *testing.PB) {
		for pb.Next() {
			conn, err := CreateTCPConnection(server.address)

			if err != nil {
				b.Error(err)
				return
			}

			if err := conn.SetLinger(0); err != nil {
				b.Error(err)
				return
			}

			<-server.registered

			if err := conn.Close(); err != nil {
				b.Error(err)
				return
			}
		}
	})

	server.stop(b)
}

func TestTCPConnectionLoad(t *testing.T) {
	for _, count := range tcpLoadConnectionCounts(t) {
		t.Run(strconv.Itoa(count)+"-connections", func(t *testing.T) {
			if budget := tcpConnectionBudget(t); count > budget {
				t.Skipf(
					"%d connections need more file descriptors than this host allows (budget %d of RLIMIT_NOFILE)",
					count, budget,
				)
			}

			var (
				server = tcpStartTestServer(t, count)
				conns  = make([]*net.TCPConn, count)
				dialWG = &sync.WaitGroup{}
			)

			for index := range conns {

				dialWG.Go(func() {

					conn, err := CreateTCPConnection(server.address)

					if !assert.NoError(t, err) {
						return
					}

					if !assert.NoError(t, conn.SetDeadline(time.Now().Add(tcpLoadTimeout))) {
						_ = conn.Close()

						return
					}

					conns[index] = conn
				})
			}

			awaitWaitGroup(t, dialWG)

			// registered after the dials are joined: nothing writes conns now
			t.Cleanup(func() {
				for _, conn := range conns {
					if conn != nil {
						_ = conn.Close()
					}
				}
			})

			for index, conn := range conns {
				require.NotNil(t, conn, "connection %d never connected", index)
			}

			ids := tcpAwaitRegistrations(t, server, count)

			for _, id := range ids {
				require.NotNil(t, DefaultTCPHub.Get(id), "the server dropped client %s from the hub", id)
			}

			roundTripWG := &sync.WaitGroup{}

			for index, conn := range conns {

				roundTripWG.Go(func() {

					tcpRoundTrip(t, conn, "ping "+strconv.Itoa(index))
				})
			}

			awaitWaitGroup(t, roundTripWG)

			// the peers stay open: taking every client down is the stop path's job
			server.stop(t)

			require.Eventually(
				t,
				func() bool {
					for _, id := range ids {
						if DefaultTCPHub.Get(id) != nil {
							return false
						}
					}

					return true
				},
				tcpLoadTimeout,
				5*time.Millisecond,
				"shutting the server down left clients on the hub",
			)
		})
	}
}
