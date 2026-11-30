package application

import (
	"errors"
	"github.com/hung-phan/prototypes/go-websocket/infrastructure"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// fakeClient records what ConnectionHandler does to the client it is given.
type fakeClient struct {
	mutex     sync.Mutex
	listeners []infrastructure.DataChannel
	written   []string
	calls     []string

	writes chan []byte
	// set before ConnectionHandler runs, so the handler loop ends on the first
	// write instead of waiting out its 5 second select
	shutdownOnWrite bool
	// errors to return from Write / Flush, also set before ConnectionHandler runs
	writeErr error
	flushErr error
	// how many writes succeed before writeErr starts being returned
	writesBeforeErr int
	// called with the listener as ConnectionHandler registers it, before the handler
	// goroutine exists: the only point at which the test can fill the listener buffer
	// with nothing racing to drain it
	onAddListener func(infrastructure.DataChannel)

	started  atomic.Bool
	shutdown atomic.Bool
}

func (fc *fakeClient) GetID() string {
	return "fake-client"
}

func (fc *fakeClient) GetHub() *infrastructure.ClientHub {
	return nil
}

func (fc *fakeClient) AddListener(ch infrastructure.DataChannel) {
	fc.mutex.Lock()
	fc.listeners = append(fc.listeners, ch)
	fc.mutex.Unlock()

	if fc.onAddListener != nil {
		fc.onAddListener(ch)
	}
}

func (fc *fakeClient) RemoveListener(ch infrastructure.DataChannel) {
	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	for index, listener := range fc.listeners {
		if listener == ch {
			fc.listeners = append(fc.listeners[:index], fc.listeners[index+1:]...)
			return
		}
	}
}

func (fc *fakeClient) Start() {
	fc.started.Store(true)
}

func (fc *fakeClient) Shutdown() {
	fc.shutdown.Store(true)
}

func (fc *fakeClient) Write(data []byte) (int, error) {
	writes := fc.record("Write", string(data))

	// non-blocking: a health check probe loop outlives the assertions it feeds, and
	// a parked Write would keep the handler goroutine alive past the test
	select {
	case fc.writes <- data:
	default:
	}

	if fc.shutdownOnWrite {
		fc.shutdown.Store(true)
	}

	if fc.writeErr != nil && writes > fc.writesBeforeErr {
		return 0, fc.writeErr
	}

	return len(data), nil
}

func (fc *fakeClient) Flush() error {
	fc.record("Flush", "")

	return fc.flushErr
}

// record returns the number of writes recorded so far, this one included.
func (fc *fakeClient) record(call, data string) int {
	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	fc.calls = append(fc.calls, call)

	if call == "Write" {
		fc.written = append(fc.written, data)
	}

	return len(fc.written)
}

// callOrder returns every Write / Flush the handler made, in order.
func (fc *fakeClient) callOrder() []string {
	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	return append([]string(nil), fc.calls...)
}

// writtenData returns every payload passed to Write, including ones dropped by the
// non-blocking send above.
func (fc *fakeClient) writtenData() []string {
	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	return append([]string(nil), fc.written...)
}

func (fc *fakeClient) IsStarted() bool {
	return fc.started.Load()
}

func (fc *fakeClient) IsShutdown() bool {
	return fc.shutdown.Load()
}

func (fc *fakeClient) listener(t *testing.T) infrastructure.DataChannel {
	t.Helper()

	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	require.Len(t, fc.listeners, 1, "ConnectionHandler registers exactly one listener")

	return fc.listeners[0]
}

func (fc *fakeClient) listenerCount() int {
	fc.mutex.Lock()
	defer fc.mutex.Unlock()

	return len(fc.listeners)
}

// nextWrite waits for the next payload the handler writes to the client.
func (fc *fakeClient) nextWrite(t *testing.T) string {
	t.Helper()

	select {
	case data := <-fc.writes:
		return string(data)
	case <-time.After(5 * time.Second):
		require.FailNow(t, "timed out waiting for the client to be written to")

		return ""
	}
}

func TestConnectionHandler(t *testing.T) {
	t.Run("writes broadcast data back to the client", func(t *testing.T) {
		client := &fakeClient{
			writes:          make(chan []byte, 1),
			shutdownOnWrite: true,
		}

		ConnectionHandler(client)

		assert.True(t, client.IsStarted(), "ConnectionHandler starts the client")

		ch := client.listener(t)
		ch <- []byte("message")

		select {
		case data := <-client.writes:
			assert.Equal(t, "message", string(data))
		case <-time.After(5 * time.Second):
			require.FailNow(t, "timed out waiting for the client to be written to")
		}

		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered once the client reports shutdown",
		)
	})

	t.Run("stops straight away when the client is already shutdown", func(t *testing.T) {
		client := &fakeClient{writes: make(chan []byte, 1)}

		client.Shutdown()
		ConnectionHandler(client)

		assert.True(t, client.IsStarted())

		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered without waiting out the select",
		)
		assert.Empty(t, client.writes)
	})
}

func TestNewConnectionHandlerHealthCheck(t *testing.T) {
	// short enough to probe several times within a test, long enough to survive a
	// scheduling hiccup under -race
	const probeInterval = 10 * time.Millisecond

	// longer than any test takes, so only the echo path runs
	const noProbe = time.Minute

	t.Run("probes an idle client once the interval passes", func(t *testing.T) {
		client := &fakeClient{writes: make(chan []byte, 1)}
		t.Cleanup(client.Shutdown)

		NewConnectionHandler(probeInterval)(client)

		assert.True(t, client.IsStarted())
		assert.Equal(t, HealthCheckMessage, client.nextWrite(t))
	})

	t.Run("shuts down an idle client that never answers the probe", func(t *testing.T) {
		client := &fakeClient{writes: make(chan []byte, 1)}

		NewConnectionHandler(probeInterval)(client)

		assert.Equal(t, HealthCheckMessage, client.nextWrite(t))

		require.Eventually(
			t,
			client.IsShutdown,
			5*time.Second,
			5*time.Millisecond,
			"a client that does not confirm the probe is treated as dead",
		)
		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered",
		)

		assert.Equal(
			t,
			1,
			countOf(client.writtenData(), HealthCheckMessage),
			"the handler probes once and gives up, it does not keep pinging a dead peer",
		)
	})

	t.Run("keeps probing a client that answers", func(t *testing.T) {
		client := &fakeClient{writes: make(chan []byte, 1)}
		t.Cleanup(client.Shutdown)

		NewConnectionHandler(probeInterval)(client)

		ch := client.listener(t)

		// answering each probe proves liveness, so the handler probes again rather
		// than shutting the client down
		for probe := 1; probe <= 3; probe++ {
			require.Equal(t, HealthCheckMessage, client.nextWrite(t), "probe %d", probe)

			ch <- []byte("pong")

			require.Equal(t, "pong", client.nextWrite(t), "echo of confirmation %d", probe)
			require.False(t, client.IsShutdown(), "a confirmed probe keeps the client alive")
		}
	})

	t.Run("does not probe a client that keeps receiving data", func(t *testing.T) {
		const interval = 100 * time.Millisecond

		client := &fakeClient{writes: make(chan []byte, 1)}
		t.Cleanup(client.Shutdown)

		NewConnectionHandler(interval)(client)

		ch := client.listener(t)

		// pacing the sends off the echoes keeps this off the wall clock: every round
		// trip re-arms time.After long before the interval is up
		for echo := 1; echo <= 20; echo++ {
			ch <- []byte("message")

			require.Equal(t, "message", client.nextWrite(t), "echo %d", echo)
		}

		assert.NotContains(t, client.writtenData(), HealthCheckMessage, "activity suppresses the probe")
	})

	t.Run("shuts the client down when the probe write fails", func(t *testing.T) {
		client := &fakeClient{
			writes:   make(chan []byte, 1),
			writeErr: errors.New("broken pipe"),
		}

		NewConnectionHandler(probeInterval)(client)

		assert.Equal(t, HealthCheckMessage, client.nextWrite(t))

		require.Eventually(
			t,
			client.IsShutdown,
			5*time.Second,
			5*time.Millisecond,
			"a probe that cannot be sent means the peer is gone",
		)
		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered",
		)
	})

	t.Run("shuts the client down when the probe flush fails", func(t *testing.T) {
		client := &fakeClient{
			writes:   make(chan []byte, 1),
			flushErr: errors.New("broken pipe"),
		}

		NewConnectionHandler(probeInterval)(client)

		assert.Equal(t, HealthCheckMessage, client.nextWrite(t))

		require.Eventually(
			t,
			client.IsShutdown,
			5*time.Second,
			5*time.Millisecond,
			"a flush failure fails the probe just like a write failure",
		)
		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered",
		)
	})

	t.Run("flushes after writing an echo", func(t *testing.T) {
		client := &fakeClient{
			writes:          make(chan []byte, 1),
			shutdownOnWrite: true,
		}

		NewConnectionHandler(noProbe)(client)

		client.listener(t) <- []byte("message")

		require.Equal(t, "message", client.nextWrite(t))
		require.Eventually(
			t,
			func() bool { return len(client.callOrder()) == 2 },
			5*time.Second,
			5*time.Millisecond,
			"TCPClient buffers writes, so an echo that is not flushed never reaches the peer",
		)
		assert.Equal(t, []string{"Write", "Flush"}, client.callOrder())
	})

	t.Run("collapses a burst of queued messages into one flush", func(t *testing.T) {
		burst := []string{"one", "two", "three", "four", "five"}

		client := &fakeClient{
			writes:          make(chan []byte, len(burst)),
			shutdownOnWrite: true,
			onAddListener: func(ch infrastructure.DataChannel) {
				for _, message := range burst {
					ch <- []byte(message)
				}
			},
		}

		NewConnectionHandler(noProbe)(client)

		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered once the burst has been handled",
		)

		assert.Equal(t, burst, client.writtenData(), "every queued message is written, in order")
		assert.Equal(
			t,
			append(slices.Repeat([]string{"Write"}, len(burst)), "Flush"),
			client.callOrder(),
			"a burst of N messages costs one flush, and so one syscall, not N",
		)
	})

	t.Run("shuts the client down when a write fails while draining the queue", func(t *testing.T) {
		client := &fakeClient{
			writes:   make(chan []byte, 2),
			writeErr: errors.New("broken pipe"),
			// the first write has to succeed, or the drain loop is never reached
			writesBeforeErr: 1,
			onAddListener: func(ch infrastructure.DataChannel) {
				ch <- []byte("first")
				ch <- []byte("second")
			},
		}

		NewConnectionHandler(noProbe)(client)

		require.Eventually(
			t,
			client.IsShutdown,
			5*time.Second,
			5*time.Millisecond,
			"a write that fails while draining means the peer is gone, like any other send failure",
		)
		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered",
		)

		assert.Equal(t, []string{"first", "second"}, client.writtenData())
		assert.NotContains(t, client.callOrder(), "Flush", "a failed drain write short-circuits the flush")
	})

	t.Run("shuts the client down when an echo write fails", func(t *testing.T) {
		client := &fakeClient{
			writes:   make(chan []byte, 1),
			writeErr: errors.New("broken pipe"),
		}

		NewConnectionHandler(noProbe)(client)

		client.listener(t) <- []byte("message")

		require.Equal(t, "message", client.nextWrite(t))
		require.Eventually(
			t,
			client.IsShutdown,
			5*time.Second,
			5*time.Millisecond,
			"a write that fails means the peer is gone, on the echo path too",
		)
		require.Eventually(
			t,
			func() bool { return client.listenerCount() == 0 },
			5*time.Second,
			5*time.Millisecond,
			"the listener is unregistered",
		)
		assert.NotContains(t, client.callOrder(), "Flush", "a failed write short-circuits the flush")
	})
}

func countOf(values []string, want string) int {
	count := 0

	for _, value := range values {
		if value == want {
			count++
		}
	}

	return count
}
