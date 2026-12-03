"""An AG-UI client: SSE in, decoded events out.

The server side of this prototype proves DSPy can *emit* AG-UI. This is the other half
- it consumes the wire format over real HTTP, so the event model is exercised across a
process boundary rather than by passing objects around in one interpreter.

Events arrive as ``{"type": "TEXT_MESSAGE_CONTENT", ...}``. Rather than reconstruct
ag_ui's pydantic union from the tag, decoding stays on plain dicts: a client's job is to
react to the events it knows and ignore the rest, and a strict union would make an event
type added by a newer server a crash instead of a no-op.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from httpx_sse import aconnect_sse


@dataclass(frozen=True)
class Event:
    type: str
    data: dict[str, Any]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


def run_input(question: str, *, thread_id: str, run_id: str) -> dict[str, Any]:
    return {
        "threadId": thread_id,
        "runId": run_id,
        "messages": [{"id": "m1", "role": "user", "content": question}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }


async def stream_run(
    url: str,
    question: str,
    *,
    thread_id: str = "ui-thread",
    run_id: str = "ui-run",
    http_timeout: float = 120.0,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[Event]:
    """Yield decoded AG-UI events for one run.

    ``client`` is an injection point so a test can drive this over an ASGI transport
    with no socket at all.
    """
    owned = client is None
    http = client or httpx.AsyncClient(timeout=http_timeout)

    try:
        async with aconnect_sse(
            http,
            "POST",
            url,
            json=run_input(question, thread_id=thread_id, run_id=run_id),
            headers={"accept": "text/event-stream"},
        ) as source:
            async for message in source.aiter_sse():
                if not message.data:
                    continue

                try:
                    payload = json.loads(message.data)
                except json.JSONDecodeError:
                    continue

                if isinstance(payload, dict):
                    yield Event(type=str(payload.get("type", "")), data=payload)
    finally:
        if owned:
            await http.aclose()
