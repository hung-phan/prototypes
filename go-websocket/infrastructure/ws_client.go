package infrastructure

import (
	"github.com/gorilla/websocket"
	"go.uber.org/zap"
	"sync"
)

type WSClient struct {
	*baseClient

	conn         *websocket.Conn
	startOnce    sync.Once
	shutdownOnce sync.Once
	m            sync.Mutex
}

func (wsClient *WSClient) Start() {
	wsClient.m.Lock()
	defer wsClient.m.Unlock()

	wsClient.isStarted.Store(true)

	go wsClient.startOnce.Do(wsClient.readPump)
}

func (wsClient *WSClient) Shutdown() {
	wsClient.m.Lock()
	defer wsClient.m.Unlock()

	wsClient.markShutdown()

	go wsClient.shutdownOnce.Do(wsClient.gracefulShutdown)
}

func (wsClient *WSClient) Write(data []byte) (int, error) {
	wsClient.m.Lock()
	defer wsClient.m.Unlock()

	if err := wsClient.conn.WriteMessage(websocket.TextMessage, data); err != nil {
		return 0, err
	}

	return len(data), nil
}

// websocket won't try to do buffering like TCP, so WebSocket Flush is a no op
func (wsClient *WSClient) Flush() error {
	return nil
}

func (wsClient *WSClient) readPump() {
	defer wsClient.Shutdown()

	for {
		_, data, err := wsClient.conn.ReadMessage()

		if err != nil {
			if websocket.IsUnexpectedCloseError(
				err,
				websocket.CloseNormalClosure,
				websocket.CloseGoingAway,
				websocket.CloseNoStatusReceived,
				websocket.CloseAbnormalClosure,
			) {
				Log.Debug("ws read fail", zap.Error(err), zap.String("id", wsClient.GetID()))
			}
			return
		}

		// no batching here: ReadMessage blocks, so there is no way to tell whether
		// another frame is already available without waiting for one
		wsClient.broadcastToChannel(data)
	}
}

func (wsClient *WSClient) gracefulShutdown() {
	wsClient.m.Lock()
	defer wsClient.m.Unlock()

	err := wsClient.conn.WriteMessage(websocket.CloseMessage, []byte{})

	if err != nil {
		Log.Error("fail to send close signal", zap.Error(err))
	}

	err = wsClient.conn.Close()

	if err != nil {
		Log.Error("fail to close WebSocket connection", zap.Error(err))
	}

	wsClient.GetHub().Del(wsClient.GetID())
}

func NewWSClient(id string, conn *websocket.Conn) *WSClient {
	client := &WSClient{
		baseClient: newBaseClient(id, DefaultWSHub),
		conn:       conn,
	}

	DefaultWSHub.Set(id, client)

	return client
}
