"""The AG-UI client half: SSE frames in, decoded events out.

Every test drives `stream_run` over an ASGI transport against a few lines of
hand-written SSE, so the wire format is exercised with no socket, no server process and
no AWS. The frames are written by hand rather than produced by the project's server
because the point here is what the client does with malformed input a real server would
never send.
"""

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from dspy_bedrock.ui.agui_client import Event, run_input, stream_run

URL = "http://testserver/"

RUN = [
    '{"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"}',
    '{"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "Paris"}',
    '{"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"}',
]


def sse_app(frames: list[str], *, seen: list[dict] | None = None) -> FastAPI:
    app = FastAPI()

    @app.post("/")
    async def run(request: Request) -> StreamingResponse:
        if seen is not None:
            seen.append(await request.json())

        async def body():
            for frame in frames:
                yield frame

        return StreamingResponse(body(), media_type="text/event-stream")

    return app


def client_for(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


def frames(*payloads: str) -> list[str]:
    return [f"data: {payload}\n\n" for payload in payloads]


async def collect(sse: list[str], *, seen: list[dict] | None = None) -> list[Event]:
    async with client_for(sse_app(sse, seen=seen)) as client:
        return [event async for event in stream_run(URL, "q", client=client)]


async def test_a_normal_run_yields_its_events_in_order():
    events = await collect(frames(*RUN))

    assert [event.type for event in events] == [
        "RUN_STARTED",
        "TEXT_MESSAGE_CONTENT",
        "RUN_FINISHED",
    ]
    assert events[1].get("delta") == "Paris"
    assert events[1].get("messageId") == "m1"
    assert events[1].data["type"] == "TEXT_MESSAGE_CONTENT"


def test_the_event_accessor_falls_back_for_a_field_that_is_absent():
    assert Event(type="RUN_STARTED", data={}).get("delta", "none") == "none"


def test_the_run_input_uses_the_camel_case_keys_the_server_validates():
    body = run_input("why?", thread_id="t1", run_id="r1")

    assert body["threadId"] == "t1"
    assert body["runId"] == "r1"
    assert body["messages"] == [{"id": "m1", "role": "user", "content": "why?"}]
    assert set(body) == {
        "threadId",
        "runId",
        "messages",
        "state",
        "tools",
        "context",
        "forwardedProps",
    }


async def test_the_posted_body_is_the_run_input():
    seen: list[dict] = []

    await collect(frames(*RUN), seen=seen)

    assert seen == [run_input("q", thread_id="ui-thread", run_id="ui-run")]


@pytest.mark.parametrize(
    "unusable",
    ["not json at all", "{", "{,}", "[1,2]", '"x"', "3", "null"],
    ids=["prose", "truncated", "malformed", "list", "string", "number", "null"],
)
async def test_a_frame_the_client_cannot_use_is_skipped(unusable):
    events = await collect(frames(RUN[0], unusable, RUN[2]))

    assert [event.type for event in events] == ["RUN_STARTED", "RUN_FINISHED"], (
        "iteration continues to the following valid frame"
    )


async def test_a_frame_with_empty_data_is_skipped():
    events = await collect([f"data: {RUN[0]}\n\n", "data:\n\n", f"data: {RUN[2]}\n\n"])

    assert [event.type for event in events] == ["RUN_STARTED", "RUN_FINISHED"]


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ('{"type": "SURFACE_PATCH_V2", "payload": 1}', "SURFACE_PATCH_V2"),
        ('{"no_type_at_all": true}', ""),
    ],
)
async def test_an_event_type_the_client_never_heard_of_is_still_yielded(frame, expected):
    """Forward compatibility is the stated design: a newer server's event has to be a
    no-op for this client, not a crash."""
    events = await collect(frames(frame))

    assert [event.type for event in events] == [expected]


async def test_an_injected_client_is_left_open_for_whoever_owns_it():
    async with client_for(sse_app(frames(*RUN))) as client:
        first = [event async for event in stream_run(URL, "q", client=client)]

        assert len(first) == 3
        assert not client.is_closed

        second = [event async for event in stream_run(URL, "q", client=client)]

        assert [event.type for event in second] == [event.type for event in first]


async def test_a_client_stream_run_created_itself_is_closed(monkeypatch):
    client = client_for(sse_app(frames(*RUN)))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: client)

    events = [event async for event in stream_run(URL, "q")]

    assert len(events) == 3
    assert client.is_closed
