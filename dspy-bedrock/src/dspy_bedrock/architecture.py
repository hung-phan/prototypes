"""What this prototype is, read off the prototype rather than typed out beside it.

The explainer page is the thing most likely to rot: prose about code drifts the moment
the code moves, and a diagram claiming "18 components" is a lie as soon as someone adds
a nineteenth. So every count, name and route on that page comes from here, and here
reads the real objects - ``RENDERABLE``, the ``Block`` union, ``FUNCTIONS``, the model
ids. The prose stays prose, because explaining *why* is not something code can report;
the facts it hangs on do not.

A test asserts these against the same sources, which is cheap but not the point. The
point is that a wrong number is now impossible rather than merely caught.
"""

import asyncio
from typing import Any, get_args

import granian

from dspy_bedrock.a2ui_render import RENDERABLE
from dspy_bedrock.compose import (
    FUNCTIONS,
    MAX_BLOCKS,
    ROLES,
    SEVERITIES,
    STREAMED_FIELDS,
    Block,
)
from dspy_bedrock.config import COMPOSE_MAX_TOKENS, MODEL_ID, SUB_MODEL_ID
from dspy_bedrock.scenarios import FOOTERS, RECORD_COUNT

# Containers hold other components; everything else is a leaf. Only used to group the
# catalogue on the page, so a reader sees structure rather than an alphabetical list.
CONTAINERS = ("Card", "Column", "Row", "List", "Tabs", "Modal")
INPUTS = ("Button", "CheckBox", "ChoicePicker", "DateTimeInput", "Slider", "TextField")
MEDIA = ("Image", "Video", "AudioPlayer")

ROUTES: tuple[dict[str, str], ...] = (
    {
        "path": "POST /compose",
        "demo": "Model-composed surface",
        "shows": "the model picks the components, and they arrive one at a time",
        "translation": "field tokens -> A2UI components",
        "streams": "yes, per block",
    },
    {
        "path": "POST /gallery",
        "demo": "Component gallery",
        "shows": "every component in the catalog, with no model in the loop",
        "translation": "none - a fixed surface",
        "streams": "no",
    },
    {
        "path": "POST /rlm",
        "demo": "dspy.RLM over records",
        "shows": "code narrows the corpus, a sub-LLM reads what survived",
        "translation": "none - one scored surface",
        "streams": "no",
    },
    {
        "path": "POST /flex",
        "demo": "dspy.Flex vs a Python rule",
        "shows": "the implementation is optimizable code, not a prompt",
        "translation": "none - one scored surface",
        "streams": "no",
    },
    {
        "path": "POST /a2ui",
        "demo": "Incident triage",
        "shows": "a typed signature, mapped onto a fixed layout by this code",
        "translation": "field tokens -> AG-UI text messages",
        "streams": "yes, per token",
    },
    {
        "path": "POST /",
        "demo": "Streaming answer",
        "shows": "one dspy.Predict, tokens as they are generated",
        "translation": "field tokens -> AG-UI text messages",
        "streams": "yes, per token",
    },
    {
        "path": "POST /train",
        "demo": "dspy.GEPA, optimizing live",
        "shows": "one GEPA compile, progress crossing from its threads to the loop",
        "translation": "metric calls -> AG-UI text, then one A2UI surface",
        "streams": "yes, one line per metric call",
    },
    {
        "path": "POST /graph",
        "demo": "LangGraph: draft then critique",
        "shows": "two async DSPy nodes, each streaming its own field",
        "translation": "graph custom channel -> AG-UI text messages",
        "streams": "yes, per token, carried by the orchestrator",
    },
)

GATES: tuple[dict[str, str], ...] = (
    {
        "attack": "naming a component",
        "gate": "Block is a discriminated union; pydantic rejects an unknown kind",
        "when": "before any UI is built",
    },
    {
        "attack": "naming a callback",
        "gate": "Act.function is a Literal; the client runs nothing outside HANDLED",
        "when": "server, then again in the client",
    },
    {
        "attack": "a link",
        "gate": "http(s) only, and the client names the host and waits for a click",
        "when": "both sides",
    },
    {
        "attack": "an image, video or audio",
        "gate": "same-origin only - an <img src> is fetched on sight",
        "when": "both sides",
    },
    {
        "attack": "a script",
        "gate": "not in the catalog, so it can only ever become a label",
        "when": "the renderer",
    },
)


def _block_kinds() -> list[str]:
    """The ``kind`` literal of every member of the Block union, in declaration order."""
    members = get_args(get_args(Block)[0])

    return [get_args(member.model_fields["kind"].annotation)[0] for member in members]


def _runtime() -> dict[str, str]:
    """Read off the running process, so the page cannot claim a stack it is not on."""
    try:
        loop = type(asyncio.get_running_loop()).__module__.split(".")[0]
    except RuntimeError:
        loop = "none running"

    return {"server": f"granian {granian.__version__}", "loop": loop}


def describe() -> dict[str, Any]:
    """The facts the explainer page renders. Read, never written by hand."""
    kinds = _block_kinds()
    drawable = sorted(RENDERABLE)

    return {
        "runtime": _runtime(),
        "models": {
            "main": MODEL_ID,
            "sub": SUB_MODEL_ID,
            "compose_max_tokens": COMPOSE_MAX_TOKENS,
        },
        "catalog": {
            "total": len(drawable),
            "containers": [c for c in drawable if c in CONTAINERS],
            "inputs": [c for c in drawable if c in INPUTS],
            "media": [c for c in drawable if c in MEDIA],
            "other": [
                c
                for c in drawable
                if c not in CONTAINERS and c not in INPUTS and c not in MEDIA
            ],
        },
        "blocks": {
            "total": len(kinds),
            "kinds": kinds,
            "cap": MAX_BLOCKS,
            "roles": list(ROLES),
        },
        "actions": {"total": len(FUNCTIONS), "names": list(FUNCTIONS)},
        "severities": list(SEVERITIES),
        "streamed_fields": [field for _, field in STREAMED_FIELDS],
        "routes": [dict(route) for route in ROUTES],
        "gates": [dict(gate) for gate in GATES],
        "scenarios": {"rlm_records": RECORD_COUNT, "flex_footers": len(FOOTERS)},
    }
