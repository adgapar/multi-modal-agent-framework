# Call Companion

A voice agent that texts the caller a link to a companion page during the call. The caller can tap or type on the page, or just talk. Either way, the agent always knows whether the link is open, which page is showing, and what has been entered.

Pages and voice share one definition. You write a flow with a system prompt and N pages. The framework generates the agent's per-page context, its tools, a Pipecat Flows node for each page, and (if you don't bring your own HTML) the on-screen UI.

## Run it

```bash
cp .env.example .env        # pick providers/models and add their keys
uv sync
uv run call-companion       # http://localhost:7860
```

Pick a flow and press **Start call**. The agent greets you and "texts" a link to the phone in the middle panel. Tap the link to open the companion. The right panel shows exactly what the agent sees and which tools it has at each step. Tick **No microphone** to type the caller's lines instead of speaking. The link also works on a real phone on the same Wi-Fi; the URL is printed under the phone.

`uv run pytest` runs the tests. They need no API keys.

## Writing a flow

Make a folder `flows/<id>/` with a `flow.yaml`:

```yaml
id: visit
title: Schedule a visit
start: service
view: views/app.html          # optional: your HTML mini-app for every page
sms_text: "Here are your visit options:"
respond_to_screen_actions: true   # optional: always (true) or never (false) speak after a tap; unset lets the classifier decide
system_prompt: |
  You are Sam, the scheduling assistant for Northside Clinic...

pages:
  - id: time
    title: Choose a time
    goal: The caller picks a time slot for tomorrow.          # what the agent is trying to finish
    data: { slots: [{ name: Morning, time: "9:30 AM" }, ...] } # shown on screen, visible to the agent
    agent_notes: Map "the later one" to Afternoon.             # extra guidance for this step only
    fields:                                                    # typed values; agent gets a set_fields tool
      email: { type: email, label: Email }
    actions:                                                   # each one is a screen button AND an agent tool
      - id: choose_time
        description: Select the caller's preferred time slot.
        inputs: { slot: { type: choice, options: [Morning, Afternoon] } }
        requires: []                                           # fields that must be filled first
        next: review                                           # allowed destination
  - id: done
    title: Booked
    goal: Say goodbye.
    terminal: true
```

Input types are `choice`, `text`, `email`, `phone`, `number`, `boolean` and `date`. An action can set `voice: false` (screen only) or `screen: false` (agent only). `go_back` is built in.

There are two ways to show a page:

- **Built-in UI.** Leave out `view`. Choice actions become tappable cards (matched to `data` entries by `name`), fields become inputs, other actions become buttons, and confirmation pages show a summary. See `flows/interview`.
- **Your own HTML.** Set `view` on a page or on the whole flow, and include the SDK. See `flows/visit/views/app.html`.

```html
<script src="/static/companion-sdk.js"></script>
<script>
  Companion.onState(state => render(state.current, state.answers));
  await Companion.act("choose_time", { slot: "Morning" });  // same path as the agent's tool
  await Companion.setFields({ email });                       // visible to the agent right away
</script>
```

You don't need to change any Python to add a flow.

## Models

Speech-to-text, the LLM, text-to-speech and an optional classifier are configured separately in `call_companion/services.py`. You change them with env vars, and a flow can override them in its own `flow.yaml`:

| Stage | Default | Alternatives |
|---|---|---|
| STT | `deepgram-flux` · `flux-general-en`: transcription plus built-in end-of-turn detection | `flux-general-multi`, `deepgram` · `nova-3` |
| LLM | `openai` · `gpt-6-luna` over the Responses API (WebSocket), lowest reasoning effort unless `LLM_REASONING_EFFORT` is set | `gpt-5.6-luna`, any OpenAI-compatible endpoint via `LLM_BASE_URL`, `anthropic` · `claude-haiku-5-5` |
| TTS | `elevenlabs` · `eleven_v4_turbo` (via ElevenLabs Text-to-Dialogue; Flash/Turbo 2.5 use the regular stream) | `eleven_flash_v2_5`, `openai` · `gpt-4o-mini-tts` |
| Classifier | `jev` (TypeSafe), on whenever `TYPESAFE_API_KEY` is set | `none` |

```yaml
# flow.yaml
voice:
  llm: { model: gpt-5.6-luna }
  tts: { voice: <elevenlabs voice id> }
```

Pipecat is pinned at 1.17.0.

To add a provider, write a builder decorated with `@register("tts", "cartesia", keys=("CARTESIA_API_KEY",), default_model=...)`. The call screen shows which models each session is using.

## How it works

```
 browser call  ──WebRTC──▶  Pipecat: STT → LLM ⇄ FlowManager → TTS
                                         │ tool call
 companion page ──WS──▶  CallSession.apply()  ◀── one lock, one page_token
                              │ state event
                              ├──▶ companion pages + call console (WS)
                              └──▶ CompanionFlow → FlowManager.set_node_from_config()
```

| File | Role |
|---|---|
| `call_companion/spec.py` | The authoring contract. Pydantic models and graph validation for `flow.yaml`. |
| `call_companion/session.py` | Per-call state: link sent/opened/visible, current page, values, history. `apply()` validates every screen and voice action. |
| `call_companion/flow.py` | Builds a Pipecat Flows node per page (context message and tools) and syncs screen events into the flow. |
| `call_companion/judge.py` | Fast classifier decisions around the LLM: apply a clear spoken choice, and decide whether to speak after a tap. |
| `call_companion/bot.py` | The pipeline: SmallWebRTC, Deepgram, OpenAI, ElevenLabs or OpenAI TTS. Nothing in it is specific to a flow. |
| `call_companion/server.py` | FastAPI routes: sessions, WebRTC signalling, the companion link and WebSockets. |
| `web/` | Call simulator, companion shell with the built-in renderer, and the view SDK. |

Behaviours that matter:

- **Before the link opens**, the agent is in a `waiting_for_link` node with a `resend_link` tool. When the link opens, the first page's node is set with `respond_immediately: False`, so the agent knows what's on screen but doesn't interrupt.
- **Voice:** the tool calls `session.apply(...)`, then returns the next node, and Pipecat Flows transitions after the tool result.
- **Tap:** `session.apply(...)` runs, then the bridge calls `set_node_from_config`. Typed field values and switching away from the tab are added as silent context notes.
- **Classifier (Jev), when `TYPESAFE_API_KEY` is set:**
  - *Spoken choices.* After each caller turn, Jev is asked in one request which option on the screen matches their words, and whether they clearly chose at all. If it is sure of both, the action is applied straight away (`source: "intent"`), so the screen moves while the LLM is still starting its reply. When the LLM then calls the same tool, it gets "already done" instead of a second transition. Actions that need typed values are left to the LLM.
  - *Speaking after a tap.* After a tap or a typed value, the page node is set silently and Jev decides whether a short spoken reply helps. It stays quiet if the caller has started talking or the screen has moved again. `respond_to_screen_actions: true/false` in a flow overrides this.
  - Every decision shows up in the call console's activity log with its confidence and latency. A failed or slow classifier never blocks the call; the LLM path still works.
- **Races:** every tool is bound to the page and `page_token` it was generated for. If a tap and a spoken choice arrive together, one of them wins and the other gets `status: "stale"` with the current screen, so the agent can recover without a double transition.

## Next: phone delivery

Swap the SmallWebRTC transport for Pipecat's Twilio websocket serializer, and send `/c/{session_id}` by SMS instead of the simulated message. `CallSession`, the flows and the companion pages stay the same.
