# Prototypes

Standalone experiments. Each top-level directory is its own self-contained project
with its own toolchain and dependencies — there is no shared build at the root.

| Project | Language | What it is |
|---|---|---|
| [go-websocket](go-websocket/) | Go 1.26 | WebSocket and TCP server: connection hub, per-connection handlers with health checks, batched reads and writes |
| [dspy-bedrock](dspy-bedrock/) | Python 3.14 | DSPy 3.5 on Bedrock with LangGraph, AG-UI and A2UI: RLM, Flex, GEPA training, token streaming and async |
| [harness2-dspy](harness2-dspy/) | Python 3.14 | Harness2-style label-free harness refinement around a DSPy ReAct agent: propose, probe, compose, select, reflect |
| [beautifier](beautifier/) | HTML + JS | Real-time makeup and hair colour try-on in the browser on MediaPipe face landmarks; no backend |

Agent guidance lives in [AGENTS.md](AGENTS.md).
