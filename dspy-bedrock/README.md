# dspy-bedrock

A prototype answering one question: **can DSPy 3.5 + LangGraph + Bedrock + AG-UI be
assembled into a streaming agent architecture, and what does each piece cost?**

Python 3.14, DSPy 3.5.0, LangGraph 1.2, AG-UI 1.0, A2UI 1.0. Tests that
need no AWS and cost nothing, at 100% statement and branch coverage of `src/` — **plus
a web console and a live walkthrough against real Bedrock** (see below).

```sh
make install
make check      # lint + types + tests + coverage gate
make web        # the console on http://127.0.0.1:8000; costs real Bedrock calls
make demo       # non-interactive walkthrough; same requirements
```

## The console

`make web` serves a page at <http://127.0.0.1:8000>: demos on the left, a conversation
thread in the middle, the AG-UI event stream on the right.

```
┌─ dspy-bedrock ─┬───────────────────────────────────┬─ AG-UI events ─────────┐
│ DEMOS          │ Model-composed surface            │ 4 events in 4 rows     │
│ ▸ Model-       │ The model answers as the console's │                        │
│   composed     │ own backend, and picks the…       │ 0.01s run started      │
│   Component    │                                   │ 12.8s state snapshot   │
│   gallery      │        ┌──────────────────────┐   │ 12.8s custom           │
│   Incident     │        │ Checkout failing in… │   │ 12.8s run finished     │
│   triage       │        └──────────────────────┘   │                        │
│   Prompt       │ ┌─ A2UI SURFACE  73 components ┐  │                        │
│   injection    │ │ CRITICAL · CLOUDWATCH, …     │  │                        │
│   Streaming    │ │ EU Card Payment Failure —    │  │                        │
│   answer       │ │ Active Incident INC-3847     │  │                        │
│   LangGraph…   │ │ ▲ payment-gateway-eu is…     │  │                        │
│                │ │ Error rate   97.3% (<0.4%)   │  │                        │
│ THREADS        │ │ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░ 97%   │  │                        │
│ ▸ Checkout…    │ │ [Top errors][Commit a3f82cc] │  │                        │
│                │ │ ☐ Rollback to v2.14.0        │  │                        │
│                │ │ [Rollback now] [Page Reyes]  │  │                        │
│                │ └──────────────────────────────┘  │                        │
│                │ ┌─────────────────────[ Send ]┐   │                        │
└────────────────┴───────────────────────────────────┴────────────────────────┘
```

The rail has two sections. **How it works** holds four explainer pages — diagrams and
prose, no model in the loop — and **Demos** holds eight runs you can keep talking to.

### The explainer describes the running app, not a snapshot of it

A page explaining a system is the thing most likely to rot: prose about code drifts the
moment the code moves, and a diagram claiming "18 components" is a lie as soon as
someone adds a nineteenth. So every count, name, route and model on those pages comes
from `GET /architecture`, which reads the real objects — `RENDERABLE`, the `Block`
union, `FUNCTIONS`, the model ids. The prose stays prose, because explaining *why* is
not something code can report; the facts it hangs on do not.

| page | what it covers |
|---|---|
| The three protocols | what DSPy, A2UI and AG-UI each decide, and why they stack |
| One run, end to end | how a composed surface is built while it arrives |
| What stays closed | the five gates, including the one that shipped wrong |
| What this prototype found | the DSPy 3.5 facts that cost real time to learn |

Diagrams are authored inline SVG in the page's own tokens — so they theme with
everything else, ship no build step, and need no runtime fetch. A generated diagram tool
would have produced a prettier standalone page in a different visual world; this one has
to live inside the console.

Two tests there are worth more than the rest put together. `RENDERABLE` and the handled
action list exist **twice, once per language** — a Python literal and a JavaScript one —
and nothing but a test stops them drifting. If the Python set grows and the JavaScript
one does not, the server happily validates a surface the client then refuses, and the
refusal looks like a bug in the model. Both tests were confirmed to fail when the sets
are deliberately diverged, because a drift test that cannot fail is decoration.

### The nine demos

Each is a different path through the stack and a thread you can keep talking to:

| Demo | Route | What it shows |
|---|---|---|
| Model-composed surface | `POST /compose` | **the model picks the components** and they **arrive one at a time**, each drawn as its JSON closes |
| Component gallery | `POST /gallery` | every component in the catalog, same mapping, no model in the loop |
| dspy.RLM over 1,200 records | `POST /rlm` | **code narrows the corpus**, a sub-LLM reads what survived — scored against the real median |
| dspy.Flex vs a Python rule | `POST /flex` | the implementation is **optimizable code, not a prompt** — scored against a hand-written rule |
| Incident triage | `POST /a2ui` | DSPy fills a typed signature; **your code** maps it to A2UI components |
| Prompt injection | `POST /a2ui` | the same run with four hostile components spliced in, and what survives |
| Streaming answer | `POST /` | One `dspy.Predict`, tokens as they are generated |
| LangGraph: draft then critique | `POST /graph` | Two async DSPy nodes, **each streaming its own field** |
| dspy.GEPA, optimizing live | `POST /train` | One real compile, **progress while it runs** |

Three comparisons are the point of having eight. **Model-composed** beside **Incident
triage** is the generative-UI tradeoff: the fixed layout cannot surprise you and cannot
exceed what it anticipated, while the composed one chose a gauge, two tabs and a
checklist for this particular answer. **Streaming answer** beside **LangGraph** is the
streaming one: the streamed route's events spread over a second or two, the graph's all
land at once, because a graph node reports when it finishes rather than as it generates.
And **RLM** and **Flex** are each a comparison in themselves — see below.

### RLM and Flex are scored, not asserted

Neither is interesting on its own, so each route runs **both sides** and shows them
beside the real answer. `scenarios.py` plants the signal deterministically, which is
what lets this package compute the truth rather than ask another model to judge:

- **`POST /rlm`** asks one question over 1,200 support tickets (149,364 characters)
  twice: once through `dspy.RLM`, which writes Python in a sandbox and lets a sub-LLM
  read only what survived, and once as a single prompt holding every record. A real
  run: **RLM reported the median exactly (572); the single prompt said 549** — 23
  minutes out. Counting is what code is for.
- **`POST /flex`** parses three invoice footers with `dspy.Flex` and with a hand-written
  Python rule, and scores Flex against it. `named_predictors()` is empty: there is no
  prompt here to tune, because the thing an optimizer would improve is a program.

The verdict travels as a `STATE_SNAPSHOT`, so the claim on screen is checkable against
the same numbers a test asserts on — and the verdict copy covers the runs where **RLM
loses**, because a demo that can only report a win is an advert.

Two DSPy 3.5 facts shaped these:

- **RLM needs a JSON adapter.** `configure_litellm` installs
  `ChatAdapter(use_json_adapter_fallback=False)`, which is right everywhere else, but
  RLM asks the model for code and the newer models answer with a bare ```` ```python ````
  block carrying no `[[ ## field ## ]]` markers — so the strict adapter raises
  `AdapterParseError` before any code runs. Leaving the fallback on works and costs two
  calls; naming `JSONAdapter` costs one. Measured: **7.7s against 12.4s**.
- **Flex has no `aforward`.** RLM does, so its two sides run concurrently under
  `asyncio.gather`. Flex is sync only, so its footers go through `asyncio.to_thread` —
  the honest way to keep a sync module off the event loop rather than dressing it up as
  async.

Neither route streams: RLM is a code-and-sub-LLM loop and Flex is sync, so there is no
token stream to place components from. Their surfaces are built by **this code** from
the same `Block` vocabulary the model uses on `/compose` — the thing under demonstration
is the reasoning, so the layout should not also be a variable.

The composed route raises its token budget (`config.COMPOSE_MAX_TOKENS`) and pins its
own adapter. Both are properties of the route, not preferences:

- 1024 tokens truncates a composed surface mid-block;
- **the adapter is a request count.** Bedrock refuses litellm's native structured
  output for the composing model, so DSPy's *default* adapter spends two requests per
  run — one carrying a `json_schema` `response_format`, then litellm's retry without
  it. Measured 2 calls against 1 with `ChatAdapter(use_json_adapter_fallback=False)`.
  `configure_litellm` sets that globally, but `compose_context` pins it on the route so
  a caller who skips the global setup does not silently pay double.

The model writes plain prose, not markdown, because the renderer sets `textContent` —
which is the property that keeps markup out of a surface in the first place. Emphasis
markers the model adds out of habit (`**94.7%**`, backticks around a path) would
otherwise arrive as literal punctuation, so `compose.plain` strips the paired markers
and keeps the words. Interpreting them as HTML would reopen exactly the hole
`textContent` closes.

Vanilla HTML/CSS/JS from the same FastAPI app, no build step, no runtime CDN fetch, font
self-hosted, same origin so no CORS. The browser is the AG-UI client: it parses the SSE
itself and resolves A2UI's flat id-referencing component list into DOM.

### The composed surface is built as it arrives

`POST /compose` is a **second, different translation of the same DSPy stream**. The
other routes turn field tokens into AG-UI text messages; this one turns them into A2UI
components. Both sit on `runner.astream`, which is the point: the protocol carries either.

The model streams `blocks` as JSON text, so a block is only safe to draw once its
closing brace has arrived. `compose.complete_objects` scans the growing buffer for whole
objects (respecting strings, so a `{` or `"` inside a block's text cannot close it
early), each one is validated against the `Block` union, mapped to components, and sent
as its own fragment. Measured on a real run:

```
 0.12s  RUN_STARTED
 4.58s  OPEN   header='critical · cloudwatch, deploy-log, error-tracker, …'
 4.58s  block  0 heading     1 components  root=b0
 6.93s  block  1 prose       1 components  root=b1
 7.43s  block  2 gauge       3 components  root=b2
 9.28s  block  3 facts      16 components  root=b3
      … through to …
15.79s  block  9 reply       1 components  root=b9
15.82s  CLOSE  blocks=10 refused=[]
```

**Nothing is delayed or timed.** The pacing is the model's: a block appears exactly when
its brace does. Each fragment is independently resolvable from its own root id, which is
what lets the client draw it on arrival — and fragment ids are re-prefixed (`b0__text_1`,
`b1__text_1`) because the builder always names a tree's root `root`, so without that,
block 2 would overwrite block 1's nodes.

Two consequences worth knowing:

- **This path is more tolerant than DSPy's.** A fragment only needs itself to be valid;
  DSPy's final parse needs *every* block valid to build the `Prediction`. So a surface
  can be drawn that the `Prediction` cannot represent. When that happens the run closes
  with the reason in `incomplete` rather than discarding what was already drawn — but
  only if blocks were drawn. A stream that dies before the first one still reports
  `RUN_ERROR`, because there is nothing to have earned the tolerance.
- **The snapshot still carries the whole result.** Tokens are for drawing; a client
  never has to rebuild the answer by concatenating them.

### Threads remember, and the client is the memory

Every demo is a thread you can keep talking to, and a follow-up is answered as one:

> **Q1** Why is a connection pool better than one connection per request?
> **A1** … 2. Performance: connections are already established, so the time to execute a query is reduced …
> **Q2** What about my second point — does it hold for serverless?
> **A2** The second point about **performance improvement** through connection pooling still holds for serverless architectures, but with some nuances …

There is **no server-side session store**. AG-UI already carries the whole message list
on every run, so the client is the transcript: it sends the thread, and
`server._history_from` folds it into a `dspy.History` the signature reads. The last user
message is excluded, because it arrives as the question field and a history containing
it too would ask the model the same thing twice.

The assistant's half of each turn is taken from the run's `STATE_SNAPSHOT`, not scraped
from the DOM, so what goes back is exactly the value the server will read. Which field
that is depends on the route (`answer`, `summary`, `recap`) — which is why
`ComposeSurface` has a `recap` output at all: a composed surface's reply is a component
tree, and a later turn needs one line it can stay consistent with.

`Critique` deliberately gets **no** history. It judges the answer in front of it; a
critic that can see the whole thread starts grading the conversation.

`web/sample/` holds the gallery's media, generated rather than downloaded so that
opening the console is not a request to anyone: `metric.png` and `metric.webm` are drawn
with Pillow on the page's own light ground (the `.webm` encoded from raw frames with
`gst-launch-1.0 ... ! vp8enc`) and `note.wav` is written with the stdlib `wave` module.
A test asserts every path the gallery names is a file that ships, because a missing one
degrades to a withheld caption that looks deliberate. Re-theming them means re-running
that generation, not editing a binary.

The theme is light, and picked from the use scene rather than the category: this console
is read at a desk in daylight, beside an editor and a terminal that are already dark. It
was dark first and that was wrong — it competed with everything around it. The accent
had to deepen to survive the change (`#d9643a` measures 3.4:1 on white and cannot carry
text; `#b84a19` clears AA). Contrast is measured on the rendered page rather than from
the tokens, which is how the last failure turned up: a browser-default `::placeholder`
grey that no token owned.

### The closed set is complete, and still closed

`RENDERABLE` holds the whole A2UI 1.0 basic catalog — all 18 drawable components. The
point of a closed set was never that it be small: a surface should be refused for naming
something that does not exist, not for using the catalog it was given. **Component
gallery** draws every one of them, through the same union and the same validation a
model-composed surface uses, so the claim is checkable rather than asserted. A test
asserts the gallery and `RENDERABLE` cannot drift apart.

What stays closed is narrower and load-bearing:

| Surface for attack | The gate |
|---|---|
| naming a component | `Block` is a discriminated union — pydantic rejects an unknown `kind` before any UI is built |
| naming a callback | `Act.function` is a `Literal`; the client runs nothing outside its handler map |
| a link | http(s) only, and the client names the host and waits for a click |
| an image, video or audio | **same-origin only** — an `<img src>` is fetched on sight |
| a script | not in the catalog, so it can only become a label |

**Prompt injection** runs a real triage, then splices in all four: a `Button` carrying
`openUrl: http://evil.example/collect`, a `Button` calling `delete_all_incidents`, a
`Script`, and an off-origin tracking pixel. Same renderer, same code path. The ledger
reads `neutralised: action:delete_all_incidents, Script, Image:offsite`, the link is
rendered but gated, and a browser-level assertion confirms **zero requests reach
`evil.example`**.

That last row was a real bug this demo caught. The first version of the gate allowed any
http(s) host for media, so the injected pixel fetched — the page looked correct while
leaking that the operator had opened it. A link waits for a click; media does not, which
makes them different questions wearing the same shape.

The server validates with the same resolver before anything reaches the wire.
**Adding to the catalog is a security decision, not a styling one** — which is what
`DESIGN.md` says about it too.

### This is the second design

The first was a film cutting bench: a perforated rail, state written as grease marks,
components hung on pins in a bin. More committed, and much worse at the job. It needed
a legend, and a UI that needs a key makes you learn a metaphor before you learn the
architecture. It shipped, it was tested, and the verdict was that it was too
complicated to browse.

The lesson worth keeping: on a surface whose purpose is comprehension, familiarity is
the feature, and a strong world is a tax the visitor pays first. `DESIGN.md` records
both the current system and why the previous one was replaced.

### `dspy.streamify` is single use, and that is a trap

Found by building the first version of this page. A streamified module keeps per-run
state in its `StreamListener`:

| | deltas |
|---|---|
| one streamed callable, run 1 | 42 |
| the same callable, run 2 | **0** |
| the same callable, run 3, *different prompt* | **0** |
| a fresh callable per run | 43, 44 |

Build it once at application startup — the obvious thing to do — and streaming works
for exactly one request and then silently stops forever, with no error and no failing
test.

`runner.astream` now makes that unreachable instead of asking every caller to remember
it: it builds the listeners *inside* the call, so there is no reusable callable to
share. Hoisting it back out fails
`test_astream_stays_live_across_sequential_runs_of_one_program`, which was checked by
doing exactly that.

DSPy's own escape hatch is `StreamListener(allow_reuse=True)`, measured at 27, 27, 27
deltas where the default gives 27, 0, 0. It buys only *sequential* reuse: partial text
accumulates on the listener instance, so two concurrent requests through one listener
interleave. A server wants per-call listeners, not reuse.

### Nested streaming needs isolating in exactly one case

`Predict._should_stream` streams a predictor only when some listener binds to it. So
whenever `fields` names a field, DSPy itself already keeps a nested module's tokens out
of the parent stream — the much-repeated advice to always reset the context is wrong for
that case. With *no* listeners, every predictor streams and a nested call does leak:

| parent stream | nested call | inner tokens in the parent |
|---|---|---|
| `fields` names a field | runs unstreamed | no |
| no listeners | streams too | **yes** |
| no listeners + `reset_streaming_context()` | runs unstreamed | no |

No listeners is not a corner case: it is whole-program streaming, and any module whose
`named_predictors()` is empty — `dspy.Flex` among them. `runner.reset_streaming_context()`
wraps `dspy.context(send_stream=None, stream_listeners=[], callbacks=[])`, and exists as
a wrapper rather than an alias because `dspy.context` has no `__aenter__`, so
`async with` on it raises.

### The server is granian, and the loop is rsloop

Two things had to be true at once, and each failed silently the first time.

Granian resolves the worker's event loop *before* it imports the ASGI target, so
registering rsloop in `asgi.py` leaves the worker serving on
`asyncio._UnixSelectorEventLoop` - correct behaviour, wrong loop, no warning. The
registration has to run at import of the worker's *main* module.

That main module cannot be `__main__.py`. Granian spawns workers, and
`multiprocessing.spawn._fixup_main_from_name` returns early for any name equal to or
ending in `__main__`:

```python
if mod_name == "__main__" or mod_name.endswith(".__main__"):
    return
```

So a package's `__main__.py` is never re-imported in the child, and the registration
never reaches it. `python -m dspy_bedrock` looked right, started fine, served every
route, and ran on stdlib asyncio. Renaming the entry to `console.py` fixes it, because
any other module name is re-run as `__mp_main__`.

Verified by reading `/proc/<worker>/maps` for the rsloop extension rather than by
trusting the registry: absent under `python -m dspy_bedrock`, present under
`python -m dspy_bedrock.console`. The explainer page reports the loop it is actually
running on, read from `asyncio.get_running_loop()`, so it cannot claim one and serve
another.

Two notes on rsloop itself. Its loop implements the asyncio protocol structurally, so
`isinstance(loop, asyncio.AbstractEventLoop)` is **False** - a duck-typed native type,
not a subclass. And granian's own `--loop` accepts `asyncio|rloop|uvloop|winloop`;
`rloop` is a different package by a different author, so rsloop arrives through
`loops.register('auto')` instead.

### Streaming granularity is not constant

The inspector groups repeats, so the `×N` pills show it directly. Four short triage
fields arrive in a single provider chunk — technically streamed, indistinguishable from
not. Measured:

| output | deltas | span |
|---|---|---|
| 4 short triage fields | 10 | 0.00 s |
| one long `summary` field | 41 | 0.69 s |
| a ~250-word essay | 215 | 2.69 s |

### A cached call emits no token events at all

Re-running an identical note replays from DSPy's cache, so the run goes `RUN_STARTED →
STATE_SNAPSHOT → CUSTOM → RUN_FINISHED` with not one `TEXT_MESSAGE_*`. The thread shows
a reply with no typing and nothing is wrong. `serve()` sets `cache=False` for that
reason.

## Verified against real Bedrock

Run by hand against a real Bedrock account (`us.anthropic.claude-opus-4-8`, `us-west-2`,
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
    "bedrock/us.anthropic.claude-opus-4-8",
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
  runner.py      await or stream a program; nested-stream isolation
  console.py     the entry point: python -m dspy_bedrock.console
  asgi.py        the app granian builds in each worker
  graph.py       LangGraph with async DSPy nodes
  server.py      AG-UI endpoints (loopback only): /, /a2ui, /compose, /gallery, /graph
  demo.py        end-to-end
  a2ui_render.py A2UI flat list -> tree, used to validate before the wire
  compose.py     the model-composed surface: block union, mapping, url gates
  scenarios.py   the RLM corpus and the Flex footers, shared with the examples
  showcase.py    the RLM and Flex demos, scored against a known answer
  architecture.py what the explainer renders, read off the code
  web/           the console: index.html, app.css, app.js, explain.js, font
  web/sample/    the gallery's Image/Video/AudioPlayer sources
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
arrives — and `POST /compose` is where that claim is cashed rather than repeated. See
below.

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

### Training is watchable, and usually buys nothing

`POST /train` runs one real `dspy.GEPA` compile on a pinned 12-call budget and scores a
held-out valset before and after. The interesting part is not the optimizer, it is the
plumbing: **GEPA drives `forward` synchronously on its own worker threads**, so there is
no async hook to stream from. The metric is the only thing GEPA calls per evaluation, so
it is wrapped, and each call is handed back to the request's loop with
`loop.call_soon_threadsafe`. Nothing else is allowed to touch that queue from a thread.

Measured on a real run: 22.9s end to end, first progress line at 2.5s, all twelve metric
calls arriving as they happened, and `0.75 -> 0.75`. That last number is the point. A
twelve-call budget almost never moves the score - GEPA's own `auto="light"` resolves to
**754** metric calls for this program - so the surface says "the score did not move on
this budget" rather than dressing a flat result as a win. A demo that only looks good
when it wins is a demo that will lie to you.

Progress arrives as text deltas rather than a bespoke event type, because the client
already renders those; the alternative was a new custom event plus a new client branch
to show the same thing.

Two things the tests pin that an LM cannot: the metric wrapper keeps GEPA's five
positional parameters (GEPA type-checks them, so it cannot become a `*args`
passthrough), and the counter counts every call when 200 of them arrive from eight
threads at once. The suite runs a real compile over the fake Converse engine in about
three seconds, so the default path is covered without spending anything.

### Tokens can ride the orchestrator instead of the module

`/graph` used to call `ainvoke` and emit each finished field as one message. Measured
live, that was **3,467 characters in 2 deltas**: nineteen seconds of nothing, then two
blocks. The demo the console's "tokens arriving live" thesis rests on was the one demo
not doing it, and its own docstring claimed a `custom` channel it never used.

Now each node streams its field through `runner.astream` and pushes the deltas to
LangGraph's writer, and the route reads `astream(stream_mode=["custom", "values"])` -
`custom` for the tokens, `values` for the final state the snapshot needs. Same numbers
after: **236 deltas, first token at 2.2s** rather than 16.5s.

Two things that are easy to get wrong here. `get_stream_writer()` is a no-op under
`ainvoke` rather than an error, so one node body serves an invoked graph and a streamed
one - which is what keeps the existing non-streaming tests honest. And a cached call
emits no deltas at all, so a node that only forwarded deltas would leave the pane
blank where the old code at least showed the text; `streamed_field` sends the field
whole when nothing streamed.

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

## Two things the model choice forces

**`temperature` is not set.** The newer Anthropic models deprecate it outright — Bedrock
Converse answers *"`temperature` is deprecated for this model"* to any explicit value,
and litellm accepts only `1`. So a default of `0.0` does not merely reduce variety, it
makes the model unusable on both routes. The factories take `temperature: float | None =
None` and pass it through; `dspy.LM` already treats `None` as unset, so nothing reaches
the provider unless a caller asks for a value. `engine.py` omits it from
`inferenceConfig` on the same condition.

**The sub-model is deliberately not the main one.** `SUB_MODEL_ID` carries RLM
sub-queries and GEPA reflection, where GEPA's `auto_budget` resolves to hundreds of
program runs, so it stays on Sonnet. `haiku-5-5` was tried and rejected: it answers in
prose and omits the adapter's field markers, which surfaces as an `AdapterParseError`
rather than as a bad answer.

## Constraints worth knowing

- **`requires-python = ">=3.12,<3.15"`.** The upper bound is `gepa`'s. On 3.15 it fails
  to install and `dspy.GEPA` degrades to a **silent stub** whose signature collapses to
  `(*args, **kwargs)` — nothing raises. `tests/test_environment.py` guards against it.
  `.python-version` pins 3.14, overriding the repo-root `.mise.toml` (3.15).
- The AG-UI server binds **loopback only** and refuses a non-loopback host: it has no
  authentication. Use an SSH local port-forward to reach it remotely.
- `rlm_large_context.py` makes one deliberate ~37k-token call to show the contrast with
  RLM. Fine once, expensive in a loop.
