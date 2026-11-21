"""Call Companion: a voice agent and a shared on-screen page, driven by one flow spec."""

from .session import ActionResult, CallSession
from .spec import ActionSpec, FlowSpec, InputSpec, PageSpec, load_flows

__all__ = [
    "ActionResult",
    "ActionSpec",
    "CallSession",
    "FlowSpec",
    "InputSpec",
    "PageSpec",
    "load_flows",
]
