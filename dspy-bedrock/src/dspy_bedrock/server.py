"""An AG-UI endpoint over the DSPy-on-Bedrock stack.

Any HTTP endpoint that accepts a ``RunAgentInput`` and streams AG-UI events is an
AG-UI agent, so this is deliberately thin: the protocol work lives in
``streaming.dspy_stream_to_agui``.

Binds loopback only. This is a local demo with no authentication, so it must not be
reachable off the machine; ``DEFAULT_HOST`` is ``127.0.0.1`` and ``serve`` refuses a
non-loopback host rather than quietly publishing an unauthenticated endpoint. If you
need it from another machine, use an SSH local port-forward, not a wider bind.
"""

import ipaddress
import uuid
from collections.abc import AsyncIterator

import dspy
from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from dspy_bedrock.graph import Draft
from dspy_bedrock.streaming import dspy_stream_to_agui, stream_module

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def _question_from(run_input: RunAgentInput) -> str:
    for message in reversed(run_input.messages or []):
        if getattr(message, "role", None) == "user":
            content = getattr(message, "content", None)

            if isinstance(content, str) and content.strip():
                return content

    return "What should I ask you?"


def build_app(module: dspy.Module | None = None) -> FastAPI:
    """``module`` is injectable so tests can drive the endpoint without Bedrock."""
    app = FastAPI(title="dspy-bedrock AG-UI agent")
    program = module if module is not None else dspy.Predict(Draft)
    streamed = stream_module(program, fields=[("", "answer")])

    @app.post("/")
    async def run_agent(run_input: RunAgentInput, request: Request):
        encoder = EventEncoder(accept=request.headers.get("accept", ""))

        async def events() -> AsyncIterator[str]:
            stream = streamed(question=_question_from(run_input))

            async for event in dspy_stream_to_agui(
                stream,
                thread_id=run_input.thread_id or str(uuid.uuid4()),
                run_id=run_input.run_id or str(uuid.uuid4()),
            ):
                yield encoder.encode(event)

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    import uvicorn

    if not _is_loopback(host):
        raise ValueError(
            f"refusing to bind {host!r}: this endpoint has no authentication, so it "
            f"stays on loopback. Use an SSH local port-forward to reach it remotely."
        )

    from dspy_bedrock.lm import configure

    configure()
    uvicorn.run(build_app(), host=host, port=port)
