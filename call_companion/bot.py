"""The voice pipeline: browser audio over WebRTC -> STT -> LLM (Pipecat Flows) -> TTS.

Nothing in here knows about specific flows. Pages, prompts and tools all come
from the session's FlowSpec through :mod:`call_companion.flow`.
"""

from __future__ import annotations

import os

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.flows import FlowManager
from pipecat.frames.frames import LLMMessagesAppendFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from .flow import CompanionFlow
from .judge import ScreenJudge
from .services import VoiceConfig, build_classifier, build_services
from .session import CallSession


def voice_config(session: CallSession) -> VoiceConfig:
    """Environment defaults, then the flow's own ``voice:`` overrides."""
    return VoiceConfig.from_env().merged(session.flow.voice)


async def run_call(connection: SmallWebRTCConnection, session: CallSession) -> None:
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    config = voice_config(session)
    logger.info(f"Voice services: {config.describe()}")
    stt, llm, tts = build_services(config)
    classifier = build_classifier(config)
    judge = (
        ScreenJudge(
            classifier,
            intent_confidence=float(os.getenv("INTENT_CONFIDENCE", "0.8")),
            respond_confidence=float(os.getenv("RESPOND_CONFIDENCE", "0.5")),
        )
        if classifier
        else None
    )

    context = LLMContext()
    aggregators = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer())
    )
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            aggregators.user(),
            llm,
            tts,
            transport.output(),
            aggregators.assistant(),
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        idle_timeout_secs=600,
        enable_rtvi=False,
    )
    flow_manager = FlowManager(
        worker=worker, llm=llm, context_aggregator=aggregators, transport=transport
    )
    bridge = CompanionFlow(session, flow_manager, judge)

    @aggregators.user().event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        session.caller_speaking = True

    @aggregators.user().event_handler("on_user_turn_stopped")
    async def on_user_turn(aggregator, strategy, message):
        session.caller_speaking = False
        if message.content:
            await session.emit({"type": "transcript", "role": "caller", "text": message.content})
            if judge:
                # Runs alongside the LLM, which is answering the same turn.
                judge.spawn(judge.apply_speech(session, message.content))

    @aggregators.assistant().event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn(aggregator, message):
        if message.content:
            await session.emit(
                {"type": "transcript", "role": "agent", "text": message.content, "interrupted": message.interrupted}
            )

    async def inject_text(text: str) -> None:
        """Typed caller input, for demos without a microphone (and for testing)."""
        await session.emit({"type": "transcript", "role": "caller", "text": text, "typed": True})
        await worker.queue_frame(
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": text}], run_llm=True)
        )
        if judge:
            judge.spawn(judge.apply_speech(session, text))

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        logger.info(f"Call connected for session {session.id}")
        session.call_active = True
        session.inject_text = inject_text
        if judge:
            await judge.setup(worker.task_manager)
        await session.emit({"type": "call", "status": "connected"})
        await bridge.start()

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(transport, client):
        logger.info(f"Call ended for session {session.id}")
        await worker.cancel()

    try:
        await WorkerRunner(handle_sigint=False).run(worker)
    finally:
        bridge.close()
        if judge:
            await judge.cleanup()
        session.call_active = False
        session.inject_text = None
        await session.emit({"type": "call", "status": "ended"})
