---
name: dspy-bedrock Cutting Bench
description: One ink on true black — a perforated orange select rail, cream windows punched through it, state written as a hand mark.
colors:
  sheet: "#0a0906"
  sheet-lift: "#141109"
  flag: "#e8541a"
  flag-bright: "#ff6a2c"
  flag-deep: "#b63d10"
  flag-text: "#140600"
  label: "#c75a22"
  muted: "#a9825f"
  muted-warm: "#b98560"
  sheet-muted: "#9e8f76"
  window: "#f1ece0"
  window-ink: "#15120c"
  window-ink-soft: "#5d5443"
  on-window-muted: "#6b5a3f"
  on-window-accent: "#a63d0d"
  grease: "#f1ece0"
  card-window: "#e7e0d0"
  on-flag-ink: "#2a0d02"
  on-flag-idle: "#8a3a10"
  on-flag-disabled: "#2a1206"
  tag-strong: "#4a4234"
  cut-edge: "#00000055"
  cut-wash: "#00000026"
  rule-soft: "#00000038"
  rule-hair: "#00000040"
  inset-hair: "#00000030"
  lift-near: "#00000066"
  lift-far: "#000000aa"
  lift-pin: "#00000080"
  scrim: "#000000c4"
typography:
  display:
    fontFamily: "Archivo Narrow, Helvetica Neue Condensed, sans-serif"
    fontSize: "clamp(44px, 7vw, 88px)"
    fontWeight: 700
    lineHeight: 0.92
    letterSpacing: "-0.03em"
  body:
    fontFamily: "Archivo Narrow, Helvetica Neue Condensed, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0.01em"
    fontFeature: "tabular-nums"
  body-strong:
    fontFamily: "Archivo Narrow, Helvetica Neue Condensed, sans-serif"
    fontSize: "17px"
    fontWeight: 700
    lineHeight: 1.52
    letterSpacing: "0.005em"
  label:
    fontFamily: "Archivo Narrow, Helvetica Neue Condensed, sans-serif"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0.2em"
rounded:
  none: "0px"
spacing:
  hair: "1px"
  gutter-narrow: "14px"
  window-pad: "26px"
  gutter: "28px"
  pitch: "74px"
  rail: "132px"
components:
  button-primary:
    backgroundColor: "{colors.flag}"
    textColor: "{colors.flag-text}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "9px 20px"
  button-primary-hover:
    backgroundColor: "{colors.flag-bright}"
    textColor: "{colors.flag-text}"
  button-primary-disabled:
    backgroundColor: "{colors.flag-deep}"
    textColor: "{colors.on-flag-disabled}"
  button-on-flag:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.flag}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "9px 20px"
  input-field:
    backgroundColor: "{colors.sheet-lift}"
    textColor: "{colors.window}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    padding: "8px 10px"
  window:
    backgroundColor: "{colors.window}"
    textColor: "{colors.window-ink}"
    rounded: "{rounded.none}"
    padding: "0px"
  frame:
    backgroundColor: "transparent"
    textColor: "{colors.flag-text}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "12px 8px 10px"
    width: "{spacing.pitch}"
  frame-punched:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.label}"
  spent-run:
    textColor: "{colors.muted-warm}"
    typography: "{typography.label}"
  spent-cell:
    backgroundColor: "{colors.flag-deep}"
    rounded: "{rounded.none}"
    width: "7px"
    height: "15px"
  spent-cell-struck:
    backgroundColor: "{colors.muted}"
  stream-state-idle:
    textColor: "{colors.muted}"
    typography: "{typography.body}"
  stream-state-open:
    textColor: "{colors.flag}"
  stream-state-closed:
    textColor: "{colors.window}"
  stream-state-failed:
    backgroundColor: "{colors.flag-deep}"
    textColor: "{colors.window}"
    padding: "0 6px"
  a2ui-card:
    backgroundColor: "{colors.card-window}"
    textColor: "{colors.window-ink}"
    rounded: "{rounded.none}"
    padding: "20px 22px"
  a2ui-text-caption:
    textColor: "{colors.on-window-muted}"
    typography: "{typography.label}"
  a2ui-text-lede:
    textColor: "{colors.window-ink}"
    typography: "{typography.body-strong}"
  record-block:
    textColor: "{colors.window-ink}"
    typography: "{typography.body}"
  record-block-live:
    textColor: "{colors.window-ink}"
    typography: "{typography.body-strong}"
  pin:
    backgroundColor: "{colors.sheet-lift}"
    textColor: "{colors.flag}"
    rounded: "{rounded.none}"
    padding: "9px 13px 10px"
  grade-panel:
    backgroundColor: "{colors.flag}"
    textColor: "{colors.flag-text}"
    rounded: "{rounded.none}"
    padding: "18px 22px 22px"
  grade-mark:
    textColor: "{colors.flag-text}"
    typography: "{typography.display}"
    rounded: "{rounded.none}"
    padding: "0 4px"
  grade-mark-unset:
    textColor: "{colors.on-flag-idle}"
  tick-label:
    textColor: "{colors.flag}"
    typography: "{typography.label}"
    padding: "26px 28px 9px"
  tag-leader:
    textColor: "{colors.on-window-muted}"
    typography: "{typography.label}"
    padding: "0 0 0 30px"
    width: "15ch"
---

# Design System: dspy-bedrock Cutting Bench

## Overview

**Creative North Star: "The Cutting Bench"**

A run of the pipeline is a strip of film being cut, not a dashboard being read. The page
is a black sheet with three orange fields laid on it — the perforated rail across the top
at a fixed height, the severity panel in the fold's right column, and the bin at the foot
— cream windows punched through, and pins hanging below. Every surface is either the
sheet, a flag field, or a punched window; there is no third material, no panel chrome, and
no container that exists only to hold something. The film grain over the whole page
(`feTurbulence` at `baseFrequency 0.62`, four octaves, desaturated, 30% at `soft-light`)
is the statement that this world is printed rather than rendered.

The system runs on a single ink. Flag orange on true black, with cream as the only light
surface — no second hue anywhere, no green for success, no red for error. The
consequence is the system's central rule: **state is written as a mark, not as a colour.**
A closed run carries a grease-pencil cross, a committed state carries a tape band, the
live edge carries a folded flag, a refused cell is punched back to the black sheet.
Severity is one display word with one strike per level. An agent adding a new state to
this page invents a new mark; it does not reach for a new colour.

Density is high and flat. Type runs at three sizes and three sizes only — a label size,
a body size, and the single display mark — and rank is carried by cell count, weight and
caps rather than by points. A window may span fifteen frame cells while its own heading
stays at the hairline label size, and the one block of the record still arriving is set
700 against 400 for everything settled. That is the discipline that replaces a type ramp:
when something needs to be the thesis, it gains weight or cells, never points.

**Key Characteristics:**
- One ink: flag orange on true black; cream punched windows are the only light surfaces.
- Three orange fields — rail, severity panel, bin — at 25% of the page, 18% of the
  desktop first viewport, 19% of the mobile one.
- State is a mark (cross, tape, flag, punch), never a hue.
- `--pitch` (74px) is the frame width *and* the layout's unit of rank.
- Three type sizes: label (11px), body (17px), one display mark; weight ranks within a size.
- Zero radius, zero gradient fills, one condensed grotesk, self-hosted.
- Printed, not rendered: full-page film grain, hand marks, hanging pins.

## Colors

One ink over one ground: a saturated flag orange on a near-black sheet, with a warm cream
standing in for paper wherever running text has to be read.

### Primary
- **Flag Orange** (`{colors.flag}`): the ink. Three whole fields — the rail, the fold's
  severity panel, the bin — plus the wordmark, section ticks on black, the caret, the
  primary button, focus rings and the selection highlight. It is allowed to hold a field
  rather than an accent, which is the inverse of the usual discipline: the field is the
  point.
- **Hot Flag** (`{colors.flag-bright}`): button hover only. The one brighter step.
- **Deep Flag** (`{colors.flag-deep}`): structural orange at hairline weight — the header
  band's bottom rule, input borders, scrollbar thumbs, spent-run cells, pin insets, and
  the disabled button ground. Where orange has to be a line rather than a field, it is
  this tone.
- **Flag Text** (`{colors.flag-text}`): the near-black that sits *on* orange — button
  labels, frame text, bin copy, and the severity display mark itself.

### Neutral
- **Sheet Black** (`{colors.sheet}`): the page. Also the punch-through: a refused cell and
  a refused-component label are the sheet showing again.
- **Sheet Lift** (`{colors.sheet-lift}`): the only other dark tone — input wells and pin
  bodies. One step, not a ramp.
- **Window Cream** (`{colors.window}`): punched windows, the sheet dialog, and the default
  body text colour on the sheet.
- **Card Cream** (`{colors.card-window}`): the A2UI card inside a window, one shade down
  so a card reads as a second cut rather than a bordered box.
- **Grease** (`{colors.grease}`): the same cream as a window, but named apart because its
  role is the hand mark — the strike, the tape band, the folded flag. Marks are drawn in
  window material; that is why they read as physical.

### Text tints
These are split from the fill tones on purpose, one per ground, so contrast holds without
tinting the fills. Collapsing them back into `flag` / `window` is the single most likely
regression in this system.
- **Label Orange** (`{colors.label}`): label-size orange on the black sheet (slate keys,
  field labels, a punched frame's text).
- **Muted Ember** (`{colors.muted}`): body and label copy on the black sheet.
- **Warm Ember** (`{colors.muted-warm}`): the slightly lighter tint for the legend, spent
  runs and the severity note, where label-size caps need more weight on black.
- **Sheet Muted** (`{colors.sheet-muted}`): input placeholders only.
- **Window Ink** (`{colors.window-ink}`): body text on cream.
- **Window Ink Soft** (`{colors.window-ink-soft}`): the field name above each streamed
  message, on cream.
- **On-Window Muted** (`{colors.on-window-muted}`): label-size text on cream — dark ticks,
  captions, leader lines, empty-state copy.
- **On-Window Accent** (`{colors.on-window-accent}`): the darkened orange used when orange
  must appear *on* cream. Flag orange itself is never set on a window.

### On-flag tints
Orange is a ground three times over, so the ink that sits on it is tokenised rather than
left inline. These are the third ground, and they are not interchangeable with the sheet
or window families.
- **On-Flag Ink** (`{colors.on-flag-ink}`): the reading tint on an orange field — a
  frame's elapsed offset, the severity panel's tick and note, the bin's copy.
- **On-Flag Idle** (`{colors.on-flag-idle}`): the one recessed tint on orange, used for
  the severity mark before a level is committed (the em dash).
- **On-Flag Disabled** (`{colors.on-flag-disabled}`): the label on a disabled button,
  whose ground has dropped to deep flag.
- **Tag Strong** (`{colors.tag-strong}`): the component *type* in a leader line, the one
  near-neutral in the system; it is warm grey so the type reads stronger than its id
  without becoming a second accent.

### Structural alphas
Every edge, rule, lift and scrim in the system is black at an alpha, named so a shadow or
a hairline cannot be invented inline. `{colors.cut-edge}` is a frame's right edge;
`{colors.cut-wash}` is a frame's hover darkening; `{colors.rule-soft}` and
`{colors.rule-hair}` are the A2UI divider and the leader-line rule; `{colors.inset-hair}`
is a card's crease; `{colors.lift-near}`, `{colors.lift-far}` and `{colors.lift-pin}` are
the three depths of drop; `{colors.scrim}` is the dialog's veil. None of them is ever a
tinted shadow — see The Black-Shadow Rule.

### Named Rules
**The One Ink Rule.** There is exactly one hue. Orange on black, cream for reading. A new
state, severity, status or category gets a mark, a weight or a cell count — never a second
hue.

**The Three Fields Rule.** Orange appears as whole fields, not as scattered accents, and
there are three of them: the rail, the fold's severity panel, and the bin. Measured, they
hold 25% of the full page, 18% of the desktop first viewport and 19% of the mobile one.
This is the named translation of the world's "orange holds a third of any screen": a
literal third above the desktop fold would need a tinted window or a second hue, and both
are forbidden here — the windows are the only light surfaces and there is one ink. The
fields are the commitment; the percentage is what those fields happen to measure. A fourth
field is a system change, not a styling choice.

**The Two Grounds Rule.** Every text tint belongs to one ground. Orange-family tints
(`label`, `muted`, `muted-warm`, `sheet-muted`) are for the black sheet; the
`on-window-*` and `window-ink-*` tints are for cream; the `on-flag-*` tints and
`flag-text` are for an orange field. Never move a tint across grounds to save a token:
`flag` on cream fails, which is why `on-window-accent` exists, and `window` cream on
orange is reserved for marks rather than for reading. (The name predates the third field;
the rule is one ground per tint, and there are now three grounds.)

**The Punch-Through Rule.** A refusal is the sheet showing through — `background: sheet`,
text in `label`. Refusal is never red and never dimmed.

## Typography

**Display Font:** Archivo Narrow (self-hosted, `fonts/archivo-narrow-latin.woff2` and
`archivo-narrow-latin-ext.woff2`, variable weight 400–700, `font-display: swap`, with
Helvetica Neue Condensed as the fallback)
**Body Font:** the same face. There is one family on the page.
**Label/Mono Font:** none. `pre` and `code` inherit the condensed grotesk and gain weight
instead of a monospace face; numerals are `tabular-nums` globally, which is what keeps the
elapsed clock and the frame offsets from jittering.

**Character:** A condensed industrial grotesk used the way a cutting bench uses a marker —
wide tracking and caps for anything that labels, tight caps for anything that ranks,
normal case only for prose that is meant to be read.

### Hierarchy
- **Display** (700, `clamp(44px, 7vw, 88px)`, line-height 0.92, `-0.03em`, uppercase): the
  severity mark, once per page, set in `flag-text` on the orange panel. The only type above
  body size, and the only place negative tracking appears.
- **Body** (400, 17px, 1.45, `0.01em`): all running prose — the streamed record
  (line-height 1.52, max 68ch), A2UI text (max 70ch), notes (34–66ch), the sheet dialog's
  payload. The size does not change at any breakpoint.
- **Body strong** (700, body size, sentence case, `0.005em`): the two places weight carries
  rank — an A2UI lede, and the one record block still arriving (`.msg:has(.caret)`), set
  against 400 for every settled block. Same size, same case, more weight.
- **Label** (400, 11px, `0.2em`, uppercase): section ticks, slate keys, field labels,
  legend, leader lines, pin reasons, captions, the frame's time and kind. Tracking varies
  by role between `0.02em` and `0.22em` — tighter where it has to fit a 74px cell, widest
  on section ticks.
- **Strong label** (700, 11px, `0.14em`, uppercase): buttons.

### Named Rules
**The Three Sizes Rule.** Label (11px), body (17px), and one display mark. Nothing else.
This is the named translation of the world's "one size throughout": a page carrying both
frame ticks and running prose cannot hold one literal size and stay readable, so the
discipline moved to rank-by-cell-count.

**The Rank-By-Cell-Count Rule.** Importance is expressed in frame cells, weight and caps.
A window spans `calc(var(--pitch) * 15)`; a lede goes 700 at body size. Do not add a type
step to make something feel bigger — give it more cells.

**The Rank-By-Weight Rule.** Within one size, 700 against 400 is the whole hierarchy, and
it is allowed to be live: the record block still arriving is 700, every settled block
drops to 400, so the thesis of the page moves with the stream. This exists because The
Three Sizes Rule forbids a fourth size for exactly the thing the page is about. Weight is
the only property allowed to carry rank this way — never opacity, never a hue.

**The Sentence-Case Rule.** Caps are for labels: ticks, slate keys, field labels, buttons,
legends, leader lines, frame kinds, captions, the display mark. Everything inside a punched
window that is meant to be *read* stays in sentence case, including a lede, which ranks by
weight alone.

## Layout

The layout's unit is `--pitch` (74px), the width of one frame on the rail. It is used
twice: as the frame's own width, and as the module against which every content column is
measured. The record column and the A2UI surface both cap at `calc(var(--pitch) * 15)`.
Sizes are stated in cells, never in arbitrary pixels or percentages.

The page is a vertical stack of full-bleed bands, not a grid of cards: a header band
(`auto 1fr minmax(320px, 42%)`, baseline-aligned to its bottom edge, closed by a hairline
`flag-deep` rule), the rail block at a fixed `--rail-h` of 132px with its spent runs hung
under it, the fold (record window + severity panel, `grid-template-columns: minmax(0,
calc(pitch*15)) 1fr`, 34px gutter, the panel `align-self: stretch` so the orange runs the
fold's full height), the surface band, and the bin. Horizontal gutters are 28px
throughout, 14–16px below 900px.
Vertical rhythm comes from the tick-heading pattern — a label-size heading padded
`26px 28px 9px` above whatever it names.

The rail is a horizontally scrolling strip with `scroll-snap-type: x mandatory` and
`scroll-snap-align: center` per frame, its own scrollbar hidden, drag-to-scrub plus arrow
keys. Sprocket perforations are painted as repeating SVG background images on the strip
itself, top and bottom, so they run the strip's full scrolled length instead of stopping
at the viewport edge.

**Adaptation (max-width: 900px).** The breakpoint drops frame *count*, never frame size:
`--pitch` is untouched and the rail keeps its 132px height, so a narrow screen simply
shows fewer cells. The fold collapses to one column (the severity panel moving below the
record rather than shrinking), the A2UI leader-line gutter (15ch, a third of a 414px
measure) collapses so tags run inline under their component, and gutters shrink to
14–16px. No type size and no mark changes at the breakpoint.

**Reduced motion.** `prefers-reduced-motion: reduce` removes the frame thread-in, the pin
swing, the caret blink and the button transition, and sets the rail to `scroll-behavior:
auto`. Everything the world needs to read survives as static marks.

### Named Rules
**The Pitch Rule.** `--pitch` is the layout module. Express a width as a multiple of it or
as a `ch` measure; never as a bare percentage.

**The Fewer-Cells Rule.** Narrow screens reduce how many cells are visible. They never
shrink a cell, a mark or the rail.

## Elevation & Depth

Nothing on this page floats. Depth comes from the metaphor of material: a window is
*punched through* the sheet, so its only edge is the cut itself — a 2px hard black lip
below it plus a wide soft drop, and no border. Shadows exist to say "this was cut out of
that", which is why they are always black on black and never carry the ink.

### Shadow Vocabulary
Every value below is composed from the named structural alphas; no shadow carries a
literal hex.
- **Cut edge** (`box-shadow: 0 2px 0 0 {colors.lift-near}, 0 14px 30px -14px
  {colors.lift-far}`): the only treatment a punched window gets, and always the pair —
  the hard 2px lip is the cut, the soft drop is the depth behind it. Replaces borders
  entirely.
- **Inset hairline** (`box-shadow: inset 0 0 0 1px {colors.inset-hair}`, or `flag-deep` on
  a pin where the crease has to be visible on black): a card's or pin's own edge, drawn
  inside so it reads as a crease rather than a frame.
- **Hanging drop** (`box-shadow: 0 10px 22px -12px {colors.lift-pin}`): a pin, which hangs
  from a nail and swings once on arrival.
- **Sheet lift** (`box-shadow: 0 24px 60px -20px {colors.lift-far}`): the frame dialog over
  its `{colors.scrim}` veil.

### Named Rules
**The Cut-Edge Rule.** A light surface has no border; it has a cut. Use the cut-edge shadow
pair and nothing else. No outlined cards, no 1px cream rules around a window.

**The Black-Shadow Rule.** Shadows are black at low alpha. There is no coloured glow, no
orange halo and no offset hard shadow used decoratively.

## Shapes

Every corner is square. `border-radius: 0` is set explicitly on buttons and inputs so a UA
default cannot creep in, and the only curves in the system are literal objects: the 7px
nail head on a pin (`border-radius: 50%`) and the 2px rounding on the sprocket holes in
the strip's SVG.

The recurring silhouettes are all cut-or-marked rather than drawn: the 74px frame cell with
a `{colors.cut-edge}` hairline on its right edge; the punched window; the folded corner flag, built
as a 15px transparent-left / cream-top border triangle; the tape band, a hard-stopped
`linear-gradient` from 56% to 74% with no feathering; the grease cross, two 2px
`border-top` rules rotated ±38°; the leader line, a 22px hairline with the label set 30px
in. Borders when they exist are `--hair` (1px) and read as scored lines.

## Components

### Buttons
- **Shape:** square (0 radius), no border.
- **Primary:** flag orange ground, near-black label, label-size 700 caps at `0.14em`,
  padding `9px 20px`. Used for the one real action per band.
- **Hover / Focus:** ground lifts to hot flag over 0.18s on the world's ease
  (`cubic-bezier(0.16, 1, 0.3, 1)`); focus takes the global 2px flag ring at 3px offset.
- **Disabled:** deep flag ground with `on-flag-disabled` text and `cursor: progress` while a run is
  in flight — the button says "working", it does not disappear.
- **On-flag inversion:** inside the bin (an orange ground), the same button inverts to a
  sheet-black ground with orange text, hovering to sheet-lift. This is the only inversion
  in the system and it exists because orange-on-orange has no contrast.

### Inputs / Fields
- **Style:** a punched well — `sheet-lift` ground, 1px `flag-deep` border, 0 radius, 8/10px
  padding, body size, `font: inherit`. Its label sits above in label-size orange caps.
- **Focus:** border goes to full flag and the focus ring tightens to a 1px offset so the
  ring hugs the well.
- **Placeholder:** `sheet-muted`, the only use of that tone.

### Cards / Containers
- **Windows** are the containers. Cream ground, window ink, no radius, no border, the
  cut-edge shadow, 22–26px internal padding, content capped at 62–70ch.
- **A2UI cards** sit inside a window on `card-window` cream with an inset hairline, padding
  `20px 22px`, laid out as `minmax(0, 1fr) 15ch` so every child can hang a leader line in
  the right-hand gutter.

### Navigation
There is no nav. The **select rail** is the only navigational surface: a flag-orange
perforated band, 132px tall, of 74px frames, each a `<button>` carrying its elapsed offset
in `on-flag-ink` label size over its event kind in label-size 700 caps. Frames thread in
from the right (`translateX(26px)` + fade, 0.5s). Hover is a `cut-wash` darkening — not a
colour change. Focus pulls the ring inside the cell (`outline-offset: -3px`). Clicking a
frame opens the sheet dialog with that event's raw payload.

### Stream state cell
The one indicator in the header slate that reports a failed run, and it reports it by
treatment rather than by hue, since there is only one hue. Four states on the same
label/value pair: **idle** in `muted` (recessed), **open** in `flag` (live), **closed** in
`window` cream (the slate's default value treatment, so a finished run reads as ordinary),
and **failed** inverted — `window` cream on a `flag-deep` ground with `0 6px` of padding,
the only filled text cell on the page. Failure is the one state that takes a box, which is
why nothing else may.

### Spent runs
Finished runs hang below the rail instead of being cleared: one row per run in label-size
`muted-warm` caps (`run 003 · 24 frames · 8.41s`), followed by a miniature of that run's
strip — one 7×15px cell per frame in `flag-deep`, with struck frames rendered in `muted`
so a closed run's shape stays readable at a twelfth of the size. The list hides itself
when empty (`.spent:empty { display: none }`). The miniature is the rail's own geometry
reduced, never a chart.

### The Marks (signature component)
The system's core vocabulary. Four marks, no hues, each a physical gesture, each with a
legend swatch (`.mk-*`) drawn from the same geometry so the legend cannot drift from the
thing it explains:
- **Struck** (`.frame.struck`) — a grease cross, two 2px cream rules at ±38°, inset 12%/14%.
  The run closed.
- **Taped** (`.frame.taped`) — a hard-edged cream band across the lower third. State
  committed.
- **Flagged** (`.frame.flagged`) — a 15px folded cream corner, top-right. The live edge;
  exactly one frame carries it at a time.
- **Punched** (`.frame.punched`) — the cell knocked back to sheet black with `label` text.
  Refused.

### The Severity Panel (signature component)
The fold's right column is the second orange field: a flag-ground panel stretched to the
fold's full height, padding `18px 22px 22px`, its tick and its note in `on-flag-ink`. The
mark itself is one display word in `flag-text` — dark on orange, `clamp(44px, 7vw, 88px)` —
struck by hand as the level rises: `medium` and `high` add a 5px `window`-cream
`border-top` rotated −3.2°, and `high` adds an inset dark wash at the baseline
(`inset 0 -14px 0 0 #14060022`). Rank is stroke count, not hue. Unset, the word is an em
dash in `on-flag-idle`. The grease strike is cream because a mark is always window
material; the type it crosses is dark because it sits on the field.

### Leader lines (signature component)
Every A2UI node names itself in the card's right gutter: a 22px hairline rule, then the
component type in 700 `tag-strong`, then its id, variant, child count and provenance, all at
label size with `0.17em` tracking. Below 900px the gutter collapses and the leader runs
inline. This is what makes the component tree read as data rather than decoration.

### Pins (signature component)
A refused component hangs in the bin: a `sheet-lift` body with a `flag-deep` inset
hairline, a 7px orange nail head above it and a hairline string between, swinging once on
arrival (`rotate(-11deg)` → settled, 1.5s, `transform-origin: 12px -14px`). The kind is
body-size 700 orange caps; the reason is label-size muted caps. Inside the bin's orange
ground the pin inverts to sheet black.

### The Sheet Dialog
A fixed `{colors.scrim}` veil with a centred cream panel, `min(760px, 100%)` wide, max 80vh,
the sheet-lift shadow, no radius. Its heading is label-size on-window-muted caps; its
payload is a `pre` that inherits the condensed face at body size with `white-space:
pre-wrap`. `.sheet[hidden] { display: none }` is required because the panel's `display:
grid` would otherwise defeat the `hidden` attribute.

### Browser surfaces
The system themes what the browser normally owns, so nothing arrives in default blue:
`::selection` is flag on flag-text, `:focus-visible` is a 2px flag ring at 3px offset
globally, scrollbars are `flag-deep` thumbs on the sheet with a flag hover and a 3px sheet
border reading as a gap, and `font-variant-numeric: tabular-nums` is set on `body`.

## Do's and Don'ts

### Do:
- **Do** express a new state as a mark — a cross, a band, a fold, a punch — in `grease`
  cream, and add its matching `.mk-*` legend swatch in the same geometry.
- **Do** size content columns in frame cells (`calc(var(--pitch) * N)`) or in `ch`.
- **Do** pick the text tint by ground: `label` / `muted` / `muted-warm` on black,
  `window-ink` / `window-ink-soft` / `on-window-muted` / `on-window-accent` on cream.
- **Do** use `on-window-accent` when orange has to appear on a cream window.
- **Do** give light surfaces the cut-edge shadow pair instead of a border.
- **Do** keep type to label (11px), body (17px) and the one display mark; rank by weight,
  caps and cell count.
- **Do** keep `border-radius: 0` explicit on form controls.
- **Do** invert a control to sheet black on orange ground, as the bin's probe button does.
- **Do** set `font-variant-numeric: tabular-nums` on anything counting, and leave `pre` and
  `code` in the condensed face with weight as their only distinction.
- **Do** keep the A2UI component map a closed set. `RENDERABLE = {Card, Column, Row, Text,
  Divider}` is a security boundary, not a styling convenience: anything outside it becomes
  an inert label plus a pin in the bin, and the visual treatment of a refusal (punch-through
  black, label orange, no widget chrome) is what makes the inertness visible. Adding a
  component to that set is a security decision, and a component that carries an action or a
  script never enters it.
- **Do** keep every animation inside the `prefers-reduced-motion` block's reach.

### Don't:
- **Don't** introduce a second hue. No green, no red, no amber, no status palette.
- **Don't** signal state with colour, opacity or a dot. Marks only.
- **Don't** put flag orange text on a cream window, or a `window`-ground tint on black.
- **Don't** add a type size, or scale something up to make it feel important — give it
  more cells.
- **Don't** border a window, or draw a rule in cream around a light surface.
- **Don't** add a coloured shadow, glow or halo; shadows are black at low alpha.
- **Don't** round a corner. The only curves are a nail head and a sprocket hole.
- **Don't** shrink `--pitch`, the rail height, or a mark at a breakpoint; show fewer cells.
- **Don't** render a server-named component by falling back to a generic widget, and don't
  hide a refusal — the bin being visible and empty is a claim the page is making.
- **Don't** add a second type family, a monospace face, or a web-font fetch; the two woff2
  subsets are self-hosted and the repo has no build step.
