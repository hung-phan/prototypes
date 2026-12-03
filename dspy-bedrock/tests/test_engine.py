"""Engine tests. These never call AWS: a fake stands in for the boto3 client, so the
mapping is verified with no credentials and no spend."""

import pytest
from botocore.exceptions import ClientError, ProfileNotFound
from dspy import lm15

from dspy_bedrock.engine import BedrockConverseEngine, _from_converse, _to_converse

CONVERSE_REPLY = {
    "output": {"message": {"role": "assistant", "content": [{"text": "Paris"}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 11, "outputTokens": 2, "totalTokens": 13},
    "ResponseMetadata": {"RequestId": "req-1"},
}


class FakeConverse:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply or CONVERSE_REPLY, error, []

    def converse(self, **arguments):
        self.calls.append(arguments)

        if self.error:
            raise self.error

        return self.reply


def engine_with(fake) -> BedrockConverseEngine:
    return BedrockConverseEngine(client=fake)


def request(text="hi", **config):
    return lm15.Request(
        model="amazon.nova-lite-v1:0",
        messages=(lm15.Message(role="user", parts=(lm15.TextPart(text=text),)),),
        system="be terse",
        tools=(),
        config=lm15.Config(**config),
    )


def test_maps_request_onto_converse_arguments():
    arguments = _to_converse(request(max_tokens=64, temperature=0.2, top_p=0.9))

    assert arguments["modelId"] == "amazon.nova-lite-v1:0"
    assert arguments["messages"] == [{"role": "user", "content": [{"text": "hi"}]}]
    assert arguments["system"] == [{"text": "be terse"}]
    assert arguments["inferenceConfig"] == {
        "maxTokens": 64,
        "temperature": 0.2,
        "topP": 0.9,
    }


def test_omits_inference_config_when_nothing_is_set():
    assert "inferenceConfig" not in _to_converse(request())


def test_refuses_tools_rather_than_dropping_them():
    with pytest.raises(lm15.UnsupportedFeatureError, match="provider tools"):
        _to_converse(
            lm15.Request(
                model="m",
                messages=(lm15.Message(role="user", parts=(lm15.TextPart(text="x"),)),),
                system=None,
                tools=(lm15.FunctionTool(name="search", description="find things"),),
                config=lm15.Config(),
            )
        )


def test_refuses_config_it_cannot_represent():
    # silently dropping seed would produce a plausible but wrong-config answer
    with pytest.raises(lm15.UnsupportedFeatureError):
        _to_converse(request(seed=7))


def test_maps_reply_onto_response():
    response = _from_converse(CONVERSE_REPLY, model="m")

    assert response.message.text == "Paris"
    assert response.finish_reason == "stop"
    assert response.usage.total_tokens == 13
    assert response.id == "req-1"


@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [
        ("end_turn", "stop"),
        ("stop_sequence", "stop"),
        ("max_tokens", "length"),
        ("tool_use", "tool_call"),
        ("content_filtered", "content_filter"),
        ("guardrail_intervened", "content_filter"),
        ("something_new", "error"),
    ],
)
def test_translates_every_stop_reason(stop_reason, expected):
    reply = CONVERSE_REPLY | {"stopReason": stop_reason}

    assert _from_converse(reply, model="m").finish_reason == expected


def test_concatenates_multiple_text_blocks():
    reply = CONVERSE_REPLY | {
        "output": {
            "message": {"role": "assistant", "content": [{"text": "a"}, {"text": "b"}]}
        }
    }

    assert _from_converse(reply, model="m").message.text == "ab"


def test_rejects_a_reply_with_no_text():
    reply = CONVERSE_REPLY | {"output": {"message": {"role": "assistant", "content": []}}}

    with pytest.raises(lm15.UnsupportedFeatureError, match="no text"):
        _from_converse(reply, model="m")


def test_completes_end_to_end_against_the_fake():
    fake = FakeConverse()

    assert engine_with(fake).complete(request()).message.text == "Paris"
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        ("AccessDeniedException", 403, lm15.AuthError),
        ("ExpiredTokenException", 403, lm15.AuthError),
        ("ThrottlingException", 429, lm15.RateLimitError),
        ("ValidationException", 400, lm15.InvalidRequestError),
        ("ResourceNotFoundException", 404, lm15.InvalidRequestError),
        ("InternalServerException", 500, lm15.ServerError),
        ("SomethingUnmapped", 503, lm15.ServerError),
        ("SomethingUnmapped", 418, lm15.ProviderError),
    ],
)
def test_translates_client_errors_so_dspy_retries_the_right_ones(code, status, expected):
    error = ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "Converse",
    )

    with pytest.raises(expected):
        engine_with(FakeConverse(error=error)).complete(request())


def test_a_missing_profile_reports_as_a_credential_problem():
    error = ProfileNotFound(profile="no-such-profile")

    with pytest.raises(lm15.MissingCredentialError, match="AWS_PROFILE"):
        engine_with(FakeConverse(error=error)).complete(request())


async def test_async_engine_runs_the_same_mapping_off_the_event_loop():
    from dspy_bedrock.engine import AsyncBedrockConverseEngine

    engine = AsyncBedrockConverseEngine(client=FakeConverse())

    response = await engine.complete(request())

    assert response.message.text == "Paris"
