package infrastructure

import "sync"

type ClientHub struct {
	rwMutex sync.RWMutex
	clients map[string]Client
}

func (ch *ClientHub) Get(key string) Client {
	ch.rwMutex.RLock()
	defer ch.rwMutex.RUnlock()

	if conn, ok := ch.clients[key]; ok {
		return conn
	}

	return nil
}

func (ch *ClientHub) Set(key string, client Client) {
	ch.rwMutex.Lock()
	defer ch.rwMutex.Unlock()

	ch.clients[key] = client
}

func (ch *ClientHub) Del(key string) {
	ch.rwMutex.Lock()
	defer ch.rwMutex.Unlock()

	delete(ch.clients, key)
}

// ExecuteAll runs fn against every client, without holding the hub lock while it
// does. Holding it deadlocks: fn is usually Shutdown, which ends in hub.Del.
func (ch *ClientHub) ExecuteAll(fn ClientHandler) {
	ch.rwMutex.RLock()

	clients := make([]Client, 0, len(ch.clients))

	for _, client := range ch.clients {
		clients = append(clients, client)
	}

	ch.rwMutex.RUnlock()

	var wg sync.WaitGroup

	for _, client := range clients {
		wg.Add(1)

		go func(client Client) {
			defer wg.Done()

			fn(client)
		}(client)
	}

	wg.Wait()
}

func NewHub() *ClientHub {
	return &ClientHub{
		clients: make(map[string]Client),
	}
}
