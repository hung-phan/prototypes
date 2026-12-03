"""The refusal and error-translation branches of the engine.

Companion to test_engine.py, which covers the happy mapping, the stop-reason table
and the ClientError code table. These never call AWS either: a fake stands in for
the boto3 client, and the one test of the real client factory replaces
``boto3.Session``.
"""

import boto3
import pytest
from botocore.exceptions import ConnectionError as BotoConnectionError
from botocore.exceptions import ReadTimeoutError
from dspy import lm15

from dspy_bedrock.engine import BedrockConverseEngine, _to_converse

ENDPOINT = "https://bedrock-runtime.us-east-1.amazonaws.com"

REPLY = {
    "output": {"message": {"role": "assistant", "content": [{"text": "Paris"}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 11, "outputTokens": 2, "totalTokens": 13},
}


class FakeClient:
    def __init__(self, error=None, stream=()):
        self.error, self.stream = error, stream

    def converse(self, **_):
        if self.error:
            raise self.error

        return REPLY

    def converse_stream(self, **_):
        if self.error:
            raise self.error

        return {"stream": self.stream}


def request(messages=None, system="be terse", **config):
    user = lm15.Message(role="user", parts=(lm15.TextPart(text="hi"),))

    return lm15.Request(
        model="amazon.nova-lite-v1:0",
        messages=messages or (user,),
        system=system,
        tools=(),
        config=lm15.Config(**config),
    )


def failing_stream(error):
    def events():
        yield {"contentBlockDelta": {"delta": {"text": "Pa"}}}
        raise error

    return events()


def test_refuses_a_system_prompt_that_is_not_a_string():
    # lm15 normalises a sequence system prompt into TextParts, so one can arrive here
    with pytest.raises(lm15.UnsupportedFeatureError, match="system prompt"):
        _to_converse(request(system=["be terse"]))


def test_refuses_a_role_converse_has_no_slot_for():
    developer = lm15.Message(role="developer", parts=(lm15.TextPart(text="be terse"),))

    with pytest.raises(lm15.UnsupportedFeatureError, match="user and assistant"):
        _to_converse(request(messages=(developer,)))


def test_refuses_a_message_mixing_text_with_media():
    mixed = lm15.Message(
        role="user",
        parts=(
            lm15.TextPart(text="what is in this picture"),
            lm15.ImagePart(media_type="image/png", data="aGk="),
        ),
    )

    with pytest.raises(lm15.UnsupportedFeatureError, match="media"):
        _to_converse(request(messages=(mixed,)))


def test_stop_sequences_reach_the_inference_config():
    arguments = _to_converse(request(stop=("STOP", "END")))

    assert arguments["inferenceConfig"]["stopSequences"] == ["STOP", "END"]


def test_omits_system_when_the_request_has_none():
    assert "system" not in _to_converse(request(system=None))


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ReadTimeoutError(endpoint_url=ENDPOINT), lm15.TimeoutError),
        (BotoConnectionError(error="name resolution failed"), lm15.ProviderError),
        (RuntimeError("something botocore never promised"), lm15.ProviderError),
    ],
)
def test_translates_failures_that_never_reached_bedrock(error, expected):
    with pytest.raises(lm15.LM15Error) as raised:
        BedrockConverseEngine(client=FakeClient(error=error)).complete(request())

    assert type(raised.value) is expected


@pytest.mark.parametrize(
    "arguments",
    [{}, {"profile": "example-profile"}, {"region": "us-east-1"}],
)
def test_refuses_to_construct_without_a_client_or_both_of_profile_and_region(arguments):
    with pytest.raises(ValueError, match="profile and region"):
        BedrockConverseEngine(**arguments)


def test_builds_a_client_that_leaves_retries_to_dspy(monkeypatch):
    recorded = {}

    class FakeSession:
        def __init__(self, profile_name, region_name):
            recorded["profile"] = profile_name
            recorded["region"] = region_name

        def client(self, service, *, config):
            recorded["service"] = service
            recorded["read_timeout"] = config.read_timeout
            recorded["max_attempts"] = config.retries["max_attempts"]

            return object()

    monkeypatch.setattr(boto3, "Session", FakeSession)

    BedrockConverseEngine(profile="example-profile", region="us-east-1", timeout=5)

    assert recorded == {
        "profile": "example-profile",
        "region": "us-east-1",
        "service": "bedrock-runtime",
        "read_timeout": 5,
        "max_attempts": 1,
    }


@pytest.mark.parametrize(
    "drive",
    [
        lambda engine, req: engine.complete(req),
        lambda engine, req: list(engine.stream(req)),
    ],
)
def test_an_lm15_error_from_the_client_is_re_raised_as_is(drive):
    # translating it again would flatten a precise error into a bare ProviderError
    error = lm15.RateLimitError("slow down", provider="bedrock")

    with pytest.raises(lm15.RateLimitError) as raised:
        drive(BedrockConverseEngine(client=FakeClient(error=error)), request())

    assert raised.value is error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ReadTimeoutError(endpoint_url=ENDPOINT), lm15.TimeoutError),
        (lm15.RateLimitError("slow down", provider="bedrock"), lm15.RateLimitError),
    ],
)
def test_a_failure_part_way_through_the_stream_body_is_translated(error, expected):
    engine = BedrockConverseEngine(client=FakeClient(stream=failing_stream(error)))

    with pytest.raises(lm15.LM15Error) as raised:
        list(engine.stream(request()))

    assert type(raised.value) is expected
