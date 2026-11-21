import asyncio
from pathlib import Path

import pytest

from call_companion.flow import CompanionFlow, page_node, page_tools, waiting_node
from call_companion.session import CallSession
from call_companion.spec import FlowSpec, load_flows

FLOWS = load_flows(Path(__file__).parent.parent / "flows")


def test_example_flows_load():
    assert {"visit", "interview"} <= set(FLOWS)
    assert FLOWS["visit"].view_for(FLOWS["visit"].page("time")) == "views/app.html"
    assert FLOWS["interview"].view_for(FLOWS["interview"].page("contact")) is None


def test_spec_rejects_unknown_destination():
    with pytest.raises(ValueError, match="unknown page"):
        FlowSpec.from_dict(
            {
                "id": "x",
                "title": "x",
                "system_prompt": "x",
                "start": "a",
                "pages": [{"id": "a", "title": "A", "goal": "g", "actions": [{"id": "go", "description": "d", "next": "zzz"}]}],
            }
        )


async def opened(flow_id="visit"):
    session = CallSession(FLOWS[flow_id])
    await session.open_link()
    return session


async def test_actions_rejected_before_link_opens():
    session = CallSession(FLOWS["visit"])
    res = await session.apply(source="voice", page_id="service", action_id="choose_service", inputs={"service": "Consultation"})
    assert res.status == "invalid"


async def test_choice_moves_to_next_page_and_records_value():
    session = await opened()
    res = await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "consultation"})
    assert res.status == "ok" and res.transitioned
    assert session.page == "time"
    assert session.values["service"] == {"service": "Consultation"}


async def test_invalid_choice_is_rejected():
    session = await opened()
    res = await session.apply(source="voice", page_id="service", action_id="choose_service", inputs={"service": "Surgery"})
    assert res.status == "invalid" and "service" in res.errors
    assert session.page == "service"


async def test_simultaneous_click_and_voice_produce_one_transition():
    session = await opened()
    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Follow-up"})
    token = session.page_token
    results = await asyncio.gather(
        session.apply(source="screen", page_id="time", page_token=token, action_id="choose_time", inputs={"slot": "Morning"}),
        session.apply(source="voice", page_id="time", page_token=token, action_id="choose_time", inputs={"slot": "Afternoon"}),
    )
    assert sorted(r.status for r in results) == ["ok", "stale"]
    assert session.page == "review"
    assert session.history == ["service", "time"]
    stale = next(r for r in results if r.status == "stale")
    assert stale.for_agent()["screen_now"]["page"] == "review"


async def test_stale_token_after_back_and_forth():
    session = await opened()
    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Follow-up"})
    old_token = session.page_token
    await session.apply(source="screen", page_id="time", action_id="go_back")
    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Consultation"})
    res = await session.apply(source="voice", page_id="time", page_token=old_token, action_id="choose_time", inputs={"slot": "Morning"})
    assert res.status == "stale"


async def test_requires_fields_and_screen_typed_values():
    session = await opened("interview")
    await session.apply(source="screen", page_id="role", action_id="choose_role", inputs={"role": "Shift Lead"})
    await session.apply(source="voice", page_id="slot", action_id="choose_slot", inputs={"slot": "Tuesday 1:00 PM"})
    res = await session.apply(source="voice", page_id="contact", action_id="submit_contact")
    assert res.status == "invalid" and set(res.errors) == {"email", "phone"}
    res = await session.apply(source="screen", page_id="contact", action_id="set_fields", inputs={"email": "not-an-email"})
    assert res.status == "invalid"
    await session.apply(source="screen", page_id="contact", action_id="set_fields", inputs={"email": "ana@example.com"})
    # Typed value is in what the agent sees.
    assert "ana@example.com" in page_node(session, respond=False)["task_messages"][0]["content"]
    res = await session.apply(source="voice", page_id="contact", action_id="submit_contact", inputs={"phone": "+1 555 222 3333"})
    assert res.status == "ok" and session.page == "review"


def test_tools_are_generated_from_page_spec():
    session = CallSession(FLOWS["interview"])
    session.link_opened = True
    session.page = "contact"
    session.history = ["role", "slot"]
    names = {t.name for t in page_tools(session)}
    assert names == {"submit_contact", "set_fields", "go_back"}
    submit = next(t for t in page_tools(session) if t.name == "submit_contact")
    assert set(submit.properties) == {"email", "phone"}
    assert waiting_node(session)["functions"][0].name == "resend_link"


async def test_voice_tool_returns_next_node():
    session = await opened()
    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Consultation"})
    tool = next(t for t in page_tools(session) if t.name == "choose_time")
    assert tool.properties["slot"]["enum"] == ["Morning", "Afternoon"]
    result, node = await tool.handler({"slot": "Afternoon"}, None)
    assert result["status"] == "ok"
    assert node["name"] == "page:review"
    assert node["respond_immediately"] is True
    assert "Afternoon" in node["task_messages"][0]["content"]
    # A late duplicate call from the same (now stale) node doesn't move anything.
    result, node = await tool.handler({"slot": "Morning"}, None)
    assert result["status"] == "stale" and node is None
    assert session.values["time"] == {"slot": "Afternoon"}


class FakeWorker:
    def __init__(self):
        self.frames = []

    async def queue_frame(self, frame):
        self.frames.append(frame)


class FakeFlowManager:
    def __init__(self):
        self.nodes = []
        self.worker = FakeWorker()

    async def initialize(self, node):
        self.nodes.append(node)

    async def set_node_from_config(self, node):
        self.nodes.append(node)


async def test_bridge_syncs_screen_events_into_the_voice_flow():
    session = CallSession(FLOWS["visit"])
    fm = FakeFlowManager()
    bridge = CompanionFlow(session, fm)
    await bridge.start()
    assert fm.nodes[-1]["name"] == "waiting_for_link" and session.link_sent

    await session.open_link()  # silent update
    assert fm.nodes[-1]["name"] == "page:service"
    assert fm.nodes[-1]["respond_immediately"] is False

    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Consultation"})
    assert fm.nodes[-1]["name"] == "page:time"
    assert "on screen" in fm.nodes[-1]["task_messages"][0]["content"]

    # Voice-driven changes are transitioned by Pipecat Flows itself, not the bridge.
    count = len(fm.nodes)
    await session.apply(source="voice", page_id="time", action_id="choose_time", inputs={"slot": "Morning"})
    assert len(fm.nodes) == count
    bridge.close()


async def test_nodes_are_accepted_by_real_pipecat_flow_manager():
    from pipecat.flows import FlowManager
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.services.openai.llm import OpenAILLMService

    class Worker:
        def __init__(self):
            self.frames = []

        async def queue_frame(self, frame):
            self.frames.append(frame)

        def set_reached_downstream_filter(self, types):
            pass

        def add_reached_downstream_filter(self, types):
            pass

        def event_handler(self, name):
            return lambda fn: fn

        async def queue_frames(self, frames):
            self.frames.extend(frames)

    worker = Worker()
    llm = OpenAILLMService(api_key="test")
    fm = FlowManager(worker=worker, llm=llm, context_aggregator=LLMContextAggregatorPair(LLMContext()))
    session = CallSession(FLOWS["interview"])
    bridge = CompanionFlow(session, fm)
    await bridge.start()
    assert fm.current_node == "waiting_for_link"
    await session.open_link()
    assert fm.current_node == "page:role"
    await session.apply(source="screen", page_id="role", action_id="choose_role", inputs={"role": "Shift Lead"})
    await session.apply(source="screen", page_id="slot", action_id="choose_slot", inputs={"slot": "Monday 4:00 PM"})
    assert fm.current_node == "page:contact"
    tools = [f for f in worker.frames if type(f).__name__ == "LLMSetToolsFrame"][-1].tools
    assert {t.name for t in tools.standard_tools} == {"submit_contact", "set_fields", "go_back"}
    bridge.close()
