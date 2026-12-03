"""Proves the engine actually satisfies DSPy's adapter: a real dspy.Predict runs
through it, sync and async, with a fake Converse client and no AWS calls."""

import dspy
import pytest

from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine

# ChatAdapter expects its field markers back; this is what a compliant reply looks like
REPLY = {
    "output": {
        "message": {
            "role": "assistant",
            "content": [{"text": "[[ ## answer ## ]]\nParis\n\n[[ ## completed ## ]]"}],
        }
    },
    "stopReason": "end_turn",
    "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
    "ResponseMetadata": {"RequestId": "r1"},
}


class FakeConverse:
    def __init__(self):
        self.calls = []

    def converse(self, **arguments):
        self.calls.append(arguments)

        return REPLY


def _engine(cls, fake):
    return cls(client=fake)


@pytest.fixture
def configured():
    fake = FakeConverse()
    lm = dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=_engine(BedrockConverseEngine, fake),
        async_engine=_engine(AsyncBedrockConverseEngine, fake),
        temperature=0,
        max_tokens=64,
        cache=False,
    )

    # dspy.context scopes the settings to this test; dspy.configure would leak them
    # into every later test in the session
    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        yield fake


def test_predict_runs_through_the_engine(configured):
    answer = dspy.Predict("question -> answer")(question="Capital of France?").answer

    assert answer == "Paris"
    assert len(configured.calls) == 1
    # the signature's instructions must reach Bedrock as a system block
    assert "system" in configured.calls[0]


async def test_acall_runs_through_the_async_engine(configured):
    predict = dspy.Predict("question -> answer")

    result = await predict.acall(question="Capital of France?")

    assert result.answer == "Paris"


def test_inference_config_carries_the_lm_settings(configured):
    dspy.Predict("question -> answer")(question="x")

    assert configured.calls[0]["inferenceConfig"] == {
        "maxTokens": 64,
        "temperature": 0.0,
    }
