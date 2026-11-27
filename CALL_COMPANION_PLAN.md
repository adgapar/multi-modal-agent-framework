# Call Companion implementation plan

## Original request (verbatim)

```text
Sierra launched this: We’re bringing multimodal agents to phone calls with Call Companion: an interactive page sent by text that lets callers see and select options while talking to the agent. It gives callers a clear view of their choices, more confidence in their decisions, and an easier way to enter details that are hard to capture by voice.

which i think would be nice to replicate in this repo. 
Some ideas i had how to design it.

For voice i think Pipecat flows? Basically the framework is i have N pages to show to user. Each page would be one part of this pipecat flow, so the move between steps would be dictated by how person moves from one to another and thereofre the voice agent context would be prepopulated by this current page data and what is possible. Meanwhile the agent in voice can via conversation move to pages too once each page goal is finished. 

The behavior is like "hey, this X, i will share with you link, once you open it, let me know" and then voice agent must know where the user is, if opened, what page, etc , so here i where framework is. So basically it should use the framework. Someone needs to say, Okay, so this is the three pages I want to share, or end pages, this is what you can do in these pages it's a bit more like HTML artifact share like um yeah like an artifact or so I guess and then um yeah like an HTML app or mini app and the building the prompts, so having like a system prompt and then the podcast flow I guess but prompts and then the context on how how those pa if I give you hand pages, how those pages are passed to the agent. that would be I think a nice way to think about it is to point yeah like literally point towards any combination of mini app or page and then say okay now this is the voice agent it provide the tool calls to that pages so have like interface to do it and uh being be able to like be aware of it I think the prototype could be in the UI. Technically it should be phone call with a twilio with a number, but to make it simple, I think we can imitate that or simulate that saying Okay, this is the uh call in the browser, and then here's the pages, and then the voice agent Knows where you are
```

## Status

Steps 1 to 5 are implemented (see `README.md`), on Pipecat 1.17. A Jev classifier applies clear spoken choices and decides when to speak after a tap. Step 6 (Twilio) is next.

## Proposed implementation

1. **Define the authoring contract.** A flow author supplies a system prompt, a starting page, and a collection of HTML pages or mini-app views. For each view, declare its ID, goal, agent-visible data, actions with typed inputs, completion conditions, and allowed destinations. Give views a small interface for reporting when they open and submitting actions. Build the demo using that same public interface.
2. **Create one session per call.** Keep link-open status, current page, submitted values, and a revision on the server. Send the browser a companion link scoped to that session. Opening the link reports the visible page immediately, so the agent can respond even if the caller says nothing.
3. **Connect Pipecat Flows.** Start with a waiting-for-open node. Generate each subsequent node's prompt and tools from the page definition and current session values.
4. **Unify screen and voice actions.** Route clicks, form submissions, and agent tool calls through the same server handler. Validate the action against the active page and revision, record the result, advance the flow when the goal is complete, and publish the resulting state to the browser. If a late tool call arrives after a click, return the current state so the agent can recover without advancing twice.
5. **Wire the browser call.** Connect microphone input and spoken agent output to the Pipecat pipeline. Show the simulated incoming link beside the call. Let the caller ask questions, choose by voice, or enter details on screen while continuing the conversation.
6. **Add phone delivery after the browser milestone.** Connect a Twilio number to the voice pipeline and send the session link by SMS. Reuse the same page definitions, session, and actions.

## Browser milestone acceptance criteria

- Before the link opens, the agent knows it is waiting. Opening it updates the agent context without a spoken acknowledgment.
- A caller can click a choice on page one, then ask “what can I choose here?” and hear the choices for page two.
- With Morning and Afternoon visible, saying “the later one works for me” selects Afternoon through a page tool and moves the screen to review.
- A value entered on screen is available to the agent for confirmation. A simultaneous click and spoken selection produce one transition.
- A second flow with a different number of pages can run by supplying its views, definitions, and prompt without editing the voice pipeline.
