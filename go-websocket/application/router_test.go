package application

import (
	"github.com/gorilla/websocket"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestCreateRouter(t *testing.T) {
	server := httptest.NewServer(CreateRouter())

	defer server.Close()

	t.Run("echoes websocket messages back on /ws", func(t *testing.T) {
		conn, response, err := websocket.DefaultDialer.Dial(
			"ws"+strings.TrimPrefix(server.URL, "http")+"/ws",
			nil,
		)
		require.NoError(t, err)

		defer func() {
			_ = conn.Close()
		}()

		assert.Equal(t, http.StatusSwitchingProtocols, response.StatusCode)

		require.NoError(t, conn.WriteMessage(websocket.TextMessage, []byte("message")))
		require.NoError(t, conn.SetReadDeadline(time.Now().Add(10*time.Second)))

		messageType, data, err := conn.ReadMessage()
		require.NoError(t, err)
		assert.Equal(t, websocket.TextMessage, messageType)
		assert.Equal(t, "message", string(data))
	})

	t.Run("rejects a plain HTTP request on /ws", func(t *testing.T) {
		response, err := http.Get(server.URL + "/ws")
		require.NoError(t, err)

		defer func() {
			_ = response.Body.Close()
		}()

		assert.Equal(t, http.StatusBadRequest, response.StatusCode)
	})

	t.Run("has no other route", func(t *testing.T) {
		response, err := http.Get(server.URL + "/")
		require.NoError(t, err)

		defer func() {
			_ = response.Body.Close()
		}()

		assert.Equal(t, http.StatusNotFound, response.StatusCode)
	})
}
