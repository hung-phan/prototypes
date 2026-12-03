"""Resolving an A2UI surface into something a renderer can walk.

A2UI ships a FLAT, id-referencing component list rather than a nested tree - leaves
first, root last - which is what makes progressive rendering possible: a client can
place a component the moment it arrives. The cost is that a renderer has to resolve the
references itself, and that resolution is the only interesting logic here, so it lives
apart from any particular widget toolkit and is tested on its own.

Resolution is deliberately closed: `RENDERABLE` lists the component types this client
understands, and anything else becomes an `Unsupported` node instead of being guessed
at or executed. That is the client half of A2UI's security model - the server promises
never to send code, and the renderer refuses to invent behaviour for a component it was
not built for. The set is the whole A2UI 1.0 basic catalog, so a surface is refused for
naming something that does not exist, not for using the catalog it was given.

Containers reference their children through four different shapes (`child`, `children`,
Modal's `trigger`/`content`, and Tabs' `tabs[].child`). Following all four matters for
more than completeness: a reference this module does not follow is a component that
never gets reached, so it would be neither drawn nor reported as unsupported.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RENDERABLE = frozenset(
    {
        "Card",
        "Column",
        "Row",
        "List",
        "Tabs",
        "Modal",
        "Divider",
        "Text",
        "Icon",
        "Image",
        "Video",
        "AudioPlayer",
        "Button",
        "CheckBox",
        "ChoicePicker",
        "DateTimeInput",
        "Slider",
        "TextField",
    }
)

ROOT_ID = "root"


class SurfaceError(ValueError):
    pass


@dataclass(frozen=True)
class Node:
    component: str
    id: str
    text: str = ""
    variant: str = "body"
    children: tuple[Node, ...] = ()
    supported: bool = True
    label: str = ""
    role: str = ""
    call: str = ""


def _index(components: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}

    for entry in components:
        identifier = entry.get("id")

        if not isinstance(identifier, str) or not identifier:
            raise SurfaceError(f"component without an id: {entry!r}")

        if identifier in by_id:
            raise SurfaceError(f"duplicate component id {identifier!r}")

        by_id[identifier] = entry

    return by_id


def _child_ids(entry: dict[str, Any]) -> list[str]:
    """Every id this component points at, in draw order, whatever shape carries it."""
    ids: list[str] = []

    if isinstance(children := entry.get("children"), list):
        ids += [c for c in children if isinstance(c, str)]

    if isinstance(child := entry.get("child"), str):
        ids.append(child)

    for key in ("trigger", "content"):
        if isinstance(reference := entry.get(key), str):
            ids.append(reference)

    if isinstance(tabs := entry.get("tabs"), list):
        ids += [
            tab["child"]
            for tab in tabs
            if isinstance(tab, dict) and isinstance(tab.get("child"), str)
        ]

    return ids


def _role_of(entry: dict[str, Any]) -> str:
    """A2UI carries extensions under `@metadata`; only a known role is honoured."""
    metadata = entry.get("@metadata")
    extensions = metadata.get("extensions") if isinstance(metadata, dict) else None
    role = extensions.get("role") if isinstance(extensions, dict) else None

    return role if isinstance(role, str) else ""


def _call_of(entry: dict[str, Any]) -> str:
    """The function a Button asks for, if it asks for one we can name."""
    action = entry.get("action")
    call = action.get("functionCall") if isinstance(action, dict) else None
    name = call.get("@call") if isinstance(call, dict) else None

    return name if isinstance(name, str) else ""


def resolve(components: list[dict[str, Any]], *, root_id: str = ROOT_ID) -> Node:
    """Turn the flat list into a tree rooted at ``root_id``.

    Raises rather than rendering a partial surface when the root is missing: a
    half-resolved surface is indistinguishable from a complete one once drawn.
    """
    by_id = _index(components)

    if root_id not in by_id:
        raise SurfaceError(f"no component with id {root_id!r}; got {sorted(by_id)}")

    def build(identifier: str, seen: frozenset[str]) -> Node:
        if identifier in seen:
            raise SurfaceError(f"component cycle through {identifier!r}")

        entry = by_id.get(identifier)

        if entry is None:
            raise SurfaceError(f"dangling child reference {identifier!r}")

        component = str(entry.get("component", ""))
        kind = component if component in RENDERABLE else "Unsupported"

        return Node(
            component=component or "Unsupported",
            id=identifier,
            text=str(entry.get("text", "")),
            variant=str(entry.get("variant", "body")),
            children=tuple(
                build(child, seen | {identifier}) for child in _child_ids(entry)
            ),
            supported=kind != "Unsupported",
            label=str(entry.get("label", entry.get("name", ""))),
            role=_role_of(entry),
            call=_call_of(entry),
        )

    return build(root_id, frozenset())


def walk(node: Node) -> list[Node]:
    return [node, *(descendant for child in node.children for descendant in walk(child))]


@dataclass
class Surface:
    surface_id: str
    root: Node
    unsupported: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_event_value(cls, value: dict[str, Any]) -> Surface:
        """Build from the payload of an ``a2ui.surface`` AG-UI CUSTOM event."""
        components = value.get("components")

        if not isinstance(components, list):
            raise SurfaceError("event value has no components list")

        root = resolve(components)

        return cls(
            surface_id=str(value.get("surface_id", "")),
            root=root,
            unsupported=tuple(
                node.component for node in walk(root) if not node.supported
            ),
        )


def to_lines(node: Node, depth: int = 0) -> list[str]:
    """A plain-text rendering, for a non-TTY run and for asserting in tests."""
    pad = "  " * depth

    if node.component == "Divider":
        body = f"{pad}" + "-" * 36
    elif node.component == "Text":
        body = f"{pad}{node.text}" if node.variant == "body" else f"{pad}[{node.text}]"
    elif not node.supported:
        body = f"{pad}<unsupported {node.component}>"
    elif node.call:
        body = f"{pad}{node.component}({node.call}):"
    elif node.label:
        body = f"{pad}{node.component}[{node.label}]:"
    else:
        body = f"{pad}{node.component}:"

    return [
        body,
        *(line for child in node.children for line in to_lines(child, depth + 1)),
    ]
