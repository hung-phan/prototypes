package infrastructure

import (
	"sync"
	"sync/atomic"
)

type baseClient struct {
	id  string
	hub *ClientHub
	// atomic: set by Start/Shutdown, read concurrently by connection handlers
	isStarted     atomic.Bool
	isShutdown    atomic.Bool
	done          chan struct{}
	doneOnce      sync.Once
	channels      []DataChannel
	channelsMutex sync.RWMutex
}

func newBaseClient(id string, hub *ClientHub) *baseClient {
	return &baseClient{id: id, hub: hub, done: make(chan struct{})}
}

// markShutdown also releases any broadcast blocked on a listener nobody drains.
func (bc *baseClient) markShutdown() {
	bc.isShutdown.Store(true)

	bc.doneOnce.Do(func() { close(bc.done) })
}

func (bc *baseClient) GetID() string {
	return bc.id
}

func (bc *baseClient) GetHub() *ClientHub {
	return bc.hub
}

func (bc *baseClient) AddListener(ch DataChannel) {
	bc.channelsMutex.Lock()
	defer bc.channelsMutex.Unlock()

	bc.channels = append(bc.channels, ch)
}

func (bc *baseClient) RemoveListener(ch DataChannel) {
	bc.channelsMutex.Lock()
	defer bc.channelsMutex.Unlock()

	for index := len(bc.channels) - 1; index >= 0; index-- {
		channel := bc.channels[index]

		if channel == ch {
			bc.channels = append(bc.channels[:index], bc.channels[index+1:]...)
		}
	}
}

func (bc *baseClient) IsStarted() bool {
	return bc.isStarted.Load()
}

func (bc *baseClient) IsShutdown() bool {
	return bc.isShutdown.Load()
}

func (bc *baseClient) broadcastToChannel(data []byte) {
	bc.broadcastBatch([][]byte{data})
}

// broadcastBatch delivers a batch to every listener, in order. It blocks until each
// listener accepts, which is what keeps messages ordered: call it sequentially (as
// readPump does) and listeners observe the stream in the order it arrived.
//
// The lock is released before sending, so a slow listener cannot hold off
// RemoveListener; done unblocks a send whose handler has already gone away.
func (bc *baseClient) broadcastBatch(batch [][]byte) {
	bc.channelsMutex.RLock()

	channels := append([]DataChannel(nil), bc.channels...)

	bc.channelsMutex.RUnlock()

	for _, data := range batch {
		for _, channel := range channels {
			select {
			case channel <- data:
			case <-bc.done:
				return
			}
		}
	}
}
