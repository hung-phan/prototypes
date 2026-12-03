"""The DSPy -> AG-UI bridge, and the AG-UI endpoint, with no AWS calls."""

import dspy
import pytest
from ag_ui.core import (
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

from dspy_bedrock.streaming import dspy_stream_to_agui


async def drain(chunks, **kwargs):
    async def source():
        for chunk in chunks:
            yield chunk

    return [
        event
        async for event in dspy_stream_to_agui(
            source(),
            thread_id=kwargs.pop("thread_id", "t1"),
            run_id=kwargs.pop("run_id", "r1"),
            **kwargs,
        )
    ]


def token(chunk: str, *, field="answer", predict="draft", last=False):
    return StreamResponse(
        predict_name=predict,
        signature_field_name=field,
        chunk=chunk,
        is_last_chunk=last,
    )


async def test_a_run_is_always_bracketed_by_started_and_finished():
    events = await drain([])

    assert isinstance(events[0], RunStartedEvent)
    assert isinstance(events[-1], RunFinishedEvent)
    assert events[0].thread_id == "t1"
    assert events[0].run_id == "r1"


async def test_tokens_become_one_message_with_deltas():
    events = await drain([token("Hello "), token("world", last=True)])

    starts = [e for e in events if isinstance(e, TextMessageStartEvent)]
    deltas = [e for e in events if isinstance(e, TextMessageContentEvent)]
    ends = [e for e in events if isinstance(e, TextMessageEndEvent)]

    assert len(starts) == 1, "one message per (predictor, field), not per token"
    assert [d.delta for d in deltas] == ["Hello ", "world"]
    assert len(ends) == 1
    # all three refer to the same message
    assert (
        {starts[0].message_id} == {d.message_id for d in deltas} == {ends[0].message_id}
    )


async def test_provenance_travels_as_metadata():
    events = await drain([token("x", field="verdict", predict="critique", last=True)])
    start = next(e for e in events if isinstance(e, TextMessageStartEvent))

    assert start.metadata["predict_name"] == "critique"
    assert start.metadata["field"] == "verdict"


async def test_two_fields_get_two_messages():
    events = await drain(
        [
            token("a", field="answer", last=True),
            token("v", field="verdict", predict="critique", last=True),
        ]
    )
    starts = [e for e in events if isinstance(e, TextMessageStartEvent)]

    assert len(starts) == 2
    assert starts[0].message_id != starts[1].message_id
    assert [s.metadata["field"] for s in starts] == ["answer", "verdict"]


async def test_the_final_prediction_is_state_not_token_content():
    """A client must not have to rebuild the result by concatenating tokens."""
    events = await drain([token("Paris", last=True), dspy.Prediction(answer="Paris")])

    snapshots = [e for e in events if isinstance(e, StateSnapshotEvent)]

    assert len(snapshots) == 1
    assert snapshots[0].snapshot == {"answer": "Paris"}
    # and it did not also leak in as a delta
    assert [e.delta for e in events if isinstance(e, TextMessageContentEvent)] == [
        "Paris"
    ]


async def test_status_messages_are_progress_not_output():
    events = await drain([StatusMessage(message="calling the model")])
    customs = [e for e in events if isinstance(e, CustomEvent)]

    assert len(customs) == 1
    assert customs[0].name == "dspy.status"
    assert customs[0].value == {"message": "calling the model"}
    assert not [e for e in events if isinstance(e, TextMessageContentEvent)]


async def test_an_unknown_chunk_is_passed_through_rather_than_dropped():
    events = await drain([object()])
    customs = [e for e in events if isinstance(e, CustomEvent)]

    assert [c.name for c in customs] == ["dspy.unknown"]


async def test_a_failure_is_reported_as_run_error_not_raised():
    async def exploding():
        yield token("partial")

        raise RuntimeError("bedrock said no")

    events = [
        event
        async for event in dspy_stream_to_agui(exploding(), thread_id="t", run_id="r")
    ]

    errors = [e for e in events if isinstance(e, RunErrorEvent)]

    assert len(errors) == 1
    assert errors[0].code == "RuntimeError"
    assert "bedrock said no" in errors[0].message
    assert not [e for e in events if isinstance(e, RunFinishedEvent)], (
        "a failed run finishes with RUN_ERROR, not RUN_FINISHED"
    )


async def test_an_open_message_is_closed_before_the_error():
    """Otherwise a client is stuck rendering a message that never ends."""

    async def exploding():
        yield token("partial")

        raise RuntimeError("boom")

    events = [
        event
        async for event in dspy_stream_to_agui(exploding(), thread_id="t", run_id="r")
    ]
    kinds = [type(e) for e in events]

    assert kinds.index(TextMessageEndEvent) < kinds.index(RunErrorEvent)


async def test_a_message_left_open_by_the_producer_is_still_closed():
    # no is_last_chunk=True anywhere
    events = await drain([token("unterminated")])

    assert len([e for e in events if isinstance(e, TextMessageEndEvent)]) == 1
    assert isinstance(events[-1], RunFinishedEvent)


async def test_ids_come_from_the_injected_factory():
    counter = iter(["m1", "m2"])
    events = await drain(
        [token("a", field="answer", last=True), token("b", field="verdict", last=True)],
        message_id_factory=lambda: next(counter),
    )
    starts = [e for e in events if isinstance(e, TextMessageStartEvent)]

    assert [s.message_id for s in starts] == ["m1", "m2"]


# ---------------------------------------------------------------- the HTTP endpoint


def test_the_server_refuses_a_non_loopback_bind():
    """An unauthenticated endpoint must not be published off the machine."""
    from dspy_bedrock.server import serve

    for host in ("0.0.0.0", "::", "10.0.0.5"):  # noqa: S104
        with pytest.raises(ValueError, match="refusing to bind"):
            serve(host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_hosts_are_accepted(host):
    from dspy_bedrock.server import _is_loopback

    assert _is_loopback(host)


def test_the_default_host_is_loopback():
    from dspy_bedrock import server

    assert server._is_loopback(server.DEFAULT_HOST)


async def test_the_endpoint_streams_a_complete_agui_run():
    """Drives the real FastAPI app over a real dspy.Predict whose engine is a fake
    Converse client - the whole chain except AWS itself."""
    import httpx

    from dspy_bedrock.engine import BedrockConverseEngine
    from dspy_bedrock.graph import Draft
    from dspy_bedrock.server import build_app

    reply = "[[ ## answer ## ]]\nParis is the capital.\n\n[[ ## completed ## ]]"

    class FakeConverse:
        def converse(self, **_):
            return {
                "output": {
                    "message": {"role": "assistant", "content": [{"text": reply}]}
                },
                "stopReason": "end_turn",
                "usage": {"inputTokens": 5, "outputTokens": 5, "totalTokens": 10},
            }

        def converse_stream(self, **_):
            # chunked, so the adapter has to reassemble across deltas like it would
            # against the real ConverseStream API
            pieces = [reply[i : i + 12] for i in range(0, len(reply), 12)]

            return {
                "stream": [
                    *(
                        {"contentBlockDelta": {"delta": {"text": piece}}}
                        for piece in pieces
                    ),
                    {"messageStop": {"stopReason": "end_turn"}},
                    {
                        "metadata": {
                            "usage": {
                                "inputTokens": 5,
                                "outputTokens": 5,
                                "totalTokens": 10,
                            }
                        }
                    },
                ]
            }

    from dspy_bedrock.engine import AsyncBedrockConverseEngine

    # streamify drives the async engine, so both halves are needed
    lm = dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=BedrockConverseEngine(client=FakeConverse()),
        async_engine=AsyncBedrockConverseEngine(client=FakeConverse()),
        temperature=0,
        max_tokens=64,
        cache=False,
    )

    app = build_app(dspy.Predict(Draft))
    transport = httpx.ASGITransport(app=app)

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/",
                json={
                    "thread_id": "t-http",
                    "run_id": "r-http",
                    "messages": [
                        {"id": "1", "role": "user", "content": "capital of France?"}
                    ],
                    "tools": [],
                    "context": [],
                    "state": {},
                },
            )

            assert response.status_code == 200
            body = response.text

    assert "RUN_STARTED" in body
    assert "RUN_FINISHED" in body
    assert "Paris is the capital." in body, "the model output reached the AG-UI stream"


async def test_healthz_is_available():
    import httpx

    from dspy_bedrock.server import build_app

    transport = httpx.ASGITransport(app=build_app())

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        assert (await client.get("/healthz")).json() == {"status": "ok"}


class UnmappablePrediction(dspy.Prediction):
    """DSPy has Prediction subclasses, and a client may add its own; one that breaks
    the mapping protocol must not take the whole run down with it."""

    def keys(self, include_dspy=False):
        raise TypeError("not a mapping")


async def test_a_prediction_that_cannot_be_dict_ed_degrades_to_its_repr():
    events = await drain([UnmappablePrediction()])

    snapshots = [e for e in events if isinstance(e, StateSnapshotEvent)]

    assert len(snapshots) == 1
    assert set(snapshots[0].snapshot) == {"result"}
    assert [e for e in events if isinstance(e, RunFinishedEvent)], "run must still end"
