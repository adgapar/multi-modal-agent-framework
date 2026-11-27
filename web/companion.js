// The companion link: connects to the call session, reports that it was opened,
// and shows the current page — either the author's HTML view (in an iframe that
// uses companion-sdk.js) or the built-in UI generated from the page spec.
const sessionId = location.pathname.split("/").pop();
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
};

let ws;
let state = null;
let seq = 0;
const pending = new Map();
let viewSrc = null;
let viewReady = false;
const drafts = {}; // unsaved typed values, per page

function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 2600);
}

function send(action, inputs = {}, page = state.current.id, token = state.page_token) {
  const req = `s${++seq}`;
  ws.send(JSON.stringify({ type: "action", req, action, inputs, page, page_token: token }));
  return new Promise((resolve) => pending.set(req, resolve));
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/companion/${sessionId}`);
  ws.onopen = () => {
    ws.send(JSON.stringify({ type: "opened" }));
    $("status").textContent = "Connected";
    $("status").classList.remove("off");
  };
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "state") {
      state = msg.state;
      render();
    } else if (msg.type === "result") {
      pending.get(msg.req)?.(msg);
      pending.delete(msg.req);
      if (msg.status === "stale") toast("The screen was already updated.");
    }
  };
  ws.onclose = (event) => {
    $("status").textContent = "Disconnected";
    $("status").classList.add("off");
    if (event.code !== 4404) setTimeout(connect, 1500);
    else $("builtin").replaceChildren(el("p", { className: "muted" }, "This link has expired."));
  };
}

function reportVisibility(visible) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "visibility", visible }));
}
document.addEventListener("visibilitychange", () => reportVisibility(document.visibilityState === "visible"));

// The call simulator's phone hides this page in an iframe, which the browser
// doesn't count as hidden, so the simulator says so itself.
window.addEventListener("message", (event) => {
  const msg = event.data;
  if (event.source === window.parent && event.origin === location.origin && msg?.source === "phone-sim") {
    reportVisibility(Boolean(msg.visible));
  }
});

// ------------------------------------------------------------- custom views
window.addEventListener("message", async (event) => {
  const msg = event.data;
  if (!msg || msg.source !== "companion-view" || event.source !== $("view").contentWindow) return;
  if (msg.type === "ready") {
    viewReady = true;
    postState();
  } else if (msg.type === "action") {
    const result = await send(msg.action, msg.inputs, msg.page, msg.page_token);
    $("view").contentWindow.postMessage({ source: "companion", type: "result", ...result, req: msg.req }, "*");
  }
});

function postState() {
  if (viewReady && state) $("view").contentWindow.postMessage({ source: "companion", type: "state", state }, "*");
}

// ------------------------------------------------------------------- render
function render() {
  $("brand").textContent = state.flow.title;
  const status = $("status");
  status.textContent = state.call_active ? "On call" : "Connected";
  renderSteps();
  const view = state.current.view;
  if (view) {
    const src = `/flows/${state.flow.id}/${view}`;
    $("builtin").replaceChildren();
    $("view").hidden = false;
    if (src !== viewSrc) {
      viewSrc = src;
      viewReady = false;
      $("view").src = src;
    } else {
      postState();
    }
  } else {
    $("view").hidden = true;
    viewSrc = null;
    renderBuiltin();
  }
}

function renderSteps() {
  const pages = state.flow.pages.filter((p) => !p.terminal);
  const index = state.current.terminal ? pages.length : pages.findIndex((p) => p.id === state.page);
  $("steps").replaceChildren(...pages.map((_, i) => el("span", { className: i <= index ? "done" : "" })));
}

function prettify(key) {
  return key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function describe(item) {
  if (item === null || typeof item !== "object") return String(item);
  return Object.entries(item)
    .filter(([k]) => k !== "name")
    .map(([, v]) => v)
    .join(" · ");
}

// Find the data entry that describes a choice option, e.g. data.slots[i].name === "Morning".
function detailsFor(option, data) {
  for (const value of Object.values(data || {})) {
    if (!Array.isArray(value)) continue;
    const hit = value.find((v) => v && typeof v === "object" && String(v.name).toLowerCase() === option.toLowerCase());
    if (hit) return describe(hit);
  }
  return "";
}

function summary(rows) {
  const dl = el("dl", { className: "summary" });
  for (const [k, v] of rows) dl.append(el("div", {}, el("dt", {}, k), el("dd", {}, String(v))));
  return dl;
}

let lastRendered = null;

function renderBuiltin() {
  const page = state.current;
  const root = $("builtin");
  const nodes = [];
  if (page.terminal) nodes.push(el("div", { className: "done-mark" }, "✓"));
  nodes.push(el("h1", { className: "page-title" }, page.title));
  if (page.description) nodes.push(el("p", { className: "page-desc" }, page.description));

  // Actions with exactly one choice input become a list of tappable options.
  const choiceActions = page.actions.filter((a) => {
    const inputs = Object.values(a.inputs || {});
    return inputs.length === 1 && inputs[0].type === "choice";
  });
  const usedData = new Set();
  for (const action of choiceActions) {
    const [name, input] = Object.entries(action.inputs)[0];
    const chosen = page.values[name];
    const list = el("div", { className: "options" });
    for (const option of input.options) {
      const details = detailsFor(option, page.data);
      list.append(
        el(
          "button",
          {
            className: "option" + (chosen === option ? " selected" : ""),
            onclick: async () => {
              const res = await send(action.id, { [name]: option });
              if (res.status === "invalid") toast(res.message);
            },
          },
          el("strong", {}, option),
          details && el("small", {}, details),
        ),
      );
    }
    nodes.push(list);
    Object.entries(page.data || {}).forEach(([k, v]) => Array.isArray(v) && usedData.add(k));
  }

  // Other data is shown as a simple summary.
  const rest = Object.entries(page.data || {}).filter(([k]) => !usedData.has(k));
  if (rest.length) nodes.push(summary(rest.map(([k, v]) => [prettify(k), Array.isArray(v) ? v.map(describe).join(", ") : describe(v)])));

  // Fields: saved to the session on change so the agent sees them right away.
  const draft = (drafts[page.id] ||= {});
  const formErrors = {};
  for (const [name, spec] of Object.entries(page.fields || {})) {
    const value = draft[name] ?? page.values[name] ?? "";
    const note = el("span", { className: page.values[name] ? "saved" : "error" }, page.values[name] ? "Saved" : "");
    const input = el("input", {
      id: `f-${name}`,
      value,
      placeholder: spec.placeholder || "",
      type: spec.type === "email" ? "email" : spec.type === "phone" ? "tel" : spec.type === "number" ? "number" : "text",
      autocomplete: spec.type === "email" ? "email" : spec.type === "phone" ? "tel" : "off",
      oninput: () => {
        draft[name] = input.value;
        note.textContent = "";
      },
      onchange: async () => {
        if (!input.value.trim()) return;
        const res = await send("set_fields", { [name]: input.value });
        note.className = res.status === "ok" ? "saved" : "error";
        note.textContent = res.status === "ok" ? "Saved" : res.errors?.[name] || res.message;
        if (res.status === "ok") delete draft[name];
      },
    });
    formErrors[name] = note;
    nodes.push(el("div", { className: "field" }, el("label", { htmlFor: `f-${name}` }, spec.label || prettify(name)), input, note));
  }

  // Confirmation-style pages show what was entered so far.
  const isConfirm = !Object.keys(page.fields || {}).length && !choiceActions.length;
  const answers = Object.values(state.answers).flatMap((vals) => Object.entries(vals));
  if ((isConfirm || page.terminal) && answers.length) nodes.push(summary(answers.map(([k, v]) => [prettify(k), v])));

  const buttons = page.actions.filter((a) => !choiceActions.includes(a));
  if (buttons.length) {
    nodes.push(
      el(
        "div",
        { className: "actions" },
        ...buttons.map((action) =>
          el(
            "button",
            {
              className: "btn primary",
              onclick: async () => {
                const inputs = {};
                for (const name of Object.keys(page.fields || {})) {
                  const v = document.getElementById(`f-${name}`)?.value;
                  if (v) inputs[name] = v;
                }
                const res = await send(action.id, inputs);
                if (res.status === "invalid") {
                  toast(res.message);
                  for (const [name, err] of Object.entries(res.errors || {})) {
                    if (formErrors[name]) {
                      formErrors[name].className = "error";
                      formErrors[name].textContent = err;
                    }
                  }
                }
              },
            },
            action.label || prettify(action.id),
          ),
        ),
      ),
    );
  }
  if (page.can_go_back) nodes.push(el("button", { className: "back", onclick: () => send("go_back") }, "← Back"));

  // Keep focus and caret if the user is typing while an update arrives.
  const focused = document.activeElement?.id;
  const caret = document.activeElement?.selectionStart;
  const fresh = page.id !== lastRendered; // slide in only when the step changes
  lastRendered = page.id;
  root.replaceChildren(el("div", { className: fresh ? "page" : "" }, ...nodes));
  if (focused && document.getElementById(focused)) {
    const f = document.getElementById(focused);
    f.focus();
    try { f.setSelectionRange(caret, caret); } catch {}
  }
}

connect();
