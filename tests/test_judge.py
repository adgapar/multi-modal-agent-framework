import asyncio
from pathlib import Path

from pipecat.classifiers.base_classifier import ChoiceResult, YesNoResult
from pipecat.frames.frames import LLMMessagesAppendFrame

from call_companion.flow import CompanionFlow, page_tools
from call_companion.judge import ScreenJudge, speech_options
from call_companion.session import CallSession
from call_companion.spec import load_flows

FLOWS = load_flows(Path(__file__).parent.parent / "flows")


class FakeClassifier:
    """Answers like Jev would, from canned choices; records what it was asked."""

    def __init__(self, choice="go_back", confidence=0.95, speak=0.9, during=None, committed=0.95):
        self.choice_answer = (choice, confidence)
        self.committed = committed
        self.speak = speak
        self.during = during  # coroutine factory run mid-question, to simulate a race
        self.asked = []

    async def ask(self, state, questions):
        self.asked.append((state, questions))
        if self.during:
            await self.during()
        choice, confidence = self.choice_answer
        assert choice in questions["choice"].options
        return {
            "choice": ChoiceResult(choice=choice, probabilities={choice: confidence}, confidence=confidence),
            "committed": YesNoResult(probability=self.committed),
        }

    async def yes_no(self, state, questions):
        self.asked.append((state, questions))
        return {"reply": YesNoResult(probability=self.speak)}


async def on_time_page():
    session = CallSession(FLOWS["visit"])
    await session.open_link()
    await session.apply(source="screen", page_id="service", action_id="choose_service", inputs={"service": "Follow-up"})
    return session


async def test_speech_options_cover_choices_and_skip_typed_actions():
    session = await on_time_page()
    options = speech_options(session)
    assert {"choose_time: Morning", "choose_time: Afternoon", "go_back"} <= set(options)
    assert "Dr. Okafor" in options["choose_time: Afternoon"].description  # from the page's data
    assert options["choose_time: Afternoon"].inputs == {"slot": "Afternoon"}

    interview = CallSession(FLOWS["interview"])
    await interview.open_link()
    interview.page = "contact"
    assert "submit_contact" not in speech_options(interview)  # needs typed email/phone


async def test_confident_choice_moves_screen_and_llm_tool_gets_already_done():
    session = await on_time_page()
    stale_tool = next(t for t in page_tools(session) if t.name == "choose_time")  # what the LLM holds
    judge = ScreenJudge(FakeClassifier("choose_time: Afternoon", 0.93))

    decision = await judge.apply_speech(session, "the later one please")
    assert decision["applied"] and session.page == "review"
    assert session.values["time"] == {"slot": "Afternoon"}

    # The LLM, answering the same turn, calls the tool it was given before the move.
    result, node = await stale_tool.handler({"slot": "afternoon"}, None)
    assert result["status"] == "ok" and "Already done" in result["message"]
    assert node is None and session.page == "review" and session.history == ["service", "time"]

    # A different choice from that old node is still stale.
    result, _ = await stale_tool.handler({"slot": "Morning"}, None)
    assert result["status"] == "stale"


async def test_unsure_or_uncommitted_changes_nothing():
    for confidence, committed in [(0.6, 0.99), (0.99, 0.2)]:
        session = await on_time_page()
        classifier = FakeClassifier("choose_time: Morning", confidence, committed=committed)
        decision = await ScreenJudge(classifier).apply_speech(session, "hmm, is morning earlier?")
        assert not decision["applied"] and session.page == "time"


async def test_tap_during_classification_wins():
    session = await on_time_page()

    async def tap():
        await session.apply(source="screen", page_id="time", action_id="choose_time", inputs={"slot": "Morning"})

    judge = ScreenJudge(FakeClassifier("choose_time: Afternoon", 0.99, during=tap))
    decision = await judge.apply_speech(session, "afternoon")
    assert not decision["applied"]
    assert session.values["time"] == {"slot": "Morning"}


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


def spoken(fm):
    return [f for f in fm.worker.frames if isinstance(f, LLMMessagesAppendFrame) and f.run_llm]


async def settle(judge):
    while judge._tasks:
        await asyncio.gather(*judge._tasks)


async def test_intent_moves_the_flow_silently():
    session = await on_time_page()
    fm = FakeFlowManager()
    bridge = CompanionFlow(session, fm, ScreenJudge(FakeClassifier("choose_time: Morning")))
    await bridge.judge.apply_speech(session, "morning works")
    assert fm.nodes[-1]["name"] == "page:review"
    assert fm.nodes[-1]["respond_immediately"] is False  # the LLM is already replying to that turn
    assert "already applied" in fm.nodes[-1]["task_messages"][0]["content"]
    bridge.close()


async def test_classifier_decides_whether_to_speak_after_a_tap():
    for speak, expected in [(0.9, 1), (0.1, 0)]:
        session = await on_time_page()
        fm = FakeFlowManager()
        judge = ScreenJudge(FakeClassifier(speak=speak))
        bridge = CompanionFlow(session, fm, judge)
        await session.apply(source="screen", page_id="time", action_id="choose_time", inputs={"slot": "Morning"})
        assert fm.nodes[-1]["name"] == "page:review" and fm.nodes[-1]["respond_immediately"] is False
        await settle(judge)
        assert len(spoken(fm)) == expected
        bridge.close()


async def test_no_reply_if_caller_started_talking():
    session = await on_time_page()
    fm = FakeFlowManager()
    judge = ScreenJudge(FakeClassifier(speak=0.99))
    bridge = CompanionFlow(session, fm, judge)
    await session.apply(source="screen", page_id="time", action_id="choose_time", inputs={"slot": "Morning"})
    session.caller_speaking = True
    await settle(judge)
    assert spoken(fm) == []
    bridge.close()


async def test_flow_setting_overrides_the_classifier():
    session = await on_time_page()
    session.flow = session.flow.model_copy(update={"respond_to_screen_actions": True})
    fm = FakeFlowManager()
    classifier = FakeClassifier(speak=0.0)
    bridge = CompanionFlow(session, fm, ScreenJudge(classifier))
    await session.apply(source="screen", page_id="time", action_id="choose_time", inputs={"slot": "Morning"})
    assert fm.nodes[-1]["respond_immediately"] is True and classifier.asked == []
    bridge.close()
