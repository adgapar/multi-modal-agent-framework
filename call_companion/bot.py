"""The voice pipeline: browser audio over WebRTC -> STT -> LLM (Pipecat Flows) -> TTS.

Nothing in here knows about specific flows. Pages, prompts and tools all come
from the session's FlowSpec through :mod:`call_companion.flow`.
"""

from __future__ import annotations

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
from .services import VoiceConfig, build_services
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
    bridge = CompanionFlow(session, flow_manager)

    @aggregators.user().event_handler("on_user_turn_stopped")
    async def on_user_turn(aggregator, strategy, message):
        if message.content:
            await session.emit({"type": "transcript", "role": "caller", "text": message.content})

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

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        logger.info(f"Call connected for session {session.id}")
        session.call_active = True
        session.inject_text = inject_text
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
        session.call_active = False
        session.inject_text = None
        await session.emit({"type": "call", "status": "ended"})
