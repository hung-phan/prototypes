## Scope

The single page served at `GET /` by the prototype's loopback FastAPI app. Visitor mode:
Experience, a showcase.

## Audience and job

An engineer evaluating this stack — the author showing a colleague, or a colleague
reading it cold. One job: browse the demos and understand how a run moves through DSPy,
A2UI and AG-UI.

## Direction contract

THESIS: on a surface whose purpose is comprehension, familiarity is the feature. The
page borrows the layout everyone already knows from chat tools so that the architecture
is the only new thing in the room. It refuses a designed world of its own.

OWN-WORLD: near-neutral greys, four grounds, one warm accent used only for the send
button, focus, the caret and refusals. One self-hosted family, five sizes, four radii.
No semantic colour ramp: state is words. Recognisable with content removed as three
panes — a narrow rail, a wide thread, a narrow inspector — and nothing else.

STORY: the visitor picks a demo, sends a message, watches text arrive as it is
generated, sees it replaced by a rendered A2UI card whose component types are named,
and reads the event stream that carried it. They leave able to say what each of the
three layers did, and can switch demos to compare a token-streamed route against
LangGraph node milestones.

FIRST VIEWPORT: rail left with three demos, the open one marked; thread centre with the
demo's name and one-line blurb, the seeded message in the composer at the bottom; the
inspector right, empty with "The wire, as it arrives." The primary action is the Send
button in the composer, bottom right of the thread pane.

FORM: a deliberate replacement for the previous direction, which was a dealt catalog
challenger (the cutting-bench select rail, `operate-a-cutting-bench-select-rail`). That
world shipped, the author tested it, and the verdict was that it was too complicated to
browse. It needed a legend, and a legend on a comprehension surface means the visitor
learns the metaphor before the architecture. No roll: the replacement is pinned by the
author's own words, "build sth like chatgpt UI, i can browse different demo and also
able to start a thread with the component".
seed: none (pinned)

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance.
