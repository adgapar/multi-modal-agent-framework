// Call simulator: a browser "phone call" (WebRTC to the Pipecat bot), a phone that
// receives the companion link by "SMS", and a live view of the agent's context.
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
};

let flows = [];
let selectedFlow = null;
let session = null;
let pc = null;
let ws = null;
let mic = null;
let pingTimer = null;
let lanBase = null;

async function init() {
  const [flowList, info] = await Promise.all([
    fetch("/api/flows").then((r) => r.json()),
    fetch("/api/info").then((r) => r.json()).catch(() => ({})),
  ]);
  flows = flowList;
  lanBase = info.lan_base || null;
  const saved = localStorageGet("flow");
  selectedFlow = flows.some((f) => f.id === saved) ? saved : flows[0]?.id;
  renderFlows();
  $("nomic").checked = localStorageGet("nomic") === "1";
  resetPhone();
  tickClock();
  setInterval(tickClock, 15000);
}

function localStorageGet(key) {
  try { return localStorage.getItem(`cc:${key}`); } catch { return null; }
}
function localStorageSet(key, value) {
  try { localStorage.setItem(`cc:${key}`, value); } catch {}
}

function renderFlows() {
  $("flows").replaceChildren(
    ...flows.map((f) =>
      el(
        "button",
        {
          className: "flow-card" + (f.id === selectedFlow ? " selected" : ""),
          role: "radio",
          ariaChecked: String(f.id === selectedFlow),
          onclick: () => {
            selectedFlow = f.id;
            localStorageSet("flow", f.id);
            renderFlows();
          },
        },
        el("strong", {}, f.title, el("em", {}, `${f.pages} pages`)),
        f.description && el("span", {}, f.description),
      ),
    ),
  );
}
$("nomic").onchange = () => localStorageSet("nomic", $("nomic").checked ? "1" : "0");

function tickClock() {
  $("clock").textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).replace(/\s?[AP]M$/i, "");
}

function setStatus(text, on) {
  $("call-status").textContent = text;
  $("call-status").classList.toggle("off", !on);
}

function warn(text) {
  $("warn").hidden = !text;
  $("warn").textContent = text || "";
}

function line(role, text, extra = "") {
  $("transcript").querySelector(".empty")?.remove();
  const who = role === "agent" ? "Agent" : role === "caller" ? "Caller" : "";
  const node = el("div", { className: `line ${role} ${extra}` }, who && el("span", { className: "who" }, who), text);
  $("transcript").append(node);
  node.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function activity(text, kind = "") {
  const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  $("activity").prepend(el("li", { className: kind }, el("time", {}, t), text));
}

function showServices(services) {
  const names = { stt: "STT", llm: "LLM", tts: "TTS", classifier: "Classifier" };
  $("services").replaceChildren(
    ...Object.entries(services || {}).map(([k, v]) => el("span", { className: "chip" }, `${names[k] || k} `, el("b", {}, v))),
  );
}

// --------------------------------------------------------------- call timer
let timer = null;
function startTimer() {
  const started = Date.now();
  $("call-timer").hidden = false;
  clearInterval(timer);
  timer = setInterval(() => {
    const s = Math.floor((Date.now() - started) / 1000);
    $("call-timer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }, 500);
}
function stopTimer() {
  clearInterval(timer);
}

// ------------------------------------------------- voice orb (audio levels)
let audioCtx = null;
const meters = {};
let meterFrame = null;

function meter(name, stream) {
  if (!audioCtx || !stream?.getAudioTracks().length) return;
  const analyser = audioCtx.createAnalyser();
  analyser.fftSize = 512;
  audioCtx.createMediaStreamSource(stream).connect(analyser);
  meters[name] = { analyser, data: new Uint8Array(analyser.fftSize), level: 0 };
  if (!meterFrame) meterFrame = requestAnimationFrame(drawMeters);
}

function drawMeters() {
  const orb = $("orb");
  for (const [name, m] of Object.entries(meters)) {
    m.analyser.getByteTimeDomainData(m.data);
    let peak = 0;
    for (const v of m.data) peak = Math.max(peak, Math.abs(v - 128));
    const target = Math.min(1, peak / 50);
    m.level += (target - m.level) * (target > m.level ? 0.5 : 0.12); // fast attack, slow release
    orb.style.setProperty(`--${name}-level`, m.level.toFixed(3));
  }
  meterFrame = requestAnimationFrame(drawMeters);
}

function stopMeters() {
  cancelAnimationFrame(meterFrame);
  meterFrame = null;
  for (const key of Object.keys(meters)) delete meters[key];
  $("orb").style.removeProperty("--agent-level");
  $("orb").style.removeProperty("--caller-level");
  $("orb").classList.remove("live");
  audioCtx?.close();
  audioCtx = null;
}

// ------------------------------------------------------------------- phone
function resetPhone() {
  $("sms").replaceChildren(el("p", { className: "empty muted" }, "No messages yet"));
  $("companion").hidden = true;
  $("companion").removeAttribute("src");
  $("phone-back").hidden = true;
  $("phone-title").textContent = "Messages";
  $("lan-link").textContent = "";
}

function receiveSms(text) {
  const path = session.companion_path;
  const flow = flows.find((f) => f.id === selectedFlow);
  const sms = $("sms");
  if (sms.querySelector(".empty")) {
    sms.replaceChildren(
      el("div", { className: "sms-sender" }, el("div", { className: "avatar" }, (flow?.title || "C")[0]), flow?.title || "Companion"),
    );
  }
  const open = (e) => { e.preventDefault(); openCompanion(); };
  sms.append(
    el("div", { className: "bubble" }, text),
    el(
      "a",
      { className: "link-card", href: path, onclick: open },
      el("div", { className: "art" }, (flow?.title || "C")[0]),
      el("div", { className: "meta" }, el("strong", {}, flow?.title || "Companion"), el("span", {}, `${location.host}${path}`)),
    ),
  );
  if (lanBase) {
    const url = `${lanBase}${path}`;
    $("lan-link").replaceChildren("Open on a real phone (same Wi-Fi): ", el("a", { href: url, target: "_blank" }, url));
  }
}

function phoneVisibility(visible) {
  $("companion").contentWindow?.postMessage({ source: "phone-sim", visible }, location.origin);
}

function openCompanion() {
  if (!$("companion").getAttribute("src")) $("companion").src = session.companion_path;
  else phoneVisibility(true);
  $("companion").hidden = false;
  $("phone-back").hidden = false;
  $("phone-title").textContent = location.host;
}
$("phone-back").onclick = () => {
  phoneVisibility(false);
  $("companion").hidden = true;
  $("phone-back").hidden = true;
  $("phone-title").textContent = "Messages";
};

// ------------------------------------------------------------ session feed
function connectFeed() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/call/${session.session_id}`);
  ws.onmessage = (event) => handle(JSON.parse(event.data));
}

function describeCause(cause, state) {
  switch (cause.kind) {
    case "link_sent": return ["Companion link texted to the caller", ""];
    case "link_opened": return [cause.first ? "Caller opened the link. Agent context updated silently" : "Companion reconnected", "screen"];
    case "visibility": return [cause.visible ? "Caller came back to the companion page" : "Caller left the companion page", "screen"];
    case "action": {
      const how = { voice: "🗣 Agent (voice)", intent: "⚡ Classifier (caller's words)", screen: "👆 Caller (screen)" }[cause.source] || cause.source;
      const inputs = Object.keys(cause.inputs || {}).length ? ` ${JSON.stringify(cause.inputs)}` : "";
      const move = cause.transitioned ? ` → ${state.current.title}` : "";
      return [`${how}: ${cause.action}${inputs}${move}`, cause.source];
    }
    default: return [null, ""];
  }
}

function handle(msg) {
  switch (msg.type) {
    case "state": {
      const [text, kind] = describeCause(msg.cause, msg.state);
      if (text) activity(text, kind);
      if (msg.state.completed) setStatus("Flow complete", true);
      break;
    }
    case "sms":
      receiveSms(msg.text);
      break;
    case "transcript":
      line(msg.role, msg.text, msg.typed ? "typed" : "");
      break;
    case "agent_context": {
      const ctx = msg.context;
      $("node").textContent = ctx.node + (ctx.speaks ? "" : " · silent");
      $("node").classList.remove("off");
      $("tools").replaceChildren(...ctx.tools.map((t) => el("span", { className: "tool" }, `${t}()`)));
      $("prompt").textContent = ctx.prompt;
      $("prompt").classList.remove("flash");
      void $("prompt").offsetWidth;
      $("prompt").classList.add("flash");
      break;
    }
    case "judge": {
      const pct = `${Math.round(msg.confidence * 100)}%`;
      if (msg.kind === "intent") {
        const verdict = msg.applied ? "applied" : msg.result ? `not applied (${msg.result})` : "not sure enough";
        activity(`Classifier heard "${msg.utterance}" → ${msg.choice} ${pct}, chose ${Math.round(msg.committed * 100)}%, ${verdict} · ${msg.ms} ms`, msg.applied ? "intent" : "judge");
      } else {
        activity(`Classifier: speak after "${msg.event}"? ${msg.speak ? "yes" : "no"} ${pct} · ${msg.ms} ms`, "judge");
      }
      break;
    }
    case "tool":
      if (msg.result.status !== "ok") activity(`Agent tool ${msg.action} → ${msg.result.status}: ${msg.result.message}`, "stale");
      break;
    case "screen_action":
      if (msg.result.status === "stale") activity(`Screen tap ${msg.action} ignored: ${msg.result.message}`, "stale");
      break;
    case "call":
      if (msg.status === "connected") {
        setStatus("On call", true);
        startTimer();
        $("orb").classList.add("live");
      }
      if (msg.status === "ended") { line("event", "Call ended"); endCall(false); }
      break;
    case "error":
      warn(msg.message);
      break;
  }
}

// -------------------------------------------------------------------- call
async function getMic() {
  if ($("nomic").checked) {
    // Silent track so the WebRTC call still carries audio both ways.
    return audioCtx.createMediaStreamDestination().stream;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    // Browsers only allow the microphone on localhost or https.
    const local = `${location.protocol}//localhost:${location.port}${location.pathname}`;
    throw new Error(
      window.isSecureContext
        ? "This browser does not allow microphone access. Turn on “No microphone” to type instead."
        : `The browser blocks the microphone on ${location.host}. Open ${local} on this computer, or turn on “No microphone” to type instead.`
    );
  }
  return navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
}

function iceGathered(peer) {
  if (peer.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const check = () => {
      if (peer.iceGatheringState === "complete") {
        peer.removeEventListener("icegatheringstatechange", check);
        resolve();
      }
    };
    peer.addEventListener("icegatheringstatechange", check);
    setTimeout(resolve, 2000);
  });
}

function setCalling(on) {
  $("start").hidden = on;
  $("hangup").hidden = !on;
  $("mute").hidden = !on || $("nomic").checked;
  $("say-text").disabled = !on;
  $("say").querySelector("button").disabled = !on;
  $("flows").classList.toggle("locked", on);
  $("flows").querySelectorAll("button").forEach((b) => (b.disabled = on));
  $("nomic").disabled = on;
}

async function startCall() {
  warn("");
  $("start").disabled = true;
  setStatus("Connecting…", true);
  $("transcript").replaceChildren();
  $("activity").replaceChildren();
  resetPhone();
  const flow = flows.find((f) => f.id === selectedFlow);
  $("call-name").textContent = flow?.title || "Call";
  try {
    audioCtx = new AudioContext(); // created on the click, so the browser lets it play
    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ flow_id: selectedFlow }),
    }).then((r) => r.json());
    session = res;
    showServices(res.services);
    if (res.missing_keys?.length) throw new Error(`Server is missing API keys: ${res.missing_keys.join(", ")}. Add them to .env and restart.`);
    connectFeed();

    mic = await getMic();
    if (!$("nomic").checked) meter("caller", mic);
    pc = new RTCPeerConnection();
    pc.addTransceiver(mic.getAudioTracks()[0], { direction: "sendrecv" });
    pc.addTransceiver("video", { direction: "sendrecv" });
    const dc = pc.createDataChannel("chat", { ordered: true });
    dc.onopen = () => { pingTimer = setInterval(() => dc.readyState === "open" && dc.send(`ping: ${Date.now()}`), 1000); };
    pc.ontrack = (event) => {
      if (event.track.kind !== "audio") return;
      const stream = event.streams[0] || new MediaStream([event.track]);
      $("bot-audio").srcObject = stream;
      meter("agent", stream);
    };
    pc.onconnectionstatechange = () => {
      if (["failed", "closed"].includes(pc?.connectionState)) endCall(false);
    };
    await pc.setLocalDescription(await pc.createOffer());
    await iceGathered(pc);
    const answer = await fetch("/api/offer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sdp: pc.localDescription.sdp, type: "offer", request_data: { session_id: session.session_id } }),
    });
    if (!answer.ok) throw new Error((await answer.json()).detail || "Could not start the call");
    await pc.setRemoteDescription(await answer.json());
    setCalling(true);
  } catch (err) {
    warn(err.message || String(err));
    endCall(false);
  } finally {
    $("start").disabled = false;
  }
}

function endCall(byUser = true) {
  clearInterval(pingTimer);
  if (pc) { const p = pc; pc = null; p.close(); }
  mic?.getTracks().forEach((t) => t.stop());
  mic = null;
  stopTimer();
  stopMeters();
  setCalling(false);
  $("start").textContent = "New call";
  $("mute").classList.remove("on");
  if (byUser || $("call-status").textContent !== "Flow complete") setStatus("Ended", false);
}

$("start").onclick = startCall;
$("hangup").onclick = () => endCall(true);
$("mute").onclick = () => {
  const track = mic?.getAudioTracks()[0];
  if (!track) return;
  track.enabled = !track.enabled;
  $("mute").classList.toggle("on", !track.enabled);
  $("mute").title = track.enabled ? "Mute" : "Unmute";
};
$("say").onsubmit = (event) => {
  event.preventDefault();
  const text = $("say-text").value.trim();
  if (!text || ws?.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ type: "say", text }));
  $("say-text").value = "";
};

init();
