package infrastructure

import (
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"sync"
	"testing"
	"time"
)

// receive takes one message off ch instead of blocking the whole test run when
// a broadcast never arrives.
func receive(t *testing.T, ch DataChannel) []byte {
	t.Helper()

	select {
	case data := <-ch:
		return data
	case <-time.After(5 * time.Second):
		require.FailNow(t, "timed out waiting for data on the listener channel")
		return nil
	}
}

func TestBaseClientAccessors(t *testing.T) {
	var (
		hub = NewHub()
		bc  = &baseClient{id: "client-id", hub: hub}
	)

	assert.Equal(t, "client-id", bc.GetID())
	assert.Same(t, hub, bc.GetHub())
}

func TestBaseClientState(t *testing.T) {
	bc := &baseClient{}

	assert.False(t, bc.IsStarted())
	assert.False(t, bc.IsShutdown())

	bc.isStarted.Store(true)
	bc.isShutdown.Store(true)

	assert.True(t, bc.IsStarted())
	assert.True(t, bc.IsShutdown())
}

func TestBaseClientListeners(t *testing.T) {
	t.Run("broadcastToChannel reaches every listener", func(t *testing.T) {
		var (
			bc    = &baseClient{}
			first = make(DataChannel, 1)
			other = make(DataChannel, 1)
		)

		bc.AddListener(first)
		bc.AddListener(other)

		bc.broadcastToChannel([]byte("message"))

		assert.Equal(t, "message", string(receive(t, first)))
		assert.Equal(t, "message", string(receive(t, other)))
	})

	t.Run("broadcastToChannel without listeners is a no-op", func(t *testing.T) {
		(&baseClient{}).broadcastToChannel([]byte("message"))
	})

	t.Run("RemoveListener stops delivery to the removed channel", func(t *testing.T) {
		var (
			bc      = &baseClient{}
			removed = make(DataChannel, 1)
			kept    = make(DataChannel, 1)
		)

		bc.AddListener(removed)
		bc.AddListener(kept)
		bc.RemoveListener(removed)

		bc.broadcastToChannel([]byte("message"))

		assert.Equal(t, "message", string(receive(t, kept)))
		assert.Empty(t, removed)
	})

	t.Run("RemoveListener keeps the other listeners in order", func(t *testing.T) {
		var (
			bc      = &baseClient{}
			first   = make(DataChannel, 1)
			removed = make(DataChannel, 1)
			last    = make(DataChannel, 1)
		)

		bc.AddListener(first)
		bc.AddListener(removed)
		bc.AddListener(last)
		bc.RemoveListener(removed)

		assert.Equal(t, []DataChannel{first, last}, bc.channels)
	})

	t.Run("RemoveListener drops every copy of a duplicated channel", func(t *testing.T) {
		var (
			bc = &baseClient{}
			ch = make(DataChannel, 2)
		)

		bc.AddListener(ch)
		bc.AddListener(ch)
		bc.RemoveListener(ch)

		assert.Empty(t, bc.channels)
	})

	t.Run("RemoveListener ignores an unknown channel", func(t *testing.T) {
		var (
			bc    = &baseClient{}
			known = make(DataChannel, 1)
		)

		bc.AddListener(known)
		bc.RemoveListener(make(DataChannel))

		assert.Equal(t, []DataChannel{known}, bc.channels)
	})
}

func TestBaseClientConcurrentListeners(t *testing.T) {
	const goroutines = 8

	var (
		bc = &baseClient{}
		wg = &sync.WaitGroup{}
	)

	for range goroutines {

		wg.Go(func() {

			// buffered for every possible concurrent broadcast so no sender blocks
			ch := make(DataChannel, goroutines)

			bc.AddListener(ch)
			bc.broadcastToChannel([]byte("message"))
			bc.RemoveListener(ch)
		})
	}

	wg.Wait()

	assert.Empty(t, bc.channels)
}

// Regression: a broadcast to a listener nobody drains used to block its goroutine
// forever. Shutdown must release it.
func TestBaseClientBroadcastReleasedByShutdown(t *testing.T) {
	client := newBaseClient("stuck", NewHub())

	// unbuffered and never read, so the broadcast cannot complete on its own
	client.AddListener(make(DataChannel))

	returned := make(chan struct{})

	go func() {
		defer close(returned)

		client.broadcastBatch([][]byte{[]byte("blocked")})
	}()

	select {
	case <-returned:
		require.FailNow(t, "the broadcast should still be waiting on the listener")
	case <-time.After(50 * time.Millisecond):
	}

	client.markShutdown()

	select {
	case <-returned:
	case <-time.After(5 * time.Second):
		require.FailNow(t, "shutdown did not release the blocked broadcast")
	}
}
