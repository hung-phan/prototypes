"""Resolving A2UI's flat, id-referencing component list into a renderable tree.

The fixtures come from `triage_to_surface`, so what is resolved here is the payload the
server actually emits rather than a hand-written approximation of it. Hand-built lists
appear only for the malformed cases a well-behaved server cannot produce.
"""

import json

import dspy
import pytest

from dspy_bedrock.a2ui_render import (
    RENDERABLE,
    Surface,
    SurfaceError,
    resolve,
    to_lines,
    walk,
)
from dspy_bedrock.a2ui_ui import surface_to_agui, triage_to_surface


def prediction(**fields) -> dspy.Prediction:
    base = {
        "headline": "Checkout returns 500",
        "severity": "high",
        "impact": "All EU customers cannot pay.",
        "first_action": "Roll back the payment service.",
    }

    return dspy.Prediction(**(base | fields))


def components(**fields) -> list[dict]:
    return json.loads(triage_to_surface(prediction(**fields)).to_json())


def event_value(**fields) -> dict:
    tree = triage_to_surface(prediction(**fields), surface_id="s1")

    return surface_to_agui(tree).value


def entry_for(flat: list[dict], component: str) -> dict:
    return next(c for c in flat if c["component"] == component)


def test_a_real_triage_surface_resolves_to_a_card_holding_a_column():
    flat = components()
    root = resolve(flat)

    assert (root.component, root.id) == ("Card", entry_for(flat, "Card")["id"])

    (column,) = root.children

    assert column.component == "Column"
    assert [child.id for child in column.children] == entry_for(flat, "Column")[
        "children"
    ], "the leaves keep the order the server sent them in"
    assert [child.component for child in column.children][:3] == [
        "Text",
        "Text",
        "Divider",
    ]
    assert column.children[0].text == "Checkout returns 500"
    assert column.children[1].variant == "caption"


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        ([{"component": "Text", "id": "leaf"}], "no component with id"),
        ([{"component": "Card", "id": "root", "child": "gone"}], "dangling child"),
        (
            [{"component": "Text", "id": "root"}, {"component": "Text", "id": "root"}],
            "duplicate component id",
        ),
        ([{"component": "Text"}], "without an id"),
        ([{"component": "Text", "id": 7}], "without an id"),
        ([{"component": "Text", "id": ""}], "without an id"),
    ],
)
def test_a_malformed_component_list_is_refused_rather_than_half_rendered(broken, message):
    with pytest.raises(SurfaceError, match=message):
        resolve(broken)


def test_a_reference_cycle_is_refused_instead_of_followed_forever():
    cycle = [
        {"component": "Card", "id": "root", "child": "loop"},
        {"component": "Card", "id": "loop", "child": "root"},
    ]

    with pytest.raises(SurfaceError, match="cycle through"):
        resolve(cycle)


def test_a_self_reference_is_a_cycle_too():
    with pytest.raises(SurfaceError, match="cycle through"):
        resolve([{"component": "Card", "id": "root", "child": "root"}])


@pytest.mark.parametrize(
    "container",
    [
        {"component": "Card", "id": "root", "child": "leaf"},
        {"component": "Column", "id": "root", "children": ["leaf"]},
    ],
)
def test_both_container_shapes_resolve(container):
    root = resolve([container, {"component": "Text", "id": "leaf", "text": "hi"}])

    assert [child.text for child in root.children] == ["hi"]


def test_a_container_with_neither_child_nor_children_is_a_leaf():
    assert resolve([{"component": "Column", "id": "root"}]).children == ()


def test_non_string_entries_in_a_children_list_are_skipped():
    root = resolve(
        [
            {
                "component": "Column",
                "id": "root",
                "children": ["leaf", None, 3, {"id": "leaf"}],
            },
            {"component": "Text", "id": "leaf"},
        ]
    )

    assert [child.id for child in root.children] == ["leaf"]


def test_a_non_list_children_value_falls_back_to_the_single_child_key():
    root = resolve(
        [
            {"component": "Card", "id": "root", "children": "leaf", "child": "leaf"},
            {"component": "Text", "id": "leaf"},
        ]
    )

    assert [child.id for child in root.children] == ["leaf"]


@pytest.mark.parametrize("component", sorted(RENDERABLE))
def test_every_renderable_component_resolves_as_supported(component):
    assert resolve([{"component": component, "id": "root"}]).supported


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"component": "Script", "id": "root"}, "Script"),
        ({"component": "WebView", "id": "root"}, "WebView"),
        ({"id": "root"}, "Unsupported"),
    ],
)
def test_a_component_outside_renderable_keeps_its_name_and_is_not_dropped(
    entry, expected
):
    root = resolve([entry])

    assert root.supported is False
    assert root.component == expected


def test_walk_returns_the_node_and_every_descendant():
    flat = components()
    nodes = walk(resolve(flat))

    assert [node.component for node in nodes][:2] == ["Card", "Column"]
    assert {node.id for node in nodes} == {c["id"] for c in flat}


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"component": "Text", "id": "root", "text": "hello"}, "hello"),
        (
            {"component": "Text", "id": "root", "text": "hello", "variant": "caption"},
            "[hello]",
        ),
        ({"component": "Divider", "id": "root"}, "-" * 36),
        ({"component": "Script", "id": "root"}, "<unsupported Script>"),
        (
            {
                "component": "Button",
                "id": "root",
                "action": {"functionCall": {"@call": "rollback"}},
            },
            "Button(rollback):",
        ),
        ({"component": "Icon", "id": "root", "name": "warning"}, "Icon[warning]:"),
        ({"component": "CheckBox", "id": "root", "label": "done"}, "CheckBox[done]:"),
        ({"component": "Card", "id": "root"}, "Card:"),
    ],
)
def test_to_lines_renders_each_node_kind(entry, expected):
    assert to_lines(resolve([entry])) == [expected]


def test_to_lines_indents_each_child_under_its_container():
    lines = to_lines(resolve(components()))

    assert lines[0] == "Card:"
    assert lines[1] == "  Column:"
    assert lines[2] == "    Checkout returns 500"
    assert lines[3] == "    [severity: high]"
    assert lines[4] == "    " + "-" * 36


def test_a_surface_is_built_from_the_real_agui_event_payload():
    surface = Surface.from_event_value(event_value())

    assert surface.surface_id == "s1"
    assert surface.root.component == "Card"
    assert surface.unsupported == ()


@pytest.mark.parametrize(
    "value",
    [{}, {"components": None}, {"components": {}}, {"components": "root"}],
)
def test_an_event_value_without_a_components_list_is_refused(value):
    with pytest.raises(SurfaceError, match="no components list"):
        Surface.from_event_value(value)


def test_unsupported_component_names_are_reported_not_silently_dropped():
    surface = Surface.from_event_value(
        {
            "components": [
                {"component": "Card", "id": "root", "child": "col"},
                {"component": "Column", "id": "col", "children": ["scr", "chart", "t"]},
                {"component": "Script", "id": "scr"},
                {"component": "Chart", "id": "chart"},
                {"component": "Text", "id": "t", "text": "fine"},
            ]
        }
    )

    assert surface.unsupported == ("Script", "Chart")
    assert surface.surface_id == ""
    assert to_lines(surface.root)[2:] == [
        "    <unsupported Script>",
        "    <unsupported Chart>",
        "    fine",
    ]
