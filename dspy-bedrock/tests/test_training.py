"""The training stream, without paying for an optimizer run.

A real GEPA compile is deliberately not in this suite - it spends money and takes
minutes. What is tested is everything around it: the metric wrapper GEPA calls, the
hand-off from GEPA's worker threads to the event loop, and the result the route draws.
The fake compile calls the metric from a real thread pool, because a bridge that works
when called from the same thread proves nothing.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import dspy
import pytest

from dspy_bedrock.scenarios import VALSET, triage_metric
from dspy_bedrock.showcase import Scored
from dspy_bedrock.training import _counter, score, stream_training


class Fixed(dspy.Module):
    """Answers the same way every time, so a score is arithmetic rather than a model."""

    def __init__(self, severity: str, priority: int) -> None:
        self.severity = severity
        self.priority = priority

    def forward(self, note: str) -> dspy.Prediction:
        return dspy.Prediction(severity=self.severity, priority=self.priority)

    async def aforward(self, note: str) -> dspy.Prediction:
        return self.forward(note)


def fake_compile(calls: int = 6, winner: dspy.Module | None = None) -> Any:
    """Stands in for GEPA.compile: spends metric calls from several threads at once."""

    def compile_with(student: dspy.Module, *, metric: Any, budget: int) -> dspy.Module:
        prediction = dspy.Prediction(severity="high", priority=1)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(
                pool.map(
                    lambda gold: metric(gold, prediction, None, None, None),
                    [VALSET[index % len(VALSET)] for index in range(calls)],
                )
            )

        return winner if winner is not None else student

    return compile_with


async def collect(**kwargs: Any) -> tuple[list[dict[str, Any]], Scored | None]:
    progress: list[dict[str, Any]] = []
    result: Scored | None = None

    async for kind, payload in stream_training(**kwargs):
        if kind == "progress":
            progress.append(payload)
        else:
            result = payload

    return progress, result


async def test_the_valset_score_is_arithmetic_on_a_fixed_answer():
    """VALSET is high, medium, low, medium - so always answering medium/2 scores half."""
    assert await score(Fixed("medium", 2)) == pytest.approx(0.5)
    assert await score(Fixed("high", 1)) == pytest.approx(0.25)
    assert await score(Fixed("nonsense", 0)) == pytest.approx(0.0)


async def test_progress_crosses_from_gepa_threads_to_the_event_loop():
    progress, result = await collect(
        program=Fixed("high", 1),
        budget=6,
        compile_with=fake_compile(calls=6, winner=Fixed("medium", 2)),
    )

    assert progress[0]["phase"] == "baseline"
    assert progress[0]["score"] == pytest.approx(0.25)

    evaluated = [step for step in progress if step["phase"] == "evaluating"]

    assert len(evaluated) == 6, f"a metric call was lost crossing threads: {progress}"
    assert sorted(step["done"] for step in evaluated) == [1, 2, 3, 4, 5, 6]
    assert result is not None


async def test_the_result_reports_the_score_the_optimizer_actually_bought():
    _, result = await collect(
        program=Fixed("high", 1),
        budget=4,
        compile_with=fake_compile(calls=4, winner=Fixed("medium", 2)),
    )

    assert result is not None
    assert result.verdict["before"] == pytest.approx(0.25)
    assert result.verdict["after"] == pytest.approx(0.5)
    assert result.verdict["budget"] == 4
    assert next(block.kind for block in result.blocks) == "heading"


async def test_a_run_that_buys_nothing_says_so_rather_than_implying_a_win():
    """Twelve metric calls usually move nothing. The surface must not pretend."""
    _, result = await collect(
        program=Fixed("medium", 2), budget=4, compile_with=fake_compile(calls=4)
    )

    assert result is not None
    assert result.verdict["before"] == result.verdict["after"]

    prose = " ".join(
        getattr(block, "text", "") for block in result.blocks if block.kind == "prose"
    )

    assert "did not move" in prose


async def test_a_failing_compile_surfaces_rather_than_hanging_the_stream():
    """The compile runs on a thread; its exception has to reach the awaiting caller."""

    def explode(student: dspy.Module, *, metric: Any, budget: int) -> dspy.Module:
        raise RuntimeError("reflection lm refused")

    with pytest.raises(RuntimeError, match="reflection lm refused"):
        await collect(program=Fixed("high", 1), budget=2, compile_with=explode)


def test_the_counter_keeps_gepas_five_argument_contract():
    """GEPA type-checks the metric signature, so this cannot become a *args wrapper."""
    import inspect

    seen: list[int] = []
    counted = _counter(seen.append, budget=10)
    parameters = list(inspect.signature(counted).parameters)

    assert parameters == ["gold", "pred", "trace", "pred_name", "pred_trace"]

    prediction = dspy.Prediction(severity="high", priority=1)
    judged = counted(VALSET[0], prediction)

    assert judged.score == triage_metric(VALSET[0], prediction).score
    assert judged.feedback, "GEPA reflects on this string; it cannot be empty"
    assert seen == [1]


def test_the_counter_stops_reporting_past_the_budget():
    """GEPA can overshoot its own budget; the progress line must not claim 13 of 12."""
    seen: list[int] = []
    counted = _counter(seen.append, budget=2)
    prediction = dspy.Prediction(severity="high", priority=1)

    for _ in range(5):
        counted(VALSET[0], prediction)

    assert seen == [1, 2]


def test_the_counter_counts_every_call_under_concurrency():
    seen: list[int] = []
    lock_free = _counter(seen.append, budget=200)
    prediction = dspy.Prediction(severity="high", priority=1)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: lock_free(VALSET[0], prediction), range(200)))

    assert sorted(seen) == list(range(1, 201)), "the counter dropped or repeated a call"


async def test_a_real_gepa_compile_runs_over_the_fake_engine():
    """Covers the default path - the GEPA this route actually constructs - with no
    spend. A tiny budget keeps it to a handful of fake calls; the point is that the
    optimizer accepts this metric, budget and program, not that it improves anything.
    """
    from tests.test_gepa_async import FakeConverse, _lm

    client = FakeConverse()
    reflector = _lm(client)

    with dspy.context(
        lm=_lm(client), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        progress, result = await collect(budget=2, reflection_lm=reflector)

    assert result is not None
    assert result.verdict["budget"] == 2
    assert any(step["phase"] == "evaluating" for step in progress), (
        "GEPA never called the metric, so no progress could be reported"
    )
    assert client.calls, "the compile never reached an LM"


def test_instructions_of_reports_every_predictor():
    """GEPA may rewrite either instruction, so the surface shows both rather than
    guessing which one mattered."""
    from dspy_bedrock.training import IncidentTriage, instructions_of

    found = instructions_of(IncidentTriage())

    assert sorted(found) == ["priority.rank", "triage.classify"]
    assert all(found.values()), "an instruction came back empty"
    assert instructions_of(Fixed("medium", 2)) == {}
