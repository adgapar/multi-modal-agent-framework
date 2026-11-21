// Include this in any custom page view:  <script src="/static/companion-sdk.js"></script>
//
//   Companion.onState(state => render(state))   // called now and on every change
//   await Companion.act("choose_time", {slot: "Morning"})   // same action the agent's tool runs
//   await Companion.setFields({email: "a@b.co"})            // typed values the agent can see
//   await Companion.back()
//
// `state.current` is the page on screen: {id, title, goal, data, fields, actions, values, can_go_back}.
// `state.answers` holds everything entered so far. Results look like {status, message, errors}.
(() => {
  let state = null;
  let seq = 0;
  const listeners = [];
  const pending = new Map();

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || msg.source !== "companion") return;
    if (msg.type === "state") {
      state = msg.state;
      listeners.forEach((fn) => fn(state));
    } else if (msg.type === "result" && pending.has(msg.req)) {
      pending.get(msg.req)(msg);
      pending.delete(msg.req);
    }
  });

  function act(action, inputs = {}) {
    if (!state) return Promise.resolve({ status: "invalid", message: "Not connected yet." });
    const req = `v${++seq}`;
    return new Promise((resolve) => {
      pending.set(req, resolve);
      window.parent.postMessage(
        {
          source: "companion-view",
          type: "action",
          req,
          action,
          inputs,
          page: state.current.id,
          page_token: state.page_token,
        },
        "*",
      );
    });
  }

  window.Companion = {
    get state() {
      return state;
    },
    onState(fn) {
      listeners.push(fn);
      if (state) fn(state);
    },
    act,
    setFields: (fields) => act("set_fields", fields),
    back: () => act("go_back"),
  };
  window.parent.postMessage({ source: "companion-view", type: "ready" }, "*");
})();
