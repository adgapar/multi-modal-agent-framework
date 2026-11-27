"""Small, fast decisions around the LLM, made by a classifier such as Jev.

The LLM stays in charge of the conversation. The judge answers two typed
questions that are cheap to ask and would otherwise wait on a full LLM turn:

* **What did the caller just pick?** After each caller turn, the judge asks in
  one request which option on the current screen fits the caller's words (a
  Choice) and whether they clearly chose anything at all (a yes/no, as TypeSafe
  recommends over a "none" option). If both are confident, the action is
  applied right away with ``source="intent"``, so the
  screen moves while the LLM is still starting its reply. When the LLM then
  calls the same tool, :meth:`CallSession.apply` answers "already done", so
  nothing moves twice.
* **Should the agent speak after this tap?** After a tap or typed value, the
  judge decides whether a spoken reply would help or just get in the way.

Both run with any :class:`~pipecat.classifiers.base_classifier.BaseClassifier`.
A failed or slow question never blocks the call: the LLM path still works.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

from loguru import logger
from pipecat.classifiers.base_classifier import BaseClassifier, ChoiceQuestion, YesNoQuestion

from .session import CallSession
from .spec import PageSpec

@dataclass(frozen=True)
class Option:
    action: str
    inputs: dict[str, Any]
    description: str


def speech_options(session: CallSession) -> dict[str, Option]:
    """Everything on the current screen the caller could pick just by saying it.

    Actions that need typed values (an email, a phone number) are left to the
    LLM, which can ask for them and fill them in.
    """
    if not session.link_opened or session.current.terminal:
        return {}
    page = session.current
    options: dict[str, Option] = {}
    for action in page.actions:
        if not action.voice or action.requires:
            continue
        required = [name for name, spec in action.inputs.items() if spec.required]
        label = action.label or action.description
        if not required:
            options[action.id] = Option(action.id, {}, label)
        elif len(required) == 1 and action.inputs[required[0]].type == "choice":
            name = required[0]
            spec = action.inputs[name]
            what = spec.label or spec.description or name.replace("_", " ")
            for value in spec.options or []:
                detail = _data_entry(page, value)
                desc = f"{what}: {value}" + (f" ({detail})" if detail else "")
                options[f"{action.id}: {value}"] = Option(action.id, {name: value}, desc)
    if session.can_go_back():
        options["go_back"] = Option("go_back", {}, "Go back to the previous step")
    return options


def _data_entry(page: PageSpec, value: str) -> str | None:
    """The on-screen details for a choice, from ``data`` entries matched by ``name``."""
    for items in (page.data or {}).values():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and str(item.get("name", "")).lower() == value.lower():
                rest = {k: v for k, v in item.items() if k != "name"}
                return ", ".join(f"{k}: {v}" for k, v in rest.items()) or None
    return None


class ScreenJudge:
    def __init__(
        self,
        classifier: BaseClassifier,
        *,
        intent_confidence: float = 0.8,
        commit_confidence: float = 0.7,
        respond_confidence: float = 0.5,
    ):
        self.classifier = classifier
        self.intent_confidence = intent_confidence
        self.commit_confidence = commit_confidence
        self.respond_confidence = respond_confidence
        self._tasks: set[asyncio.Task] = set()

    @property
    def name(self) -> str:
        return getattr(self.classifier, "model", None) or type(self.classifier).__name__

    async def setup(self, task_manager) -> None:
        try:
            await self.classifier.setup(task_manager)
        except Exception:
            logger.exception("Classifier setup failed; the judge will try on first use")

    async def cleanup(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        try:
            await self.classifier.cleanup()
        except Exception:
            logger.exception("Classifier cleanup failed")

    def spawn(self, coro) -> None:
        """Run a decision in the background so the pipeline never waits on it."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -------------------------------------------------------------- idea 1

    async def apply_speech(self, session: CallSession, utterance: str) -> dict[str, Any] | None:
        """Apply the caller's spoken choice to the screen if the classifier is sure of it."""
        options = speech_options(session)
        if not options or not utterance.strip():
            return None
        page_id, token, revision = session.page, session.page_token, session.revision
        questions = {
            "choice": ChoiceQuestion(
                instructions=(
                    "On a phone call, the caller and the agent share a screen. Which option on "
                    "the screen best matches what the caller said last?"
                ),
                options={key: o.description for key, o in options.items()},
            ),
            "committed": YesNoQuestion(
                instructions=(
                    "With their last words, did the caller clearly choose one of the options on "
                    "the screen, so it can be selected for them now?"
                ),
                yes="They stated or confirmed a choice, e.g. 'the afternoon one', 'yes, book it'.",
                no="They asked a question, hesitated, compared options, or talked about something else.",
            ),
        }
        state = {
            "screen": session.current.title,
            "goal": session.current.goal,
            "conversation": session.recent_lines(4),
            "caller_just_said": utterance,
        }
        started = time.monotonic()
        try:
            answers = await self.classifier.ask(state, questions)
        except Exception as exc:
            logger.warning(f"Intent check failed: {exc}")
            return None
        answer, committed = answers["choice"], answers["committed"]
        ms = round((time.monotonic() - started) * 1000)
        decision = {
            "kind": "intent",
            "utterance": utterance,
            "choice": answer.choice,
            "confidence": round(answer.confidence, 3),
            "committed": round(committed.probability, 3),
            "ms": ms,
            "applied": False,
        }
        option = options.get(answer.choice)
        sure = answer.confidence >= self.intent_confidence and committed.probability >= self.commit_confidence
        if option and sure and session.revision == revision:
            res = await session.apply(
                source="intent",
                page_id=page_id,
                page_token=token,
                action_id=option.action,
                inputs=option.inputs,
            )
            decision["applied"] = res.status == "ok"
            decision["result"] = res.status
        await session.emit({"type": "judge", **decision})
        return decision

    # -------------------------------------------------------------- idea 2

    async def should_respond(self, session: CallSession, what_happened: str) -> bool:
        """Would a spoken reply help right now, after something the caller did on screen?"""
        question = YesNoQuestion(
            instructions=(
                "On a phone call, the caller just did something on a screen they share with "
                "the voice agent. Should the agent say something right now?"
            ),
            yes=(
                "The caller would expect a reply: they finished a step, made a choice, typed "
                "a value that should be read back, or the call would go quiet otherwise."
            ),
            no=(
                "A reply would be redundant or interrupt: they are still filling in the page, "
                "the agent already covered this, or they are likely to keep tapping."
            ),
        )
        state = {
            "caller_did": what_happened,
            "screen_now": session.current.title,
            "goal": session.current.goal,
            "values_on_screen": session.values.get(session.page, {}),
            "conversation": session.recent_lines(4),
        }
        started = time.monotonic()
        try:
            answer = (await self.classifier.yes_no(json.loads(json.dumps(state, default=str)), {"reply": question}))[
                "reply"
            ]
        except Exception as exc:
            logger.warning(f"Respond check failed: {exc}")
            return False
        ms = round((time.monotonic() - started) * 1000)
        speak = answer.probability >= self.respond_confidence
        await session.emit(
            {
                "type": "judge",
                "kind": "respond",
                "event": what_happened,
                "speak": speak,
                "confidence": round(answer.probability, 3),
                "ms": ms,
            }
        )
        return speak
