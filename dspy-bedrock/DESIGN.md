---
name: dspy-bedrock console
description: A quiet three-pane console — demos on the left, a conversation thread in the middle, the AG-UI wire on the right. Familiar on purpose, so the architecture is the only thing to learn.
colors:
  bg: "#ffffff"
  rail: "#f8f7f5"
  panel: "#f1efec"
  line: "#ddd8d1"
  line-soft: "#efedea"
  text: "#1b1a18"
  text-dim: "#5a5651"
  text-faint: "#6a655d"
  accent: "#b84a19"
  accent-dim: "#f0c9b6"
  user: "#eeebe7"
  accent-hover: "#9c3d12"
  on-accent: "#ffffff"
  scroll-hover: "#c6c0b7"
typography:
  family: Archivo
  mono: ui-monospace, SFMono-Regular, Menlo, monospace
  sizes:
    label: 11px
    small: 12px
    secondary: 13px
    body: 15px
    title: 17px
rounded:
  sm: 8px
  md: 10px
  lg: 14px
  pill: 999px
spacing:
  hair: 1px
  tight: 10px
  gutter: 18px
  pane: 28px
---

# dspy-bedrock console

## What this surface is for

One job: let someone browse the prototype's demos and understand how a run moves
through DSPy, A2UI and AG-UI. It is a showcase, not an operations tool.

This replaced an earlier design — a film cutting bench, with a perforated rail, state
written as grease marks, and components hung on pins. It was more committed and much
worse at the job. It needed a legend, and a UI that needs a key is making you learn a
metaphor before you learn the architecture. The author tested it and said so. The
lesson worth keeping: on a surface whose purpose is comprehension, familiarity is the
feature, and a strong world is a tax the visitor pays first.

## The shape

Three panes, the layout people already know from chat tools:

- **Rail** (`250px`): demos above, threads below. Picking a demo starts a thread.
- **Thread** (fluid): the conversation. User turns are right-aligned on `--user`;
  assistant turns are left-aligned and unbubbled, so alignment alone says who spoke and
  no name label is needed.
- **Inspector** (`320px`): the AG-UI event stream for the current thread.

At `1100px` the inspector drops below the other two and caps at `240px`. At `760px`
everything stacks in one column. Nothing is hidden at any width.

## Colour

**Light, and chosen from the use scene rather than the category.** This console is read
at a desk in daylight, beside an editor and a terminal that are already dark; it is the
one window whose job is to be read rather than typed into. It was dark first and that
was wrong — it competed with everything around it.

Near-neutral greys with a single warm accent. The greys carry a little red, kept from
the dark world, so white does not read as clinical beside the orange. Four grounds,
lightest to darkest: `--bg` (pure white, the thread), `--rail`, `--line-soft`,
`--panel`. One accent, `--accent`, used for the send button, focus rings, the caret,
primary buttons and refusals — nothing else. `--accent-dim` is a pale tint for
selection, a warning callout's border and a checked chip; `--accent-hover` darkens on
hover, and `--on-accent` is the only ink that goes on top of the accent.

The accent had to darken for light: `#d9643a` measures 3.4:1 on white, so it could not
carry text. `#b84a19` clears AA, which is why the orange here is deeper than the dark
world's.

**Every text tint clears WCAG AA against the darkest ground it sits on**, which is
`--panel` and not `--bg`. That is why `--text-faint` is `#6a655d` rather than something
lighter: at `#767169` it measured 4.22:1 on `--panel`. Check against `--panel` when
adding a tint, and measure the rendered page rather than the token — the failure that
survived longest here was a browser-default `::placeholder` grey that no token owned.

There is no semantic colour system. State is carried by words — `run started`,
`refused` — because the surface has only one accent and colour-coding would need more.

## Type

One family, self-hosted Archivo in two woff2 subsets, variable 400–700. A monospace
stack is used **only** for `<code>`, where it marks a real filename or identifier.
Five sizes and no others; `tabular-nums` is global so the event timings align.

## Components

- **`.demos button`** — two lines: name in `600`, one-line hint in `--text-faint`.
  `aria-current` marks the open demo.
- **`.msg.user` / `.msg.assistant`** — see The shape. Max measure `68ch`.
- **`.field-label`** — the uppercase label above each streamed field, carrying the
  signature field name the server sent in AG-UI metadata.
- **`.surface`** — the A2UI result as a bordered card with a header bar naming the
  component types it contains. It **replaces** the streamed preview of the same fields
  when it arrives, rather than appearing below it, because keeping both says everything
  twice.
- **`.events li`** — one row per event, with elapsed time and a `×N` pill when
  consecutive identical events are grouped. Grouping is why the header counts both
  events and rows.
- **`.caret`** — a 2px accent bar at the live edge of streaming text.
- **`.a2ui-arriving`** — a block of a composed surface fades up 6px where it lands, so
  the eye follows the surface being assembled rather than being yanked to a finished
  one. These two are the only animation on the page, and both stop under
  `prefers-reduced-motion`. The motion is not decoration here: it is the only cue that
  distinguishes a surface still arriving from one that is complete.

## Reading is a different mode from operating

The console is **Operate**: scanability and precision, brand in the details. The
explainer pages are **Read**, and they are laid out accordingly — one column at a
comfortable measure (`74ch` for the article, `68ch` for body copy), generous space above
a heading and tight below it, and no three-pane scanning. The composer is hidden there,
because there is nothing to send, and the inspector says so rather than sitting empty.

Diagrams are authored inline SVG using the page's own tokens (`.dbox`, `.dlabel`,
`.darrow`), so they re-theme with everything else and ship no build step or runtime
fetch. They are drawn as vertical pipelines rather than swimlanes: the first attempt at
a three-lane sequence diagram put every label in the first lane and left two lanes
empty, which looked like a diagram and communicated nothing.

**No count on those pages is typed by hand.** They come from `GET /architecture`, which
reads the real objects. A number in the markup is a lie waiting to happen, and a test
asserts the script fetches rather than hardcodes.

## The rules that are not style rules

`RENDERABLE` in `web/app.js` is the whole A2UI 1.0 basic catalog — 18 drawable
components. A component the server names but the set does not hold becomes an
`.a2ui-refused` label and nothing else. The set being *complete* is deliberate: a
surface should be refused for naming something that does not exist, not for using the
catalog it was given. **Adding to it is still a security decision, not a styling one.**
The server validates with the same resolver before anything reaches the wire.

Four gates carry the weight now that every component draws. They are in `app.js` and
mirrored in `compose.py`, because either side could be the one that is wrong:

| What arrives | What the client does |
|---|---|
| a component outside `RENDERABLE` | `.a2ui-refused` label, listed in the ledger |
| an action outside `HANDLED` | the button draws, `.inert`, struck through, disabled |
| an external link | draws normally; a click names the host and waits for confirmation |
| media (`Image`, `Video`, `AudioPlayer`) | **same-origin only** — otherwise `.a2ui-withdrawn`, never fetched |

The last one is the subtle one and it shipped wrong once: an `<img src>` is a request
the moment it is drawn, so an external image is a tracking pixel even when the page
looks right. A link waits for a click and media does not, which makes them different
questions despite having the same shape.

Two ledger lines sit under a surface, and they are not the same claim.
`.surface-refused` (accent) is what was neutralised; `.surface-gated` (dim) is what
rendered normally but will ask before acting. Collapsing them would either cry wolf
about a legitimate link or stay quiet about a hostile one.

### A surface arriving is a different state from a surface finished

The composed route appends blocks as they stream, so the surface has a visible
in-progress state that nothing else on the page has. Three things carry it, and none is
a spinner: the bar counts up (`18 components · 3 types` becoming `64 components · 10
types · 11 blocks` at close), each block fades up as it lands, and the composer's send
button stays disabled. A spinner would say "wait"; these say "this is being built, and
here is how much of it exists".

The shell is created on `open` and never torn down and rebuilt, so nothing already drawn
moves when the next block arrives.

### Icons are drawn, and media ships on the page's own ground

The A2UI `Icon` component maps to authored SVG at one grid and one stroke
(`ICON_PATHS` in `app.js`), not to a unicode glyph. A glyph inherits the font's weight,
optical size and vertical metrics — none of which are ours — so it reads as a character
that wandered in. Only the names `compose.Callout` can ask for are drawn; anything else
falls back to a dot rather than guessing.

`web/sample/` is drawn on `--bg` with `--accent` for the trace, so an attached graph or
clip belongs to the page instead of punching a dark rectangle through it. These assets
are generated (see README), so re-theming them means re-running that, not editing a
binary.

### Hierarchy rides in an extension, not a new component

A2UI's basic `Text` has only `caption` and `body`, which is not enough type hierarchy
for a composed surface. The role travels in `@metadata.extensions.role` — A2UI's own
extension point — from a closed vocabulary (`heading`, `callout`, `metric`, `source`).
An extension can restyle a known component and can never introduce one, so this buys
hierarchy without widening the attack surface. A role the client does not render must
not be in that vocabulary: an unhonoured role is a lie about what the surface will look
like.

## Do

- Add a demo by appending to `DEMOS` in `app.js`; it needs a `path`, a name, a one-line
  hint, a blurb and a seed message. The rail and the composer follow from that.
- Check a new text tint against `--panel`, the darkest ground.
- Carry new state in words, at an existing size.
- Let the thread scroll; the composer and both rails stay put.
- Keep inputs inert and say so. The gallery's blurb names it: the controls are live DOM
  but local only, because this prototype does not implement A2UI's data binding.

## Don't

- Don't add a second accent or a semantic colour ramp. One accent is the system.
- Don't add a size or a radius outside the scales above.
- Don't add a name label to assistant turns; alignment already carries it.
- Don't render a server-named component by falling back to a generic widget, and don't
  hide a refusal.
- Don't fetch a font, a script or a style at runtime. Both woff2 subsets are
  self-hosted and this repo has no build step.
- Don't reach for a metaphor. This surface was rebuilt once for exactly that reason.
