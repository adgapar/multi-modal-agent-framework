"""The authoring contract: a flow is a system prompt plus N pages.

A flow lives in its own directory with a ``flow.yaml`` and, optionally, the
HTML views it points at. Each page declares what the agent should know about it
(``goal``, ``data``, ``agent_notes``), what can be done on it (``fields`` and
``actions`` with typed inputs), when it is complete (``requires`` on an action)
and where it may go next (``next``). The voice tools, the agent prompt for each
step and the default on-screen UI are all generated from this one definition.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

IDENT = r"^[a-z][a-z0-9_]*$"
BUILTIN_ACTIONS = {"go_back", "set_fields"}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class InputSpec(BaseModel):
    """A typed value the caller or the agent can provide."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["choice", "text", "email", "phone", "number", "boolean", "date"] = "text"
    label: str | None = None
    description: str = ""
    options: list[str] | None = None
    required: bool = True
    pattern: str | None = None
    placeholder: str | None = None

    @model_validator(mode="after")
    def _choice_has_options(self) -> InputSpec:
        if self.type == "choice" and not self.options:
            raise ValueError("choice inputs need options")
        return self

    def json_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": "string"}
        if self.type == "choice":
            schema["enum"] = list(self.options or [])
        elif self.type == "number":
            schema = {"type": "number"}
        elif self.type == "boolean":
            schema = {"type": "boolean"}
        elif self.type == "date":
            schema["format"] = "date"
        description = self.description or self.label or ""
        if self.type in {"email", "phone"}:
            description = f"{description} ({self.type})".strip()
        if description:
            schema["description"] = description
        return schema

    def coerce(self, value: Any) -> Any:
        """Validate and normalise a submitted value, raising ValueError if invalid."""
        if self.type == "boolean":
            if isinstance(value, bool):
                return value
            if str(value).lower() in {"true", "yes", "1"}:
                return True
            if str(value).lower() in {"false", "no", "0"}:
                return False
            raise ValueError("expected yes or no")
        if self.type == "number":
            try:
                return float(value) if "." in str(value) else int(value)
            except (TypeError, ValueError):
                raise ValueError("expected a number") from None
        text = str(value).strip()
        if not text:
            raise ValueError("empty value")
        if self.type == "choice":
            match = next((o for o in self.options or [] if o.lower() == text.lower()), None)
            if match is None:
                raise ValueError(f"must be one of: {', '.join(self.options or [])}")
            return match
        if self.type == "email" and not EMAIL.match(text):
            raise ValueError("not a valid email address")
        if self.type == "phone" and len(re.sub(r"\D", "", text)) < 7:
            raise ValueError("not a valid phone number")
        if self.pattern and not re.fullmatch(self.pattern, text):
            raise ValueError("does not match the expected format")
        return text


class ActionSpec(BaseModel):
    """Something the caller (by tapping) or the agent (by tool call) can do on a page."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=IDENT)
    label: str | None = None
    description: str
    inputs: dict[str, InputSpec] = {}
    requires: list[str] = []
    next: str | None = None
    voice: bool = True
    screen: bool = True

    @model_validator(mode="after")
    def _not_builtin(self) -> ActionSpec:
        if self.id in BUILTIN_ACTIONS:
            raise ValueError(f"'{self.id}' is a built-in action name")
        return self


class PageSpec(BaseModel):
    """One step of the flow: one screen on the companion and one node in the voice flow."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=IDENT)
    title: str
    goal: str
    description: str | None = None
    agent_notes: str = ""
    data: dict[str, Any] = {}
    fields: dict[str, InputSpec] = {}
    actions: list[ActionSpec] = []
    view: str | None = None
    terminal: bool = False
    allow_back: bool = True

    def action(self, action_id: str) -> ActionSpec | None:
        return next((a for a in self.actions if a.id == action_id), None)


class FlowSpec(BaseModel):
    """A complete companion flow: a system prompt, a start page and its pages."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=IDENT)
    title: str
    description: str = ""
    system_prompt: str
    sms_text: str = "Here is the link we talked about:"
    start: str
    respond_to_screen_actions: bool | None = None  # None: the classifier decides (or always, without one)
    view: str | None = None
    voice: dict[str, dict[str, Any]] | None = None  # per-flow stt/llm/tts overrides
    pages: list[PageSpec]

    _root: Path | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check_graph(self) -> FlowSpec:
        ids = [p.id for p in self.pages]
        if len(ids) != len(set(ids)):
            raise ValueError("page ids must be unique")
        if self.start not in ids:
            raise ValueError(f"start page '{self.start}' is not defined")
        for page in self.pages:
            seen: set[str] = set()
            for action in page.actions:
                if action.id in seen:
                    raise ValueError(f"page '{page.id}' repeats action '{action.id}'")
                seen.add(action.id)
                if action.next and action.next not in ids:
                    raise ValueError(f"{page.id}.{action.id} goes to unknown page '{action.next}'")
                for name in action.requires:
                    if name not in page.fields:
                        raise ValueError(f"{page.id}.{action.id} requires unknown field '{name}'")
                clash = set(action.inputs) & set(page.fields)
                if clash:
                    raise ValueError(f"{page.id}.{action.id} inputs clash with fields {clash}")
            if page.terminal and page.actions:
                raise ValueError(f"terminal page '{page.id}' cannot have actions")
        return self

    @property
    def root(self) -> Path | None:
        return self._root

    def page(self, page_id: str) -> PageSpec:
        for page in self.pages:
            if page.id == page_id:
                return page
        raise KeyError(page_id)

    def view_for(self, page: PageSpec) -> str | None:
        """The HTML view for a page: its own, else the flow's shared mini-app, else built-in UI."""
        return page.view or self.view

    def view_path(self, view: str) -> Path | None:
        if self._root is None:
            return None
        path = (self._root / view).resolve()
        return path if path.is_relative_to(self._root.resolve()) and path.is_file() else None

    def asset_path(self, path: str) -> Path | None:
        """A file the companion may load: inside a folder that holds a declared view.

        Keeps ``flow.yaml`` (and its system prompt) and other private files off the web.
        """
        file = self.view_path(path)
        if file is None or file.name == "flow.yaml":
            return None
        views = {self.view_for(p) for p in self.pages} - {None}
        folders = {self.view_path(v).parent for v in views if self.view_path(v)}
        return file if any(file.is_relative_to(folder) for folder in folders) else None

    @classmethod
    def from_dict(cls, data: dict[str, Any], root: Path | None = None) -> FlowSpec:
        flow = cls.model_validate(data)
        flow._root = root
        if root is not None:
            for page in flow.pages:
                view = flow.view_for(page)
                if view and flow.view_path(view) is None:
                    raise ValueError(f"view '{view}' for page '{page.id}' not found in {root}")
        return flow

    @classmethod
    def load(cls, path: str | Path) -> FlowSpec:
        path = Path(path)
        file = path / "flow.yaml" if path.is_dir() else path
        return cls.from_dict(yaml.safe_load(file.read_text()), root=file.parent)


def load_flows(directory: str | Path) -> dict[str, FlowSpec]:
    """Load every ``*/flow.yaml`` under ``directory``, keyed by flow id."""
    flows: dict[str, FlowSpec] = {}
    for file in sorted(Path(directory).glob("*/flow.yaml")):
        flow = FlowSpec.load(file)
        if flow.id in flows:
            raise ValueError(f"duplicate flow id '{flow.id}'")
        flows[flow.id] = flow
    return flows
