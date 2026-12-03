"""dspy.ReAct on a provider with no tool API at all.

THE QUESTION
------------
`engine.py` refuses `request.tools` outright:

    raise lm15.UnsupportedFeatureError("this Bedrock engine does not forward
    provider tools; DSPy's ChatAdapter, ReAct, RLM and Flex all drive tools as
    text, so they do not need them")

That is a load-bearing claim. Bedrock Converse *does* have a `toolConfig`, and this
engine maps none of it. If DSPy reached for the provider tool API when running an
agent, the refusal would turn every agent loop into an exception, and the "no native
Bedrock provider" gap would block the most interesting thing you can build.

So: does an engine with ZERO tool support run an agent?

THE ANSWER
----------
Yes, and the reason is worth internalising. DSPy does not use provider tool APIs for
`ReAct`. It serialises the tool definitions into the prompt as text, and the model
replies with a `tool_calls` block that the adapter parses back out:

    [[ ## next_thought ## ]]
    I need to find the population of Paris using the 'population' tool.

    [[ ## tool_calls ## ]]
    {"tool_calls": [{"name": "population", "args": {"city": "Paris"}}]}

    [[ ## completed ## ]]

`request.tools` is `()` on every single LM call in the loop - this file prints the
proof rather than asserting it, and `tests/test_react_tools.py` pins it.

The consequence: provider tool support is NOT on the critical path for agents in DSPy.
A thin engine that can only send text and receive text is enough to run ReAct, RLM and
Flex. That is what makes the missing native Bedrock provider survivable.

The trade is real, though, and worth stating. Text-driven tools mean no provider-side
JSON-schema enforcement, so a malformed `args` object is caught by DSPy's parser after
the tokens are spent rather than refused by Bedrock before generation. You pay in
retries for what a native tool API would reject up front. For a small tool surface that
is a good trade; for dozens of tools with strict schemas, it is the thing to measure.

WHAT CHANGED IN 3.5
-------------------
Two shape changes that break code migrating from earlier DSPy:

  - `ReAct` is now ONE predictor (`react`) emitting `next_thought: Reasoning` and
    `tool_calls: ToolCalls`. Earlier versions had a second `extract` predictor; there is
    no `.extract` attribute to reach for any more.
  - the result carries `history` (a `dspy.History`) and `termination_reason`. It does
    NOT carry `trajectory`. Code reading `result.trajectory` raises AttributeError.

Termination is a synthetic `submit` tool that ReAct injects alongside yours; the loop
ends when the model calls it, and `termination_reason` says `"submit"`.

RUN IT
------
    uv run python examples/react_tools.py

Costs a handful of small Bedrock calls. Needs `.env`; see README.md.
"""

import sys

import dspy

from dspy_bedrock.config import ConfigError, Settings, load
from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine
from dspy_bedrock.engine import _client as bedrock_client

POPULATIONS = {
    "paris": 2_100_000,
    "lyon": 520_000,
    "marseille": 870_000,
}

tool_log: list[str] = []


def population(city: str) -> str:
    """Return the population of a French city, or 'unknown'."""
    tool_log.append(f"population({city!r})")
    found = POPULATIONS.get(city.strip().lower())

    return str(found) if found is not None else "unknown"


def add(a: float, b: float) -> float:
    """Add two numbers and return the sum."""
    tool_log.append(f"add({a}, {b})")

    return a + b


class Combined(dspy.Signature):
    """Answer the question. Use the tools for every lookup and every sum - do not do
    arithmetic yourself."""

    question: str = dspy.InputField()
    answer: str = dspy.OutputField(desc="the number alone, no units and no commentary")


class ToolSpy(BedrockConverseEngine):
    """Captures the canonical Request before any Converse mapping, so the printout
    below is the real thing DSPy asked for rather than a reconstruction."""

    def __init__(self, client):
        super().__init__(client=client)
        self.requests: list[dspy.lm15.Request] = []

    def complete(self, request: dspy.lm15.Request) -> dspy.lm15.Response:
        self.requests.append(request)

        return super().complete(request)


def build_lm(settings: Settings) -> tuple[dspy.LM, ToolSpy]:
    client = bedrock_client(settings.profile, settings.region, 60)
    engine = ToolSpy(client)

    lm = dspy.LM(
        settings.model_id,
        engine=engine,
        async_engine=AsyncBedrockConverseEngine(client=client),
        # no temperature: the default model deprecates it, and Converse rejects a value
        max_tokens=2048,
        # caching a ReAct run would hide the loop on a second run
        cache=False,
    )

    return lm, engine


def main() -> None:
    try:
        settings = load()
    except ConfigError as error:
        sys.exit(str(error))

    lm, engine = build_lm(settings)
    question = "What is the combined population of Paris, Lyon and Marseille?"
    expected = sum(POPULATIONS.values())

    print(f"model: {settings.model_id}  region: {settings.region}")
    print(f"question: {question}\n")

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        react = dspy.ReAct(Combined, tools=[population, add], max_iters=8)
        result = react(question=question)

    print("-- 1. the agent ran ------------------------------------------------")
    print(f"answer:   {result.answer}")
    print(f"expected: {expected}")
    print(f"tools actually called ({len(tool_log)}):")

    for entry in tool_log:
        print(f"  {entry}")

    print("\n-- 2. the proof: no provider tools were ever requested -------------")
    print(f"LM calls in the loop: {len(engine.requests)}")

    for index, request in enumerate(engine.requests):
        print(f"  request[{index}].tools = {request.tools!r}")

    if all(request.tools == () for request in engine.requests):
        print("\n=> every call carried zero provider tools.")
        print("   An engine that refuses toolConfig still runs a full agent loop.")
    else:
        print("\n=> SOME CALL CARRIED PROVIDER TOOLS. engine.py's refusal is unsafe;")
        print("   it would raise mid-loop. Re-read the claim in its docstring.")

    print("\n-- 3. where the tools actually travelled --------------------------")
    first = str(engine.requests[0].system) + str(engine.requests[0].messages)

    for name in ("population", "add", "submit"):
        print(f"  {name!r} present in the first prompt: {name in first}")

    print("   ('submit' is injected by ReAct; it is how the loop ends.)")

    print("\n-- 4. the 3.5 result shape ----------------------------------------")
    print(f"  termination_reason: {result.termination_reason}")
    print(
        f"  history:            {type(result.history).__name__}, "
        f"{len(result.history.messages)} turns"
    )
    print(f"  has .trajectory:    {hasattr(result, 'trajectory')}  (pre-3.5 name)")

    for index, turn in enumerate(result.history.messages):
        thought = str(turn.get("next_thought", "")).strip().splitlines()
        print(f"  turn {index}: {thought[0][:70] if thought else '(none)'}")


if __name__ == "__main__":
    main()
