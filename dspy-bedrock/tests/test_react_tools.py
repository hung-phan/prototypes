"""dspy.ReAct over an engine that REFUSES provider tools.

engine.py raises UnsupportedFeatureError on request.tools, which would make it useless
for agents if DSPy drove tools through the provider's tool API. It does not: tools are
serialised into the prompt and the model answers with a tool_calls block in the text.
These tests pin that invariant, because it is the whole reason the refusal is safe.

The scripted replies are copies of what Bedrock actually returned for this ReAct run.
"""

import dspy
import pytest
from dspy import lm15

from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine

CALL_POPULATION = """[[ ## next_thought ## ]]
I need to find the population of Paris using the 'population' tool.

[[ ## tool_calls ## ]]
{"tool_calls": [{"name": "population", "args": {"city": "Paris"}}]}

[[ ## completed ## ]]"""

SUBMIT = """[[ ## next_thought ## ]]
I have the population of Paris, and I can now submit the final answer.

[[ ## tool_calls ## ]]
{"tool_calls": [{"name": "submit", "args": {"answer": "2.1 million"}}]}

[[ ## completed ## ]]"""


def reply(text: str) -> dict:
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 20, "outputTokens": 30, "totalTokens": 50},
        "ResponseMetadata": {"RequestId": "r1"},
    }


class ScriptedConverse:
    """Returns the scripted replies in order, then repeats the last one."""

    def __init__(self, *texts: str):
        self.texts = list(texts)
        self.calls: list[dict] = []

    def converse(self, **arguments):
        self.calls.append(arguments)
        index = min(len(self.calls) - 1, len(self.texts) - 1)

        return reply(self.texts[index])


class RecordingEngine(BedrockConverseEngine):
    """Captures the canonical Request DSPy hands the engine, before any mapping."""

    def __init__(self, client):
        super().__init__(client=client)
        self.requests: list[lm15.Request] = []

    def complete(self, request: lm15.Request) -> lm15.Response:
        self.requests.append(request)

        return super().complete(request)


def population(city: str) -> str:
    """Return the population of a city."""
    return {"paris": "2.1 million"}.get(city.strip().lower(), "unknown")


class Ask(dspy.Signature):
    """Answer the question using the tools."""

    question: str = dspy.InputField()
    answer: str = dspy.OutputField()


@pytest.fixture
def react():
    fake = ScriptedConverse(CALL_POPULATION, SUBMIT)
    engine = RecordingEngine(fake)
    lm = dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=engine,
        async_engine=AsyncBedrockConverseEngine(client=fake),
        temperature=0,
        max_tokens=1024,
        cache=False,
    )

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        yield engine, dspy.ReAct(Ask, tools=[population])


def test_react_completes_over_an_engine_that_refuses_provider_tools(react):
    engine, module = react

    result = module(question="What is the population of Paris?")

    assert result.answer == "2.1 million"
    assert len(engine.requests) == 2


def test_dspy_never_populates_request_tools_for_react(react):
    """The invariant engine.py's refusal rests on. If this ever fails, the engine
    starts raising mid-agent-loop instead of answering."""
    engine, module = react

    module(question="What is the population of Paris?")

    assert engine.requests, "no LM call was made, so the assertion below proves nothing"
    assert all(request.tools == () for request in engine.requests)


def test_the_tool_definitions_travel_as_prompt_text_instead(react):
    engine, module = react

    module(question="What is the population of Paris?")

    prompt = str(engine.requests[0].messages) + str(engine.requests[0].system)

    assert "population" in prompt


def test_react_reports_the_3_5_result_shape(react):
    """3.5 returns history + termination_reason; earlier versions returned trajectory,
    so code migrating from those breaks here rather than at import."""
    _, module = react

    result = module(question="What is the population of Paris?")

    assert result.termination_reason == "submit"
    assert isinstance(result.history, dspy.History)
    assert not hasattr(result, "trajectory")


def test_the_loop_terminates_on_the_synthetic_submit_tool(react):
    engine, module = react

    module(question="What is the population of Paris?")

    assert "submit" in str(engine.requests[0].messages) + str(engine.requests[0].system)


def test_a_tool_result_is_fed_back_into_the_next_prompt(react):
    engine, module = react

    module(question="What is the population of Paris?")

    assert "2.1 million" in str(engine.requests[1].messages)


async def test_react_runs_the_same_way_through_acall(react):
    _, module = react

    result = await module.acall(question="What is the population of Paris?")

    assert result.answer == "2.1 million"
