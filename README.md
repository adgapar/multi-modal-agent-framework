<h1 align="center">Call Companion</h1>

<p align="center"><b>A voice agent that shares a screen with the caller.</b><br>
Talk, tap or type. The agent and the page always stay in step.</p>

<p align="center">
  <img alt="Pipecat 1.17" src="https://img.shields.io/badge/Pipecat-1.17-8b5cf6">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-14b8a6">
  <img alt="Flows in YAML" src="https://img.shields.io/badge/flows-YAML-6366f1">
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/call-dark.jpg">
  <img alt="A live call: the transcript on the left, the caller's phone in the middle showing the companion page, and what the agent sees on the right" src="docs/assets/call-light.jpg">
</picture>

<p align="center"><sub>A real call. The caller said "the afternoon one works for me", and the page moved before the agent finished its sentence.</sub></p>

## Why

Phone calls are great for conversation and terrible for choosing between six time slots or spelling an email address. Screens are the opposite. Call Companion gives you both in the same call:

- The agent **texts a link** mid-call. It opens a small page showing the current step.
- The caller **says** "the later one", **taps** a card, or **types** their email. Whatever is easiest.
- The agent **always knows** whether the link is open, which step is showing and what was entered. It never asks for something the caller just typed.

You describe the conversation once, as pages in a YAML file. The agent's instructions, its tools, the page on the phone and the sync between them come from that one file.

## Try it

```bash
cp .env.example .env      # add OpenAI, Deepgram and ElevenLabs keys (TypeSafe optional)
uv sync
uv run call-companion     # open http://localhost:7860
```

Pick a flow, press **Start call**, and open the link that arrives on the phone. No microphone handy? Flip **No microphone** and type your side of the call.

## Make your own

Open the repo in [Claude Code](https://claude.com/claude-code) and describe the call:

> Build a flow where a dentist's office calls to confirm or move tomorrow's appointment.

The built-in `new-flow` skill writes the flow, checks it and fixes what the checker finds. Restart the server and call it.

A flow is small and readable:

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
      - id: choose_window              # a button on the page *and* a tool for the agent
        description: Select the customer's delivery window.
        inputs: { window: { type: choice, options: [Morning, Evening] } }
        next: notes
```

Pages use a clean built-in design, or your own HTML. The full guide and reference is in [docs/flows.md](docs/flows.md).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg">
  <img alt="The caller talks to the voice agent, which calls tools on the call session; the companion page taps and types into the same session; Jev applies the caller's choice in about 150 ms" src="docs/assets/how-it-works-light.svg">
</picture>

- **One session, two ways in.** A tap and an agent tool call go through the same code path, so the page and the agent can never disagree about where the call is.
- **One step at a time.** The agent sees only the current page and its actions. Small context, fast model, no jumping ahead.
- **No double steps.** If the caller taps while the agent acts on what they said, one wins and the other is told the screen already moved.
- **Fast small decisions.** With a TypeSafe key, [Jev](https://docs.typesafe.ai) maps "the afternoon one" to the right option in ~150 ms and decides when a tap deserves a spoken reply. Without it, the LLM does everything.

Built on [Pipecat](https://github.com/pipecat-ai/pipecat) and Pipecat Flows, with Deepgram Flux, `gpt-6-luna` and ElevenLabs v4 by default. Each one can be swapped in `.env`.

## What's next

Real phone numbers: swap the browser call for Pipecat's Twilio transport and send the link by SMS. Flows and pages stay exactly the same.
