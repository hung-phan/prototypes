"""The litellm route - the one that needs no custom code.

DSPy 3.5 has no native Bedrock provider, but it keeps litellm as an optional
compatibility engine. `engine="litellm"` reaches every Bedrock model, streams, and
accepts litellm's Bedrock auth kwargs (including the per-call temporary credentials
a cross-account fallback mechanism depends on) with no engine of our own.

These tests use litellm's own `mock_response`, so no AWS call and no spend.

Skipped entirely unless the extra is installed: `uv sync --extra litellm`.
"""

import dspy
import pytest
from ag_ui.core import (
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
)

from dspy_bedrock.graph import Draft
from dspy_bedrock.runner import astream
from dspy_bedrock.streaming import dspy_stream_to_agui

litellm = pytest.importorskip(
    "litellm", reason="litellm route needs `uv sync --extra litellm`"
)

REPLY = (
    "[[ ## answer ## ]]\nPooling avoids per-request handshakes.\n\n[[ ## completed ## ]]"
)


def litellm_lm(**kwargs):
    return dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        temperature=0,
        max_tokens=64,
        cache=False,
        mock_response=REPLY,
        **kwargs,
    )


def test_the_litellm_engine_is_selected_explicitly():
    """engine='auto' would reject bedrock/ before any provider I/O, because 3.5 has no
    native Bedrock provider. The compatibility engine has to be asked for."""
    assert litellm_lm().model == "bedrock/amazon.nova-lite-v1:0"


def test_predict_works_over_the_litellm_route():
    with dspy.context(
        lm=litellm_lm(), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        answer = dspy.Predict(Draft)(question="why pool?").answer

    assert answer == "Pooling avoids per-request handshakes."


async def test_the_agui_architecture_streams_over_the_litellm_route():
    """The point of the prototype: the streaming architecture does not care which LM
    route is underneath. Same assertions as the boto3-engine test."""
    with dspy.context(
        lm=litellm_lm(), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        events = [
            event
            async for event in dspy_stream_to_agui(
                astream(
                    dspy.Predict(Draft), fields=[("", "answer")], question="why pool?"
                ),
                thread_id="t",
                run_id="r",
            )
        ]

    assert isinstance(events[0], RunStartedEvent)
    assert isinstance(events[-1], RunFinishedEvent)

    deltas = [e.delta for e in events if isinstance(e, TextMessageContentEvent)]
    assert deltas, "no tokens streamed"
    assert "".join(deltas) == "Pooling avoids per-request handshakes."

    snapshots = [e for e in events if isinstance(e, StateSnapshotEvent)]
    assert len(snapshots) == 1
    assert snapshots[0].snapshot["answer"] == "Pooling avoids per-request handshakes."


async def test_bedrock_auth_kwargs_are_accepted_on_this_route():
    """The shape a cross-account setup needs: temporary per-account credentials passed per
    call. Nothing is sent here - mock_response short-circuits before any I/O."""
    lm = litellm_lm(
        aws_access_key_id="AKIAEXAMPLE",
        aws_secret_access_key="secretexample",
        aws_session_token="tokenexample",
    )

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        assert dspy.Predict(Draft)(question="why pool?").answer


def test_aws_profile_also_works_on_this_route():
    lm = litellm_lm(aws_profile_name="example-profile")

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        assert dspy.Predict(Draft)(question="why pool?").answer
