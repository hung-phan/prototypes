"""Translate a DSPy 3.5 stream into AG-UI protocol events.

This is the reusable half of a streaming design proven elsewhere, rebuilt on 3.5 and on a
standard wire format instead of a bespoke one.

What carries over unchanged, because it was never DSPy-specific:

* **Several producer shapes collapse into one consumer contract.** DSPy emits
  ``StreamResponse`` (a per-signature-field token), ``StatusMessage`` (lifecycle
  text), and finally a ``Prediction`` (the structured result). The final prediction is
  *not* forwarded as token content - it becomes a state snapshot, so a client never
  has to reconstruct the result by concatenating tokens.
* **Provenance travels as low-cardinality tags**, here as AG-UI event metadata
  (``predict_name``, ``field``), so a client can render one predictor's field out of a
  multi-predictor module.
* **Errors are emitted, not raised.** A failure mid-stream becomes ``RUN_ERROR`` so the
  transport can report it without tearing the connection down.

What changes on 3.5: ``StreamResponse`` now carries ``is_last_chunk``, so message
boundaries come from the producer instead of being inferred.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import dspy
from ag_ui.core import (
    PROTOCOL_VERSION,
    BaseEvent,
    CustomEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from dspy.streaming import StatusMessage, StreamResponse


def _snapshot(prediction: Any) -> dict[str, Any]:
    """A Prediction is not JSON-serialisable; take its field mapping."""
    try:
        return dict(prediction)
    except (TypeError, ValueError):
        return {"result": str(prediction)}


async def dspy_stream_to_agui(
    stream: AsyncIterator[Any],
    *,
    thread_id: str,
    run_id: str,
    message_id_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> AsyncIterator[BaseEvent]:
    """Wrap one DSPy streamed call as a complete AG-UI run.

    Emits RUN_STARTED, then a text message per (predictor, field) pair, a
    STATE_SNAPSHOT of the final prediction, and RUN_FINISHED. Any exception from the
    underlying stream is reported as RUN_ERROR rather than propagating, so the caller
    always sees a terminated run.
    """
    yield RunStartedEvent(
        thread_id=thread_id, run_id=run_id, protocol_version=PROTOCOL_VERSION
    )

    # one AG-UI message per DSPy (predictor, field); opened lazily on first token
    open_messages: dict[tuple[str, str], str] = {}

    def message_id_for(key: tuple[str, str]) -> tuple[str, bool]:
        if key in open_messages:
            return open_messages[key], False

        open_messages[key] = message_id_factory()

        return open_messages[key], True

    try:
        async for chunk in stream:
            match chunk:
                case StreamResponse():
                    key = (chunk.predict_name or "", chunk.signature_field_name)
                    message_id, is_new = message_id_for(key)

                    if is_new:
                        yield TextMessageStartEvent(
                            message_id=message_id,
                            role="assistant",
                            metadata={
                                "predict_name": chunk.predict_name,
                                "field": chunk.signature_field_name,
                            },
                        )

                    if chunk.chunk:
                        yield TextMessageContentEvent(
                            message_id=message_id, delta=chunk.chunk
                        )

                    if chunk.is_last_chunk:
                        yield TextMessageEndEvent(message_id=message_id)
                        del open_messages[key]

                case StatusMessage():
                    # lifecycle text, not model output: a client renders it as progress
                    yield CustomEvent(
                        name="dspy.status", value={"message": chunk.message}
                    )

                case dspy.Prediction():
                    # the structured result, deliberately not token content
                    yield StateSnapshotEvent(snapshot=_snapshot(chunk))

                case _:
                    yield CustomEvent(
                        name="dspy.unknown", value={"repr": repr(chunk)[:500]}
                    )
    except Exception as error:
        # close anything still open so the client is not left mid-message
        for message_id in open_messages.values():
            yield TextMessageEndEvent(message_id=message_id)

        yield RunErrorEvent(message=str(error), code=type(error).__name__)

        return

    for message_id in open_messages.values():
        yield TextMessageEndEvent(message_id=message_id)

    yield RunFinishedEvent(thread_id=thread_id, run_id=run_id)


def stream_module(
    module: dspy.Module, fields: list[tuple[str, str]] | None = None
) -> Callable[..., Any]:
    """Prepare a module for streaming.

    ``fields`` is a list of (predict_name, signature_field_name) to stream. Listeners
    are built here, per call, because ``StreamListener`` accumulates partial text -
    sharing one across concurrent requests interleaves two users' tokens.
    """
    # a listener has to bind to a real predictor; with none, dspy's resolution fails
    # with an opaque "cannot unpack non-iterable NoneType". Stream the whole program
    # instead of pretending to stream a field that has no predictor behind it.
    has_predictors = bool(module.named_predictors())

    listeners = (
        [
            dspy.streaming.StreamListener(
                signature_field_name=field, predict_name=predict or None
            )
            for predict, field in (fields or [])
        ]
        if has_predictors
        else []
    )

    return dspy.streamify(
        module,
        stream_listeners=listeners or None,
        include_final_prediction_in_output_stream=True,
        # modules here define aforward, so do not let streamify push them onto a
        # worker thread via asyncify
        is_async_program=hasattr(module, "aforward"),
    )
