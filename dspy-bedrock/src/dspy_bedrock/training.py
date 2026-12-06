"""Optimizing a program with ``dspy.GEPA``, watched live from the browser.

``examples/gepa_async.py`` documents why training is shaped this way; the short
version, measured against dspy 3.5.0 rather than read in the docs:

* **GEPA drives ``forward``, synchronously.** ``GEPA.compile`` is sync with no
  ``acompile``, and trace capture monkeypatches ``program.forward``, so a module with
  only ``aforward`` cannot be optimized at all. Every module here keeps both, sharing
  one implementation, or you optimize instructions for a program you do not ship.
* **The metric must return text, not a number.** GEPA reflects on the ``feedback``
  string; a bare float leaves it reasoning about "score 0.0". It also type-checks the
  metric for five positional parameters.

Putting that in a browser adds one problem the example does not have: progress has to
leave GEPA's worker threads and arrive on the event loop serving the request. The
metric is the only hook GEPA calls per evaluation, so this wraps it and hands each
call over with ``loop.call_soon_threadsafe``. Nothing else here is allowed to touch
the queue from a thread.
"""

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

import dspy

from dspy_bedrock.compose import Fact, Facts, Gauge, Heading, Prose, Split
from dspy_bedrock.config import Settings, load
from dspy_bedrock.lm import bedrock_lm
from dspy_bedrock.scenarios import (
    TRAINSET,
    VALSET,
    Rank,
    Triage,
    triage_metric,
)
from dspy_bedrock.showcase import Scored

# shortcut: a demo budget, not a real optimization run. GEPA's auto="light" resolves to
# 754 metric calls for this program; raise this once a task and metric are settled.
TRAIN_BUDGET = 12
REFLECTION_MAX_TOKENS = 4096


class AsyncTriage(dspy.Module):
    """A real ``aforward`` down to the async engine. ``forward`` stays for GEPA."""

    def __init__(self) -> None:
        self.classify = dspy.Predict(Triage)

    def forward(self, note: str) -> dspy.Prediction:
        return self.classify(note=note)

    async def aforward(self, note: str) -> dspy.Prediction:
        return await self.classify.acall(note=note)


class SyncPriority(dspy.Module):
    """Sync-only logic, awaitable through dspy's own bridge."""

    def __init__(self) -> None:
        self.rank = dspy.Predict(Rank)

    def forward(self, note: str, severity: str) -> dspy.Prediction:
        return self.rank(note=note, severity=severity)

    async def aforward(self, *args: Any, **kwargs: Any) -> dspy.Prediction:
        # asyncify(self), not asyncify(self.forward): the worker thread then goes
        # through __call__, which is what installs callbacks and usage tracking
        return await dspy.asyncify(self)(*args, **kwargs)


class IncidentTriage(dspy.Module):
    def __init__(self) -> None:
        self.triage = AsyncTriage()
        self.priority = SyncPriority()

    def forward(self, note: str) -> dspy.Prediction:
        severity = self.triage(note=note).severity

        return dspy.Prediction(
            severity=severity,
            priority=self.priority(note=note, severity=severity).priority,
        )

    async def aforward(self, note: str) -> dspy.Prediction:
        severity = (await self.triage.acall(note=note)).severity
        ranked = await self.priority.acall(note=note, severity=severity)

        return dspy.Prediction(severity=severity, priority=ranked.priority)


async def score(
    program: dspy.Module, examples: list[dspy.Example] | None = None
) -> float:
    """Score the valset concurrently through ``acall``.

    GEPA cannot do this - it scores through ``forward`` on a thread pool - but the
    serving path can, which is the whole reason both shapes exist.
    """
    chosen = VALSET if examples is None else examples
    predictions = await asyncio.gather(
        *(program.acall(**example.inputs()) for example in chosen)
    )

    return sum(
        triage_metric(gold, pred).score
        for gold, pred in zip(chosen, predictions, strict=True)
    ) / len(chosen)


def instructions_of(program: dspy.Module) -> dict[str, str]:
    """Every predictor's instruction. GEPA may rewrite any of them, so showing only
    the first would misreport which one changed."""
    return {
        name: str(predictor.signature.instructions or "")
        for name, predictor in program.named_predictors()
    }


def _counter(report: Callable[[int], None], budget: int) -> Any:
    """GEPA's metric, wrapped to report each call. Runs on GEPA's worker threads.

    The five positional parameters are GEPA's documented contract and it type-checks
    them, so this cannot be a ``*args`` passthrough.
    """
    lock = threading.Lock()
    done = 0

    def counted(gold, pred, trace=None, pred_name=None, pred_trace=None):
        nonlocal done
        judged = triage_metric(gold, pred, trace, pred_name, pred_trace)

        with lock:
            done += 1
            seen = done

        if seen <= budget:
            report(seen)

        return judged

    return counted


def _result_blocks(
    before: float, after: float, budget: int, instructions: dict[str, str]
) -> list[Any]:
    moved = after - before
    verdict = (
        "GEPA rewrote the instruction and the valset score moved with it."
        if moved > 0
        else "The score did not move on this budget. That is the usual outcome of "
        "twelve metric calls: GEPA needs enough evaluations to tell a better "
        "instruction from a luckier sample."
    )

    return [
        Heading(text="One optimizer run, watched while it happened"),
        Facts(
            rows=[
                Fact(label="metric calls spent", value=str(budget)),
                Fact(label="valset score before", value=f"{before:.2f}"),
                Fact(label="valset score after", value=f"{after:.2f}"),
                Fact(label="change", value=f"{moved:+.2f}"),
            ]
        ),
        Gauge(label="valset score after training", value=round(after * 100)),
        Prose(text=verdict),
        Split(),
        Heading(text="The instructions GEPA ended on"),
        *[
            Prose(text=f"{name}: {text}")
            for name, text in (instructions or {"program": "(no predictors)"}).items()
        ],
    ]


def _bedrock_reflector(settings: Settings | None) -> dspy.LM:
    """A stronger model proposes better instructions and is called once per step, so it
    is a small share of the bill. Loaded here, not up front: an injected reflector or
    compile needs no AWS settings at all.
    """
    chosen = settings if settings is not None else load()

    return bedrock_lm(
        chosen,
        model_id=chosen.sub_model_id,
        temperature=1.0,
        max_tokens=REFLECTION_MAX_TOKENS,
    )


async def stream_training(
    settings: Settings | None = None,
    *,
    budget: int = TRAIN_BUDGET,
    program: dspy.Module | None = None,
    reflection_lm: dspy.LM | None = None,
    compile_with: Callable[..., dspy.Module] | None = None,
) -> AsyncIterator[tuple[str, Any]]:
    """Run one GEPA compile, yielding ``("progress", ...)`` then ``("result", Scored)``.

    ``compile_with`` is the seam a test uses to drive the progress plumbing without
    paying for a real optimizer run.
    """
    student = program if program is not None else IncidentTriage()
    before = await score(student)

    yield (
        "progress",
        {"phase": "baseline", "done": 0, "budget": budget, "score": before},
    )

    loop = asyncio.get_running_loop()
    events: asyncio.Queue[Any] = asyncio.Queue()
    finished = object()

    def report(done: int) -> None:
        # called on GEPA's worker threads: this hand-off is the only safe way back
        loop.call_soon_threadsafe(
            events.put_nowait,
            ("progress", {"phase": "evaluating", "done": done, "budget": budget}),
        )

    metric = _counter(report, budget)

    def work() -> dspy.Module:
        try:
            if compile_with is not None:
                return compile_with(student, metric=metric, budget=budget)

            reflector = reflection_lm or _bedrock_reflector(settings)

            return dspy.GEPA(
                metric=metric,
                max_metric_calls=budget,
                reflection_lm=reflector,
                reflection_minibatch_size=3,
                track_stats=True,
            ).compile(student, trainset=TRAINSET, valset=VALSET)
        finally:
            loop.call_soon_threadsafe(events.put_nowait, finished)

    running = asyncio.create_task(asyncio.to_thread(work))

    while True:
        item = await events.get()

        if item is finished:
            break

        yield item

    # await after draining, so a compile failure surfaces here rather than as a
    # task-destroyed warning with the stream already closed
    optimized = await running
    after = await score(optimized)

    yield (
        "result",
        Scored(
            blocks=_result_blocks(before, after, budget, instructions_of(optimized)),
            verdict={
                "before": round(before, 4),
                "after": round(after, 4),
                "budget": budget,
                "instructions": instructions_of(optimized),
            },
        ),
    )
