package infrastructure

import (
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// stubClient is a Client that records the lifecycle calls a hub makes on it.
type stubClient struct {
	*baseClient

	startCount    atomic.Int32
	shutdownCount atomic.Int32
}

func (sc *stubClient) Start() {
	sc.startCount.Add(1)
	sc.isStarted.Store(true)
}

func (sc *stubClient) Shutdown() {
	sc.shutdownCount.Add(1)
	sc.isShutdown.Store(true)
}

func (sc *stubClient) Write(data []byte) (int, error) {
	return len(data), nil
}

func (sc *stubClient) Flush() error {
	return nil
}

func newStubClient(id string) *stubClient {
	return &stubClient{baseClient: &baseClient{id: id}}
}

func TestClientHub(t *testing.T) {
	t.Run("Get returns nil for an unknown key", func(t *testing.T) {
		assert.Nil(t, NewHub().Get("missing"))
	})

	t.Run("Get returns the client stored by Set", func(t *testing.T) {
		var (
			hub    = NewHub()
			client = newStubClient("one")
		)

		hub.Set("one", client)

		assert.Same(t, client, hub.Get("one"))
	})

	t.Run("Set overwrites an existing key", func(t *testing.T) {
		var (
			hub      = NewHub()
			original = newStubClient("one")
			replaced = newStubClient("one")
		)

		hub.Set("one", original)
		hub.Set("one", replaced)

		assert.Same(t, replaced, hub.Get("one"))
	})

	t.Run("Del removes the client", func(t *testing.T) {
		hub := NewHub()

		hub.Set("one", newStubClient("one"))
		hub.Del("one")

		assert.Nil(t, hub.Get("one"))
	})

	t.Run("Del on an unknown key is a no-op", func(t *testing.T) {
		var (
			hub    = NewHub()
			client = newStubClient("one")
		)

		hub.Set("one", client)
		hub.Del("missing")

		assert.Same(t, client, hub.Get("one"))
	})

	t.Run("ExecuteAll runs the handler for every client", func(t *testing.T) {
		var (
			hub   = NewHub()
			ids   = []string{"one", "two", "three"}
			mutex = &sync.Mutex{}
			seen  []string
		)

		for _, id := range ids {
			hub.Set(id, newStubClient(id))
		}

		hub.ExecuteAll(func(client Client) {
			mutex.Lock()
			defer mutex.Unlock()

			seen = append(seen, client.GetID())
		})

		assert.ElementsMatch(t, ids, seen)
	})

	t.Run("ExecuteAll on an empty hub returns without calling the handler", func(t *testing.T) {
		NewHub().ExecuteAll(func(client Client) {
			t.Errorf("handler must not be called, got %s", client.GetID())
		})
	})

	t.Run("ExecuteAll can be called repeatedly", func(t *testing.T) {
		var (
			hub    = NewHub()
			client = newStubClient("one")
		)

		hub.Set("one", client)

		hub.ExecuteAll(func(client Client) { client.Shutdown() })
		hub.ExecuteAll(func(client Client) { client.Shutdown() })

		assert.Equal(t, int32(2), client.shutdownCount.Load())
		assert.True(t, client.IsShutdown())
	})
}

func TestClientHubConcurrentAccess(t *testing.T) {
	const goroutines = 16

	var (
		hub      = NewHub()
		wg       = &sync.WaitGroup{}
		executed atomic.Int32
	)

	for i := range goroutines {

		wg.Go(func() {

			id := strconv.Itoa(i)

			hub.Set(id, newStubClient(id))
			hub.Get(id)
			hub.ExecuteAll(func(client Client) { executed.Add(1) })
			hub.Del(id)
		})
	}

	wg.Wait()

	assert.Positive(t, executed.Load())

	for i := range goroutines {
		assert.Nil(t, hub.Get(strconv.Itoa(i)))
	}
}

// Regression: ExecuteAll used to hold the hub write lock while running fn, which
// deadlocked the process whenever fn touched the hub - and Shutdown always does,
// via gracefulShutdown's hub.Del.
func TestClientHubExecuteAllDoesNotHoldLockDuringHandler(t *testing.T) {
	hub := NewHub()
	hub.Set("a", newStubClient("a"))

	done := make(chan struct{})

	go func() {
		defer close(done)

		hub.ExecuteAll(func(client Client) {
			hub.Get(client.GetID())
			hub.Set("b", newStubClient("b"))
			hub.Del(client.GetID())
		})
	}()

	select {
	case <-done:
	case <-time.After(10 * time.Second):
		require.FailNow(t, "ExecuteAll deadlocked against a handler that uses the hub")
	}

	assert.Nil(t, hub.Get("a"), "the handler deleted it")
	assert.NotNil(t, hub.Get("b"), "the handler added it")
}
