"""The other half of generative UI: the *model* chooses the components.

``a2ui_ui`` is the conservative path - the model fills five strings and code maps them
onto a fixed layout. That is the right default, but it caps what the model can express
at whatever the layout anticipated.

Here the model composes the surface itself, from a closed discriminated union of
blocks. The union is the security boundary that the fixed layout used to be:

    pydantic   rejects any block whose ``kind`` is not in the union, before we build UI
    this code  decides which A2UI component each kind becomes
    the model  decides which blocks to use, in what order, with what content

So the model has real authorship - it picks a gauge over a fact table, adds a tab,
drops the checklist - and still cannot name a component, emit a script, or invent an
action the handler map does not hold. A prompt injection gets the same deal.

Actions are the sharp edge. ``Act.function`` is a Literal, so the model can only ask
for a call the client already knows how to make; a free-form string there would hand
an injection an arbitrary callback. Links are worse again, because a URL is a request
to a host of someone else's choosing - ``Link.url`` is validated to http(s) here and
confirmed by the human in the client rather than auto-navigated.
"""

import re
from types import SimpleNamespace
from typing import Annotated, Literal, get_args
from urllib.parse import urlparse

import dspy
from a2ui.builder import v1_0 as ui
from pydantic import BaseModel, Field

# What a button may ask the client to do. Closed on purpose: see the module docstring.
Function = Literal[
    "acknowledge",
    "escalate",
    "rollback",
    "page_oncall",
    "open_runbook",
    "snooze",
    "refresh",
]
FUNCTIONS = get_args(Function)

Severity = Literal["low", "medium", "high", "critical"]
SEVERITIES = get_args(Severity)

Variant = Literal["caption", "body"]

MAX_BLOCKS = 18


class Fact(BaseModel):
    """One label/value pair, as a backend would return it."""

    label: str
    value: str


class Step(BaseModel):
    label: str
    done: bool = False


class Option(BaseModel):
    label: str
    value: str


class Act(BaseModel):
    label: str
    function: Function = "acknowledge"
    primary: bool = False


class Heading(BaseModel):
    kind: Literal["heading"] = "heading"
    text: str


class Prose(BaseModel):
    kind: Literal["prose"] = "prose"
    text: str


class Note(BaseModel):
    kind: Literal["note"] = "note"
    text: str


class Callout(BaseModel):
    """An icon beside a line, for the one thing the reader must not miss."""

    kind: Literal["callout"] = "callout"
    icon: Literal["warning", "error", "info", "check", "lock", "notifications"] = "info"
    text: str


class Facts(BaseModel):
    kind: Literal["facts"] = "facts"
    rows: list[Fact] = Field(default_factory=list)


class Gauge(BaseModel):
    """A measurement with a bar: percent, utilisation, error rate."""

    kind: Literal["gauge"] = "gauge"
    label: str
    value: int = 0
    unit: str = "%"


class Checklist(BaseModel):
    kind: Literal["checklist"] = "checklist"
    title: str = ""
    steps: list[Step] = Field(default_factory=list)


class Choices(BaseModel):
    kind: Literal["choices"] = "choices"
    label: str
    options: list[Option] = Field(default_factory=list)
    chosen: list[str] = Field(default_factory=list)


class Reply(BaseModel):
    """Somewhere for the human to type, when the next step needs their words."""

    kind: Literal["reply"] = "reply"
    label: str
    placeholder: str = ""
    long: bool = True


class When(BaseModel):
    kind: Literal["when"] = "when"
    label: str


class Actions(BaseModel):
    kind: Literal["actions"] = "actions"
    acts: list[Act] = Field(default_factory=list)


class Link(BaseModel):
    kind: Literal["link"] = "link"
    label: str
    url: str


class Panel(BaseModel):
    title: str
    body: str
    rows: list[Fact] = Field(default_factory=list)


class Panels(BaseModel):
    """Tabs, for detail that would drown the main column."""

    kind: Literal["panels"] = "panels"
    panels: list[Panel] = Field(default_factory=list)


class Evidence(BaseModel):
    """A graph or dashboard crop the backend would have attached.

    ``url`` must be same-origin (see ``safe_media_url``). The console serves one real
    metric graph at ``/sample/metric.png``; anything else is withheld rather than
    fetched, so there is no point inventing an image URL.
    """

    kind: Literal["evidence"] = "evidence"
    caption: str
    url: str = "/sample/metric.png"


class Clip(BaseModel):
    """A session replay or an on-call voice note, as the backend would have attached."""

    kind: Literal["clip"] = "clip"
    media: Literal["video", "audio"] = "audio"
    caption: str = ""
    url: str = "/sample/note.wav"
    poster_url: str = "/sample/metric.png"


class Drawer(BaseModel):
    """Detail long enough to deserve hiding behind its own trigger."""

    kind: Literal["drawer"] = "drawer"
    label: str
    title: str = ""
    body: str = ""
    rows: list[Fact] = Field(default_factory=list)


class Split(BaseModel):
    kind: Literal["split"] = "split"


Block = Annotated[
    Heading
    | Prose
    | Note
    | Callout
    | Facts
    | Gauge
    | Checklist
    | Choices
    | Reply
    | When
    | Actions
    | Link
    | Panels
    | Evidence
    | Clip
    | Drawer
    | Split,
    Field(discriminator="kind"),
]


class ComposeSurface(dspy.Signature):
    """Answer an operator as the live incident console they are already logged into.

    You are the agent behind that console, and you have just queried the backend:
    CloudWatch, the deploy log, the error-tracker, the runbook index, the on-call rota.
    Answer with what those systems returned.

    Report readings, not restatements. The operator already knows what they typed, so a
    row saying "affected region: EU" is worthless. Tell them what only the backend
    knows, and invent those values: the service by name, each metric beside its
    baseline, the deploy that correlates and its commit, the window in UTC, the blast
    radius as a count. For an unrelated question about search ranking, that shape looks
    like "search-rank p95 23ms (19ms baseline); relevance@10 down 4.1pts since 09:40
    UTC; suspect index build ix-4471" - borrow the shape of that, never its values,
    because they belong to a different incident than the one you are being asked about.

    Keep it internally consistent: the numbers should tell one story and the times
    should line up. Never say you lack access, never mention being a model, never leave
    a placeholder or a TODO. Write plain prose, not markdown: there is no markdown
    renderer here, so `**bold**` and backticks arrive as literal punctuation.

    Then compose the reply as a surface, choosing the blocks this particular answer
    needs: a gauge for anything you would quote as a percentage or a utilisation, facts
    for the other readings, panels or a drawer for detail that would drown the main
    column, a callout for the one risk they must not miss, a checklist for steps, a
    reply box when you need their words, actions for what they can do next, a link for
    the runbook, and an evidence block when a graph would carry the metric better than a
    number would - this console serves one real metric graph, so leave that block's url
    at its default rather than inventing one. Lead with a heading, keep any one facts
    block to about five rows, and
    use 7 to 11 blocks of varied kinds - a wall of prose is a failure, a single long
    fact table is a failure, and so is using every block you have.
    """

    history: dspy.History = dspy.InputField(
        desc="earlier turns in this thread. A follow-up is about the SAME incident: "
        "keep the identifiers, services and numbers you already reported consistent, "
        "and answer only what was just asked rather than restating the whole surface."
    )
    request: str = dspy.InputField(desc="what the operator typed")

    severity: Severity = dspy.OutputField(desc="how bad this is")
    source: str = dspy.OutputField(
        desc="which backend systems this answer came from, comma separated, "
        "e.g. 'cloudwatch, deploy-log, runbook-index'"
    )
    recap: str = dspy.OutputField(
        desc="one line stating what you found and what you asked for, so a later turn "
        "in this thread can stay consistent with it without re-reading the surface"
    )
    blocks: list[Block] = dspy.OutputField(
        desc="the surface, in reading order, 7 to 11 blocks of varied kinds. Every "
        "number, name, id and timestamp must be a specific invented value, never a "
        "restatement of the request and never a placeholder."
    )


# style hints the client honours, each a closed-vocabulary tag on a *known* component.
# A2UI puts these in `@metadata.extensions`, which is the spec's own extension point: it
# can restyle a Text, never introduce one.
ROLES = ("heading", "callout", "metric", "source")


def safe_url(url: str) -> str:
    """A link the human may follow: absolute http(s), or a same-origin path.

    ``javascript:`` and ``data:`` are how a link becomes code, so only http(s) survives.
    An absolute URL to another host is allowed here *because a link is not a fetch* -
    the client shows the host and waits for a click. Media is a different question; see
    ``safe_media_url``.
    """
    candidate = (url or "").strip()

    try:
        parsed = urlparse(candidate)
    except ValueError:
        return ""

    if not parsed.scheme and not parsed.netloc:
        # same origin, and "//host" is netloc rather than a path, so it cannot slip past
        return candidate if candidate.startswith("/") else ""

    return candidate if parsed.scheme in ("http", "https") and parsed.netloc else ""


def safe_media_url(url: str) -> str:
    """Media must be same-origin. An ``<img src>`` is a fetch nobody consented to.

    A link needs a click, so the human is in the loop and an external host is fine. An
    Image, Video or AudioPlayer is requested the moment it is drawn: the host learns the
    operator opened this surface, and that is a usable tracking pixel. Nothing in a
    model-composed surface needs to reach another host, so none of it may.
    """
    candidate = safe_url(url)

    return candidate if candidate.startswith("/") else ""


# `**bold**` and backticks in a Text node render as literal punctuation, because the
# renderer sets textContent - which is exactly what keeps a surface from carrying markup.
# So the markers are stripped rather than interpreted: turning them into HTML would
# reopen the hole that textContent closes. Only paired `**`, `__` and backticks go; a
# lone `*` is left alone because it is more often a glob or a footnote than emphasis.
_EMPHASIS = re.compile(r"\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`", re.DOTALL)


def plain(value: str) -> str:
    """Drop markdown emphasis the model added out of habit, keeping the words."""
    return _EMPHASIS.sub(
        lambda m: next(g for g in m.groups() if g is not None), value or ""
    )


def _text(value: str, *, variant: Variant = "body", role: str = "") -> ui.Text:
    """A2UI's basic Text has only caption/body, so hierarchy rides in an extension."""
    return ui.Text(
        text=plain(value).strip(),
        variant=variant,
        extensions={"role": role} if role in ROLES else None,
    )


def _fact_row(fact: Fact) -> ui.Row:
    return ui.Row(
        children=[
            _text(fact.label, variant="caption"),
            _text(fact.value),
        ]
    )


def _fact_list(facts: list[Fact]) -> list[ui.List]:
    """Label/value pairs read the same everywhere, so they always go through a List."""
    rows = [_fact_row(fact) for fact in facts]

    return [ui.List(children=rows, direction="vertical")] if rows else []


def _button(act: Act) -> ui.Button:
    return ui.Button(
        child=_text(act.label or act.function),
        action=ui.Action(function_call=ui.FunctionCall(call=act.function)),
        variant="primary" if act.primary else "default",
    )


def _block_to_component(block: Block) -> ui.ComponentBuilderNode | None:
    match block:
        case Heading():
            return _text(block.text, role="heading")

        case Prose():
            return _text(block.text)

        case Note():
            return _text(block.text, variant="caption")

        case Callout():
            return ui.Row(
                children=[ui.Icon(name=block.icon), _text(block.text)],  # type: ignore[arg-type]
                extensions={"role": "callout", "tone": block.icon},
            )

        case Facts():
            rows = _fact_list(block.rows)

            return rows[0] if rows else None

        case Gauge():
            return ui.Column(
                children=[
                    _text(
                        f"{block.label} — {block.value}{block.unit}",
                        variant="caption",
                        role="metric",
                    ),
                    ui.Slider(value=float(max(0, min(100, block.value))), min=0, max=100),
                ]
            )

        case Checklist():
            boxes = [
                ui.CheckBox(label=plain(step.label), value=step.done)
                for step in block.steps
            ]

            if not boxes:
                return None

            head = [_text(block.title, role="heading")] if block.title.strip() else []

            return ui.Column(children=[*head, *boxes])

        case Choices():
            options = [
                ui.ChoicePickerOption(label=plain(option.label), value=option.value)
                for option in block.options
            ]

            if not options:
                return None

            allowed = {option.value for option in block.options}

            return ui.Column(
                children=[
                    _text(block.label, variant="caption"),
                    ui.ChoicePicker(
                        options=options,
                        value=[v for v in block.chosen if v in allowed],
                        variant="multipleSelection",
                        display_style="chips",
                    ),
                ]
            )

        case Reply():
            return ui.TextField(
                label=plain(block.label),
                value="",
                placeholder=block.placeholder,
                variant="longText" if block.long else "shortText",
            )

        case When():
            return ui.Column(
                children=[
                    _text(block.label, variant="caption"),
                    ui.DateTimeInput(value="", enable_date=True, enable_time=True),
                ]
            )

        case Actions():
            buttons = [_button(act) for act in block.acts]

            return ui.Row(children=buttons) if buttons else None

        case Link():
            url = safe_url(block.url)

            if not url:
                return _text(f"{block.label} (link withheld)", variant="caption")

            # OpenUrl is a FunctionCall whose call is "openUrl": the client still decides
            # whether to follow it, and this one asks the human first
            return ui.Button(
                child=_text(block.label),
                action=ui.Action(function_call=ui.OpenUrl(url=url)),
            )

        case Panels():
            tabs = [
                ui.TabItem(
                    title=plain(panel.title) or "detail",
                    child=ui.Column(
                        children=[_text(panel.body), *_fact_list(panel.rows)]
                    ),
                )
                for panel in block.panels
            ]

            return ui.Tabs(tabs=tabs) if tabs else None

        case Evidence():
            url = safe_media_url(block.url)
            caption = _text(block.caption, variant="caption")

            if not url:
                return caption

            return ui.Column(
                children=[ui.Image(url=url, description=block.caption), caption]
            )

        case Clip():
            url = safe_media_url(block.url)
            caption = _text(block.caption, variant="caption")

            if not url:
                return caption

            player = (
                ui.Video(url=url, poster_url=safe_media_url(block.poster_url) or None)
                if block.media == "video"
                else ui.AudioPlayer(url=url, description=block.caption)
            )

            return ui.Column(children=[player, caption])

        case Drawer():
            return ui.Modal(
                trigger=ui.Button(
                    child=_text(block.label),
                    action=ui.Action(function_call=ui.FunctionCall(call="open_modal")),
                    variant="borderless",
                ),
                content=ui.Column(
                    children=[
                        _text(block.title or block.label, role="heading"),
                        _text(block.body),
                        *_fact_list(block.rows),
                    ]
                ),
            )

        case Split():
            return ui.Divider()

    return None


def blocks_to_surface(
    prediction: object, *, surface_id: str = "composed"
) -> ui.ComponentTree:
    """Build the surface the model asked for, one component per block it chose."""
    blocks = list(getattr(prediction, "blocks", None) or [])[:MAX_BLOCKS]
    source = plain(str(getattr(prediction, "source", "") or "")).strip()

    # the signature types severity as a Literal, but a prediction is not always a
    # validated one - a snapshot dict or a partial parse reaches here too - so an
    # unrecognised severity is dropped rather than displayed as if it were a grade
    severity = str(getattr(prediction, "severity", "") or "").strip().lower()

    if severity not in SEVERITIES:
        severity = ""

    body: list[ui.ComponentBuilderNode] = []

    for block in blocks:
        component = _block_to_component(block)

        if component is not None:
            body.append(component)

    if not body:
        body.append(_text("the model returned no blocks", variant="caption"))

    children: list[ui.ComponentBuilderNode] = []

    if severity or source:
        label = " · ".join(part for part in (severity, source) if part)
        children.append(_text(label, variant="caption", role="source"))
        children.append(ui.Divider())

    children += body

    return ui.ComponentTree(
        surface_id=surface_id, root=ui.Card(child=ui.Column(children=children))
    )


class Composer(dspy.Module):
    """One predictor whose output type *is* the component vocabulary."""

    def __init__(self) -> None:
        super().__init__()
        self.compose = dspy.Predict(ComposeSurface)

    async def aforward(
        self, request: str, history: dspy.History | None = None
    ) -> dspy.Prediction:
        return await self.compose.acall(
            request=request, history=history or dspy.History(messages=[])
        )


def gallery_surface(*, surface_id: str = "gallery") -> ui.ComponentTree:
    """Every block kind at once, so the catalog can be seen rather than described.

    Built from the same union and the same mapping as a model-composed surface, so this
    is a real exercise of that path and not a hand-drawn mock of it.
    """
    blocks: list[Block] = [
        Heading(text="Every A2UI component this client draws"),
        Note(text="One of each block, through the same mapping a composed surface uses."),
        Callout(icon="info", text="Callout — an Icon beside a line, for the one thing."),
        Facts(
            rows=[
                Fact(label="Facts", value="a List of label/value Rows"),
                Fact(label="catalog", value="a2ui/v1.0 basic"),
            ]
        ),
        Gauge(label="Gauge — a Slider, read only", value=64),
        Checklist(
            title="Checklist — CheckBox per step",
            steps=[
                Step(label="a step already done", done=True),
                Step(label="a step still open", done=False),
            ],
        ),
        Choices(
            label="Choices — a ChoicePicker",
            options=[
                Option(label="eu-west-1", value="euw1"),
                Option(label="us-east-1", value="use1"),
            ],
            chosen=["euw1"],
        ),
        Reply(label="Reply — a TextField", placeholder="type here…"),
        When(label="When — a DateTimeInput"),
        Panels(
            panels=[
                Panel(
                    title="Panels",
                    body="Tabs, for detail that would drown the main column.",
                    rows=[Fact(label="each tab", value="holds its own subtree")],
                ),
                Panel(
                    title="Second tab",
                    body="Switching tabs is client state. Nothing is re-fetched, "
                    "because the surface already arrived whole.",
                ),
            ]
        ),
        Drawer(
            label="Drawer — open a Modal",
            title="Modal content",
            body="A Modal keeps its trigger and its content as separate components.",
            rows=[Fact(label="shape", value="trigger + content")],
        ),
        Evidence(
            caption="Evidence — an Image. Served from this origin, not a third party.",
            url="/sample/metric.png",
        ),
        Clip(
            media="video",
            caption="Clip — a Video: the error rate climbing through the deploy.",
            poster_url="/sample/metric.png",
            url="/sample/metric.webm",
        ),
        Clip(
            media="audio",
            caption="Clip — an AudioPlayer, playing a locally generated tone.",
            url="/sample/note.wav",
        ),
        Split(),
        Link(label="Link — http(s) only", url="https://github.com/google/A2UI"),
        Link(label="Link — javascript: is dropped", url="javascript:alert(1)"),
        Actions(
            acts=[
                Act(label="Acknowledge", function="acknowledge", primary=True),
                Act(label="Escalate", function="escalate"),
                Act(label="Page on-call", function="page_oncall"),
            ]
        ),
    ]

    return blocks_to_surface(
        # no severity: a static catalog is not an incident
        SimpleNamespace(blocks=blocks, severity="", source="static — no model ran"),
        surface_id=surface_id,
    )
