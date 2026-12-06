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


The program, the metric and the datasets live in ``dspy_bedrock.training`` and
``dspy_bedrock.scenarios`` so the ``/train`` route in the console optimizes the same
program this file documents.
"""

import asyncio
import tempfile
from pathlib import Path

import dspy

from dspy_bedrock.config import ConfigError, Settings, load
from dspy_bedrock.lm import bedrock_lm, configure
from dspy_bedrock.scenarios import TRAINSET, VALSET, triage_metric
from dspy_bedrock.training import (
    TRAIN_BUDGET,
    AsyncTriage,
    IncidentTriage,
    SyncPriority,
    score,
)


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
    # to the main model id when the sub model is unset.
    reflection_lm = bedrock_lm(
        settings, model_id=settings.sub_model_id, temperature=1.0, max_tokens=4096
    )
    optimized = dspy.GEPA(
        # five arguments is GEPA's documented metric contract; the GEPAFeedbackMetric
        # protocol adds an optional sixth, program_trace, that GEPA passes only to
        # metrics declaring it.
        metric=triage_metric,  # ty: ignore[invalid-argument-type]
        max_metric_calls=TRAIN_BUDGET,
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
