"use strict";

// The explainer pages. Diagrams are authored SVG in the page's own tokens rather than a
// generated image, so they theme with everything else and ship no build step. Every
// count and name is fetched from GET /architecture, which reads the real objects - a
// page describing a system is the thing most likely to rot, and a diagram claiming "18
// components" is a lie the moment someone adds a nineteenth.

const SVG = "http://www.w3.org/2000/svg";

let facts = null;

async function architecture() {
  if (!facts) facts = await (await fetch("architecture")).json();

  return facts;
}

/* ------------------------------------------------------------------ drawing */

function svg(viewBox, label) {
  const node = document.createElementNS(SVG, "svg");

  node.setAttribute("viewBox", viewBox);
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", label);
  node.classList.add("diagram");

  return node;
}

function shape(tag, attrs) {
  const node = document.createElementNS(SVG, tag);

  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, String(value));
  }

  return node;
}

function label(x, y, text, kind = "") {
  const node = shape("text", { x, y, class: `dlabel ${kind}`.trim() });

  node.textContent = text;

  return node;
}

function box(x, y, w, h, kind = "") {
  return shape("rect", { x, y, width: w, height: h, rx: 8, class: `dbox ${kind}`.trim() });
}

// a single arrow marker, defined once per diagram that needs one
function arrowDefs() {
  const defs = document.createElementNS(SVG, "defs");
  const marker = shape("marker", {
    id: "arrow",
    viewBox: "0 0 10 10",
    refX: 9,
    refY: 5,
    markerWidth: 5,
    markerHeight: 5,
    orient: "auto-start-reverse",
  });

  marker.appendChild(shape("path", { d: "M0,1 L9,5 L0,9", class: "dhead" }));
  defs.appendChild(marker);

  return defs;
}

function arrow(x1, y1, x2, y2, kind = "") {
  return shape("line", {
    x1, y1, x2, y2,
    class: `darrow ${kind}`.trim(),
    "marker-end": "url(#arrow)",
  });
}

/* ------------------------------------------------------------- the diagrams */

function stackDiagram() {
  const node = svg("0 0 760 290", "Three protocols stacked: DSPy decides what to say, "
    + "A2UI describes what to show, AG-UI carries it to the browser");
  const rows = [
    ["DSPy", "decides what to say", "a typed Signature", 20],
    ["A2UI", "describes what to show", "validated data, never code", 95],
    ["AG-UI", "carries it to the client", "a CUSTOM event in the run stream", 170],
  ];

  node.appendChild(arrowDefs());

  for (const [name, role, how, y] of rows) {
    node.appendChild(box(20, y, 720, 58));
    node.appendChild(label(40, y + 25, name, "strong"));
    node.appendChild(label(140, y + 25, role));
    node.appendChild(label(140, y + 44, how, "dim"));

    if (y < 170) node.appendChild(arrow(380, y + 58, 380, y + 75));
  }

  node.appendChild(arrow(380, 228, 380, 245));
  node.appendChild(box(20, 245, 720, 38, "ghost"));
  node.appendChild(label(40, 269, "the browser", "strong"));
  node.appendChild(
    label(140, 269, "parses the SSE itself and resolves the flat list into DOM", "dim")
  );

  return node;
}

function runDiagram() {
  const node = svg("0 0 760 330", "A compose run as a pipeline: the model streams JSON, "
    + "complete_objects finds each whole object, the union validates it, this code maps "
    + "it to components, and the browser appends the fragment on arrival");
  const stages = [
    ["the model", "streams `blocks` as JSON text, a token at a time", "ghost"],
    ["complete_objects", "finds one whole object — braces, respecting strings", ""],
    ["Block union", "pydantic validates it, or it is skipped and counted", ""],
    ["block_fragment", "becomes components under their own prefixed root id", ""],
    ["CUSTOM a2ui.surface.block", "one fragment on the wire, per block", ""],
    ["the browser", "resolves it and appends — drawn on arrival", "ghost"],
  ];

  node.appendChild(arrowDefs());

  stages.forEach(([name, what, kind], index) => {
    const y = 16 + index * 48;

    node.appendChild(box(20, y, 600, 38, kind));
    node.appendChild(label(36, y + 17, name, "strong"));
    node.appendChild(label(36, y + 31, what, "dim"));

    if (index < stages.length - 1) node.appendChild(arrow(320, y + 38, 320, y + 46));
  });

  // the repeat: stages two to five run once per block, not once per run
  node.appendChild(
    shape("path", {
      d: "M640,70 h40 v196 h-40",
      class: "dbracket",
    })
  );
  node.appendChild(label(690, 160, "once per", "dim"));
  node.appendChild(label(690, 176, "block", "dim"));
  node.appendChild(label(20, 322, "nothing is delayed — the pacing is the model's", "dim"));

  return node;
}

function gatesDiagram() {
  const node = svg("0 0 760 250", "Model output passes a union check, a mapping, a URL "
    + "gate and the renderer's closed component set before anything is drawn");
  const stages = [
    ["the model", "names a kind and fills it", "ghost"],
    ["pydantic", "unknown kind refused", ""],
    ["this code", "picks the component", ""],
    ["url gate", "http(s), media same-origin", ""],
    ["renderer", "closed catalog, closed actions", ""],
  ];

  node.appendChild(arrowDefs());

  stages.forEach(([name, what, kind], index) => {
    const y = 20 + index * 45;

    node.appendChild(box(20, y, 460, 36, kind));
    node.appendChild(label(36, y + 23, name, "strong"));
    node.appendChild(label(150, y + 23, what, "dim"));

    if (index < stages.length - 1) node.appendChild(arrow(250, y + 36, 250, y + 43));
  });

  node.appendChild(box(510, 65, 230, 126, "ghost"));
  node.appendChild(label(528, 90, "refused, and said so", "strong"));
  node.appendChild(label(528, 114, "a label, never behaviour", "dim"));
  node.appendChild(label(528, 136, "listed under the surface", "dim"));
  node.appendChild(label(528, 158, "an off-origin image is", "dim"));
  node.appendChild(label(528, 176, "never fetched at all", "dim"));
  node.appendChild(arrow(480, 128, 505, 128));

  return node;
}

/* ------------------------------------------------------- building the pages */

function article(title, lede) {
  const wrap = document.createElement("article");
  const head = document.createElement("h2");
  const intro = document.createElement("p");

  wrap.className = "explainer";
  head.textContent = title;
  intro.className = "lede";
  intro.textContent = lede;
  wrap.append(head, intro);

  return wrap;
}

function para(wrap, text) {
  const node = document.createElement("p");

  node.textContent = text;
  wrap.appendChild(node);

  return node;
}

function subhead(wrap, text) {
  const node = document.createElement("h3");

  node.textContent = text;
  wrap.appendChild(node);
}

function table(wrap, headers, rows) {
  const node = document.createElement("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  const body = document.createElement("tbody");

  node.className = "facts-table";

  for (const text of headers) {
    const cell = document.createElement("th");

    cell.textContent = text;
    headRow.appendChild(cell);
  }

  head.appendChild(headRow);

  for (const row of rows) {
    const line = document.createElement("tr");

    for (const text of row) {
      const cell = document.createElement("td");

      cell.textContent = text;
      line.appendChild(cell);
    }

    body.appendChild(line);
  }

  node.append(head, body);
  wrap.appendChild(node);
}

function chips(wrap, items) {
  const list = document.createElement("ul");

  list.className = "name-chips";

  for (const item of items) {
    const entry = document.createElement("li");

    entry.textContent = item;
    list.appendChild(entry);
  }

  wrap.appendChild(list);
}

/* ------------------------------------------------------------- the four pages */

const PAGES = [
  {
    id: "stack",
    name: "The three protocols",
    hint: "what each one decides, and why they stack",
    build(data) {
      const wrap = article(
        "Three protocols, one run",
        "They stack rather than compete. Each answers a different question, and the "
          + "reason to use all three is that no one of them answers the other two."
      );

      wrap.appendChild(stackDiagram());
      para(
        wrap,
        "The division matters most at the middle layer. A2UI carries validated data, "
          + "never code — so the worst a hallucinated or injected field can do is put "
          + "wrong text inside a component this client already knows how to draw. It "
          + "cannot introduce a widget, a script, or a link nobody sanctioned."
      );
      para(
        wrap,
        "AG-UI is deliberately boring by comparison: any HTTP endpoint that accepts a "
          + "RunAgentInput and streams AG-UI events is an AG-UI agent. A2UI payloads "
          + "travel as CUSTOM events, which is where AG-UI's own docs put generative-UI "
          + "specs rather than giving them a dedicated type."
      );

      subhead(wrap, "What it runs on");
      table(
        wrap,
        ["piece", "what", "why"],
        [
          [
            "server",
            data.runtime.server,
            "spawns its workers, so the app is built in the worker, not handed to it",
          ],
          [
            "event loop",
            data.runtime.loop,
            "registered in the console entry module: granian builds the loop before it "
              + "imports the app, and a package __main__ is never re-imported in a "
              + "spawned worker",
          ],
        ]
      );

      subhead(wrap, "Which model does what");
      table(
        wrap,
        ["role", "model", "why"],
        [
          ["main", data.models.main, "every route except the two below"],
          [
            "sub",
            data.models.sub,
            "RLM sub-queries and GEPA reflection, where the call count is high",
          ],
          [
            "compose budget",
            `${data.models.compose_max_tokens} tokens`,
            "1024 truncates a composed surface mid-block",
          ],
        ]
      );

      subhead(wrap, `The ${data.routes.length} demo routes`);
      table(
        wrap,
        ["route", "demo", "what it shows"],
        data.routes.map((route) => [route.path, route.demo, route.shows])
      );

      return wrap;
    },
  },
  {
    id: "run",
    name: "One run, end to end",
    hint: "how a composed surface is built while it arrives",
    build(data) {
      const wrap = article(
        "One /compose run, end to end",
        "A2UI serialises to a flat, id-referencing component list rather than a nested "
          + "tree. That is what makes progressive rendering possible, and this route is "
          + "where the claim is cashed instead of repeated."
      );

      wrap.appendChild(runDiagram());
      para(
        wrap,
        "The model streams its blocks as JSON text, so a block is only safe to draw "
          + "once its closing brace has arrived. The scanner has to respect strings, or "
          + "a brace inside a block's own text would close it early. Each complete "
          + "object is validated against the union, mapped to components, and sent as "
          + "its own fragment."
      );
      para(
        wrap,
        "Fragment ids are re-prefixed — b0__text_1, b1__text_1 — because the builder "
          + "always names a tree's root `root`. Without that, block 2 would silently "
          + "overwrite block 1's nodes and the client would resolve the wrong one."
      );

      subhead(wrap, "One asymmetry worth knowing");
      para(
        wrap,
        "This path is more tolerant than DSPy's own. A fragment only needs itself to "
          + "be valid; DSPy's final parse needs every block valid to build the "
          + "Prediction. So a surface can be drawn that the Prediction cannot "
          + "represent. When that happens the run closes with the reason rather than "
          + "discarding what was already on screen — but only if blocks were drawn. A "
          + "stream that dies before the first one still reports RUN_ERROR, because "
          + "there is nothing to have earned the tolerance."
      );

      subhead(wrap, "The fields this route streams");
      chips(wrap, data.streamed_fields);
      para(
        wrap,
        "severity and source precede blocks in the signature, so the header is already "
          + "complete by the time the first block closes."
      );

      subhead(wrap, "Which routes stream, and into what");
      table(
        wrap,
        ["route", "translation", "streams"],
        data.routes.map((route) => [route.path, route.translation, route.streams])
      );
      para(
        wrap,
        "Two of those translations are the comparison worth having: the same DSPy "
          + "stream becomes AG-UI text messages on one route and A2UI components on "
          + "another. Both sit on the same runner.astream."
      );

      return wrap;
    },
  },
  {
    id: "closed",
    name: "What stays closed",
    hint: "the gates, and the one that shipped wrong",
    build(data) {
      const wrap = article(
        "What stays closed, and why",
        "The renderer draws the whole A2UI basic catalog. The point of a closed set was "
          + "never that it be small: a surface should be refused for naming something "
          + "that does not exist, not for using the catalog it was given."
      );

      wrap.appendChild(gatesDiagram());
      subhead(wrap, "Five surfaces for attack, five gates");
      table(
        wrap,
        ["what arrives", "the gate", "where"],
        data.gates.map((gate) => [gate.attack, gate.gate, gate.when])
      );

      subhead(wrap, "The one that shipped wrong");
      para(
        wrap,
        "The media row was a real bug, and the prompt-injection demo is what caught "
          + "it. The first version of the gate allowed any http(s) host, so an injected "
          + "tracking pixel actually fetched: the page looked correct while telling "
          + "that host the operator had opened the surface. A link waits for a click "
          + "and an <img src> does not, which makes them different questions wearing "
          + "the same shape. Media is now same-origin only on both sides, and a "
          + "browser-level assertion in the test suite confirms no request escapes."
      );

      subhead(wrap, `${data.catalog.total} components the client draws`);
      para(wrap, "Containers hold other components; the rest are leaves.");
      chips(wrap, data.catalog.containers);
      chips(wrap, data.catalog.inputs);
      chips(wrap, [...data.catalog.media, ...data.catalog.other]);

      subhead(wrap, `${data.blocks.total} blocks the model may choose from`);
      para(
        wrap,
        "This is the vocabulary, not the catalog: the model names a block and this code "
          + "decides which component it becomes. Anything outside the union is rejected "
          + "by pydantic before any UI exists, and at most "
          + `${data.blocks.cap} blocks are drawn.`
      );
      chips(wrap, data.blocks.kinds);

      subhead(wrap, `${data.actions.total} actions a button may ask for`);
      para(
        wrap,
        "A free-form string here would hand an injection an arbitrary callback. The "
          + "client runs nothing outside this list and draws the rest struck through."
      );
      chips(wrap, data.actions.names);

      return wrap;
    },
  },
  {
    id: "findings",
    name: "What this prototype found",
    hint: "the DSPy 3.5 facts worth keeping",
    build(data) {
      const wrap = article(
        "What this prototype found",
        "The demos are the visible part. These are the things that cost real time to "
          + "learn, several of which were shipped broken first."
      );

      subhead(wrap, "dspy.streamify is single use");
      para(
        wrap,
        "Its StreamListener keeps per-run state, so a reused one yields zero deltas on "
          + "every run after the first, whatever the prompt. Measured 42 deltas, then 0, "
          + "then 0 on a shared callable against 43 and 44 on fresh ones. Both streaming "
          + "routes build theirs per request. This shipped broken in three pull requests "
          + "before it was caught, because a page with no typing looks like a slow model."
      );

      subhead(wrap, "Async training is still impossible in 3.5");
      para(
        wrap,
        "dspy.Evaluate contains no acall or aforward, and GEPA monkeypatches "
          + "program.forward to capture traces. So a module that only defines aforward "
          + "is never optimised at all — the patch lands on an attribute nothing calls. "
          + "If your modules are async in production, optimising them still needs a sync "
          + "shim, and that shim is the thing you ship."
      );

      subhead(wrap, "A structured field does stream");
      para(
        wrap,
        "Which is what made progressive rendering real rather than staged: 253 chunks "
          + "and roughly 3,000 characters of JSON over 19 seconds, the first arriving at "
          + "4 seconds. Had it arrived in one piece, the only honest options would have "
          + "been to say so or to split the call."
      );

      subhead(wrap, "RLM needs a JSON adapter");
      para(
        wrap,
        "RLM asks the model for code, and the newer models answer with a bare fenced "
          + "block carrying no field markers — so a strict ChatAdapter raises before any "
          + "code runs. Leaving the JSON fallback on works and costs two calls; naming "
          + "JSONAdapter costs one. Measured 7.7 seconds against 12.4. This was broken "
          + "for a while behind a cache hit from an older model, which is why the suite "
          + "now runs with the cache off."
      );

      subhead(wrap, "Provider tool support is not on the critical path");
      para(
        wrap,
        "request.tools is empty on every ReAct call: in 3.5 the tools travel as prompt "
          + "text, not as a provider tool spec. So a text-only engine runs ReAct, RLM "
          + "and Flex perfectly well, and an engine that refuses toolConfig still drives "
          + "a full agent loop."
      );

      subhead(wrap, "The newer models deprecate temperature");
      para(
        wrap,
        "Bedrock Converse answers “temperature is deprecated for this model” to "
          + "any explicit value, and litellm accepts only 1. A default of 0.0 does not "
          + "merely reduce variety, it makes the model unusable. Nothing is sent now, "
          + "which is what dspy.LM already does when the value is None."
      );

      subhead(wrap, "Counting is what code is for");
      para(
        wrap,
        `Over ${data.scenarios.rlm_records.toLocaleString()} records, RLM reported the `
          + "median exactly while one prompt holding every record guessed. Both answers "
          + "are scored here against a figure this package computes, so neither is being "
          + "graded by another model — and the verdict copy covers the runs where RLM "
          + "loses, because a demo that can only report a win is an advert."
      );

      return wrap;
    },
  },
];
