"""One call's shared state: which page the caller sees and what has been entered.

Every change — a tap on the companion page, a typed field, an agent tool call —
goes through :meth:`CallSession.apply`. It runs under one lock and checks that
the action targets the page that is on screen *right now* (via ``page_token``),
so a tap and a spoken choice that race each other produce exactly one
transition; the loser gets back the current state instead.

Sources: ``screen`` (a tap or typed value), ``voice`` (an agent tool call) and
``intent`` (the classifier applying what the caller just said, ahead of the LLM).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .spec import FlowSpec, PageSpec

Source = Literal["screen", "voice", "intent"]
Listener = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class ActionResult:
    status: Literal["ok", "stale", "invalid"]
    message: str
    source: Source
    action: str
    page_before: str
    transitioned: bool = False
    errors: dict[str, str] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)

    def for_agent(self) -> dict[str, Any]:
        """The tool result the LLM sees."""
        current = self.state.get("current") or {}
        result: dict[str, Any] = {"status": self.status, "message": self.message}
        if self.errors:
            result["errors"] = self.errors
        result["screen_now"] = {
            "page": current.get("id"),
            "title": current.get("title"),
            "values": current.get("values"),
        }
        return result


class CallSession:
    def __init__(self, flow: FlowSpec, session_id: str | None = None):
        self.id = session_id or uuid.uuid4().hex[:10]
        self.flow = flow
        self.created_at = time.time()
        self.link_sent = False
        self.link_opened = False
        self.screen_visible = False
        self.page = flow.start
        self.page_token = 0
        self.revision = 0
        self.values: dict[str, dict[str, Any]] = {}
        self.history: list[str] = []
        self.agent_context: dict[str, Any] | None = None
        self.call_active = False
        self.inject_text: Callable[[str], Awaitable[None]] | None = None
        self.caller_speaking = False
        self.transcript: list[dict[str, str]] = []
        # The last action that moved the screen, so a late duplicate of it can be
        # answered with "already done" instead of "stale".
        self._last_move: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        self._listeners: list[Listener] = []

    # ----------------------------------------------------------------- events

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    async def emit(self, event: dict[str, Any]) -> None:
        event.setdefault("at", time.time())
        if event.get("type") == "transcript":
            self.transcript.append({"role": event["role"], "text": event["text"]})
        for listener in list(self._listeners):
            try:
                await listener(event)
            except Exception:  # a broken listener must not break the call
                import logging

                logging.getLogger(__name__).exception("session listener failed")

    async def _changed(self, cause: dict[str, Any]) -> None:
        self.revision += 1
        await self.emit({"type": "state", "cause": cause, "state": self.snapshot()})

    # ------------------------------------------------------------------ state

    @property
    def current(self) -> PageSpec:
        return self.flow.page(self.page)

    @property
    def completed(self) -> bool:
        return self.link_opened and self.current.terminal

    def recent_lines(self, n: int = 6) -> list[str]:
        return [f"{'Agent' if t['role'] == 'agent' else 'Caller'}: {t['text']}" for t in self.transcript[-n:]]

    def can_go_back(self) -> bool:
        return bool(self.history) and self.current.allow_back and not self.current.terminal

    def page_public(self, page: PageSpec | None = None) -> dict[str, Any]:
        page = page or self.current
        return {
            "id": page.id,
            "title": page.title,
            "goal": page.goal,
            "description": page.description,
            "data": page.data,
            "fields": {k: v.model_dump(exclude_none=True) for k, v in page.fields.items()},
            "actions": [
                a.model_dump(exclude_none=True, exclude={"voice"}) for a in page.actions if a.screen
            ],
            "view": self.flow.view_for(page),
            "terminal": page.terminal,
            "can_go_back": self.can_go_back() if page.id == self.page else False,
            "values": dict(self.values.get(page.id, {})),
        }

    def answers(self) -> dict[str, dict[str, Any]]:
        """Values entered so far, keyed by page title, in visiting order."""
        out: dict[str, dict[str, Any]] = {}
        for page_id in [*self.history, self.page]:
            if self.values.get(page_id):
                out[self.flow.page(page_id).title] = dict(self.values[page_id])
        return out

    def snapshot(self) -> dict[str, Any]:
        return {
            "session_id": self.id,
            "flow": {
                "id": self.flow.id,
                "title": self.flow.title,
                "pages": [{"id": p.id, "title": p.title, "terminal": p.terminal} for p in self.flow.pages],
            },
            "link": {
                "sent": self.link_sent,
                "opened": self.link_opened,
                "visible": self.screen_visible,
            },
            "call_active": self.call_active,
            "page": self.page,
            "page_token": self.page_token,
            "revision": self.revision,
            "completed": self.completed,
            "history": list(self.history),
            "values": {k: dict(v) for k, v in self.values.items()},
            "answers": self.answers(),
            "current": self.page_public(),
        }

    # ---------------------------------------------------------------- changes

    async def send_link(self) -> None:
        async with self._lock:
            self.link_sent = True
            await self.emit({"type": "sms", "text": self.flow.sms_text, "session_id": self.id})
            await self._changed({"kind": "link_sent"})

    async def open_link(self) -> bool:
        """Mark the companion as opened. Returns True only for the first open."""
        async with self._lock:
            first = not self.link_opened
            self.link_opened = True
            self.screen_visible = True
            await self._changed({"kind": "link_opened", "first": first})
            return first

    async def set_visibility(self, visible: bool) -> None:
        async with self._lock:
            if not self.link_opened or self.screen_visible == visible:
                return
            self.screen_visible = visible
            await self._changed({"kind": "visibility", "visible": visible})

    async def apply(
        self,
        *,
        source: Source,
        page_id: str,
        action_id: str,
        inputs: dict[str, Any] | None = None,
        page_token: int | None = None,
    ) -> ActionResult:
        """Validate and apply one action from the screen or the agent."""
        inputs = dict(inputs or {})
        async with self._lock:
            before = self.page

            def result(status, message, **kw) -> ActionResult:
                return ActionResult(
                    status=status,
                    message=message,
                    source=source,
                    action=action_id,
                    page_before=before,
                    state=self.snapshot(),
                    **kw,
                )

            if not self.link_opened:
                return result("invalid", "The caller has not opened the companion page yet.")
            if page_id != self.page or (page_token is not None and page_token != self.page_token):
                if self._repeats_last_move(page_id, page_token, action_id, inputs):
                    return result(
                        "ok",
                        f"Already done: this was applied a moment ago. Screen now shows '{self.current.title}'.",
                    )
                return result(
                    "stale",
                    f"Nothing changed: the screen has already moved to '{self.current.title}'.",
                )
            page = self.current
            if page.terminal:
                return result("invalid", "This flow is already complete.")

            if action_id == "go_back":
                if not self.can_go_back():
                    return result("invalid", "There is no previous step to go back to.")
                self._last_move = {"page": before, "token": self.page_token, "action": action_id, "inputs": {}}
                self.page = self.history.pop()
                self.page_token = self.revision + 1
                res = result("ok", f"Went back to '{self.current.title}'.", transitioned=True)
                await self._changed(self._cause(source, action_id, before, {}))
                res.state = self.snapshot()
                return res

            if action_id == "set_fields":
                errors, clean = _validate(page.fields, inputs, partial=True)
                if errors:
                    return result("invalid", "Some values were not accepted.", errors=errors)
                if not clean:
                    return result("invalid", "No fields were provided.")
                self.values.setdefault(page.id, {}).update(clean)
                res = result("ok", "Saved " + ", ".join(clean) + ".")
                await self._changed(self._cause(source, action_id, before, clean))
                res.state = self.snapshot()
                return res

            action = page.action(action_id)
            if action is None or (source == "screen" and not action.screen):
                return result("invalid", f"'{action_id}' is not available on this page.")
            if source == "voice" and not action.voice:
                return result("invalid", f"'{action_id}' can only be done on screen.")

            # Field values may ride along with any action (e.g. a form submit).
            field_inputs = {k: inputs.pop(k) for k in list(inputs) if k in page.fields}
            errors, fields_clean = _validate(page.fields, field_inputs, partial=True)
            action_errors, action_clean = _validate(action.inputs, inputs, partial=False)
            errors.update(action_errors)
            if errors:
                return result("invalid", "Some values were not accepted.", errors=errors)

            merged = {**self.values.get(page.id, {}), **fields_clean}
            missing = [name for name in action.requires if merged.get(name) in (None, "")]
            if missing:
                labels = [page.fields[m].label or m for m in missing]
                return result(
                    "invalid",
                    "Still needed before this step is complete: " + ", ".join(labels) + ".",
                    errors={m: "required" for m in missing},
                )

            self.values[page.id] = {**merged, **action_clean}
            transitioned = bool(action.next)
            if transitioned:
                self._last_move = {
                    "page": page.id,
                    "token": self.page_token,
                    "action": action_id,
                    "inputs": {**fields_clean, **action_clean},
                }
                self.history.append(page.id)
                self.page = action.next
                self.page_token = self.revision + 1
            label = action.label or action.id
            message = f"Done: {label}." + (f" Screen now shows '{self.current.title}'." if transitioned else "")
            res = result("ok", message, transitioned=transitioned)
            await self._changed(self._cause(source, action_id, before, {**fields_clean, **action_clean}))
            res.state = self.snapshot()
            return res

    def _repeats_last_move(self, page_id: str, page_token: int | None, action_id: str, inputs: dict[str, Any]) -> bool:
        last = self._last_move
        if not last or last["page"] != page_id or last["action"] != action_id:
            return False
        if page_token is not None and page_token != last["token"]:
            return False
        page = self.flow.page(page_id)
        action = page.action(action_id)
        specs = {**page.fields, **(action.inputs if action else {})}
        errors, clean = _validate(specs, inputs, partial=True)
        return not errors and all(last["inputs"].get(k) == v for k, v in clean.items())

    def _cause(self, source: Source, action: str, page: str, inputs: dict[str, Any]) -> dict[str, Any]:
        return {
            "kind": "action",
            "source": source,
            "action": action,
            "from_page": page,
            "to_page": self.page,
            "transitioned": page != self.page,
            "inputs": inputs,
        }


def _validate(specs, inputs: dict[str, Any], *, partial: bool):
    errors: dict[str, str] = {}
    clean: dict[str, Any] = {}
    for name, value in inputs.items():
        spec = specs.get(name)
        if spec is None:
            errors[name] = "unknown field"
            continue
        if value is None or value == "":
            continue
        try:
            clean[name] = spec.coerce(value)
        except ValueError as exc:
            errors[name] = str(exc)
    if not partial:
        for name, spec in specs.items():
            if spec.required and name not in clean and name not in errors:
                errors[name] = "required"
    return errors, clean
