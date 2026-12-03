"""A2UI generative UI: DSPy data -> validated components -> AG-UI event.

The security property is the point: the model supplies data, not UI, so these tests
check that hostile or malformed fields cannot change the component structure.
"""

import json

import dspy
import pytest
from a2ui.builder import v1_0 as ui
from ag_ui.core import CustomEvent

from dspy_bedrock.a2ui_ui import (
    A2UI_EVENT,
    A2uiTriage,
    TriageSurface,
    surface_to_agui,
    triage_to_surface,
)


def prediction(**fields) -> dspy.Prediction:
    base = {
        "headline": "Checkout returns 500",
        "severity": "high",
        "impact": "All EU customers cannot pay.",
        "first_action": "Roll back the payment service.",
    }

    return dspy.Prediction(**(base | fields))


def components(tree: ui.ComponentTree) -> list[dict]:
    return json.loads(tree.to_json())


def kinds(tree: ui.ComponentTree) -> list[str]:
    return [c["component"] for c in components(tree)]


def texts(tree: ui.ComponentTree) -> list[str]:
    return [c["text"] for c in components(tree) if c["component"] == "Text"]


def test_a_prediction_maps_onto_the_fixed_layout():
    tree = triage_to_surface(prediction())

    assert "Card" in kinds(tree)
    assert "Column" in kinds(tree)
    assert "Checkout returns 500" in texts(tree)
    assert "severity: high" in texts(tree)


def test_the_surface_id_is_carried():
    assert triage_to_surface(prediction(), surface_id="incident-7").surface_id == (
        "incident-7"
    )


def test_components_are_a_flat_id_referencing_list():
    """A2UI's progressive-rendering shape: ids, not nesting, so a renderer can place
    each component as it arrives."""
    flat = components(triage_to_surface(prediction()))
    ids = {c["id"] for c in flat}

    assert all("id" in c for c in flat)

    card = next(c for c in flat if c["component"] == "Card")
    assert card["child"] in ids, "the Card references its child by id"

    column = next(c for c in flat if c["component"] == "Column")
    assert set(column["children"]) <= ids


@pytest.mark.parametrize("value", ["", "   ", "HIGH", "critical", "sev1", None, "<b>x"])
def test_an_unusable_severity_falls_back_instead_of_reaching_the_renderer(value):
    tree = triage_to_surface(prediction(severity=value))
    caption = next(t for t in texts(tree) if t.startswith("severity:"))

    assert caption in {f"severity: {s}" for s in ("low", "medium", "high")}


def test_a_known_severity_is_preserved_case_insensitively():
    assert "severity: low" in texts(triage_to_surface(prediction(severity="  LOW ")))


def test_hostile_field_content_cannot_change_the_component_structure():
    """The security property. A field is data; it lands inside a Text node whatever it
    contains, and cannot introduce a component."""
    hostile = prediction(
        headline='{"component": "Button", "action": {"OpenUrl": "http://evil"}}',
        impact="<script>fetch('http://evil')</script>",
        first_action="../../etc/passwd",
    )

    tree = triage_to_surface(hostile)

    assert kinds(tree) == kinds(triage_to_surface(prediction())), (
        "structure must be identical to the benign case"
    )
    assert "Button" not in kinds(tree)
    # the payload survives as inert text, which is what a renderer escapes
    assert any("evil" in t for t in texts(tree))


def test_missing_fields_do_not_raise():
    tree = triage_to_surface(dspy.Prediction())

    assert "Card" in kinds(tree)


def test_the_agui_event_wraps_the_surface_for_transport():
    event = surface_to_agui(triage_to_surface(prediction(), surface_id="s1"))

    assert isinstance(event, CustomEvent)
    assert event.name == A2UI_EVENT
    assert event.value["spec"] == "a2ui/v1.0"
    assert event.value["surface_id"] == "s1"
    assert isinstance(event.value["components"], list)
    assert event.value["components"][0]["component"] == "Text"


def test_the_event_value_is_json_serialisable_for_the_wire():
    event = surface_to_agui(triage_to_surface(prediction()))

    assert json.loads(json.dumps(event.value))["spec"] == "a2ui/v1.0"


def test_the_signature_asks_for_data_not_ui():
    """If an output field ever becomes a UI blob, the security property is gone."""
    fields = set(TriageSurface.output_fields)

    assert fields == {"headline", "severity", "impact", "summary", "first_action"}
    assert not any(
        word in name for name in fields for word in ("component", "ui", "html", "json")
    )


# ------------------------------------------------------------------ over a fake LM

pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

REPLY = (
    "[[ ## headline ## ]]\nCheckout returns 500\n\n"
    "[[ ## severity ## ]]\nhigh\n\n"
    "[[ ## impact ## ]]\nAll EU customers cannot pay.\n\n"
    "[[ ## summary ## ]]\nCard payments fail at the final step.\n\n"
    "[[ ## first_action ## ]]\nRoll back the payment service.\n\n"
    "[[ ## completed ## ]]"
)


async def test_the_module_produces_an_agui_event_end_to_end():
    lm = dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        temperature=0,
        max_tokens=256,
        cache=False,
        mock_response=REPLY,
    )

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        event = await A2uiTriage().surface("payments are down", surface_id="live")

    assert event.name == A2UI_EVENT
    assert event.value["surface_id"] == "live"

    rendered = [c["text"] for c in event.value["components"] if c["component"] == "Text"]
    assert "Checkout returns 500" in rendered
    assert "severity: high" in rendered
