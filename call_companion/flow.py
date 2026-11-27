"""Turn a flow spec + live session into Pipecat Flows nodes, and keep them in sync.

There is one node per page, regenerated from the session every time the page
changes, plus a ``waiting_for_link`` node before the companion is opened.

* Agent tool call -> ``CallSession.apply`` -> the handler returns the next node,
  so Pipecat Flows performs the transition after the tool result.
* Tap on screen -> ``CallSession.apply`` -> :class:`CompanionFlow` hears the state
  event and calls ``FlowManager.set_node_from_config``.
* Link opened -> the first page node is set *without* running the LLM, so the
  agent knows what is on screen but does not interrupt.
* Caller's words matched by the classifier (``source="intent"``) -> the node is
  set silently, because the LLM is already answering that same caller turn.
* After a tap, the classifier decides whether the agent should speak, unless
  the flow forces it with ``respond_to_screen_actions``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from loguru import logger
from pipecat.flows import FlowManager, FlowsFunctionSchema, NodeConfig
from pipecat.frames.frames import LLMMessagesAppendFrame

from .session import CallSession

if TYPE_CHECKING:
    from .judge import ScreenJudge

FRAMEWORK_RULES = """\
You are speaking with a caller on a live phone call. During the call you text them a link to a \
companion page that shows the current step: its options, details and fields. You and the caller \
share that page.

How to work with the companion page:
- Messages starting with "COMPANION SCREEN" describe exactly what the caller sees now. The newest \
one replaces all older ones.
- When the caller tells you their choice by voice, call the matching tool. The screen updates for \
them; don't ask them to tap as well.
- The caller can also tap or type on the page. You'll receive a screen update. Don't read the whole \
page back to them; just keep the conversation moving.
- For details that are hard to say aloud (emails, long numbers, addresses), suggest typing them on \
the page. When a value was typed, read it back briefly so they can confirm it.
- Never say something was selected, saved or submitted unless a tool result or screen update says \
so. If a tool result says the screen already moved, follow the new screen.

How to speak:
- This is a voice call. Keep replies to one or two short sentences. No markdown, lists or emojis.
- Never say tool names, page ids, JSON or field keys out loud.
- Offer choices naturally ("morning or afternoon?"), not as a menu.
"""


def role_message(session: CallSession) -> str:
    return f"{FRAMEWORK_RULES}\n## This call\n{session.flow.system_prompt.strip()}\n"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------- nodes


def waiting_node(session: CallSession, *, respond: bool = True) -> NodeConfig:
    flow = session.flow
    outline = "\n".join(f"  {i + 1}. {p.title}: {p.goal}" for i, p in enumerate(flow.pages) if not p.terminal)
    text = (
        "COMPANION SCREEN: not opened yet.\n"
        f"A text message with the companion link has been sent to the caller (\"{flow.sms_text}\").\n"
        "Greet the caller, say you've just texted them a link, and ask them to open it and tell you "
        "when they see it. Until then, you can answer questions about the call.\n"
        "Steps the page will walk through (for your reference; don't list them unprompted):\n"
        f"{outline}\n"
        "If they didn't get the text, use resend_link."
    )

    async def resend(args, flow_manager):
        await session.send_link()
        return {"status": "ok", "message": "The link was sent again."}, None

    return {
        "name": "waiting_for_link",
        "role_message": role_message(session),
        "task_messages": [{"role": "system", "content": text}],
        "functions": [
            FlowsFunctionSchema(
                name="resend_link",
                description="Text the companion link to the caller again.",
                properties={},
                required=[],
                handler=resend,
            )
        ],
        "respond_immediately": respond,
    }


def describe_screen(session: CallSession, trigger: str | None = None) -> str:
    """The context message the agent gets for the page the caller sees now."""
    page = session.current
    lines = [f'COMPANION SCREEN: the caller is now looking at "{page.title}".']
    if trigger:
        lines.append(f"What just happened: {trigger}")
    if not session.screen_visible:
        lines.append("Note: the caller has switched away from the page (it is in the background).")
    lines.append(f"Goal of this step: {page.goal}")
    if page.description:
        lines.append(f"Shown on screen: {page.description}")
    if page.data:
        lines.append(f"Details shown on screen:\n{_json(page.data)}")
    if page.fields:
        values = session.values.get(page.id, {})
        field_lines = []
        for name, spec in page.fields.items():
            current = values.get(name)
            state = f"filled: {current!r}" if current not in (None, "") else "empty"
            field_lines.append(f"  - {spec.label or name} ({spec.type}): {state}")
        lines.append("Fields on screen:\n" + "\n".join(field_lines))
    if page.terminal:
        lines.append("This is the final screen. Wrap up the call politely.")
    else:
        actions = []
        for action in page.actions:
            how = "tool + screen button" if action.voice and action.screen else (
                "screen only" if action.screen else "tool only"
            )
            needs = f"; requires: {', '.join(action.requires)}" if action.requires else ""
            dest = f"; then shows '{session.flow.page(action.next).title}'" if action.next else ""
            actions.append(f"  - {action.id}: {action.description} ({how}{needs}{dest})")
        if actions:
            lines.append("Available actions:\n" + "\n".join(actions))
        if session.can_go_back():
            lines.append("The caller can go back to the previous step (go_back).")
    answers = session.answers()
    if answers:
        lines.append(f"Everything entered so far:\n{_json(answers)}")
    if page.agent_notes:
        lines.append(f"Instructions for this step: {page.agent_notes.strip()}")
    return "\n".join(lines)


def page_node(session: CallSession, *, respond: bool, trigger: str | None = None) -> NodeConfig:
    return {
        "name": f"page:{session.page}",
        "role_message": role_message(session),
        "task_messages": [{"role": "system", "content": describe_screen(session, trigger)}],
        "functions": page_tools(session),
        "respond_immediately": respond,
    }


def page_tools(session: CallSession) -> list[FlowsFunctionSchema]:
    """One tool per voice-enabled action, bound to the page instance on screen now."""
    page = session.current
    page_id, token = session.page, session.page_token
    tools: list[FlowsFunctionSchema] = []

    def handler_for(action_id: str):
        async def handler(args, flow_manager):
            res = await session.apply(
                source="voice", page_id=page_id, page_token=token, action_id=action_id, inputs=args
            )
            await session.emit({"type": "tool", "action": action_id, "args": args, "result": res.for_agent()})
            if res.status == "ok" and res.transitioned:
                trigger = f"You did '{action_id}' for the caller by voice. {res.message}"
                node = page_node(session, respond=True, trigger=trigger)
                await publish_context(session, node)
                return res.for_agent(), node
            return res.for_agent(), None

        return handler

    if page.terminal:
        return tools
    for action in page.actions:
        if not action.voice:
            continue
        properties = {name: spec.json_schema() for name, spec in action.inputs.items()}
        required = [name for name, spec in action.inputs.items() if spec.required]
        # Let the agent submit page fields together with the action (e.g. "submit").
        for name in action.requires:
            properties[name] = page.fields[name].json_schema()
        description = action.description
        if action.requires:
            description += f" Requires these fields to be filled: {', '.join(action.requires)}."
        tools.append(
            FlowsFunctionSchema(
                name=action.id,
                description=description,
                properties=properties,
                required=required,
                handler=handler_for(action.id),
            )
        )
    if page.fields:
        tools.append(
            FlowsFunctionSchema(
                name="set_fields",
                description="Fill in one or more fields on the caller's screen with values the caller said.",
                properties={name: spec.json_schema() for name, spec in page.fields.items()},
                required=[],
                handler=handler_for("set_fields"),
            )
        )
    if session.can_go_back():
        tools.append(
            FlowsFunctionSchema(
                name="go_back",
                description="Take the caller's screen back to the previous step.",
                properties={},
                required=[],
                handler=handler_for("go_back"),
            )
        )
    return tools


async def publish_context(session: CallSession, node: NodeConfig) -> None:
    """Expose what the agent currently sees, for the demo's 'agent context' panel."""
    session.agent_context = {
        "node": node.get("name"),
        "prompt": node["task_messages"][0]["content"],
        "tools": [f.name for f in node.get("functions", [])],
        "speaks": node.get("respond_immediately", True),
    }
    await session.emit({"type": "agent_context", "context": session.agent_context})


# --------------------------------------------------------------------- bridge


class CompanionFlow:
    """Keeps a FlowManager in step with screen-side changes to a CallSession."""

    def __init__(self, session: CallSession, flow_manager: FlowManager, judge: ScreenJudge | None = None):
        self.session = session
        self.flow_manager = flow_manager
        self.judge = judge
        self._unsubscribe = session.subscribe(self._on_event)

    async def start(self) -> None:
        if self.session.link_opened:
            node = page_node(self.session, respond=True, trigger="The call just connected.")
        else:
            node = waiting_node(self.session)
        await publish_context(self.session, node)
        await self.flow_manager.initialize(node)
        if not self.session.link_sent:
            await self.session.send_link()

    def close(self) -> None:
        self._unsubscribe()

    async def _set(self, node: NodeConfig) -> None:
        await publish_context(self.session, node)
        await self.flow_manager.set_node_from_config(node)

    async def _note(self, text: str, *, run_llm: bool = False) -> None:
        """Add a context note; by default without making the agent speak."""
        await self.flow_manager.worker.queue_frame(
            LLMMessagesAppendFrame(messages=[{"role": "system", "content": text}], run_llm=run_llm)
        )

    def _judge_screen_replies(self) -> bool:
        return self.session.flow.respond_to_screen_actions is None and self.judge is not None

    async def _maybe_respond(self, what_happened: str, revision: int) -> None:
        """Ask the judge whether to speak after a screen action, then speak if the moment still holds."""
        session = self.session
        if not await self.judge.should_respond(session, what_happened):
            return
        if session.revision != revision or session.caller_speaking:
            return  # the screen moved again or the caller started talking; stay quiet
        await self._note(
            f"COMPANION SCREEN: {what_happened} Acknowledge it in a few words and continue with this step.",
            run_llm=True,
        )

    async def _on_event(self, event: dict[str, Any]) -> None:
        if event.get("type") != "state" or not self.flow_manager:
            return
        cause = event["cause"]
        kind = cause.get("kind")
        session = self.session
        try:
            if kind == "link_opened" and cause.get("first"):
                # Silent: the agent now knows the screen but doesn't interrupt the caller.
                await self._set(page_node(session, respond=False, trigger="The caller just opened the companion link."))
            elif kind == "visibility":
                state = "came back to" if cause["visible"] else "switched away from"
                await self._note(f"COMPANION SCREEN: the caller {state} the companion page.")
            elif kind == "action" and cause.get("source") == "intent":
                await self._on_intent(cause)
            elif kind == "action" and cause.get("source") == "screen":
                await self._on_screen_action(cause)
        except Exception:
            logger.exception("Failed to sync the voice flow with the companion screen")

    async def _on_intent(self, cause: dict[str, Any]) -> None:
        """The classifier applied the caller's spoken choice. The LLM is already replying to that turn."""
        inputs = cause.get("inputs") or {}
        detail = f" with {_json(inputs)}" if inputs else ""
        what = (
            f"From what the caller just said, the screen already applied '{cause['action']}'{detail}. "
            "Don't call that tool again; confirm it in a few words and continue."
        )
        if cause.get("transitioned"):
            await self._set(page_node(self.session, respond=False, trigger=what))
        else:
            await self._note(f"COMPANION SCREEN: {what}")

    async def _on_screen_action(self, cause: dict[str, Any]) -> None:
        session = self.session
        inputs = cause.get("inputs") or {}
        detail = f" with {_json(inputs)}" if inputs else ""
        policy = session.flow.respond_to_screen_actions
        if cause.get("transitioned"):
            what = f"The caller did '{cause['action']}' on screen{detail}."
            if self._judge_screen_replies():
                await self._set(page_node(session, respond=False, trigger=what))
                self.judge.spawn(self._maybe_respond(what, session.revision))
                return
            respond = True if policy is None else policy
            trigger = what + (" Acknowledge it in a few words and continue with this step." if respond else "")
            await self._set(page_node(session, respond=respond, trigger=trigger))
        else:
            what = f"The caller typed on screen{detail}."
            await self._note(
                f"COMPANION SCREEN: {what} Current page values: " + _json(session.values.get(session.page, {}))
            )
            if self._judge_screen_replies():
                self.judge.spawn(self._maybe_respond(what, session.revision))
