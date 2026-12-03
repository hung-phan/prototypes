"""The server side of the console: the /a2ui run, and the page itself being served.

No sockets and no AWS: everything runs over an ASGI transport. The A2UI-to-DOM mapping
lives in web/app.js and is exercised by driving a real browser, not from here.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import dspy
import httpx
import pytest

from dspy_bedrock.a2ui_render import Node, Surface, SurfaceError
from dspy_bedrock.compose import Act, Actions, Gauge, Heading
from dspy_bedrock.server import build_app

pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

TRIAGE_REPLY = "\n".join(
    [
        "[[ ## headline ## ]]",
        "Checkout returns 500",
        "",
        "[[ ## severity ## ]]",
        "high",
        "",
        "[[ ## impact ## ]]",
        "EU customers cannot pay.",
        "",
        "[[ ## summary ## ]]",
        "Card payments fail at the final step. It began twenty minutes ago.",
        "",
        "[[ ## first_action ## ]]",
        "Roll back the payment service.",
        "",
        "[[ ## completed ## ]]",
    ]
)


def fake_lm() -> dspy.LM:
    return dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        temperature=0,
        max_tokens=256,
        cache=False,
        mock_response=TRIAGE_REPLY,
    )


async def run_events(path: str = "/a2ui", app=None) -> list[dict]:
    """POST a run and collect the decoded SSE payloads."""
    transport = httpx.ASGITransport(app if app is not None else build_app())
    body = {
        "threadId": "t1",
        "runId": "r1",
        "messages": [{"id": "m1", "role": "user", "content": "checkout is broken"}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        with dspy.context(
            lm=fake_lm(), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
        ):
            response = await client.post(
                path, json=body, headers={"accept": "text/event-stream"}
            )

    events = []

    for line in response.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line.removeprefix("data: ")))

    return events


async def test_the_a2ui_route_brackets_a_complete_run():
    types = [event["type"] for event in await run_events()]

    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types


async def test_the_surface_arrives_before_the_run_finishes():
    """A client that tears down on RUN_FINISHED must already have the surface, so the
    splice order is part of the contract rather than a detail."""
    types = [event["type"] for event in await run_events()]
    customs = [index for index, kind in enumerate(types) if kind == "CUSTOM"]

    assert customs, "no CUSTOM event carried a surface"
    assert customs[-1] < types.index("RUN_FINISHED")


async def test_the_surface_is_a_renderable_a2ui_payload():
    events = await run_events()
    surfaces = [
        event
        for event in events
        if event["type"] == "CUSTOM" and event.get("name") == "a2ui.surface"
    ]

    assert len(surfaces) == 1

    surface = Surface.from_event_value(surfaces[0]["value"])

    assert surface.surface_id == "incident-live"
    assert surface.unsupported == ()
    assert surface.root.component == "Card"


async def test_the_surface_is_built_from_the_snapshot_not_a_second_model_call():
    events = await run_events()
    snapshot = next(e for e in events if e["type"] == "STATE_SNAPSHOT")["snapshot"]
    surface = Surface.from_event_value(
        next(e for e in events if e["type"] == "CUSTOM")["value"]
    )
    texts = [node.text for node in _walk(surface.root)]

    assert snapshot["headline"] == "Checkout returns 500"
    assert "Checkout returns 500" in texts


def _walk(node: Node) -> list[Node]:
    return [node, *(found for child in node.children for found in _walk(child))]


async def test_the_long_field_is_streamed_as_tokens():
    """summary is the field the UI shows arriving progressively; if it stops being
    streamed the token pane silently goes empty."""
    events = await run_events()
    deltas = "".join(
        event["delta"] for event in events if event["type"] == "TEXT_MESSAGE_CONTENT"
    )

    assert "twenty minutes ago" in deltas


async def test_the_console_page_is_served_at_the_root():
    transport = httpx.ASGITransport(build_app())

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        page = await c.get("/")
        css = await c.get("/app.css")
        js = await c.get("/app.js")

    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert "AG-UI events" in page.text
    assert css.status_code == 200
    assert js.status_code == 200


async def test_the_self_hosted_font_is_served_so_the_page_needs_no_cdn():
    transport = httpx.ASGITransport(build_app())

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        font = await c.get("/fonts/archivo-latin.woff2")

    assert font.status_code == 200
    assert len(font.content) > 1000


async def test_healthz_survives_the_static_mount_at_the_root():
    """A mount at "/" swallows every path declared after it, so route order matters."""
    transport = httpx.ASGITransport(build_app())

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        health = await c.get("/healthz")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}


async def test_the_page_references_no_remote_origin():
    """It is a loopback tool; a runtime CDN fetch would make it need the network."""
    page = (Path(__file__).parent.parent / "src/dspy_bedrock/web/index.html").read_text()
    css = (Path(__file__).parent.parent / "src/dspy_bedrock/web/app.css").read_text()

    for source in (page, css):
        assert "http://" not in source.replace("http://www.w3.org", "")
        assert "https://" not in source


async def test_two_runs_in_one_process_both_stream_tokens():
    """A streamified module is single use: its StreamListener keeps per-run state, so a
    reused one yields zero deltas on every run after the first whatever the prompt. The
    route builds one per request, and this is the regression guard."""
    app = build_app()

    counts = []

    for _ in range(2):
        events = await run_events(app=app)
        counts.append(sum(1 for e in events if e["type"] == "TEXT_MESSAGE_CONTENT"))

    assert counts[0] > 0
    assert counts[1] > 0, f"the second run streamed nothing: {counts}"


async def test_an_unrenderable_surface_becomes_a_run_error_not_a_bad_payload(monkeypatch):
    """The server validates with the same resolver the client uses, so a surface the
    closed renderer could not draw never reaches the wire."""
    from dspy_bedrock import server

    def refuse(_value):
        raise SurfaceError("synthetic")

    monkeypatch.setattr(server.Surface, "from_event_value", staticmethod(refuse))

    events = await run_events()
    errors = [e for e in events if e["type"] == "RUN_ERROR"]

    assert errors
    assert "unrenderable surface" in errors[0]["message"]
    assert not [e for e in events if e["type"] == "CUSTOM"]


async def test_the_langgraph_route_answers_then_critiques():
    """The graph demo's own route. Its events are node milestones rather than tokens,
    which is the comparison the console puts beside the streamed routes."""
    from dspy_bedrock.graph import build_graph

    class Drafted(dspy.Module):
        async def aforward(self, question: str, **kwargs) -> dspy.Prediction:
            return dspy.Prediction(answer=f"pool because: {question}")

    class Judged(dspy.Module):
        async def aforward(self, question: str, answer: str) -> dspy.Prediction:
            return dspy.Prediction(verdict="adequate")

    app = build_app(graph=build_graph(draft=Drafted(), critique=Judged()))
    events = await run_events("/graph", app=app)
    types = [event["type"] for event in events]
    fields = [
        event["metadata"]["field"]
        for event in events
        if event["type"] == "TEXT_MESSAGE_START"
    ]

    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types
    assert fields == ["answer", "verdict"]


async def test_a_failing_graph_is_reported_as_run_error_not_raised():
    """A UI that loses the connection learns nothing; the run has to terminate itself."""

    class Broken:
        async def ainvoke(self, _state):
            raise RuntimeError("the graph fell over")

    events = await run_events("/graph", app=build_app(graph=Broken()))
    errors = [e for e in events if e["type"] == "RUN_ERROR"]

    assert errors
    assert errors[0]["message"] == "the graph fell over"
    assert events[-1]["type"] == "RUN_ERROR", "nothing should follow the error"


# ---------------------------------------------------- the composed and static routes


class StubComposer(dspy.Module):
    """Stands in for the real Composer so the route can be driven without Bedrock.

    The route is injectable for this reason, the same way ``module`` and ``graph`` are:
    the composed signature's output type is a block union, which a text ``mock_response``
    cannot satisfy.
    """

    def __init__(self, prediction=None, error: Exception | None = None) -> None:
        super().__init__()
        self._prediction = prediction
        self._error = error

    async def acall(self, request: str, **kwargs):  # type: ignore[override]
        if self._error is not None:
            raise self._error

        return self._prediction


def composed_prediction():
    return dspy.Prediction(
        severity="critical",
        source="cloudwatch, deploy-log",
        recap="payment-gateway-eu 97% error rate; asked for a rollback",
        blocks=[
            Heading(text="EU card payments failing"),
            Gauge(label="error rate", value=97),
            Actions(acts=[Act(label="Roll back", function="rollback", primary=True)]),
        ],
    )


async def test_the_compose_route_carries_a_surface_the_model_chose():
    app = build_app(compose=StubComposer(composed_prediction()))
    events = await run_events("/compose", app=app)
    types = [event["type"] for event in events]

    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types

    surface = next(
        event
        for event in events
        if event["type"] == "CUSTOM" and event["name"] == "a2ui.surface"
    )
    drawn = {entry["component"] for entry in surface["value"]["components"]}

    assert {"Slider", "Button"} <= drawn
    assert Surface.from_event_value(surface["value"]).unsupported == ()


async def test_the_compose_snapshot_names_the_blocks_the_model_picked():
    """The snapshot is the audit trail: which blocks, not just the rendered result."""
    app = build_app(compose=StubComposer(composed_prediction()))
    events = await run_events("/compose", app=app)
    snapshot = next(
        event["snapshot"] for event in events if event["type"] == "STATE_SNAPSHOT"
    )

    assert snapshot["blocks"] == ["heading", "gauge", "actions"]
    assert snapshot["severity"] == "critical"


async def test_a_failing_compose_run_reports_run_error_rather_than_hanging():
    app = build_app(compose=StubComposer(error=RuntimeError("bedrock said no")))
    events = await run_events("/compose", app=app)
    failures = [event for event in events if event["type"] == "RUN_ERROR"]

    assert failures and failures[0]["code"] == "RuntimeError"
    assert "bedrock said no" in failures[0]["message"]


async def test_an_unrenderable_composed_surface_is_refused_before_the_wire():
    """``Surface.from_event_value`` is the last gate: a surface the closed renderer
    cannot resolve must never reach the browser as a half-drawn card."""
    broken = dspy.Prediction(severity="low", source="x", blocks="not a block list")
    app = build_app(compose=StubComposer(broken))
    events = await run_events("/compose", app=app)

    assert [event["type"] for event in events][-1] != "RUN_FINISHED"
    assert any(event["type"] == "RUN_ERROR" for event in events)


async def test_the_gallery_route_needs_no_model_and_refuses_nothing():
    events = await run_events("/gallery")
    surface = next(
        event
        for event in events
        if event["type"] == "CUSTOM" and event["name"] == "a2ui.surface"
    )
    snapshot = next(
        event["snapshot"] for event in events if event["type"] == "STATE_SNAPSHOT"
    )

    assert snapshot["unsupported"] == []
    assert snapshot["components"] == len(surface["value"]["components"])
    assert Surface.from_event_value(surface["value"]).unsupported == ()


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/sample/metric.png", "image/png"),
        ("/sample/metric.webm", "video/webm"),
        ("/sample/note.wav", "audio/"),
    ],
)
async def test_the_gallery_sample_media_is_served_from_this_origin(path, kind):
    """The gallery references these by path. A missing one renders as a withheld
    caption, which looks deliberate - so it has to fail here instead."""
    transport = httpx.ASGITransport(build_app())

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=10
    ) as client:
        response = await client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(kind)
    assert len(response.content) > 1000


def test_every_media_url_the_gallery_names_is_a_file_that_exists():
    from dspy_bedrock.compose import gallery_surface
    from dspy_bedrock.server import WEB

    referenced = {
        entry[key]
        for entry in json.loads(gallery_surface().to_json())
        for key in ("url", "posterUrl")
        if isinstance(entry.get(key), str) and entry[key].startswith("/")
    }

    assert referenced
    missing = [ref for ref in referenced if not (WEB / ref.lstrip("/")).is_file()]

    assert missing == [], f"gallery references files that are not shipped: {missing}"


# ------------------------------------------------------- multi-turn memory


def thread_body(*messages: tuple[str, str]) -> dict:
    """A run whose message list is a whole conversation, as AG-UI sends it."""
    return {
        "threadId": "t1",
        "runId": "r2",
        "messages": [
            {"id": f"m{i}", "role": role, "content": content}
            for i, (role, content) in enumerate(messages)
        ],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }


def test_history_pairs_earlier_turns_and_excludes_the_current_question():
    """The last user message is the question field, so a history containing it too
    would ask the model the same thing twice."""
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from, _question_from

    run_input = RunAgentInput.model_validate(
        thread_body(
            ("user", "why is a pool better?"),
            ("assistant", "it amortises connection setup"),
            ("user", "and for serverless?"),
        )
    )
    history = _history_from(run_input, asks="question", answers="answer")

    assert history.messages == [
        {"question": "why is a pool better?", "answer": "it amortises connection setup"}
    ]
    assert _question_from(run_input) == "and for serverless?"


def test_a_first_turn_has_an_empty_history_rather_than_a_missing_one():
    """dspy.History is a required input, so turn one needs an empty one, not None."""
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from

    run_input = RunAgentInput.model_validate(thread_body(("user", "first question")))

    assert _history_from(run_input, asks="question", answers="answer").messages == []


def test_an_unanswered_user_message_does_not_become_a_turn():
    """A run that errored leaves a user message with no assistant reply; pairing it with
    the next reply would attribute an answer to the wrong question."""
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from

    run_input = RunAgentInput.model_validate(
        thread_body(
            ("user", "dropped question"),
            ("user", "real question"),
            ("assistant", "real answer"),
            ("user", "now"),
        )
    )
    history = _history_from(run_input, asks="question", answers="answer")

    assert history.messages == [{"question": "real question", "answer": "real answer"}]


def test_multimodal_content_contributes_its_text_to_history():
    """AG-UI content may be a list of parts rather than a string."""
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from

    body = thread_body(("user", "x"), ("assistant", "y"), ("user", "now"))
    body["messages"][0]["content"] = [
        {"type": "text", "text": "look at"},
        {"type": "image", "source": {"type": "url", "value": "/sample/metric.png"}},
        {"type": "text", "text": "this graph"},
    ]
    history = _history_from(
        RunAgentInput.model_validate(body), asks="question", answers="answer"
    )

    assert history.messages == [{"question": "look at this graph", "answer": "y"}]


async def test_the_streaming_route_sees_the_earlier_turn():
    """The reported defect: a follow-up was answered as if the thread were empty."""
    seen: list[dspy.History] = []

    class Remembering(dspy.Module):
        async def aforward(
            self, question: str, history: dspy.History | None = None
        ) -> dspy.Prediction:
            seen.append(history or dspy.History(messages=[]))

            return dspy.Prediction(answer="noted")

    transport = httpx.ASGITransport(build_app(module=Remembering()))

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        with dspy.context(
            lm=fake_lm(), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
        ):
            await client.post(
                "/",
                json=thread_body(
                    ("user", "why a pool?"),
                    ("assistant", "setup cost"),
                    ("user", "and serverless?"),
                ),
                headers={"accept": "text/event-stream"},
            )

    assert seen, "the route never called the module"
    assert seen[0].messages == [{"question": "why a pool?", "answer": "setup cost"}]


async def test_the_graph_route_threads_history_into_its_draft_node():
    from dspy_bedrock.graph import build_graph

    seen: list[dspy.History] = []

    class Drafted(dspy.Module):
        async def aforward(
            self, question: str, history: dspy.History | None = None
        ) -> dspy.Prediction:
            seen.append(history or dspy.History(messages=[]))

            return dspy.Prediction(answer="pooled")

    class Judged(dspy.Module):
        async def aforward(self, question: str, answer: str) -> dspy.Prediction:
            return dspy.Prediction(verdict="fine")

    app = build_app(graph=build_graph(draft=Drafted(), critique=Judged()))
    transport = httpx.ASGITransport(app)

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        await client.post(
            "/graph",
            json=thread_body(
                ("user", "why a pool?"),
                ("assistant", "setup cost"),
                ("user", "and serverless?"),
            ),
            headers={"accept": "text/event-stream"},
        )

    assert seen[0].messages == [{"question": "why a pool?", "answer": "setup cost"}]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (SimpleNamespace(content="  spaced  "), "spaced"),
        (SimpleNamespace(content=[{"type": "text", "text": "a"}]), "a"),
        # neither a string nor a list: a part shape we were not built for
        (SimpleNamespace(content=None), ""),
        (SimpleNamespace(content=42), ""),
        (SimpleNamespace(), ""),
        # a list whose parts carry no text at all
        (SimpleNamespace(content=[{"type": "image"}, SimpleNamespace(text=None)]), ""),
    ],
)
def test_text_of_keeps_text_and_ignores_everything_else(message, expected):
    from dspy_bedrock.server import _text_of

    assert _text_of(message) == expected


def test_an_assistant_message_with_no_question_before_it_is_not_a_turn():
    """Otherwise the first reply would be paired with whatever question came next."""
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from

    run_input = RunAgentInput.model_validate(
        thread_body(
            ("assistant", "unprompted greeting"),
            ("user", "real question"),
            ("assistant", "real answer"),
            ("user", "now"),
        )
    )
    history = _history_from(run_input, asks="question", answers="answer")

    assert history.messages == [{"question": "real question", "answer": "real answer"}]


def test_a_blank_message_is_skipped_rather_than_becoming_an_empty_turn():
    from ag_ui.core import RunAgentInput

    from dspy_bedrock.server import _history_from

    run_input = RunAgentInput.model_validate(
        thread_body(
            ("user", "   "),
            ("assistant", "answer with no question"),
            ("user", "q"),
            ("assistant", "a"),
            ("user", "now"),
        )
    )
    history = _history_from(run_input, asks="question", answers="answer")

    assert history.messages == [{"question": "q", "answer": "a"}]
