"""The UI's own pieces: the /a2ui route, the A2UI-to-Textual mapping, and the bind.

No sockets and no AWS: the route is driven over an ASGI transport and the widget
mapping is pure. The one test that does open a socket asserts it is on loopback, which
is the whole reason it is worth opening.
"""

import json

import dspy
import httpx
import pytest
from textual.containers import Horizontal, Vertical
from textual.widgets import Label, Rule

from dspy_bedrock.a2ui_ui import surface_to_agui, triage_to_surface
from dspy_bedrock.server import build_app
from dspy_bedrock.ui.a2ui_render import Node, Surface
from dspy_bedrock.ui.app import LOOPBACK, LoopbackServer, node_widgets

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


async def run_events(path: str = "/a2ui") -> list[dict]:
    """POST a run and collect the decoded SSE payloads."""
    transport = httpx.ASGITransport(build_app())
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


def text_node(text: str, variant: str = "body") -> Node:
    return Node(component="Text", id="t", text=text, variant=variant)


def test_a_text_node_becomes_one_label():
    widgets = node_widgets(text_node("hello"))

    assert len(widgets) == 1
    assert isinstance(widgets[0], Label)


def test_a_caption_gets_its_own_class_so_it_can_be_styled_apart():
    assert "a2ui-caption" in node_widgets(text_node("x", "caption"))[0].classes
    assert "a2ui-text" in node_widgets(text_node("x"))[0].classes


def test_a_divider_becomes_a_rule():
    assert isinstance(node_widgets(Node(component="Divider", id="d"))[0], Rule)


@pytest.mark.parametrize(
    ("component", "container"),
    [("Card", Vertical), ("Column", Vertical), ("Row", Horizontal)],
)
def test_containers_map_onto_textual_containers(component, container):
    node = Node(component=component, id="c", children=(text_node("a"), text_node("b")))

    widgets = node_widgets(node)

    assert len(widgets) == 1
    assert isinstance(widgets[0], container)


def test_an_unsupported_component_becomes_a_visible_label_not_behaviour():
    """The client half of A2UI's security model: a component the server invents can
    only ever become text here, never a widget with behaviour."""
    node = Node(component="Script", id="s", supported=False)

    widgets = node_widgets(node)

    assert len(widgets) == 1
    assert isinstance(widgets[0], Label)
    assert "a2ui-unsupported" in widgets[0].classes
    assert "Script" in str(widgets[0].content)


def test_a_real_surface_maps_end_to_end_without_unsupported_nodes():
    prediction = dspy.Prediction(
        headline="h", severity="high", impact="i", summary="s", first_action="a"
    )
    event = surface_to_agui(triage_to_surface(prediction))
    surface = Surface.from_event_value(event.value)

    widgets = node_widgets(surface.root)

    assert surface.unsupported == ()
    assert len(widgets) == 1


def test_the_demo_server_binds_loopback_on_a_kernel_chosen_port():
    """port 0 so two of these can run at once; loopback because the endpoint has no
    authentication."""
    server = LoopbackServer()

    try:
        host, port = server._socket.getsockname()[:2]

        assert host == LOOPBACK == "127.0.0.1"
        assert port > 0
        assert server.url("/a2ui") == f"http://127.0.0.1:{port}/a2ui"
    finally:
        server._socket.close()
