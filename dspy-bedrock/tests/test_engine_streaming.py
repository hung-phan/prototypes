"""The Converse streaming path.

Needed because `dspy.streamify` refuses an engine without it: "The sync engine does
not support streaming; implement stream(Request) -> Iterator[StreamEvent]". The async
half is needed too - streamify drives the async engine.
"""

import pytest
from botocore.exceptions import ClientError
from dspy import lm15

from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine

STREAM_EVENTS = [
    {"contentBlockDelta": {"delta": {"text": "Pa"}}},
    {"contentBlockDelta": {"delta": {"text": "ris"}}},
    {"messageStop": {"stopReason": "end_turn"}},
    {"metadata": {"usage": {"inputTokens": 3, "outputTokens": 2, "totalTokens": 5}}},
]


class FakeStream:
    def __init__(self, events=None, error=None):
        self.events = STREAM_EVENTS if events is None else events
        self.error = error

    def converse_stream(self, **_):
        if self.error:
            raise self.error

        return {"stream": self.events}


def text_of(events) -> list[str]:
    """Narrowed: only TextDelta carries .text, and Delta is a union."""
    return [
        event.delta.text
        for event in events
        if isinstance(event, lm15.StreamDeltaEvent)
        and isinstance(event.delta, lm15.TextDelta)
    ]


def request(text="hi", tools=()):
    return lm15.Request(
        model="amazon.nova-lite-v1:0",
        messages=(lm15.Message(role="user", parts=(lm15.TextPart(text=text),)),),
        system="be terse",
        tools=tools,
        config=lm15.Config(),
    )


def test_stream_is_bracketed_by_start_and_end():
    events = list(BedrockConverseEngine(client=FakeStream()).stream(request()))

    assert isinstance(events[0], lm15.StreamStartEvent)
    assert isinstance(events[-1], lm15.StreamEndEvent)


def test_stream_forwards_text_deltas_in_order():
    events = list(BedrockConverseEngine(client=FakeStream()).stream(request()))

    assert text_of(events) == ["Pa", "ris"]


def test_finish_reason_and_usage_reach_the_end_event():
    events = list(BedrockConverseEngine(client=FakeStream()).stream(request()))
    end = events[-1]

    assert isinstance(end, lm15.StreamEndEvent)
    assert end.finish_reason == "stop"
    assert end.usage is not None
    assert end.usage.total_tokens == 5


def test_blocks_with_no_text_are_skipped_and_stop_reason_still_maps():
    noisy = [
        {"contentBlockDelta": {"delta": {}}},
        {"contentBlockStart": {}},
        {"contentBlockDelta": {"delta": {"text": "x"}}},
        {"messageStop": {"stopReason": "max_tokens"}},
    ]
    events = list(BedrockConverseEngine(client=FakeStream(noisy)).stream(request()))
    end = events[-1]

    assert text_of(events) == ["x"]
    assert isinstance(end, lm15.StreamEndEvent)
    assert end.finish_reason == "length"


def test_stream_translates_client_errors_like_complete_does():
    error = ClientError(
        {
            "Error": {"Code": "ThrottlingException"},
            "ResponseMetadata": {"HTTPStatusCode": 429},
        },
        "ConverseStream",
    )

    with pytest.raises(lm15.RateLimitError):
        list(BedrockConverseEngine(client=FakeStream(error=error)).stream(request()))


def test_stream_refuses_tools_before_touching_the_api():
    engine = BedrockConverseEngine(client=FakeStream())
    tooled = request(tools=(lm15.FunctionTool(name="search"),))

    with pytest.raises(lm15.UnsupportedFeatureError):
        list(engine.stream(tooled))


async def test_async_stream_yields_the_same_events():
    engine = AsyncBedrockConverseEngine(client=FakeStream())

    events = [event async for event in engine.stream(request())]

    assert text_of(events) == ["Pa", "ris"]
    assert isinstance(events[-1], lm15.StreamEndEvent)
