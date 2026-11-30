# Prototypes

Standalone experiments. Each top-level directory is its own self-contained project
with its own toolchain and dependencies — there is no shared build at the root.

| Project | Language | What it is |
|---|---|---|
| [go-websocket](go-websocket/) | Go 1.26 | WebSocket and TCP server: connection hub, per-connection handlers with health checks, batched reads and writes |

Agent guidance lives in [AGENTS.md](AGENTS.md).
