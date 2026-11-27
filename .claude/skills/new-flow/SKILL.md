---
name: new-flow
description: Create or change a Call Companion flow (flows/<id>/flow.yaml, its pages, actions and optional HTML view). Use when asked to build, add, edit or review a flow, a page of one, or a companion view.
---

A flow is one phone conversation, split into pages. Each page is a single step the caller sees on their phone; its actions are both buttons on that page and tools the voice agent calls. The format is documented in `docs/flows.md` (guide, reference, design notes) and enforced by `call_companion/spec.py`; `flows/visit` (custom HTML view) and `flows/interview` (built-in UI, typed fields) are working examples.

## Steps

1. **Pin down the conversation.** You need: who calls whom and why, the outcome that ends the call, and the steps in between, with what the caller chooses or types at each. Ask the user only for what you can't reasonably invent; for a demo, make up plausible names, times and prices.

2. **Write `flows/<id>/flow.yaml`**, folder name equal to `id`, following the design rules below.

3. **Run the checker until it's clean:**

   ```bash
   uv run call-companion-check flows/<id>
   ```

   Fix every `error`. Fix each `warning` or tell the user why it's fine. Then read the agent's context for the busiest page as if you were the agent: `uv run call-companion-check flows/<id> --context <page>`. If you couldn't run the step from that text alone, improve the page's `goal`, `data` or `agent_notes`.

4. **Custom design, only if asked.** Add `view: views/app.html` to the flow (or a page) and build it on `/static/companion-sdk.js`, copying the shape of `flows/visit/views/app.html`. Keep actions going through `Companion.act(...)` so taps and voice share one path.

5. **Hand over:** the file path, the page path the checker printed, and that the server must be restarted to pick up a new flow.

Done when the checker prints `✓` for the flow and every warning is fixed or explained.

## Design rules

- **One decision per page.** A page asks for one thing: a choice, or a small group of typed fields. The agent only ever sees the current page, so a page that asks for three things makes it juggle.
- **`goal` is the finish line**, written as what the caller has done: "The caller picks a time slot for tomorrow."
- **Choices are `choice` inputs with short, distinct option names** ("Morning", "Evening"), each matched by a `data` entry with the same `name` holding the details shown on its card. Distinct names let the classifier map "the later one" straight to an option.
- **Hard-to-say values are `fields`** (email, phone, address, reference numbers), with `requires` on the action that submits them, so the caller can type them while talking.
- **Confirm before anything binding:** a review page whose only action confirms, then a `terminal` page. An action with no inputs fires on a plain "yes", so put it where "yes" means yes.
- **`agent_notes` carry step-specific judgement:** how to map vague phrases, what to read back, when not to proceed.
- **`system_prompt` is the persona and purpose** in a few lines: who the agent is, who they're calling, tone, limits. The framework already teaches the agent about the companion page, tools and voice style, so the prompt covers only this call.
- **Write everything to be spoken:** titles, labels and descriptions the agent may read aloud, with no codes or jargon.
