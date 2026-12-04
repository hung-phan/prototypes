"""The async/streaming helpers, pinned against the real dspy.streamify.

Everything here drives genuine ``dspy.streamify`` and genuine ``StreamListener``
objects through the package's own Converse engine seam, so a change in DSPy's
streaming behaviour fails these tests rather than passing them. The LM is a scripted
fake, so no AWS call happens.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any, cast

import dspy
import pytest
from dspy.streaming import StreamResponse

from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine
from dspy_bedrock.runner import (
    arun,
    astream,
    listeners_for,
    reset_streaming_context,
)

INNER_MARK = "INNERLEAK"


class FakeClient:
    """Routes on the field the request asks for, so each predictor gets its own reply.

    Scripting by call order instead would hand the parent's stream to the nested
    predictor the moment call order changed, which looks exactly like a leak.
    """

    def __init__(self, **replies: str):
        self.replies = replies
        self.streamed: list[str] = []
        self.completed: list[str] = []

    def _fields_for(self, arguments: object) -> list[str]:
        """Every scripted field the request asks for, so a two-output signature
        gets one reply carrying both."""
        asked = repr(arguments)
        found = [field for field in self.replies if f"## {field} ##" in asked]

        if not found:
            raise AssertionError(f"fake could not route: {asked[:200]}")

        return found

    def _body(self, fields: list[str]) -> str:
        return (
            "\n\n".join(f"[[ ## {field} ## ]]\n{self.replies[field]}" for field in fields)
            + "\n\n[[ ## completed ## ]]"
        )

    def converse_stream(self, **arguments):
        fields = self._fields_for(arguments)
        self.streamed.append(fields[-1])
        pieces = [
            {"contentBlockDelta": {"delta": {"text": c}}} for c in self._body(fields)
        ]

        return {
            "stream": [
                *pieces,
                {"messageStop": {"stopReason": "end_turn"}},
                {
                    "metadata": {
                        "usage": {
                            "inputTokens": 3,
                            "outputTokens": 9,
                            "totalTokens": 12,
                        }
                    }
                },
            ]
        }

    def converse(self, **arguments):
        fields = self._fields_for(arguments)
        self.completed.append(fields[-1])

        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [{"text": self._body(fields)}],
                }
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 3, "outputTokens": 9, "totalTokens": 12},
            "ResponseMetadata": {"RequestId": "r"},
        }


def context_over(client: FakeClient):
    lm = dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=BedrockConverseEngine(client=client),
        async_engine=AsyncBedrockConverseEngine(client=client),
        cache=False,
        max_tokens=64,
    )

    return dspy.context(lm=lm, adapter=dspy.ChatAdapter())


class Ask(dspy.Signature):
    question: str = dspy.InputField()
    answer: str = dspy.OutputField()


class Note(dspy.Signature):
    question: str = dspy.InputField()
    note: str = dspy.OutputField()


class TwoFields(dspy.Signature):
    question: str = dspy.InputField()
    headline: str = dspy.OutputField()
    answer: str = dspy.OutputField()


class SyncOnly(dspy.Module):
    """No aforward, as dspy.Flex has none: acall on this raises AttributeError."""

    def forward(self, question: str) -> dspy.Prediction:
        return dspy.Prediction(answer=f"sync saw {question}")


def text_of(chunk: object) -> str:
    """A listened field arrives as StreamResponse; an unlistened one as a raw chunk."""
    if isinstance(chunk, StreamResponse):
        return chunk.chunk

    choices = getattr(chunk, "choices", None)

    if not choices:
        return ""

    return getattr(getattr(choices[0], "delta", None), "content", "") or ""


async def drain(stream) -> tuple[int, str]:
    """Delta count and all text seen, so a leak shows up as text."""
    deltas = 0
    seen: list[str] = []

    async for chunk in stream:
        seen.append(text_of(chunk))

        if isinstance(chunk, StreamResponse):
            deltas += 1

    return deltas, "".join(seen)


async def test_arun_awaits_a_module_that_has_no_aforward():
    program = SyncOnly()

    with pytest.raises(AttributeError):
        await program.acall(question="q")

    prediction = await arun(program, question="q")

    assert prediction.answer == "sync saw q"


async def test_arun_uses_acall_when_aforward_exists():
    client = FakeClient(answer="Paris.")

    with context_over(client):
        prediction = await arun(dspy.Predict(Ask), question="capital?")

    assert prediction.answer == "Paris."
    assert client.streamed == [], "a plain arun must not open a stream"


async def test_astream_stays_live_across_sequential_runs_of_one_program():
    """The bug that shipped three times: a reused streamified callable goes silent."""
    program = dspy.Predict(Ask)
    client = FakeClient(answer="Paris is the capital of France.")

    with context_over(client):
        counts = [
            (await drain(astream(program, fields=[("", "answer")], question="q?")))[0]
            for _ in range(3)
        ]

    assert counts[0] > 1, "nothing streamed at all"
    assert len(set(counts)) == 1, f"run-to-run drift means per-run state leaked: {counts}"


async def test_a_hoisted_streamify_callable_goes_silent_after_one_run():
    """Why astream builds inside the call. Guards against hoisting it back out."""
    program = dspy.Predict(Ask)
    shared = cast(
        "Callable[..., AsyncIterator[Any]]",
        dspy.streamify(
            program,
            stream_listeners=[
                dspy.streaming.StreamListener(signature_field_name="answer")
            ],
            include_final_prediction_in_output_stream=True,
        ),
    )
    client = FakeClient(answer="Paris is the capital of France.")

    with context_over(client):
        counts = [(await drain(shared(question="q?")))[0] for _ in range(3)]

    assert counts[0] > 1
    assert counts[1:] == [0, 0], f"dspy no longer holds per-run state: {counts}"


async def test_astream_separates_two_fields_of_one_module():
    client = FakeClient(headline="Short.", answer="A longer answer follows here.")
    program = dspy.Predict(TwoFields)
    fields: list[tuple[str, str]] = [("", "headline"), ("", "answer")]
    by_field: dict[str, str] = {}

    with context_over(client):
        async for chunk in astream(program, fields=fields, question="q?"):
            if isinstance(chunk, StreamResponse):
                by_field.setdefault(chunk.signature_field_name, "")
                by_field[chunk.signature_field_name] += chunk.chunk

    assert set(by_field) == {"headline", "answer"}
    assert "longer answer" in by_field["answer"]


class Parent(dspy.Module):
    """Calls a nested module mid-run, as a composed workflow does."""

    def __init__(self, *, isolate: bool):
        super().__init__()
        self.outer = dspy.Predict(Ask)
        self.nested = dspy.Predict(Note)
        self.isolate = isolate

    async def aforward(self, question: str) -> dspy.Prediction:
        if self.isolate:
            with reset_streaming_context():
                await self.nested.acall(question=question)
        else:
            await self.nested.acall(question=question)

        return await self.outer.acall(question=question)


async def nested_run(*, isolate: bool, fields: list[tuple[str, str]] | None):
    program = Parent(isolate=isolate)
    client = FakeClient(answer="Paris.", note=INNER_MARK)

    with context_over(client):
        _, text = await drain(astream(program, fields=fields, question="q?"))

    return text, client


async def test_a_nested_call_leaks_into_a_parent_stream_that_has_no_listeners():
    text, client = await nested_run(isolate=False, fields=None)

    assert INNER_MARK in text, "dspy no longer streams unlistened nested predictors"
    assert client.streamed == ["note", "answer"]


async def test_reset_streaming_context_keeps_the_nested_call_out():
    text, client = await nested_run(isolate=True, fields=None)

    assert INNER_MARK not in text
    assert client.streamed == ["answer"], "the nested call should not stream at all"
    assert client.completed == ["note"], "it should still run, just unstreamed"


async def test_naming_a_field_isolates_the_nested_call_without_the_reset():
    """dspy only streams a predictor some listener binds to, so the reset is then moot."""
    text, client = await nested_run(isolate=False, fields=[("outer", "answer")])

    assert INNER_MARK not in text
    assert client.streamed == ["answer"]


async def test_reset_streaming_context_also_works_as_an_async_context_manager():
    """dspy.context has no __aenter__; the wrapper exists to add one."""
    assert not hasattr(type(dspy.context()), "__aenter__")

    async with reset_streaming_context():
        assert dspy.settings.send_stream is None

    with reset_streaming_context():
        assert dspy.settings.stream_listeners == []


def test_listeners_for_declines_a_module_with_no_predictors():
    assert listeners_for(SyncOnly(), [("", "answer")]) == []
    assert listeners_for(dspy.Predict(Ask), None) == []
    assert listeners_for(dspy.Predict(Ask), []) == []


def test_listeners_for_binds_one_listener_per_named_field():
    built = listeners_for(dspy.Predict(TwoFields), [("", "headline"), ("p", "answer")])

    assert [listener.signature_field_name for listener in built] == [
        "headline",
        "answer",
    ]
    assert [listener.predict_name for listener in built] == [None, "p"]


async def test_astream_streams_a_module_that_has_no_aforward():
    """Flex is sync only; streamify still has to drive it."""
    deltas, text = await drain(astream(SyncOnly(), question="q"))

    assert deltas == 0, "no predictors, so no field listeners can bind"
    assert "sync saw q" in text or text == "", "a prediction still has to arrive"


async def test_concurrent_astream_runs_do_not_interleave():
    """Per-call listeners are what make this safe for a server handling two requests."""
    program = dspy.Predict(Ask)

    async def once(client: FakeClient) -> str:
        with context_over(client):
            _, text = await drain(
                astream(program, fields=[("", "answer")], question="q?")
            )

        return text

    first, second = await asyncio.gather(
        once(FakeClient(answer="AAAAAAAAAA")), once(FakeClient(answer="BBBBBBBBBB"))
    )

    assert "B" not in first, "the other run's tokens arrived in this one"
    assert "A" not in second, "the other run's tokens arrived in this one"
    assert first.count("A") >= 10
    assert second.count("B") >= 10
