# Go WebSocket

WebSocket and TCP server prototype: a connection hub, per-connection handlers with
health checks, and batched reads and writes.

Go 1.26. Module `github.com/hung-phan/prototypes/go-websocket`.

```
main.go              run() wires both servers; main() only installs signal handlers
application/         handlers (echo + health check), router
infrastructure/      servers, clients, connection hub, logger
```

`infrastructure` owns transport; `application` owns behavior and imports
`infrastructure`, never the reverse.

## Run

```sh
go run .            # HTTP/WebSocket on :3000, TCP on :3001
```

## Test

```sh
go build ./...
go test -race ./...                 # must be green
gofmt -l .                          # must be empty
go vet ./...                        # must be clean
```

## Coverage

**Must stay above 95% of statements.** If a change drops it, add the tests in the
same change.

```sh
go test -coverprofile=/tmp/c.out ./... && go tool cover -func=/tmp/c.out | tail -1
awk '$3==0 {print $1, "stmts="$2}' /tmp/c.out      # what is missed
go tool cover -html=/tmp/c.out                     # the same, visually
```

These are deliberately uncovered — do not add a test-only injection seam to reach
them:

- `main()` — signal wiring only; the real logic is in `run()`, which is tested.
- `logger.go` `zap.NewDevelopment()` failure — not reachable.
- `tcp_client.go` the two `SetKeepAlive*` failures — cannot fail on a freshly dialed
  socket.
- `http_server.go` the `server.Shutdown(ctx)` error branch — `Serve` untracks the
  listener before `Shutdown` sees it, and the context is a hardcoded 5 minutes.

## Benchmarks and load tests

Never benchmark under `-race`; it distorts results by an order of magnitude. Run
measurements serially — a concurrent test run or a second benchmark skews them.

```sh
go test -run XXX -bench 'TCP|WS' -benchtime=3s -count=3 ./infrastructure/...

LOAD_TEST_CONNECTIONS=1000,5000,10000 go test -timeout 15m -count=1 \
  -run 'TestTCPConnectionLoad|TestWSConnectionLoad' -v ./infrastructure/...
```

`LOAD_TEST_CONNECTIONS` takes a comma-separated list and replaces the default table
in both load tests. The default table is small on purpose so `go test ./...` stays
under a few seconds; `-short` shrinks it further.

Baseline on 32-core EPYC, loopback, no `-race`: TCP connect ~70µs, WS upgrade ~138µs
(the HTTP upgrade costs ~2x a raw connect), message round trip ~31µs on either
transport. 10k concurrent connections hold cleanly on both.

### Gotchas that will waste your time

- **After a large ramp, the next `go test` fails in `freeAddress` with an address
  error.** That is TIME_WAIT exhausting the ephemeral range, not a code fault. Wait
  ~60s; check with `ss -s`.
- **Connection counts above ~24k cannot be tested here.** Both peers live in the test
  process dialing `127.0.0.1`, so the 4-tuple space is capped by
  `/proc/sys/net/ipv4/ip_local_port_range` (~28k). A harness limit, not a server
  limit — going higher needs multiple loopback IPs or a second host.
- **`ulimit -n` in your shell does nothing.** The Go runtime raises the soft limit to
  the hard limit before `main`, so the descriptor budget keys off
  `syscall.Getrlimit`. To exercise the skip path, lower the *hard* limit
  (`ulimit -Hn 400`).

## Test conventions

- testify (`require` to stop, `assert` to continue).
- **Bind `127.0.0.1:0` and read the assigned port.** Never hardcode one. Two
  pre-existing tests still hardcode `localhost:3000`/`3001` and sync with jittered
  sleeps — they are the flake risk in this suite; don't copy them.
- **No `time.Sleep` to wait for async work.** Use a channel, a `sync.WaitGroup`, or
  `require.Eventually`.
- `infrastructure/setup_test.go` holds the shared helpers — `freeAddress`,
  `awaitWaitGroup`, `awaitListeningSocket`, `awaitLog`, `holdLog`/`logGate`. Reuse
  them; prefix new ones to avoid collisions. Its `TestMain` swaps `Log` for a zaptest
  observer, and `observedLogs` accumulates across the whole run, so never assert on
  global log counts.
- `DefaultTCPHub` and `DefaultWSHub` are package-level singletons shared by every
  test. Clean up, and filter by your own ids rather than counting hub entries.

## Behavior worth knowing before you change it

- **The `ConnectionHandler` health check is a protocol contract.** An idle client
  gets `"ping"`; any inbound data counts as confirmation; a client that sends nothing
  by the end of the next interval is shut down. Clients that only listen get
  disconnected. Detection takes up to two intervals, so the interval must exceed
  worst-case client RTT.
- **`TCPClient` buffers writes.** An unflushed write never reaches the peer. Always
  `Flush` after `Write` — `sendBatch` does it once per burst. `WSClient.Flush` is a
  documented no-op.
- **`ClientHub.ExecuteAll` must not hold the hub lock while running its handler.**
  Holding it deadlocks the process unrecoverably: the handler is usually `Shutdown`,
  which ends in `hub.Del`. There is a regression test.
- Read batching applies to TCP only. `WSClient` cannot batch: `ReadMessage` blocks,
  so there is no way to know another frame is available without waiting for one.
- **`broadcastBatch` blocks until each listener accepts**, and that is deliberate:
  sequential delivery is what keeps messages ordered, and a full listener buffer
  applying backpressure beats an unbounded queue. `markShutdown` closes `done`,
  which releases a send whose handler has gone away. Call it sequentially.

## Known open issues

Not fixed, listed so you don't rediscover them:

1. **`ClientHub` has no size or snapshot accessor**, so tests assert membership
   id-by-id through `Get`. An accessor would not help much: `DefaultTCPHub` and
   `DefaultWSHub` are process-wide singletons, so a count is not trustworthy from a
   test anyway. The real fix is injecting hubs instead of using package globals.
2. **The health check cannot detect a half-open connection promptly.** It relies on
   the peer answering; a peer that silently vanished is only caught when a write
   eventually fails. Proper liveness detection would be websocket ping/pong control
   frames with a read deadline, plus a wire protocol for raw TCP.
3. **Two pre-existing tests hardcode `localhost:3000`/`3001`** and synchronise with
   jittered sleeps. They are the remaining flake risk; everything else binds port 0.
