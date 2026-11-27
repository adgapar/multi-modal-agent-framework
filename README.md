# Call Companion

A voice agent that shares a screen with the caller.

During a phone call, the agent texts the caller a link. The link opens a small companion page: the options, details and fields for the current step of the conversation. From then on the caller can **talk, tap or type**, whichever is easiest, and both sides stay in step:

- Say "the afternoon one" and the page moves to the next step.
- Tap a card and the agent knows, and carries on from there.
- Type an email address instead of spelling it out loud, and the agent reads it back.

The agent always knows whether the link is open, which page is showing and what has been entered, because it all goes through one shared session.

You describe the conversation once, as a list of pages in a YAML file. The framework turns that into the agent's instructions and tools for each step, the page the caller sees, and the logic that keeps the two in sync. No Python is needed to add a new flow.

Built on [Pipecat](https://github.com/pipecat-ai/pipecat) 1.17 and Pipecat Flows. Today the "phone call" runs in the browser; real phone numbers (Twilio) are the next step.

## Try it

You need [uv](https://docs.astral.sh/uv/) and API keys for OpenAI, Deepgram and ElevenLabs. A TypeSafe key is optional.

```bash
cp .env.example .env      # paste your keys in
uv sync
uv run call-companion     # then open http://localhost:7860
```

Use `localhost`, not your LAN address: browsers only allow the microphone on `localhost` or https.

### A five-minute demo

1. Pick **Schedule a visit** and press **Start call**. Allow the microphone. Sam, the clinic assistant, greets you and says they've texted you a link.
2. Look at the phone in the middle: the text message has arrived. Tap the link. The companion page opens on the phone. The agent doesn't interrupt you, but the right-hand panel shows that its context has changed: it now knows you're looking at "Choose a visit".
3. Say "a follow-up, please". The page moves to the time slots on its own.
4. Tap **Afternoon** on the phone instead of speaking. The agent acknowledges it and moves on to the review.
5. Say "yes, book it". The page shows the confirmation and the agent wraps up.

The right-hand panel is the point of the demo. It shows, at every step, exactly what the agent sees, which tools it has, and a log of who did what: 🗣 the agent by voice, 👆 the caller by tap, or ⚡ the classifier acting on the caller's words.

Things worth trying:

- Talk before opening the link. The agent nudges you to open it, and can text it again.
- Tap one time slot while saying the other. Only one wins; the log shows the other as ignored.
- Press **‹ Messages** on the phone to leave the page. The agent is told you switched away.
- Tick **No microphone** to type your side of the call, which is handy in a meeting room.
- Open the link on your real phone (same Wi-Fi). The URL is printed under the simulated phone.
- The **Book a job interview** flow uses the built-in page design and has email and phone fields.

`uv run pytest` runs the tests. They need no API keys.

## Build your own flow

**With Claude Code:** open this repo and describe the call you want, e.g. "build a flow where a dentist's office calls to confirm or move tomorrow's appointment". The project's `new-flow` skill writes the `flow.yaml`, checks it and fixes what the checker reports.

**By hand:** a flow is a folder with a `flow.yaml`. This walks through a small one: confirming a delivery slot.

**1. Create `flows/delivery/flow.yaml`** with who the agent is and where it starts:

```yaml
id: delivery
title: Confirm a delivery
description: Customer picks a delivery window.
start: window
sms_text: "Your delivery options:"
system_prompt: |
  You are Robin from Parcelly, calling to arrange tomorrow's delivery.
  Be friendly and brief.
```

**2. Add the pages**, one per step. Each page says what the step is for (`goal`), what is on screen (`data`), and what can be done (`actions`). Every action is both a button on the page and a tool the agent can call:

```yaml
pages:
  - id: window
    title: Pick a delivery window
    goal: The customer picks a window for tomorrow.
    data:
      windows:
        - { name: Morning, time: "8 AM to 12 PM" }
        - { name: Evening, time: "5 PM to 9 PM" }
    actions:
      - id: choose_window
        description: Select the customer's delivery window.
        inputs:
          window: { type: choice, options: [Morning, Evening] }
        next: notes

  - id: notes
    title: Anything we should know?
    goal: The customer optionally adds delivery instructions, then confirms.
    fields:
      instructions: { type: text, label: Delivery instructions, required: false }
    actions:
      - id: confirm
        label: Confirm delivery
        description: Confirm the delivery with the chosen window.
        next: done

  - id: done
    title: You're all set
    goal: Say goodbye.
    terminal: true
```

**3. Check it:**

```bash
uv run call-companion-check flows/delivery                   # page path, tools per page, problems
uv run call-companion-check flows/delivery --context window  # exactly what the agent reads on a page
```

**4. Restart the server**, pick **Confirm a delivery** and call. Without a `view`, the built-in design is used: the `choice` options become cards, filled in from the `data` entries with the same `name`, and fields become inputs.

**5. Optional: give the agent per-step hints** with `agent_notes`, for example `Map "after work" to Evening.`

**6. Optional: bring your own page design.** Add `view: views/app.html` to the flow (or to one page) and write plain HTML that uses the SDK. The page receives the current state and calls the same actions as the agent:

```html
<script src="/static/companion-sdk.js"></script>
<script>
  Companion.onState((state) => render(state.current, state.answers));
  // on a tap:
  await Companion.act("choose_window", { window: "Evening" });
  await Companion.setFields({ instructions: "Leave it with the neighbour" });
</script>
```

`flows/visit/views/app.html` is a complete example.

## Reference

### `flow.yaml`

| Key | Meaning |
|---|---|
| `id`, `title`, `description` | Identify the flow; `title` and `description` appear in the flow picker. |
| `system_prompt` | Who the agent is and what the call is for. |
| `start` | The id of the first page. |
| `sms_text` | The text message sent with the link. |
| `view` | Optional HTML file used for every page. |
| `respond_to_screen_actions` | `true`: always speak after a tap. `false`: never. Unset: the classifier decides, or always speak if there is no classifier. |
| `voice` | Optional per-flow model overrides, e.g. `llm: { model: gpt-5.6-luna }`. |
| `pages` | The steps, below. |

### Pages

| Key | Meaning |
|---|---|
| `id`, `title` | Page identity; the title is shown to the caller and the agent. |
| `goal` | What this step must achieve. The agent works towards it. |
| `description` | Optional text shown under the title. |
| `data` | Anything shown on screen. The agent sees it too. |
| `agent_notes` | Instructions for the agent on this step only. |
| `fields` | Typed values, keyed by name. The agent gets a `set_fields` tool for them. |
| `actions` | What can be done on this page, below. |
| `view` | Optional HTML for this page, overriding the flow's. |
| `terminal` | The flow ends here. |
| `allow_back` | Whether `go_back` is offered (default `true`). |

### Actions

| Key | Meaning |
|---|---|
| `id` | Tool and button name. `go_back` and `set_fields` are built in. |
| `label` | Button text. |
| `description` | What the action does; this is the agent's tool description. |
| `inputs` | Values the action takes, keyed by name. |
| `requires` | Page fields that must be filled first. |
| `next` | The page shown afterwards. |
| `voice` / `screen` | Set either to `false` to offer the action only on screen or only to the agent. |

Inputs and fields have a `type` (`choice`, `text`, `email`, `phone`, `number`, `boolean`, `date`), plus optional `label`, `description`, `options` (for `choice`), `required` (default `true`), `pattern` and `placeholder`.

### Models and settings

Set in `.env` (see `.env.example`). A flow can override any of these in its `voice:` block.

| Stage | Default | Other options | Settings |
|---|---|---|---|
| Speech-to-text | `deepgram-flux` · `flux-general-en` (detects end of turn too) | `deepgram` · `nova-3` | `STT_PROVIDER`, `STT_MODEL` |
| LLM | `openai` · `gpt-6-luna` via the Responses API, lowest reasoning effort | `gpt-5.6-luna`; `anthropic` · `claude-haiku-5-5`; any OpenAI-compatible endpoint | `LLM_PROVIDER`, `LLM_MODEL`, `LLM_REASONING_EFFORT`, `LLM_BASE_URL` |
| Text-to-speech | `elevenlabs` · `eleven_v4_turbo` | `eleven_flash_v2_5`; `openai` · `gpt-4o-mini-tts` | `TTS_PROVIDER`, `TTS_MODEL`, `TTS_VOICE` |
| Classifier | `jev` (TypeSafe), on whenever `TYPESAFE_API_KEY` is set | `none` | `CLASSIFIER_PROVIDER`, `CLASSIFIER_MODEL`, `INTENT_CONFIDENCE` (0.8), `RESPOND_CONFIDENCE` (0.5) |

New providers are added in `call_companion/services.py` with `@register("tts", "name", keys=(...))`.

### Code

| File | Role |
|---|---|
| `call_companion/spec.py` | The `flow.yaml` format and its validation. |
| `call_companion/session.py` | Per-call state. Every change, from a tap or the agent, goes through `CallSession.apply()`. |
| `call_companion/flow.py` | Turns each page into a Pipecat Flows node (instructions and tools) and keeps it in sync with the screen. |
| `call_companion/judge.py` | The classifier's two decisions, described below. |
| `call_companion/services.py` | The speech-to-text, LLM, text-to-speech and classifier choices. |
| `call_companion/bot.py` | The voice pipeline. Nothing in it is specific to a flow. |
| `call_companion/server.py` | Web server: sessions, the call connection, the companion link. |
| `call_companion/check.py` | `call-companion-check`: validates flows and prints what the agent gets on each page. |
| `.claude/skills/new-flow` | The Claude Code skill for creating and editing flows. |
| `web/` | The call simulator, the companion page with its built-in design, and the SDK for custom views. |

## How it works

```
 caller's voice ──▶  speech-to-text → LLM ⇄ Pipecat Flows → text-to-speech ──▶ caller's ear
                                       │ tool call
 companion page ──▶  CallSession.apply()   ◀── one lock, one page token
                          │ state change
                          ├──▶ companion page and call console
                          └──▶ the agent's current step (Flows node)
```

**One session, two ways in.** A tap on the page and a tool call by the agent end up in the same place: `CallSession.apply()`. It validates the input, records it, moves to the next page, and tells everyone, so the page and the agent can never disagree about where the call is.

**One step at a time.** Each page becomes a Pipecat Flows node. The agent's instructions contain only the current page: its goal, what's on screen, what's been entered so far. Its tools are only that page's actions. A smaller context makes a fast model more reliable and keeps it from jumping ahead.

**Quiet updates.** When the caller opens the link, switches away, or types into a field, the agent's context is updated without making it speak. It would be strange for the agent to announce "I see you've opened the page" while the caller is mid-sentence.

**Races.** The caller can tap at the same moment the agent acts on what they said. Every tool is tied to the page it was created for, so whichever arrives first wins and the other is told "the screen has already moved", along with what's on screen now. There is never a double step.

**A classifier for the small decisions.** An LLM turn is slow for a yes/no question. With a TypeSafe key set, [Jev](https://docs.typesafe.ai) makes two of them in a few hundred milliseconds:

- *What did the caller just pick?* After each caller turn, Jev is asked which option on screen matches their words, and whether they clearly chose at all. If it's sure of both, the page moves right away, while the LLM is still starting its reply. When the LLM then calls the same tool, it is told "already done".
- *Should the agent speak after this tap?* Picking a slot deserves a word; typing half an email doesn't.

If the classifier is off, slow or fails, nothing breaks: the LLM handles everything as before. Each decision appears in the call console with its confidence and timing.

## Next: real phone calls

Swap the browser connection for Pipecat's Twilio transport and send the companion link by SMS instead of the simulated message. The session, flows and companion pages stay the same. See `CALL_COMPANION_PLAN.md` for the original plan.
