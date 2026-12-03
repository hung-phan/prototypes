"""Generative UI: a DSPy module drives an A2UI surface, carried over AG-UI.

The three protocols stack rather than compete:

    DSPy      decides *what* to say        (a typed Signature)
    A2UI      describes *what UI* to show  (validated data, never code)
    AG-UI     carries it to the client     (a CUSTOM event in the run stream)

**The model never emits UI.** It fills a typed DSPy signature with ordinary data, and
the mapping from that data to components happens here, in code, against A2UI's
builder. That is A2UI's security-first principle made concrete: the app decides what
can be rendered, so a hallucinated or injected field can at worst produce wrong text
inside a known widget - never a new widget, a script, or a link we did not sanction.

Letting an LLM emit A2UI JSON directly is the alternative and is strictly worse: the
model would then be choosing components, and a prompt injection would be choosing them
for it.

A2UI serialises to a flat, id-referencing component list, which is what makes
progressive rendering possible: a renderer can place a component as soon as it arrives
instead of waiting for a whole tree.
"""

import json
from typing import Any

import dspy
from a2ui.builder import v1_0 as ui
from ag_ui.core import CustomEvent

# What the renderer is allowed to show. Anything outside this is unrepresentable.
SEVERITIES = ("low", "medium", "high")

# AG-UI event name the client subscribes to for A2UI payloads.
A2UI_EVENT = "a2ui.surface"


class TriageSurface(dspy.Signature):
    """Triage an incident note into the fields a support UI needs."""

    history: dspy.History = dspy.InputField(
        desc="earlier turns in this thread; a follow-up note updates the same incident "
        "rather than opening a new one"
    )
    note: str = dspy.InputField(desc="free text from a reporter")

    headline: str = dspy.OutputField(desc="one short line naming the problem")
    severity: str = dspy.OutputField(desc="exactly one of: low, medium, high")
    impact: str = dspy.OutputField(desc="one sentence on who is affected")
    summary: str = dspy.OutputField(
        desc="three or four sentences of context for whoever picks this up"
    )
    first_action: str = dspy.OutputField(desc="the single next step for the on-call")


def _severity_or_default(value: str) -> str:
    """The model is asked for an enum but is not trusted to honour it."""
    cleaned = (value or "").strip().lower()

    return cleaned if cleaned in SEVERITIES else "medium"


def triage_to_surface(prediction: Any, *, surface_id: str = "triage") -> ui.ComponentTree:
    """Map a prediction onto a fixed component layout.

    Every string lands in a Text node, so the worst a bad field can do is read badly.
    The severity drives a `variant` choice from a closed set, not a free-form style.
    """
    severity = _severity_or_default(getattr(prediction, "severity", ""))

    return ui.ComponentTree(
        surface_id=surface_id,
        root=ui.Card(
            child=ui.Column(
                children=[
                    ui.Text(
                        text=str(getattr(prediction, "headline", "")).strip(),
                        extensions={"role": "heading"},
                    ),
                    ui.Text(text=f"severity: {severity}", variant="caption"),
                    ui.Divider(),
                    ui.Text(text=str(getattr(prediction, "impact", "")).strip()),
                    ui.Text(text=str(getattr(prediction, "summary", "")).strip()),
                    ui.Text(
                        text="next: "
                        + str(getattr(prediction, "first_action", "")).strip(),
                        variant="caption",
                    ),
                ]
            )
        ),
    )


# which signature field each component in the fixed layout was built from, so the
# client can show provenance instead of asserting it
PROVENANCE = {
    "root__text_1": "headline",
    "root__text_2": "severity",
    "root__text_3": "impact",
    "root__text_4": "summary",
    "root__text_5": "first_action",
}


def surface_to_agui(
    tree: ui.ComponentTree,
    *,
    predictor: str = "triage",
    provenance: dict[str, str] | None = None,
) -> CustomEvent:
    """Wrap an A2UI surface as the AG-UI event that carries it.

    CUSTOM is the right family: AG-UI's own docs put generative-UI specs such as A2UI
    in the passthrough events rather than giving them a dedicated type.

    ``provenance`` maps component id to source field. It defaults to the fixed triage
    layout's map; a surface the model composed passes ``{}``, because there is no
    field-per-node to point at - the model chose the nodes.
    """
    mapping = PROVENANCE if provenance is None else provenance

    return CustomEvent(
        name=A2UI_EVENT,
        value={
            "spec": "a2ui/v1.0",
            "surface_id": tree.surface_id,
            "components": json.loads(tree.to_json()),
            "provenance": {
                node: f"{predictor}.{field}" for node, field in mapping.items()
            },
        },
    )


class A2uiTriage(dspy.Module):
    """Async by design, like every module in this prototype."""

    def __init__(self) -> None:
        super().__init__()
        self.triage = dspy.Predict(TriageSurface)

    async def aforward(
        self, note: str, history: dspy.History | None = None
    ) -> dspy.Prediction:
        return await self.triage.acall(
            note=note, history=history or dspy.History(messages=[])
        )

    async def surface(self, note: str, *, surface_id: str = "triage") -> CustomEvent:
        prediction = await self.acall(note=note)

        return surface_to_agui(triage_to_surface(prediction, surface_id=surface_id))
