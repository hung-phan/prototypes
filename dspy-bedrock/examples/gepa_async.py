"""Optimizing an async DSPy module with ``dspy.GEPA`` on Bedrock.

Run with ``uv run python examples/gepa_async.py``. Needs a filled-in ``.env``; without
one it exits with a message and spends nothing.

ASYNC IN DSPy 3.5 - WHAT IS NATIVE AND WHAT IS NOT
``Module.acall(...)`` is the public async entry point and ``aforward(...)`` is the hook
you override. There is no automatic sync-to-async fallback: ``acall`` calls
``self.aforward(...)`` unconditionally (``dspy/primitives/module.py:129``), and
``dspy.Module`` defines no ``aforward``, so awaiting a module that only has ``forward``
raises ``AttributeError: '...' object has no attribute 'aforward'``. Verified against
the installed dspy 3.5.0, not inferred.

What 3.5 *does* give you is ``dspy.asyncify`` - a public, supported bridge that runs a
sync callable on an anyio worker thread and copies the caller's ``dspy.settings``
overrides into that thread, so ``dspy.context(lm=...)`` still applies inside. That
reduces the hand-rolled bridge to the two lines in ``SyncPriority.aforward`` below. No
``nest_asyncio``, no private ThreadPoolExecutor, no "am I already in a loop?" probing,
no manually re-entering the settings context in the worker thread - which is the part
hand-rolled bridges usually get wrong and only notice when an optimizer's
``dspy.context`` silently fails to reach the sub-module. Concurrency is bounded by
``dspy.settings.async_max_workers``.

Mixing shapes is fine, and this example does: ``AsyncTriage`` has a real ``aforward``
that awaits ``Predict.acall``; ``SyncPriority`` is sync-only and bridged. The composed
``IncidentTriage`` awaits both.

GEPA DOES NOT DRIVE ASYNC - IT CALLS ``forward`` SYNCHRONOUSLY
``GEPA.compile`` evaluates candidates through ``DspyAdapter.evaluate``
(``dspy/teleprompt/gepa/gepa_utils.py:225``), which uses ``dspy.Evaluate`` or
``bootstrap_trace_data``. ``dspy/evaluate/evaluate.py:174`` calls
``program(**example.inputs())``, i.e. ``__call__`` -> ``forward``; and
``dspy/teleprompt/bootstrap_trace.py:62,120`` monkeypatches ``program.forward`` to
capture traces. Nothing under ``dspy/teleprompt/gepa/`` mentions ``acall``,
``aforward``, ``asyncio`` or ``asyncify``.

Two consequences before you port anything:
  - Your module MUST have a working ``forward``. An ``aforward``-only module cannot be
    optimized by GEPA at all - trace capture patches the attribute it never calls.
  - Optimization-time parallelism comes from ``num_threads``, not from your event loop.
    ``aforward`` is for your serving path; both must share the same logic or you
    optimize instructions for a program you do not ship.

THE METRIC IS THE PART PEOPLE GET WRONG
GEPA reflects on *text*, not on a number. A metric that returns a bare float gives it
nothing to reason about and it falls back to "This trajectory got a score of 0.0."
Return ``dspy.Prediction(score=..., feedback=...)`` where the feedback says why the
score was what it was and what a better answer looks like - that string is what the
reflection LM reads and folds into the next instruction. ``GEPA.__init__`` also
type-checks the signature: the metric must accept five positional arguments
``(gold, pred, trace, pred_name, pred_trace)``.

BUDGET
GEPA on Bedrock spends real money, roughly ``max_metric_calls`` program runs plus one
reflection call per step. ``auto="light"`` is not small: for this program (2 predictors,
4-example valset) ``GEPA.auto_budget`` resolves it to 754 metric calls. This example
pins ``max_metric_calls=30`` so a demo run is a handful of dollars at most.
"""

import asyncio
import tempfile
from pathlib import Path

import dspy

from dspy_bedrock.config import ConfigError, Settings, load
from dspy_bedrock.lm import bedrock_lm, configure

LEVELS = ("low", "medium", "high")
PRIORITY_FOR = {"low": 3, "medium": 2, "high": 1}
RUBRIC = (
    "The rule is: high means customers cannot complete something right now; "
    "medium means degraded, delayed or staff-only; low means cosmetic."
)


class Triage(dspy.Signature):
    """Assign a severity to an incident note."""

    note: str = dspy.InputField()
    severity: str = dspy.OutputField(desc="one of: low, medium, high")


class Rank(dspy.Signature):
    """Turn a severity into an on-call priority number."""

    note: str = dspy.InputField()
    severity: str = dspy.InputField()
    priority: int = dspy.OutputField(desc="1 is most urgent, 3 is least")


class AsyncTriage(dspy.Module):
    """Shape 1: a real ``aforward``, awaiting ``Predict.acall`` down to the async
    engine. ``forward`` stays because GEPA only ever calls that one."""

    def __init__(self):
        self.classify = dspy.Predict(Triage)

    def forward(self, note: str):
        return self.classify(note=note)

    async def aforward(self, note: str):
        return await self.classify.acall(note=note)


class SyncPriority(dspy.Module):
    """Shape 2: sync-only logic, awaitable through the native bridge."""

    def __init__(self):
        self.rank = dspy.Predict(Rank)

    def forward(self, note: str, severity: str):
        return self.rank(note=note, severity=severity)

    async def aforward(self, *args, **kwargs):
        # asyncify(self), not asyncify(self.forward): the worker thread then goes
        # through __call__, which is what installs callbacks and usage tracking.
        return await dspy.asyncify(self)(*args, **kwargs)


class IncidentTriage(dspy.Module):
    def __init__(self):
        self.triage = AsyncTriage()
        self.priority = SyncPriority()

    def forward(self, note: str):
        severity = self.triage(note=note).severity

        return dspy.Prediction(
            severity=severity,
            priority=self.priority(note=note, severity=severity).priority,
        )

    async def aforward(self, note: str):
        severity = (await self.triage.acall(note=note)).severity
        ranked = await self.priority.acall(note=note, severity=severity)

        return dspy.Prediction(severity=severity, priority=ranked.priority)


def triage_metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    """Half the score for severity, half for a consistent priority, and feedback that
    names the gold label and restates the rubric so reflection has something to use."""
    severity = str(getattr(pred, "severity", "") or "").strip().lower()
    priority = getattr(pred, "priority", None)
    score = 0.0
    notes = []

    if severity not in LEVELS:
        notes.append(
            f"Severity {severity!r} is unusable: it must be exactly one of "
            f"{', '.join(LEVELS)} - one lowercase word, no punctuation or explanation, "
            f"because the next step keys off this string. Expected {gold.severity!r}."
        )
    elif severity != gold.severity:
        notes.append(
            f"Severity {severity!r} is wrong; the correct label is "
            f"{gold.severity!r}. {RUBRIC}"
        )
    else:
        score += 0.5
        notes.append(f"Severity {severity!r} is correct.")

    wanted = PRIORITY_FOR[gold.severity]

    if isinstance(priority, bool) or not isinstance(priority, int):
        notes.append(
            f"Priority {priority!r} is not an integer. Return the digit alone. The "
            f"mapping is fixed: {PRIORITY_FOR}, so this note needed {wanted}."
        )
    elif priority != wanted:
        notes.append(
            f"Priority {priority} does not match the required mapping "
            f"{PRIORITY_FOR}; for severity {gold.severity!r} it must be {wanted}."
        )
    else:
        score += 0.5
        notes.append(f"Priority {priority} matches severity {gold.severity!r}.")

    return dspy.Prediction(score=score, feedback=" ".join(notes))


def _example(note: str, severity: str) -> dspy.Example:
    return dspy.Example(
        note=note, severity=severity, priority=PRIORITY_FOR[severity]
    ).with_inputs("note")


TRAINSET = [
    _example("Checkout returns HTTP 500 for every customer in eu-west-1.", "high"),
    _example("Order confirmation emails have been queued 40 minutes, none sent.", "high"),
    _example(
        "The nightly revenue report landed four hours late; nobody saw stale data.",
        "medium",
    ),
    _example(
        "Internal admin search takes 12 seconds; only staff are affected.", "medium"
    ),
    _example("The marketing site footer still shows last year's copyright.", "low"),
]

VALSET = [
    _example("Image uploads fail for all mobile users with a 413 error.", "high"),
    _example(
        "Search autocomplete is 2s slower than usual but still returns results.", "medium"
    ),
    _example("A tooltip on the settings page has a missing translation string.", "low"),
    _example(
        "Billing exports to the finance bucket stopped overnight; no customer impact.",
        "medium",
    ),
]


async def score(program: dspy.Module, examples: list[dspy.Example]) -> float:
    """Scores the valset concurrently through ``acall``. GEPA cannot do this - it
    scores through ``forward`` on a thread pool - but your serving path can."""
    predictions = await asyncio.gather(
        *(program.acall(**example.inputs()) for example in examples)
    )

    return sum(
        triage_metric(gold, pred, None, None, None).score
        for gold, pred in zip(examples, predictions, strict=True)
    ) / len(examples)


async def run(settings: Settings) -> None:
    configure(settings)

    print("1. module with a real aforward")
    triage = AsyncTriage()
    severity = (await triage.acall(note=VALSET[0].note)).severity
    print(f"   severity={severity!r}\n")

    print("2. sync-only module, awaited through the dspy.asyncify bridge")
    ranked = await SyncPriority().acall(note=VALSET[0].note, severity=severity)
    print(f"   priority={ranked.priority!r}\n")

    print("3. feedback-shaped metric on a deliberately bad prediction")
    bad = dspy.Prediction(severity="Severity: HIGH", priority="urgent")
    judged = triage_metric(VALSET[1], bad, None, None, None)
    print(f"   score={judged.score}\n   feedback={judged.feedback}\n")

    print("4. GEPA compile on a pinned budget")
    program = IncidentTriage()
    before = await score(program, VALSET)
    # A stronger reflection model proposes better instructions and is called once per
    # step, so it is a small share of the bill; the student runs ~30 times. Falls back
    # to BEDROCK_MODEL_ID when BEDROCK_SUB_MODEL_ID is unset.
    reflection_lm = bedrock_lm(
        settings, model_id=settings.sub_model_id, temperature=1.0, max_tokens=4096
    )
    optimized = dspy.GEPA(
        # five arguments is GEPA's documented metric contract; the GEPAFeedbackMetric
        # protocol adds an optional sixth, program_trace, that GEPA passes only to
        # metrics declaring it.
        metric=triage_metric,  # ty: ignore[invalid-argument-type]
        # shortcut: 30 metric calls is a demo budget, not a real optimization run;
        # raise it (or switch to auto="light") once the task and metric are settled.
        max_metric_calls=30,
        reflection_lm=reflection_lm,
        reflection_minibatch_size=3,
        # code_proposer= would optimize dspy.Flex submodules; this program has none.
        track_stats=True,
    ).compile(program, trainset=TRAINSET, valset=VALSET)
    after = await score(optimized, VALSET)
    print(f"   valset score {before:.2f} -> {after:.2f}\n")

    print("5. save and reload")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "triage.json"
        # State only, as JSON: it carries the optimized instructions, not the class, so
        # a reload needs the same source on disk. save_program=True pickles the
        # architecture too and will not load across dspy versions.
        optimized.save(path)
        reloaded = IncidentTriage()
        reloaded.load(path)

    signature = reloaded.triage.classify.signature

    assert signature is not None  # load() replaces the signature, never clears it
    print(f"   reloaded instructions: {signature.instructions}")


def main() -> int:
    try:
        settings = load()
    except ConfigError as error:
        print(f"Cannot run: {error}")

        return 1

    asyncio.run(run(settings))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
