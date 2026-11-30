package infrastructure

import (
	"github.com/segmentio/ksuid"
	"go.uber.org/zap"
	"net"
	"sync"
	"time"
)

const acceptErrorBackoff = 5 * time.Millisecond

func StartTCPServer(
	address string,
	stopSignal chan bool,
	wg *sync.WaitGroup,
	ch ClientHandler,
) {
	wg.Add(1)

	listener, err := net.Listen("tcp", address)

	// Error not Fatal: os.Exit here would skip wg.Done and deadlock the caller
	if err != nil {
		Log.Error("failed to start TCP server:", zap.Error(err))
		wg.Done()

		return
	}

	Log.Info("start TCP server", zap.String("address", address))

	var (
		connCh = make(chan *net.TCPConn)
		done   = make(chan struct{})
	)

	go func() {
		for {
			conn, err := listener.Accept()

			if err != nil {
				Log.Debug("failed to accept new connection request:", zap.Error(err))

				select {
				case <-done:
					return
				default:
				}

				// a persistent error (EMFILE once descriptors run out) would spin a core
				time.Sleep(acceptErrorBackoff)

				continue
			}

			select {
			case connCh <- conn.(*net.TCPConn):
			case <-done:
				// the select loop below has already returned, so nobody will serve this
				closeTCPConn(conn.(*net.TCPConn))

				return
			}
		}
	}()

	for {
		select {
		case conn := <-connCh:
			go ch(NewTCPClient(
				ksuid.New().String(),
				conn,
			))

		case <-stopSignal:
			DefaultTCPHub.ExecuteAll(func(client Client) {
				client.Shutdown()
			})

			close(done)

			if err := listener.Close(); err != nil {
				Log.Error("failed to close TCP server:", zap.Error(err))
			}

			Log.Info("Shutdown TCP server")

			wg.Done()

			return
		}
	}
}
