package main

import (
	"github.com/hung-phan/prototypes/go-websocket/application"
	"github.com/hung-phan/prototypes/go-websocket/infrastructure"
	"os"
	"os/signal"
	"sync"
	"syscall"
)

// run serves until stopSignal fires, then shuts both servers down and waits for them.
func run(httpAddress, tcpAddress string, stopSignal <-chan os.Signal) {
	var (
		wg             = &sync.WaitGroup{}
		tcpStopSignal  = make(chan bool)
		httpStopSignal = make(chan bool)
	)

	go infrastructure.StartHTTPServer(
		httpAddress,
		httpStopSignal,
		wg,
		application.CreateRouter(),
	)

	go infrastructure.StartTCPServer(
		tcpAddress,
		tcpStopSignal,
		wg,
		application.ConnectionHandler,
	)

	<-stopSignal

	tcpStopSignal <- true
	httpStopSignal <- true

	wg.Wait()
}

func main() {
	stopSignal := make(chan os.Signal, 1)

	signal.Notify(stopSignal, syscall.SIGTERM, syscall.SIGINT)

	run(":3000", ":3001", stopSignal)
}
