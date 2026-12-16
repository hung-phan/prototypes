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

from dspy_bedrock.a2ui_render import Node, Surface, SurfaceError, resolve, walk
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
    """The graph demo's own route. Its tokens ride the graph's custom channel, so the
    comparison beside the streamed routes is the carrier, not the granularity."""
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
        """Fails after a delta is already out, which is what a node blowing up mid-run
        looks like - the half-open message still has to be closed."""

        async def astream(self, _state, stream_mode=None):
            yield "custom", {"field": "answer", "delta": "partial"}

            raise RuntimeError("the graph fell over")

    events = await run_events("/graph", app=build_app(graph=Broken()))
    types = [event["type"] for event in events]
    errors = [e for e in events if e["type"] == "RUN_ERROR"]

    assert errors
    assert errors[0]["message"] == "the graph fell over"
    assert types[-1] == "RUN_ERROR", "nothing should follow the error"
    assert types[-2] == "TEXT_MESSAGE_END", "the open message was left dangling"


# ---------------------------------------------------- the composed and static routes


COMPOSED_BLOCKS = [
    {"kind": "heading", "text": "EU card payments failing"},
    {"kind": "gauge", "label": "error rate", "value": 97},
    {"kind": "actions", "acts": [{"label": "Roll back", "function": "rollback"}]},
]

COMPOSED_REPLY = "\n".join(
    [
        "[[ ## severity ## ]]",
        "critical",
        "",
        "[[ ## source ## ]]",
        "cloudwatch, deploy-log",
        "",
        "[[ ## recap ## ]]",
        "payment-gateway-eu at 97% error rate; asked for a rollback",
        "",
        "[[ ## blocks ## ]]",
        json.dumps(COMPOSED_BLOCKS),
        "",
        "[[ ## completed ## ]]",
    ]
)


def compose_lm_stub(reply: str = COMPOSED_REPLY) -> dspy.LM:
    return dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        max_tokens=2048,
        cache=False,
        mock_response=reply,
    )


async def compose_events(reply: str = COMPOSED_REPLY) -> list[dict]:
    """Drive the real Composer through the real streaming path, on a mock LM.

    ``compose=Composer()`` is injected so the route keeps the ambient LM: the point is
    to exercise `runner.astream` and `stream_fragments` for real, not to stub them out.
    """
    from dspy_bedrock.compose import Composer

    transport = httpx.ASGITransport(build_app(compose=Composer()))

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        with dspy.context(
            lm=compose_lm_stub(reply),
            adapter=dspy.ChatAdapter(use_json_adapter_fallback=False),
        ):
            response = await client.post(
                "/compose",
                json=thread_body(("user", "checkout is broken")),
                headers={"accept": "text/event-stream"},
            )

    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def customs(events: list[dict], suffix: str) -> list[dict]:
    return [
        event["value"]
        for event in events
        if event["type"] == "CUSTOM" and event["name"] == f"a2ui.surface.{suffix}"
    ]


async def test_the_compose_route_sends_one_fragment_per_block():
    """The progressive contract: a block is its own component list with its own root,
    so a client can place it before the rest of the surface exists."""
    events = await compose_events()
    blocks = customs(events, "block")

    assert [block["kind"] for block in blocks] == ["heading", "gauge", "actions"]
    assert [block["index"] for block in blocks] == [0, 1, 2]
    assert [block["root"] for block in blocks] == ["b0", "b1", "b2"]

    drawn = {entry["component"] for block in blocks for entry in block["components"]}

    assert {"Text", "Slider", "Button"} <= drawn


async def test_each_fragment_resolves_on_its_own_from_its_own_root():
    """If a fragment needed its siblings it could not be drawn on arrival, which is the
    whole point of the flat list."""
    for block in customs(await compose_events(), "block"):
        tree = resolve(block["components"], root_id=block["root"])

        assert tree.component
        assert all(node.supported for node in walk(tree))


async def test_fragment_ids_never_collide_across_blocks():
    """Every fragment is built as its own tree, and the builder always names the root
    `root`, so without re-prefixing block 2 would overwrite block 1's nodes."""
    blocks = customs(await compose_events(), "block")
    ids = [entry["id"] for block in blocks for entry in block["components"]]

    assert len(ids) == len(set(ids)), f"duplicate ids: {ids}"


async def test_the_run_opens_with_a_header_and_closes_with_a_count():
    events = await compose_events()
    types = [event["type"] for event in events]
    opened = customs(events, "open")
    closed = customs(events, "close")

    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types
    assert opened[0]["header"] == "critical · cloudwatch, deploy-log"
    assert closed[0] == {"spec": "a2ui/v1.0", "blocks": 3, "refused": []}


async def test_the_open_event_precedes_every_block_and_close_follows_them():
    """A client builds its shell on open and appends on each block, so the order is
    part of the contract rather than an accident of the loop."""
    names = [
        event["name"] for event in await compose_events() if event["type"] == "CUSTOM"
    ]

    assert names[0] == "a2ui.surface.open"
    assert names[-1] == "a2ui.surface.close"
    assert names.count("a2ui.surface.open") == 1


async def test_the_snapshot_still_carries_the_whole_result():
    """Tokens are for drawing; the snapshot is so a client never has to rebuild the
    result by concatenating them."""
    snapshot = next(
        event["snapshot"]
        for event in await compose_events()
        if event["type"] == "STATE_SNAPSHOT"
    )

    assert snapshot["blocks"] == ["heading", "gauge", "actions"]
    assert snapshot["severity"] == "critical"
    assert snapshot["rendered"] == 3
    assert "rollback" in snapshot["recap"]


async def test_a_malformed_block_is_skipped_and_counted_not_fatal():
    """One bad block must not cost the rest of the surface."""
    reply = COMPOSED_REPLY.replace(
        json.dumps(COMPOSED_BLOCKS),
        json.dumps(
            [
                COMPOSED_BLOCKS[0],
                {"kind": "gauge"},
                {"kind": "nonsense", "text": "x"},
                COMPOSED_BLOCKS[2],
            ]
        ),
    )
    events = await compose_events(reply)
    blocks = customs(events, "block")
    closed = customs(events, "close")[0]

    assert [block["kind"] for block in blocks] == ["heading", "actions"]
    assert len(closed["refused"]) == 2
    # DSPy's final parse needs EVERY block valid to build the Prediction, so there is no
    # snapshot here - but the two good blocks were already drawn, so the run closes with
    # the reason rather than throwing the surface away
    assert "Failed to parse field blocks" in closed["incomplete"]
    assert not [event for event in events if event["type"] == "STATE_SNAPSHOT"]
    assert [event["type"] for event in events][-1] == "RUN_FINISHED"


async def test_a_failure_before_any_block_is_a_run_error_not_a_quiet_close():
    """The tolerance above is only earned by having drawn something. A stream that dies
    before the first block has produced nothing, so it must report as a failure."""
    reply = COMPOSED_REPLY.replace(json.dumps(COMPOSED_BLOCKS), '[{"kind": "nope"}]')
    events = await compose_events(reply)

    assert not customs(events, "block")
    assert [event["type"] for event in events][-1] == "RUN_ERROR"


async def test_a_run_that_produces_no_blocks_still_opens_and_closes():
    """Otherwise a client that builds its shell on open would never build one."""
    events = await compose_events(
        COMPOSED_REPLY.replace(json.dumps(COMPOSED_BLOCKS), "[]")
    )

    assert customs(events, "open")
    assert customs(events, "close")[0]["blocks"] == 0
    assert not customs(events, "block")


async def test_a_failing_compose_run_reports_run_error_rather_than_hanging():
    class Broken(dspy.Module):
        async def aforward(self, **kwargs) -> dspy.Prediction:
            raise RuntimeError("bedrock said no")

    transport = httpx.ASGITransport(build_app(compose=Broken()))

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        with dspy.context(lm=compose_lm_stub()):
            response = await client.post(
                "/compose",
                json=thread_body(("user", "x")),
                headers={"accept": "text/event-stream"},
            )

    events = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    failures = [event for event in events if event["type"] == "RUN_ERROR"]

    assert failures, events
    assert "bedrock said no" in failures[0]["message"]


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


# ------------------------------------------------- the RLM and Flex routes


def scored_stub(blocks, verdict):
    from dspy_bedrock.showcase import Scored

    async def runner():
        return Scored(blocks=blocks, verdict=verdict)

    return runner


def failing_stub(error: Exception):
    async def runner():
        raise error

    return runner


async def scored_events(path: str, **kwargs) -> list[dict]:
    transport = httpx.ASGITransport(build_app(**kwargs))

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30
    ) as client:
        response = await client.post(
            path,
            json=thread_body(("user", "go")),
            headers={"accept": "text/event-stream"},
        )

    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


@pytest.mark.parametrize(("path", "key"), [("/rlm", "rlm"), ("/flex", "flex")])
async def test_a_scored_route_delivers_one_surface_and_the_numbers_behind_it(path, key):
    """The claim on screen has to be checkable against the same values a test sees, so
    the verdict travels as a snapshot rather than only as rendered text."""
    from dspy_bedrock.compose import Fact, Facts, Heading

    blocks = [Heading(text="a demo"), Facts(rows=[Fact(label="k", value="v")])]
    events = await scored_events(path, **{key: scored_stub(blocks, {"agreed": 3})})
    types = [event["type"] for event in events]

    assert types == ["RUN_STARTED", "STATE_SNAPSHOT", "CUSTOM", "RUN_FINISHED"]

    snapshot = next(e["snapshot"] for e in events if e["type"] == "STATE_SNAPSHOT")
    surface = next(e["value"] for e in events if e["type"] == "CUSTOM")

    assert snapshot == {"agreed": 3}
    assert Surface.from_event_value(surface).unsupported == ()
    assert any(entry.get("text") == "a demo" for entry in surface["components"])


@pytest.mark.parametrize(("path", "key"), [("/rlm", "rlm"), ("/flex", "flex")])
async def test_a_scored_route_reports_a_failure_rather_than_a_blank_surface(path, key):
    """RLM runs code in a sandbox and Flex needs one too, so "it did not run here" is a
    normal outcome and has to arrive as an error, not an empty card."""
    events = await scored_events(
        path, **{key: failing_stub(RuntimeError("no interpreter available"))}
    )
    failures = [event for event in events if event["type"] == "RUN_ERROR"]

    assert failures, events
    assert failures[0]["code"] == "RuntimeError"
    assert "no interpreter" in failures[0]["message"]
    assert [event["type"] for event in events][-1] != "RUN_FINISHED"


async def test_a_scored_route_refuses_a_surface_the_renderer_could_not_resolve():
    """Surface.from_event_value is the last gate before the wire on this route too."""
    events = await scored_events("/flex", flex=scored_stub([], {"agreed": 0}))
    surface = next(e["value"] for e in events if e["type"] == "CUSTOM")
    texts = [e.get("text") for e in surface["components"] if e["component"] == "Text"]

    # an empty block list is representable: it draws the "no blocks" note, not a crash
    assert any("no blocks" in (t or "") for t in texts)


async def test_the_langgraph_route_streams_many_deltas_per_field():
    """The stubbed route test only ever sends one delta per field, which would pass
    just as well if the route had stayed on ainvoke."""
    from tests.test_graph import built_graph

    events = await run_events("/graph", app=build_app(graph=built_graph()))
    per_field: dict[str, int] = {}
    owner = {
        event["messageId"]: event["metadata"]["field"]
        for event in events
        if event["type"] == "TEXT_MESSAGE_START"
    }

    for event in events:
        if event["type"] == "TEXT_MESSAGE_CONTENT":
            field = owner[event["messageId"]]
            per_field[field] = per_field.get(field, 0) + 1

    assert sorted(per_field) == ["answer", "verdict"]
    assert min(per_field.values()) > 1, f"a field arrived whole: {per_field}"
    assert [e["type"] for e in events][-1] == "RUN_FINISHED"


async def test_a_custom_event_with_no_delta_opens_the_message_but_sends_nothing():
    """A node may announce a field before it has text; that must not emit an empty
    content event."""

    class Announcing:
        async def astream(self, _state, stream_mode=None):
            yield "custom", {"field": "answer"}
            yield "custom", {"field": "answer", "delta": "then text"}
            yield "values", {"answer": "then text"}

    events = await run_events("/graph", app=build_app(graph=Announcing()))
    types = [event["type"] for event in events]

    assert types.count("TEXT_MESSAGE_START") == 1
    assert types.count("TEXT_MESSAGE_CONTENT") == 1, "the empty delta must be skipped"
    assert types[-1] == "RUN_FINISHED"


# ------------------------------------------------------------------- the training route


async def test_the_training_route_streams_progress_then_draws_the_result():
    """The optimizer spends minutes, so progress has to arrive while it runs rather
    than as one block at the end."""
    from dspy_bedrock.compose import Heading
    from dspy_bedrock.showcase import Scored

    async def steps():
        yield ("progress", {"phase": "baseline", "done": 0, "budget": 2, "score": 0.25})
        yield ("progress", {"phase": "evaluating", "done": 1, "budget": 2})
        yield ("progress", {"phase": "evaluating", "done": 2, "budget": 2})
        yield (
            "result",
            Scored(
                blocks=[Heading(text="One optimizer run")],
                verdict={"before": 0.25, "after": 0.5, "budget": 2, "instruction": "x"},
            ),
        )

    events = await run_events("/train", app=build_app(train=steps))
    types = [event["type"] for event in events]
    deltas = [e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT"]
    snapshots = [e["snapshot"] for e in events if e["type"] == "STATE_SNAPSHOT"]

    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types
    assert len(deltas) == 3, f"progress did not stream: {deltas}"
    assert "baseline valset score 0.25" in deltas[0]
    assert "evaluated 2 of 2" in deltas[2]
    assert snapshots[0]["after"] == 0.5
    assert any(e["type"] == "CUSTOM" and e["name"] == "a2ui.surface" for e in events), (
        "the result surface never arrived"
    )


async def test_a_training_stream_that_yields_no_result_is_an_error_not_an_empty_run():
    async def steps():
        yield ("progress", {"phase": "evaluating", "done": 1, "budget": 1})

    events = await run_events("/train", app=build_app(train=steps))
    types = [event["type"] for event in events]

    assert types[-1] == "RUN_ERROR"
    assert types[-2] == "TEXT_MESSAGE_END", "the progress message was left open"


async def test_a_failing_optimizer_is_reported_as_run_error():
    async def steps():
        yield ("progress", {"phase": "baseline", "done": 0, "budget": 1, "score": 0.0})

        raise RuntimeError("the optimizer fell over")

    events = await run_events("/train", app=build_app(train=steps))
    errors = [e for e in events if e["type"] == "RUN_ERROR"]

    assert errors
    assert errors[0]["message"] == "the optimizer fell over"


def test_the_client_marks_a_run_that_never_finished_as_interrupted():
    """A fetch reader has no reconnect: a dropped stream just ends, and a truncated
    answer then reads as a whole one. Verified in a browser against scripted streams
    (cut off, failed request, HTTP 500); this guards the wiring against removal."""
    from pathlib import Path

    source = (Path(__file__).parent.parent / "src/dspy_bedrock/web/app.js").read_text()
    send = source[
        source.index("async function send(") : source.index("function interrupted(")
    ]

    assert 'event.type === "RUN_FINISHED" || event.type === "RUN_ERROR"' in send
    assert "if (!ended) interrupted(" in send, "a stream that just stops goes unmarked"
    assert "await request()" in send.split("try {", 1)[1], (
        "a failed request goes unmarked"
    )
