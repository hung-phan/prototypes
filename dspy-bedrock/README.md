# dspy-bedrock

A prototype answering one question: **can DSPy 3.5 + LangGraph + Bedrock + AG-UI be
assembled into a streaming agent architecture, and what does each piece cost?**

Python 3.14, DSPy 3.5.0, LangGraph 1.2, AG-UI 1.0, A2UI 1.0, Textual 8.2. Tests that
need no AWS and cost nothing, at 100% statement and branch coverage of `src/` — **plus
a terminal UI and a live walkthrough against real Bedrock** (see below).

```sh
make install
make check      # lint + types + tests + coverage gate
make ui         # the terminal UI; needs .env, costs real Bedrock calls
make demo       # non-interactive walkthrough; same requirements
```

## The UI

`make ui` is the demo worth looking at, because the two claims that matter here are
invisible in a passing test: that tokens arrive *progressively*, and that an A2UI
surface becomes real widgets the **client** chose.

```
┌─ dspy-bedrock ───────────── http://127.0.0.1:41947/a2ui ──────────────┐
│ Customers in the EU report the checkout page spins forever…          │
├──────────────────────────────┬────────────────────────────────────────┤
│ streamed tokens              │ A2UI surface                           │
│ Checkout Page Not Completing │ ╭─ A2UI Card root ────────────────────╮ │
│ Payment for EU Customers     │ │ Checkout Page Not Completing Pay…   │ │
│                              │ │ severity: high                      │ │
│ Customers in the EU are      │ │ ──────────────────────────────────  │ │
│ experiencing an issue where  │ │ Customers in the EU are unable to…  │ │
│ the checkout page spins      │ │ Card payments fail at the final…    │ │
│ indefinitely after they      │ │ next: Investigate the checkout…     │ │
│ press the pay button…        │ ╰─────────────────────────────────────╯ │
│                              ├────────────────────────────────────────┤
│                              │ TEXT_MESSAGE_CONTENT  ×41              │
│                              │ STATE_SNAPSHOT                         │
│                              │ CUSTOM → surface incident-live         │
│                              │ RUN_FINISHED                           │
└──────────────────────────────┴────────────────────────────────────────┘
```

It is a Textual app, so the whole client is Python. It starts uvicorn in a thread on
`127.0.0.1` with **port 0** - the kernel picks a free port, so two can run at once -
and then talks to its own endpoint over a real socket. The HTTP hop is the point: AG-UI
is a transport protocol, and calling the module in-process would prove less.

`ui/a2ui_render.py` resolves A2UI's flat id-referencing list into a tree;
`ui/app.py` maps that tree onto Textual widgets. That mapping is a **closed set** - the
client half of A2UI's security model. A component the server invents cannot become
behaviour here; it becomes a visible `<unsupported X>` label, and `Surface.unsupported`
names it.

### Three things dogfooding the UI found that the tests had not

1. **A cached LM call emits no token events at all.** Re-running the same note replayed
   from DSPy's cache, so the run went `RUN_STARTED → STATE_SNAPSHOT → CUSTOM →
   RUN_FINISHED` with not one `TEXT_MESSAGE_*`, and the token pane sat empty. The UI
   looked broken; it wasn't. `make ui` sets `cache=False` for exactly this reason - a
   streaming demo with caching on is self-defeating.
2. **Token streaming is only visible when the output is long.** The triage's short
   fields arrive from Bedrock in a single provider chunk, so all 10 deltas landed in the
   same 10 ms - technically streamed, indistinguishable from not. A 3,215-character
   generation gives 215 deltas spanning 2.69 s. Measured, not assumed:

   | output | deltas | span |
   |---|---|---|
   | 4 short triage fields | 10 | 0.00 s |
   | one long `summary` field | 41 | 0.69 s |
   | a ~250-word essay | 215 | 2.69 s |

   That is the concrete form of the advice further down: stream node *milestones*
   unless the output is prose. The UI streams the long `summary` field because the short
   ones have nothing to show.
3. **Two fields concatenated into one run of text.** Each `(predictor, field)` is its
   own AG-UI message, and the first version appended every delta to one string, so the
   headline ran straight into the summary (`…CustomersCustomers in the EU…`). The pane
   now keys on `messageId`. A bug you only see by looking at it.

CI runs the same gate. `fail_under` is 95 rather than 100 deliberately: a gate at the
exact current number makes one defensive line a build failure, and that pressure is
what produces test-only seams. `demo.py` is omitted from the measurement — it only
sequences calls into the measured modules and every step needs live Bedrock.

## Verified against real Bedrock

Run by hand against a real Bedrock account (`us.amazon.nova-lite-v1:0`, `us-west-2`,
credentials from an `AWS_PROFILE`). All of this ran live, not against fakes:

- all three LM routes returned real completions
- `make demo` streamed tokens over AG-UI on two routes, plus the LangGraph async graph
- GEPA training ran: baseline 66.7%, reflection rewrote the `priority.rank`
  instruction, candidate accepted at 0.75, save/reload round-tripped
- A2UI produced a validated surface from live model output

### RLM vs Predict, on identical input

The sharpest result here. 1,200 synthetic tickets (149 KB, ~37k tokens), asked for the
region with the worst **median** P1 close time:

| | region | median minutes |
|---|---|---|
| ground truth, computed in Python | eu-west-1 | **572** |
| `dspy.RLM` | eu-west-1 | **572.0** — exact |
| `dspy.Predict`, every record in one prompt | eu-west-1 | **193.0** — wrong by 3x |

RLM wrote Python against the records to compute the median, then used `llm_query` only
for the judgement part ("what do the slow ones have in common") — and got that right
too. Predict found the right region and invented the arithmetic.

That is the division of labour to take away: **code narrows and computes, the sub-LLM
judges.** An LLM reading 37k tokens approximates; it does not calculate.

`Flex` also ran live and matched the deterministic parser on all three invoice footers,
including the European `1.234,56` convention. `named_predictors()` is empty — there is
no prompt to tune, because the implementation *is* the code.

### Agents need no provider tool API at all

The sharpest *architectural* result, and the one that makes the missing native Bedrock
provider survivable. `engine.py` refuses `request.tools` outright — it maps none of
Bedrock's `toolConfig`. That would make it useless for agents if DSPy drove tools
through the provider's tool API. It does not:

```
$ uv run python examples/react_tools.py
answer:   3490000      expected: 3490000
tools actually called (5):
  population('Paris')  population('Lyon')  population('Marseille')
  add(2100000.0, 520000.0)  add(2620000.0, 870000.0)

LM calls in the loop: 4
  request[0].tools = ()   request[1].tools = ()
  request[2].tools = ()   request[3].tools = ()
=> every call carried zero provider tools.
```

DSPy serialises the tool definitions into the **prompt text** and the model answers
with a `tool_calls` block the adapter parses back out. Termination is a synthetic
`submit` tool that ReAct injects. So a thin engine that can only send and receive text
runs `ReAct`, `RLM` and `Flex` — provider tool support is not on the critical path.

The trade is real: no provider-side schema enforcement, so a malformed `args` object is
caught by DSPy's parser *after* the tokens are spent. The live run above shows it
happening — turn 3's thought begins *"There was an error because the 'submit' tool
expects the 'answer' to be…"* and ReAct recovers on the next turn. Good trade for a
small tool surface; the thing to measure with dozens of strict schemas.

`tests/test_react_tools.py` pins `request.tools == ()`, because the engine's refusal is
only safe for as long as that holds.

### ReAct changed shape in 3.5

Two breaks for code migrating from earlier DSPy:

- `ReAct` is now **one** predictor emitting `next_thought: Reasoning` and
  `tool_calls: ToolCalls`. There is no second `extract` predictor to reach for.
- the result carries `history` (a `dspy.History`) and `termination_reason`. It does
  **not** carry `trajectory` — `result.trajectory` raises `AttributeError`.

### The async engine is really concurrent

`AsyncBedrockConverseEngine` hands a blocking boto3 call to `asyncio.to_thread`, which
could easily have been async-looking but serial. It is not: five gathered `acall`s
finish in about the time one takes, and `tests/test_concurrency.py` asserts observed
overlap rather than elapsed time so it cannot flake on a loaded CI box.

Two limits are pinned there too. Cancelling the await frees the caller but **does not**
abort the in-flight request — `to_thread` cannot interrupt blocking boto3, so the
tokens are still spent. And one engine with one boto3 client is safe under
`dspy.Parallel`'s threads, which matters because the optimizers drive the sync engine.

Multi-turn `dspy.History` and `dspy.Refine` both work over this engine unchanged; the
engine accepts only `user`/`assistant` turns and DSPy never asks for more.

### Two gotchas found only by running it

- **`load_dotenv()` does not override an already-set shell variable.** `AWS_REGION` in
  the environment beat the one in `.env`, so the run used `us-west-2`.
- **`openai.gpt-oss-*` emit inline `<reasoning>…</reasoning>` in the content**, which
  breaks `ChatAdapter` field parsing. SigV4 and the transport were fine — the model is
  the incompatibility. Budget generously or use a non-reasoning model there.

## The headline findings

### 1. DSPy 3.5 has no native Bedrock provider

`dspy.lm15` ships `AnthropicLM`, `OpenAIChatLM`, `GeminiLM`, `XaiLM` — and nothing for
Bedrock. DSPy's own docs call the Bedrock recipe an "application-owned exception", and
that recipe still calls litellm underneath.

So "drop litellm and use the simplified provider with Bedrock" is **not available**.
Three routes work instead:

| Route | Custom code | Models | Streaming | Verdict |
|---|---|---|---|---|
| **litellm compatibility** | **none** | all | yes | **use this** |
| boto3 Converse engine | ~330 lines | all | yes, hand-written | only if you must drop litellm |
| native `OpenAIChatLM` + SigV4 | ~140 lines | `openai.*` only | yes, free | narrow but elegant |

```python
# the recommended route - this is the whole thing
dspy.LM(
    "bedrock/amazon.nova-lite-v1:0",
    engine="litellm",
    aws_region_name=...,
    aws_profile_name=...,
)
```

`engine="litellm"` must be explicit: the default `"auto"` prefers the native engine and
rejects `bedrock/` *before* any provider I/O.

**The architecture is route-agnostic** — `tests/test_litellm_route.py` and
`tests/test_streaming_agui.py` run the same AG-UI assertions over different LM routes.
That is the result that matters; the engine is plumbing.

Why the other two exist: Bedrock *does* serve OpenAI Chat Completions at
`bedrock-runtime.{region}.amazonaws.com/openai/v1` and accepts **SigV4 as well as a
bearer key**, so `src/dspy_bedrock/sigv4.py` signs at the transport seam and gets the
native provider on profile credentials. Only `openai.*` models are served there, which
is why it is not the default.

### 2. Async training is still impossible in DSPy 3.5.0

Verified against the installed package, not the docs:

- `dspy.Module` defines **no** `aforward`, and `acall` calls `await self.aforward(...)`
  unconditionally → an `aforward`-only module raises `AttributeError`.
- **There is no `asyncify` fallback in `acall`.** The docs say otherwise; the docs are
  wrong. `dspy.asyncify` is public, but you call it yourself.
- `dspy.Evaluate` contains no `acall`/`aforward`; GEPA monkeypatches `program.forward`.
- `Teleprompter.compile` is sync, with no `acompile`.

So if your modules are async in production, optimizing them **still** needs a sync
shim. Three requirements: a `forward` the optimizer can call synchronously, a
long-lived event loop off the caller's thread so concurrency survives and client state
is reused, and `copy_context()` at both hops - caller to loop, and again into
`ParallelExecutor`'s worker threads, which copy only DSPy's own overrides.

Two more doc errors found: `reflection_lm` is **required** (an assert, not a default),
and `auto="light"` is **754** metric calls, not a small budget.

### 3. Streaming needs `stream()` on the engine, both halves

`dspy.streamify` refuses an engine without it — *"The sync engine does not support
streaming; implement stream(Request) -> Iterator[StreamEvent]"* — and because
`streamify` is async, the **async** engine needs it too. The litellm route gets this
for free.

## Layout

```
src/dspy_bedrock/
  lm.py          three routes; bedrock_lm_via_litellm is recommended
  engine.py      boto3 Converse engine (complete + stream)
  sigv4.py       SigV4 transport for the native OpenAI provider
  streaming.py   DSPy stream -> AG-UI events   <- the architecture
  graph.py       LangGraph with async DSPy nodes
  server.py      AG-UI endpoint (loopback only): / and /a2ui
  demo.py        end-to-end
  ui/
    a2ui_render.py  A2UI flat list -> tree; the renderer-agnostic half
    agui_client.py  SSE -> decoded AG-UI events
    app.py          the Textual UI   <- `make ui`
examples/
  rlm_large_context.py       RLM: code narrows, sub-LLM judges
  flex_optimizable_code.py   Flex: the implementation is optimizable code
  gepa_async.py              GEPA + the async reality
```

## A2UI: generative UI, safely

The three protocols stack rather than compete:

| Layer | Decides | Module |
|---|---|---|
| DSPy | *what to say* — a typed signature | `a2ui_ui.TriageSurface` |
| A2UI | *what UI to show* — validated data, never code | `a2ui_ui.triage_to_surface` |
| AG-UI | *how it reaches the client* — a `CUSTOM` event | `a2ui_ui.surface_to_agui` |

**The model never emits UI.** It fills a typed DSPy signature with ordinary strings;
the mapping to components happens in code against A2UI's builder. So a hallucinated or
injected field can at worst produce wrong text inside a known widget — never a new
widget, a script, or a link we did not sanction. `test_a2ui.py` asserts exactly that: a
`headline` containing `{"component": "Button", "action": {"OpenUrl": "http://evil"}}`
produces a byte-identical component structure to the benign case.

Letting an LLM emit A2UI JSON directly is the obvious alternative and is strictly
worse — the model would be choosing components, and a prompt injection would be
choosing them for it.

A2UI serialises to a **flat, id-referencing component list**, not a nested tree. That
is what makes progressive rendering possible: a renderer places each component as it
arrives.

Verified against real Bedrock — DSPy filled the fields, this code built the surface:

```
AG-UI event: a2ui.surface | surface: incident-live
  Text     root__text_1     Checkout Page Not Submitting in EU
  Text     root__text_2     severity: high
  Divider  root__divider_1
  Text     root__text_3     Customers in the EU are unable to complete purchases.
  Text     root__text_4     next: Investigate the checkout page and card form in EU.
  Column   root__column_1   [text_1, text_2, divider_1, text_3, text_4]
  Card     root             root__column_1
```

## AG-UI

AG-UI is the *runtime* protocol; A2UI is a *generative UI spec* that rides on top of it.
They are complementary, not alternatives. Bedrock AgentCore has AG-UI support.

The design below is not novel - a hand-rolled streaming layer tends to converge on
roughly this event model. It is worth stating because none of it is DSPy-specific:

- **Several producer shapes, one consumer contract.** `StreamResponse` (a per-field
  token), `StatusMessage` (lifecycle), and the final `Prediction` collapse into one
  event stream. The final prediction becomes a `STATE_SNAPSHOT`, **not** token content,
  so a client never rebuilds the result by concatenating deltas.
- **Provenance as low-cardinality tags** → AG-UI metadata (`predict_name`, `field`), so
  a client can render one predictor's field out of a multi-predictor module.
- **Errors are emitted, not raised** → `RUN_ERROR`, so a failure mid-stream does not
  tear the connection down. Open messages are closed first.

New in 3.5: `StreamResponse.is_last_chunk`, so message boundaries come from the
producer instead of being inferred.

Worth deciding deliberately: streaming node *milestones* rather than tokens is often
enough, and much cheaper to reason about. Token streaming matters when the output is
prose; a signature returning structured lists gains little from it.

## Deno

`RLM` and `Flex` both need Deno for `dspy.PythonInterpreter` — **`Flex` needs it even
unoptimized**, since it executes `module_src` on every forward. `RLM` bills a main-LM
call *before* touching the interpreter, so both examples preflight for Deno and exit
cleanly rather than making you pay and then fail.

`uv add 'dspy[deno]'` is DSPy's preferred install and ships a managed Deno that is
**not on PATH**, so a bare `shutil.which` check false-negatives a working setup. That
is not hypothetical — it is how Deno is installed here, and the preflight only finds it
because it tries `deno.find_deno_bin()` first. Both examples have been run against real
Bedrock through that interpreter.

`dspy.LocalInterpreter` needs no Deno but its own docstring says it is **not a security
sandbox** — plain subprocess with your files, credentials and network. Deliberately not
wired up.

## Configuration

Copy `.env.example` to `.env`. It holds exactly two values:

```sh
AWS_PROFILE=      # names a profile in ~/.aws/config; boto3 resolves SigV4 from it
AWS_REGION=
```

`.env` is gitignored and holds **no credentials**. `AWS_BEARER_TOKEN_BEDROCK` is listed
commented-out — it *is* a real credential, and SigV4 means you do not need it.

**Model ids are code, not configuration** — `MODEL_ID`, `SUB_MODEL_ID` and
`OPENAI_MODEL_ID` in `src/dspy_bedrock/config.py`. Which model a route can serve is a
property of the route: `bedrock-runtime`'s `/openai/v1` endpoint serves only `openai.*`
ids, Converse serves the rest. An env var that can hold a model the route cannot serve
just moves the failure to run time, so the constant that each route defaults to is the
one it can actually use. Override per call with `model_id=`, or
`dataclasses.replace(load(), model_id=...)`.

A leftover `BEDROCK_MODEL_ID` in your shell now has no effect at all; there is a test
pinning that, because a stale value silently taking effect is the failure worth
preventing.

## Constraints worth knowing

- **`requires-python = ">=3.12,<3.15"`.** The upper bound is `gepa`'s. On 3.15 it fails
  to install and `dspy.GEPA` degrades to a **silent stub** whose signature collapses to
  `(*args, **kwargs)` — nothing raises. `tests/test_environment.py` guards against it.
  `.python-version` pins 3.14, overriding the repo-root `.mise.toml` (3.15).
- The AG-UI server binds **loopback only** and refuses a non-loopback host: it has no
  authentication. Use an SSH local port-forward to reach it remotely.
- `rlm_large_context.py` makes one deliberate ~37k-token call to show the contrast with
  RLM. Fine once, expensive in a loop.
