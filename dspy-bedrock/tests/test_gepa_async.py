"""Tests for examples/gepa_async.py. No AWS calls and no spend: a fake Converse
client stands in for boto3, and the one test that would really compile is skipped."""

import os
import sys
from pathlib import Path

import dspy
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.gepa_async import run

from dspy_bedrock.engine import (
    AsyncBedrockConverseEngine,
    BedrockConverseEngine,
)
from dspy_bedrock.scenarios import VALSET, Triage, triage_metric
from dspy_bedrock.training import AsyncTriage, IncidentTriage, SyncPriority

requires_bedrock = pytest.mark.skipif(
    not os.environ.get("RUN_BEDROCK_TESTS"),
    reason=(
        "a real GEPA compile makes ~30 student calls plus one reflection call per step "
        "against Bedrock and costs money; set RUN_BEDROCK_TESTS=1 with a filled-in .env"
    ),
)


class FakeConverse:
    """Answers whichever signature asked, so one fake drives the whole program."""

    def __init__(self, severity="high", priority="1"):
        self.calls = []
        self.severity = severity
        self.priority = priority

    def converse(self, **arguments):
        self.calls.append(arguments)
        # `priority` appears as an output field only in Rank; `severity` is an input
        # there, so it shows up in both system prompts. Check for priority first.
        system = arguments["system"][0]["text"]
        field, value = (
            ("priority", self.priority)
            if "`priority`" in system
            else ("severity", self.severity)
        )

        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {"text": f"[[ ## {field} ## ]]\n{value}\n\n[[ ## completed ## ]]"}
                    ],
                }
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 9, "outputTokens": 3, "totalTokens": 12},
            "ResponseMetadata": {"RequestId": "r1"},
        }


def _borrowed(cls, fake):
    return cls(client=fake)


def _lm(fake):
    return dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=_borrowed(BedrockConverseEngine, fake),
        async_engine=_borrowed(AsyncBedrockConverseEngine, fake),
        temperature=0,
        max_tokens=64,
        cache=False,
    )


@pytest.fixture
def fake():
    client = FakeConverse()
    dspy.configure(
        lm=_lm(client), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    )

    return client


async def test_aforward_module_awaits_down_to_the_async_engine(fake):
    result = await AsyncTriage().acall(note="Checkout is down for everyone.")

    assert result.severity == "high"
    assert len(fake.calls) == 1


async def test_asyncify_bridge_runs_a_sync_only_module_under_await(fake):
    result = await SyncPriority().acall(note="Checkout is down.", severity="high")

    assert result.priority == 1
    assert len(fake.calls) == 1


async def test_composed_program_awaits_both_shapes(fake):
    result = await IncidentTriage().acall(note="Checkout is down for everyone.")

    assert (result.severity, result.priority) == ("high", 1)
    assert len(fake.calls) == 2


async def test_acall_does_not_fall_back_to_forward_without_aforward(fake):
    """Pins the finding: dspy 3.5 has no implicit sync-to-async fallback, which is why
    SyncPriority has to spell out the two-line dspy.asyncify bridge."""

    class ForwardOnly(dspy.Module):
        def __init__(self):
            self.classify = dspy.Predict(Triage)

        def forward(self, note):
            return self.classify(note=note)

    with pytest.raises(AttributeError, match="aforward"):
        await ForwardOnly().acall(note="Checkout is down.")


def test_gepa_evaluation_drives_forward_not_aforward(fake):
    """dspy.Evaluate is the exact evaluator GEPA's DspyAdapter.evaluate constructs, so
    whatever it calls is what GEPA calls."""
    entered = []

    class Recorder(IncidentTriage):
        def forward(self, note):
            entered.append("forward")

            return super().forward(note=note)

        async def aforward(self, note):
            entered.append("aforward")

            return await super().aforward(note=note)

    dspy.Evaluate(devset=VALSET[:1], metric=lambda gold, pred, trace=None: 1.0)(
        Recorder()
    )

    assert entered == ["forward"]


def test_metric_scores_and_explains_a_correct_prediction():
    gold = VALSET[0]
    judged = triage_metric(
        gold, dspy.Prediction(severity="high", priority=1), None, None, None
    )

    assert judged.score == 1.0
    assert "correct" in judged.feedback
    assert "matches severity" in judged.feedback


def test_metric_feedback_names_the_gold_label_when_severity_is_wrong():
    judged = triage_metric(
        VALSET[0], dspy.Prediction(severity="low", priority=3), None, None, None
    )

    assert judged.score == 0.0
    # feedback has to carry the right answer and the rule, or reflection learns nothing
    assert "'low' is wrong" in judged.feedback
    assert "'high'" in judged.feedback
    assert "cannot complete something right now" in judged.feedback


def test_metric_feedback_states_the_mapping_when_only_priority_is_wrong():
    judged = triage_metric(
        VALSET[0], dspy.Prediction(severity="high", priority=3), None, None, None
    )

    assert judged.score == 0.5
    assert "must be 1" in judged.feedback


def test_metric_feedback_describes_the_closed_set_for_a_malformed_severity():
    judged = triage_metric(
        VALSET[1],
        dspy.Prediction(severity="Severity: MEDIUM", priority="urgent"),
        None,
        None,
        None,
    )

    assert judged.score == 0.0
    assert "unusable" in judged.feedback
    assert "low, medium, high" in judged.feedback
    assert "not an integer" in judged.feedback


def test_metric_tolerates_a_prediction_missing_both_fields():
    judged = triage_metric(VALSET[2], dspy.Prediction(), None, None, None)

    assert judged.score == 0.0
    assert judged.feedback


def test_gepa_constructs_with_the_pinned_budget(fake):
    # triage_metric declares GEPA's documented five arguments; the GEPAFeedbackMetric
    # protocol adds an optional sixth, program_trace, that GEPA passes only to metrics
    # declaring it (gepa_flex_utils._metric_scoring_kwargs), so five is a valid metric.
    gepa = dspy.GEPA(
        metric=triage_metric,  # ty: ignore[invalid-argument-type]
        max_metric_calls=30,
        reflection_lm=_lm(fake),
    )

    # dspy.GEPA is a union of the real optimizer and a stand-in whose __init__ raises
    # when the gepa package is absent; gepa is a dependency here, so having constructed
    # one at all proves this is the real optimizer, which carries both attributes.
    assert gepa.max_metric_calls == 30  # ty: ignore[missing-union-attribute]
    assert gepa.auto is None  # ty: ignore[missing-union-attribute]


def test_gepa_rejects_two_budget_arguments(fake):
    with pytest.raises(AssertionError, match="Exactly one of"):
        dspy.GEPA(
            metric=triage_metric,  # ty: ignore[invalid-argument-type]
            auto="light",
            max_metric_calls=30,
            reflection_lm=_lm(fake),
        )


def test_gepa_rejects_a_metric_without_the_feedback_signature(fake):
    with pytest.raises(TypeError, match="five arguments"):
        dspy.GEPA(
            # a metric too narrow for the protocol is what this test is about
            metric=lambda gold, pred: 1.0,  # ty: ignore[invalid-argument-type]
            max_metric_calls=30,
            reflection_lm=_lm(fake),
        )


def test_optimized_instructions_survive_save_and_reload(tmp_path):
    """Step 5 of the example runs after a paid compile, so prove the round trip here
    rather than discovering a broken path at the end of a real run."""
    program = IncidentTriage()
    signature = program.triage.classify.signature

    assert signature is not None  # bound at construction, from the Triage class
    program.triage.classify.signature = signature.with_instructions("TUNED")
    path = tmp_path / "triage.json"
    program.save(path)

    reloaded = IncidentTriage()
    reloaded.load(path)
    restored = reloaded.triage.classify.signature

    assert restored is not None  # load() replaces the signature, never clears it
    assert restored.instructions == "TUNED"


@requires_bedrock
async def test_example_compiles_against_real_bedrock():
    from dspy_bedrock.config import load

    await run(load())
