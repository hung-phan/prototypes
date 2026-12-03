# dspy-bedrock

## What it is

A working prototype that answers one question: can DSPy 3.5, LangGraph, AG-UI and A2UI
be assembled into a streaming agent architecture on Amazon Bedrock, and what does each
piece cost? It is a research artifact with production-grade engineering, not a product
for sale.

## The mechanism it owns

Three protocols stack rather than compete, and the stacking is the finding:

- **DSPy** decides *what to say* — a typed signature the model fills with ordinary data.
- **A2UI** describes *what UI to show* — validated data, never code. The mapping from
  data to components happens in application code against a closed component set, so a
  hallucinated or prompt-injected field can at worst produce wrong text inside a known
  widget. It can never introduce a widget, a script, or a link nobody sanctioned.
- **AG-UI** carries it to the client — a run of typed events over SSE.

The second finding: DSPy 3.5 ships no native Bedrock provider, and it does not matter.
Tool definitions travel as prompt text, so a thin engine that can only send and receive
text runs ReAct, RLM and Flex. Provider tool support is not on the critical path.

## The audience and the scene

Engineers evaluating whether to build on this stack — the author showing a colleague,
or a colleague reading it cold. One person, one laptop, a browser on localhost, indoor
light, full attention for a few minutes. Not a monitored dashboard; nobody is on call
in front of it.

## This surface

A local web page, served from the prototype's own loopback FastAPI endpoint, that makes
the pipeline visible. Its subject is an incident-triage run: free text in, a typed
triage out, rendered as an A2UI surface, with the raw AG-UI event stream alongside.

**It is a showcase, and the thing it must prove in the first seconds is tokens arriving
live** — the one property no screenshot and no passing test can show.

## Constraints that bind

- Loopback only, no authentication. It is a tool one person opens on their own machine;
  `serve()` refuses any non-loopback host and that stays.
- The raw AG-UI event log stays visible, not hidden behind a toggle. The event stream is
  part of what the page is for.
- Served by the existing FastAPI app with no build step and no runtime CDN fetch — the
  repo has no JS toolchain and should not grow one.
- Every Bedrock call costs money and takes a second or two. The page is driven by
  deliberate runs, never by polling.

## What is demonstration material

The incident notes are synthetic and authored for the demo. Model output is real, from
`us.amazon.nova-lite-v1:0`. There are no customers, benchmarks, prices or SLAs to cite,
and none may be invented.

## Assumptions

Recorded from a three-question round with the author, not inferred: purpose (showcase),
first-seconds thesis (tokens arriving live), and the three binding constraints above.
Audience and scene are the author's own working situation, taken from the repo's history
rather than asked.
