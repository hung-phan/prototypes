"""An AG-UI endpoint over the DSPy-on-Bedrock stack, and the web page that reads it.

Any HTTP endpoint that accepts a ``RunAgentInput`` and streams AG-UI events is an
AG-UI agent, so this is deliberately thin: the protocol work lives in
``streaming.dspy_stream_to_agui``.

``GET /`` serves the console in ``web/``, which consumes ``POST /a2ui`` over SSE from
the browser. Same origin, so no CORS and no second server.

Binds loopback only. This is a local demo with no authentication, so it must not be
reachable off the machine; ``DEFAULT_HOST`` is ``127.0.0.1`` and ``serve`` refuses a
non-loopback host rather than quietly publishing an unauthenticated endpoint. If you
need it from another machine, use an SSH local port-forward, not a wider bind.
"""

import ipaddress
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dspy
from ag_ui.core import (
    CustomEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from dspy_bedrock.a2ui_render import Surface, SurfaceError, resolve
from dspy_bedrock.a2ui_ui import A2uiTriage, surface_to_agui, triage_to_surface
from dspy_bedrock.architecture import describe
from dspy_bedrock.compose import (
    STREAMED_FIELDS,
    Composer,
    blocks_to_surface,
    gallery_surface,
    stream_fragments,
)
from dspy_bedrock.graph import Draft, build_graph
from dspy_bedrock.lm import compose_context
from dspy_bedrock.runner import astream
from dspy_bedrock.showcase import Scored, run_flex, run_rlm
from dspy_bedrock.streaming import dspy_stream_to_agui
from dspy_bedrock.training import stream_training

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

WEB = Path(__file__).parent / "web"


def _question_from(run_input: RunAgentInput) -> str:
    for message in reversed(run_input.messages or []):
        if getattr(message, "role", None) == "user":
            content = getattr(message, "content", None)

            if isinstance(content, str) and content.strip():
                return content

    return "What should I ask you?"


def _text_of(message: Any) -> str:
    """AG-UI content may be a string or a list of multimodal parts; keep the text.

    Parts arrive as pydantic models once ``RunAgentInput`` has validated them, not as
    the dicts they were on the wire, so read them by attribute. Non-text parts (an
    image, an audio clip) have no text to contribute and are skipped rather than
    stringified.
    """
    content = getattr(message, "content", None)

    if isinstance(content, str):
        return content.strip()

    if not isinstance(content, list):
        return ""

    texts = []

    for part in content:
        text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)

        if isinstance(text, str) and text.strip():
            texts.append(text.strip())

    return " ".join(texts)


def _history_from(run_input: RunAgentInput, *, asks: str, answers: str) -> dspy.History:
    """Turn the thread AG-UI already sent us into the history a signature can read.

    AG-UI carries the whole message list on every run, so multi-turn memory needs no
    server-side session store: the client is the transcript. The last user message is
    the current question, so it is excluded - it arrives as the question field instead,
    and a history that also contained it would ask the model the same thing twice.

    ``asks``/``answers`` name the signature's own fields, because that is the contract
    dspy.History expects: each entry's keys must match the signature it is read by.
    """
    messages = list(run_input.messages or [])

    # drop the trailing user message; it is the current turn
    while messages and getattr(messages[-1], "role", None) == "user":
        messages.pop()

    turns: list[dict[str, Any]] = []
    pending: str | None = None

    for message in messages:
        role = getattr(message, "role", None)
        text = _text_of(message)

        if not text:
            continue

        if role == "user":
            pending = text
        elif role == "assistant" and pending is not None:
            turns.append({asks: pending, answers: text})
            pending = None

    return dspy.History(messages=turns)


def build_app(
    module: dspy.Module | None = None,
    graph: Any | None = None,
    compose: dspy.Module | None = None,
    rlm: Callable[[], Awaitable[Scored]] | None = None,
    flex: Callable[[], Awaitable[Scored]] | None = None,
    train: Callable[[], AsyncIterator[tuple[str, Any]]] | None = None,
) -> FastAPI:
    """``module``, ``graph`` and ``compose`` are injectable so tests can drive the
    endpoints without Bedrock, and so one fake LM does not have to answer several
    different signatures.

    An injected ``compose`` also keeps the ambient LM and adapter: only the one this
    function builds for itself gets ``compose_context``'s raised token budget.
    ``rlm`` and ``flex`` are whole runners, because what their routes do is deliver one
    finished surface - there is no stream to intercept half way.
    """
    app = FastAPI(title="dspy-bedrock AG-UI agent")
    program = module if module is not None else dspy.Predict(Draft)

    @app.post("/")
    async def run_agent(run_input: RunAgentInput, request: Request):
        encoder = EventEncoder(accept=request.headers.get("accept", ""))

        async def events() -> AsyncIterator[str]:
            stream = astream(
                program,
                fields=[("", "answer")],
                question=_question_from(run_input),
                history=_history_from(run_input, asks="question", answers="answer"),
            )

            async for event in dspy_stream_to_agui(
                stream,
                thread_id=run_input.thread_id or str(uuid.uuid4()),
                run_id=run_input.run_id or str(uuid.uuid4()),
            ):
                yield encoder.encode(event)

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    triage = A2uiTriage()

    @app.post("/a2ui")
    async def run_triage(run_input: RunAgentInput, request: Request):
        """Same run shape as ``/``, plus an A2UI surface spliced in before the run ends.

        The surface is built from the STATE_SNAPSHOT this stream already carries rather
        than by calling the model a second time.
        """
        encoder = EventEncoder(accept=request.headers.get("accept", ""))

        async def events() -> AsyncIterator[str]:
            # summary is the long field, so it is the one where token streaming is
            # visible; the short fields arrive in a single provider chunk
            stream = astream(
                triage,
                fields=[("", "headline"), ("", "summary")],
                note=_question_from(run_input),
                history=_history_from(run_input, asks="note", answers="summary"),
            )
            snapshot: dict[str, object] = {}

            async for event in dspy_stream_to_agui(
                stream,
                thread_id=run_input.thread_id or str(uuid.uuid4()),
                run_id=run_input.run_id or str(uuid.uuid4()),
            ):
                if isinstance(event, StateSnapshotEvent):
                    snapshot = dict(event.snapshot or {})

                if isinstance(event, RunFinishedEvent) and snapshot:
                    surface_event = surface_to_agui(
                        triage_to_surface(
                            SimpleNamespace(**snapshot), surface_id="incident-live"
                        )
                    )

                    # never put a surface on the wire the closed renderer cannot draw
                    try:
                        Surface.from_event_value(surface_event.value)
                    except SurfaceError as error:
                        yield encoder.encode(
                            RunErrorEvent(message=f"unrenderable surface: {error}")
                        )
                    else:
                        yield encoder.encode(surface_event)

                yield encoder.encode(event)

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    composer = compose if compose is not None else Composer()

    def composing() -> AbstractContextManager[Any]:
        """An injected composer keeps the ambient LM and adapter; ours pins both."""
        return nullcontext() if compose is not None else compose_context()

    @app.post("/compose")
    async def run_compose(run_input: RunAgentInput, request: Request):
        """The route where the *model* picks the components, and they arrive one by one.

        A2UI serialises to a flat id-referencing component list precisely so a client
        can place a component before the whole tree exists. This route is where that
        pays: the model streams `blocks` as JSON, and each block is mapped and sent the
        moment its closing brace arrives. Nothing is delayed or timed - the pacing is
        the model's.

        That makes it a second, different translation of the same DSPy stream. The other
        routes turn field tokens into AG-UI text messages; this one turns them into A2UI
        components, which is the comparison worth having.
        """
        encoder = EventEncoder(accept=request.headers.get("accept", ""))
        asked = _question_from(run_input)

        async def events() -> AsyncIterator[str]:
            thread_id = run_input.thread_id or str(uuid.uuid4())
            run_id = run_input.run_id or str(uuid.uuid4())

            yield encoder.encode(
                RunStartedEvent(
                    thread_id=thread_id, run_id=run_id, protocol_version="0.0.1"
                )
            )

            try:
                with composing():
                    stream = astream(
                        composer,
                        fields=list(STREAMED_FIELDS),
                        request=asked,
                        history=_history_from(run_input, asks="request", answers="recap"),
                    )

                    async for kind, payload in stream_fragments(stream):
                        if kind == "snapshot":
                            yield encoder.encode(StateSnapshotEvent(snapshot=payload))

                            continue

                        if kind == "block":
                            # never put a fragment on the wire the closed renderer
                            # cannot resolve
                            resolve(payload["components"], root_id=payload["root"])

                        yield encoder.encode(
                            CustomEvent(
                                name=f"a2ui.surface.{kind}",
                                value={"spec": "a2ui/v1.0", **payload},
                            )
                        )
            except Exception as error:
                yield encoder.encode(
                    RunErrorEvent(message=str(error), code=type(error).__name__)
                )

                return

            yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    @app.post("/gallery")
    async def run_gallery(run_input: RunAgentInput, request: Request):
        """Every component at once, with no model in the loop.

        Same union, same mapping, same validation as a composed surface - so this shows
        the real catalog rather than a drawing of it, and it answers "does the client
        draw X" without spending a Bedrock call to find out.
        """
        encoder = EventEncoder(accept=request.headers.get("accept", ""))

        async def events() -> AsyncIterator[str]:
            thread_id = run_input.thread_id or str(uuid.uuid4())
            run_id = run_input.run_id or str(uuid.uuid4())

            yield encoder.encode(
                RunStartedEvent(
                    thread_id=thread_id, run_id=run_id, protocol_version="0.0.1"
                )
            )

            surface_event = surface_to_agui(
                gallery_surface(), predictor="gallery", provenance={}
            )
            surface = Surface.from_event_value(surface_event.value)

            yield encoder.encode(
                StateSnapshotEvent(
                    snapshot={
                        "components": len(surface_event.value["components"]),
                        "unsupported": list(surface.unsupported),
                    }
                )
            )
            yield encoder.encode(surface_event)
            yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    @app.post("/rlm")
    async def run_rlm_route(run_input: RunAgentInput, request: Request):
        """dspy.RLM against one big prompt, on the same 1,200 records."""
        return _scored_route(request, rlm or run_rlm, "rlm")

    @app.post("/flex")
    async def run_flex_route(run_input: RunAgentInput, request: Request):
        """dspy.Flex against a hand-written Python rule, on the same footers."""
        return _scored_route(request, flex or run_flex, "flex")

    @app.post("/train")
    async def run_training(run_input: RunAgentInput, request: Request):
        """One GEPA compile, with its progress visible while it runs.

        Progress arrives as text deltas rather than a bespoke event: the optimizer
        spends minutes, and a pane that shows nothing until it finishes is the failure
        this console exists to avoid.
        """
        encoder = EventEncoder(accept=request.headers.get("accept", ""))

        async def events() -> AsyncIterator[str]:
            thread_id = run_input.thread_id or str(uuid.uuid4())
            run_id = run_input.run_id or str(uuid.uuid4())
            message_id = str(uuid.uuid4())

            yield encoder.encode(
                RunStartedEvent(
                    thread_id=thread_id, run_id=run_id, protocol_version="0.0.1"
                )
            )
            yield encoder.encode(
                TextMessageStartEvent(
                    message_id=message_id,
                    role="assistant",
                    metadata={"predict_name": "gepa", "field": "progress"},
                )
            )

            scored: Scored | None = None

            try:
                steps = train() if train is not None else stream_training()

                async for kind, payload in steps:
                    if kind == "result":
                        scored = payload

                        continue

                    yield encoder.encode(
                        TextMessageContentEvent(
                            message_id=message_id, delta=_progress_line(payload)
                        )
                    )

                scored = _require_result(scored)

                surface_event = surface_to_agui(
                    blocks_to_surface(
                        SimpleNamespace(blocks=scored.blocks, severity="", source=""),
                        surface_id="train",
                    ),
                    predictor="train",
                    provenance={},
                )
                Surface.from_event_value(surface_event.value)
            except Exception as error:
                yield encoder.encode(TextMessageEndEvent(message_id=message_id))
                yield encoder.encode(
                    RunErrorEvent(message=str(error), code=type(error).__name__)
                )

                return

            yield encoder.encode(TextMessageEndEvent(message_id=message_id))
            yield encoder.encode(StateSnapshotEvent(snapshot=scored.verdict))
            yield encoder.encode(surface_event)
            yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    @app.post("/graph")
    async def run_graph(run_input: RunAgentInput, request: Request):
        """The LangGraph demo: two async DSPy nodes in sequence, draft then critique.

        Tokens come from the graph's own `custom` channel rather than from streamify
        directly, which is the comparison worth having: the same deltas reach the
        browser, carried by the orchestrator instead of by one streamed module.
        """
        encoder = EventEncoder(accept=request.headers.get("accept", ""))
        question = _question_from(run_input)

        async def events() -> AsyncIterator[str]:
            thread_id = run_input.thread_id or str(uuid.uuid4())
            run_id = run_input.run_id or str(uuid.uuid4())

            yield encoder.encode(
                RunStartedEvent(
                    thread_id=thread_id, run_id=run_id, protocol_version="0.0.1"
                )
            )

            compiled = graph if graph is not None else build_graph()
            opened: dict[str, str] = {}
            result: dict[str, Any] = {}

            try:
                async for mode, payload in compiled.astream(
                    {
                        "question": question,
                        "history": _history_from(
                            run_input, asks="question", answers="answer"
                        ),
                    },
                    stream_mode=["custom", "values"],
                ):
                    if mode == "values":
                        result = dict(payload)

                        continue

                    field = str(payload.get("field", ""))

                    if field not in opened:
                        opened[field] = str(uuid.uuid4())

                        yield encoder.encode(
                            TextMessageStartEvent(
                                message_id=opened[field],
                                role="assistant",
                                metadata={"predict_name": "graph", "field": field},
                            )
                        )

                    if delta := payload.get("delta"):
                        yield encoder.encode(
                            TextMessageContentEvent(
                                message_id=opened[field], delta=str(delta)
                            )
                        )
            except Exception as error:
                # close what is open, or the client is left mid-message
                for message_id in opened.values():
                    yield encoder.encode(TextMessageEndEvent(message_id=message_id))

                yield encoder.encode(
                    RunErrorEvent(message=str(error), code=type(error).__name__)
                )

                return

            for message_id in opened.values():
                yield encoder.encode(TextMessageEndEvent(message_id=message_id))

            yield encoder.encode(StateSnapshotEvent(snapshot=result))
            yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

        return StreamingResponse(events(), media_type=encoder.get_content_type())

    @app.get("/")
    async def console() -> FileResponse:
        return FileResponse(WEB / "index.html")

    @app.get("/architecture")
    async def architecture() -> dict[str, Any]:
        """What the explainer page renders, read off the code rather than typed beside it.

        A page describing a system is the thing most likely to rot, so its counts and
        names come from here and here reads the real objects.
        """
        return describe()

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # last: a mount at "/" catches every path the routes above did not claim
    app.mount("/", StaticFiles(directory=WEB), name="web")

    return app


def _scored_route(
    request: Request,
    runner: Callable[[], Awaitable[Scored]],
    surface_id: str,
) -> StreamingResponse:
    """Run a scored demo and deliver its whole surface, plus the numbers behind it.

    These two do not stream: RLM is a code-and-sub-LLM loop and Flex is sync, so there
    is no token stream to place components from. The verdict goes out as a
    STATE_SNAPSHOT so the claim on screen ("RLM reported the median exactly") is
    checkable against the same values a test asserts on.
    """
    encoder = EventEncoder(accept=request.headers.get("accept", ""))

    async def events() -> AsyncIterator[str]:
        thread_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())

        yield encoder.encode(
            RunStartedEvent(thread_id=thread_id, run_id=run_id, protocol_version="0.0.1")
        )

        try:
            scored = await runner()
            surface_event = surface_to_agui(
                blocks_to_surface(
                    SimpleNamespace(blocks=scored.blocks, severity="", source=""),
                    surface_id=surface_id,
                ),
                predictor=surface_id,
                provenance={},
            )
            Surface.from_event_value(surface_event.value)
        except Exception as error:
            yield encoder.encode(
                RunErrorEvent(message=str(error), code=type(error).__name__)
            )

            return

        yield encoder.encode(StateSnapshotEvent(snapshot=scored.verdict))
        yield encoder.encode(surface_event)
        yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

    return StreamingResponse(events(), media_type=encoder.get_content_type())


def _require_result(scored: Scored | None) -> Scored:
    """A stream that ends without a result is a bug, not an empty run."""
    if scored is None:
        raise RuntimeError("the optimizer produced no result")

    return scored


def _progress_line(payload: dict[str, Any]) -> str:
    """One readable line per optimizer step; the client renders pre-wrap."""
    if payload.get("phase") == "baseline":
        return f"baseline valset score {payload.get('score', 0.0):.2f}\n"

    return f"evaluated {payload.get('done')} of {payload.get('budget')}\n"


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Serve the console on granian. Run it as ``python -m dspy_bedrock``.

    The target is named rather than passed as an object because granian spawns its
    workers, so the app is built in the worker by ``asgi.app``.
    """
    if not _is_loopback(host):
        raise ValueError(
            f"refusing to bind {host!r}: this endpoint has no authentication, so it "
            f"stays on loopback. Use an SSH local port-forward to reach it remotely."
        )

    from granian import Granian
    from granian.constants import Interfaces

    print(f"console on http://{host}:{port}")
    Granian(
        "dspy_bedrock.asgi:app",
        address=host,
        port=port,
        interface=Interfaces.ASGI,
        factory=True,
        workers=1,
    ).serve()
