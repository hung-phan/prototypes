package application

import (
	"github.com/hung-phan/prototypes/go-websocket/infrastructure"
	"time"
)

const (
	DefaultHealthCheckInterval = 5 * time.Second
	HealthCheckMessage         = "ping"

	// bounded on purpose: a full queue makes the sender wait, so a slow peer cannot
	// grow an unbounded backlog
	listenerBufferSize = 64
)

// NewConnectionHandler echoes broadcast data back to the client and probes it with
// HealthCheckMessage once idle for healthCheckInterval. Any inbound data counts as
// confirmation; a client that sends nothing back by the end of the next interval is
// shut down as dead. Clients must therefore answer, or they get disconnected.
func NewConnectionHandler(healthCheckInterval time.Duration) infrastructure.ClientHandler {
	return func(client infrastructure.Client) {
		ch := make(infrastructure.DataChannel, listenerBufferSize)

		client.AddListener(ch)

		go func() {
			// unregister rather than close: broadcastBatch parks a goroutine per
			// listener on the send, and closing under a parked sender panics
			defer client.RemoveListener(ch)

			awaitingConfirmation := false

			for {
				if client.IsShutdown() {
					return
				}

				select {
				case data := <-ch:
					awaitingConfirmation = false

					if err := sendBatch(client, data, ch); err != nil {
						client.Shutdown()

						return
					}

				case <-time.After(healthCheckInterval):
					if awaitingConfirmation {
						client.Shutdown()

						return
					}

					if err := send(client, []byte(HealthCheckMessage)); err != nil {
						client.Shutdown()

						return
					}

					awaitingConfirmation = true
				}
			}
		}()

		client.Start()
	}
}

func ConnectionHandler(client infrastructure.Client) {
	NewConnectionHandler(DefaultHealthCheckInterval)(client)
}

// send flushes because TCPClient buffers writes: an unflushed write never reaches
// the peer.
func send(client infrastructure.Client, data []byte) error {
	if _, err := client.Write(data); err != nil {
		return err
	}

	return client.Flush()
}

// sendBatch collapses a burst into one flush, and so one syscall, instead of one per
// message.
func sendBatch(client infrastructure.Client, data []byte, queued infrastructure.DataChannel) error {
	if _, err := client.Write(data); err != nil {
		return err
	}

	for draining := true; draining; {
		select {
		case next := <-queued:
			if _, err := client.Write(next); err != nil {
				return err
			}

		default:
			draining = false
		}
	}

	return client.Flush()
}
