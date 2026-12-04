"""Run a DSPy 3.5 program asynchronously, streamed or not.

Four facts about 3.5 shape this module. Each was measured against the installed
library, not inferred from its docs:

* **A streamified callable is single use.** ``StreamListener`` keeps per-run state, so
  one shared callable yields 27 deltas, then 0, then 0 across three sequential runs,
  whatever the prompt. ``astream`` builds its listeners *inside* the call, which makes
  that bug unreachable rather than something every caller has to remember. DSPy's own
  escape hatch is ``StreamListener(allow_reuse=True)`` - measured 27, 27, 27 - but it
  buys only *sequential* reuse: partial text accumulates on the instance, so two
  concurrent runs through one listener interleave.
* **``acall`` is not universal.** ``dspy.Module`` defines no ``aforward``, so ``acall``
  on a sync-only module raises ``AttributeError``; ``dspy.Flex`` is the live case here.
  ``arun`` dispatches on that, and ``astream`` passes ``is_async_program`` to match, so
  a module that already has ``aforward`` is not pushed onto a worker thread.
* **Nested isolation is needed in exactly one case.** ``Predict._should_stream`` streams
  a predictor only if some listener binds to it, so whenever ``fields`` names a field,
  DSPy itself keeps a nested module's tokens out of the parent stream. With *no*
  listeners - whole-program streaming, or a module whose ``named_predictors`` is empty,
  as ``Flex``'s is - every predictor streams and a nested call's tokens do leak into the
  parent. Measured both ways. ``reset_streaming_context`` is the fix, and a harmless
  no-op in the bound case.
* **``dspy.context`` is a sync context manager only** - it has no ``__aenter__``, which
  is the whole reason ``reset_streaming_context`` is a wrapper and not an alias.
"""

from collections.abc import AsyncIterator, Callable
from typing import Any, cast

import dspy
from dspy.streaming import StreamListener


class _ResetStreamingContext:
    """Clears inherited streaming config, as both a sync and an async context manager."""

    def __init__(self) -> None:
        self._context = dspy.context(send_stream=None, stream_listeners=[], callbacks=[])

    def __enter__(self) -> Any:
        return self._context.__enter__()

    def __exit__(self, *details: Any) -> Any:
        return self._context.__exit__(*details)

    async def __aenter__(self) -> Any:
        return self.__enter__()

    async def __aexit__(self, *details: Any) -> Any:
        return self.__exit__(*details)


def reset_streaming_context() -> _ResetStreamingContext:
    """Keep a nested call's tokens, status and callbacks out of an enclosing stream.

    Needed when the parent stream has no field listeners; see the module docstring.
    """
    return _ResetStreamingContext()


def listeners_for(
    program: dspy.Module, fields: list[tuple[str, str]] | None
) -> list[StreamListener]:
    """One listener per (predict_name, field); an empty predict_name means any."""
    # a listener must bind to a real predictor: with none, dspy's resolution fails with
    # an opaque "cannot unpack non-iterable NoneType". Stream the whole program instead
    # of pretending to stream a field that has no predictor behind it.
    if not fields or not program.named_predictors():
        return []

    return [
        StreamListener(signature_field_name=field, predict_name=predict or None)
        for predict, field in fields
    ]


async def arun(program: dspy.Module, **inputs: Any) -> Any:
    """Await a program whether or not it implements ``aforward``."""
    if hasattr(program, "aforward"):
        return await program.acall(**inputs)

    return await dspy.asyncify(program)(**inputs)


async def astream(
    program: dspy.Module, *, fields: list[tuple[str, str]] | None = None, **inputs: Any
) -> AsyncIterator[Any]:
    """Stream one run of a program, yielding DSPy's own chunk types.

    ``fields`` names the (predict_name, signature_field_name) pairs to listen on, which
    is how several fields of one module - or one field of one predictor among many -
    arrive distinguishable by ``predict_name`` and ``signature_field_name``. Naming no
    field streams the whole program as raw provider chunks.
    """
    listeners = listeners_for(program, fields)
    # streamify's declared return is the sync-call shape; is_async_program picks the
    # async-generator one at runtime, which the annotation cannot express
    streamed = cast(
        "Callable[..., AsyncIterator[Any]]",
        dspy.streamify(
            program,
            stream_listeners=listeners or None,
            include_final_prediction_in_output_stream=True,
            is_async_program=hasattr(program, "aforward"),
        ),
    )

    async for chunk in streamed(**inputs):
        yield chunk
