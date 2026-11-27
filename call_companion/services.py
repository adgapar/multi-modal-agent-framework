"""Speech-to-text, LLM and text-to-speech, chosen by configuration rather than code.

Each stage has a provider and a model. Defaults come from environment variables
(see ``.env.example``); a flow can override any of them in a ``voice:`` block in
its ``flow.yaml``. New providers are added with ``@register("stt", "name")``.

    STT_PROVIDER=deepgram-flux   STT_MODEL=flux-general-en
    LLM_PROVIDER=openai          LLM_MODEL=gpt-6-luna   LLM_REASONING_EFFORT=<none|low|...>
    TTS_PROVIDER=elevenlabs      TTS_MODEL=eleven_v4_turbo  TTS_VOICE=<voice id>
    CLASSIFIER_PROVIDER=jev      CLASSIFIER_MODEL=<jev model>

The classifier is optional. It makes small, fast decisions around the LLM (see
:mod:`call_companion.judge`) and is switched on whenever its key is set.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal

Stage = Literal["stt", "llm", "tts", "classifier"]
OFF = {"", "none", "off"}


@dataclass(frozen=True)
class ServiceConfig:
    provider: str
    model: str | None = None
    voice: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VoiceConfig:
    stt: ServiceConfig
    llm: ServiceConfig
    tts: ServiceConfig
    classifier: ServiceConfig | None = None

    @classmethod
    def from_env(cls) -> VoiceConfig:
        env = os.getenv
        llm_options: dict[str, Any] = {}
        if effort := env("LLM_REASONING_EFFORT"):
            llm_options["reasoning_effort"] = effort
        if base_url := env("LLM_BASE_URL"):
            llm_options["base_url"] = base_url
        return cls(
            stt=ServiceConfig(env("STT_PROVIDER", "deepgram-flux"), env("STT_MODEL")),
            llm=ServiceConfig(env("LLM_PROVIDER", "openai"), env("LLM_MODEL"), options=llm_options),
            tts=ServiceConfig(env("TTS_PROVIDER", "elevenlabs"), env("TTS_MODEL"), env("TTS_VOICE")),
            classifier=(
                None
                if (provider := env("CLASSIFIER_PROVIDER", "jev").strip().lower()) in OFF
                else ServiceConfig(provider, env("CLASSIFIER_MODEL"))
            ),
        )

    def merged(self, overrides: dict[str, dict[str, Any]] | None) -> VoiceConfig:
        """Apply a flow's ``voice:`` block. Changing a provider resets its model and voice."""
        if not overrides:
            return self
        stages = {}
        for stage in ("stt", "llm", "tts", "classifier"):
            base: ServiceConfig | None = getattr(self, stage)
            o = dict(overrides.get(stage) or {})
            if str(o.get("provider", "")).lower() in OFF and "provider" in o:
                stages[stage] = None
                continue
            if base is None and "provider" not in o:
                stages[stage] = None
                continue
            if base is None or ("provider" in o and o["provider"] != base.provider):
                base = ServiceConfig(o.pop("provider"))
            o.pop("provider", None)
            options = {**base.options, **o.pop("options", {})}
            stages[stage] = replace(base, **o, options=options)
        return VoiceConfig(**stages)

    def describe(self) -> dict[str, str]:
        out = {}
        for stage in ("stt", "llm", "tts", "classifier"):
            c: ServiceConfig | None = getattr(self, stage)
            if stage == "classifier" and not classifier_enabled(self):
                out[stage] = "off"
                continue
            spec = PROVIDERS[stage].get(c.provider)
            model = c.model or (spec.default_model if spec else None)
            out[stage] = f"{c.provider}" + (f" · {model}" if model else "")
        return out


@dataclass(frozen=True)
class Provider:
    build: Callable[[ServiceConfig], Any]
    keys: tuple[str, ...]
    default_model: str | None = None


PROVIDERS: dict[Stage, dict[str, Provider]] = {"stt": {}, "llm": {}, "tts": {}, "classifier": {}}


def register(stage: Stage, name: str, *, keys: tuple[str, ...] = (), default_model: str | None = None):
    def wrap(build: Callable[[ServiceConfig], Any]):
        PROVIDERS[stage][name] = Provider(build, keys, default_model)
        return build

    return wrap


def _provider(stage: Stage, config: ServiceConfig) -> Provider:
    try:
        return PROVIDERS[stage][config.provider]
    except KeyError:
        known = ", ".join(PROVIDERS[stage])
        raise ValueError(f"Unknown {stage} provider '{config.provider}'. Known: {known}") from None


def classifier_enabled(config: VoiceConfig) -> bool:
    """The classifier is optional: it runs only when configured and its keys are set."""
    c = config.classifier
    if c is None or c.provider not in PROVIDERS["classifier"]:
        return False
    return all(os.getenv(k) for k in PROVIDERS["classifier"][c.provider].keys)


def missing_keys(config: VoiceConfig) -> list[str]:
    """Problems that stop a call from starting. The optional classifier is never one."""
    problems: list[str] = []
    for stage in ("stt", "llm", "tts"):
        try:
            provider = _provider(stage, getattr(config, stage))
        except ValueError as exc:
            problems.append(str(exc))
            continue
        problems += [k for k in provider.keys if not os.getenv(k) and k not in problems]
    return problems


def build(stage: Stage, config: ServiceConfig):
    provider = _provider(stage, config)
    model = config.model or provider.default_model
    return provider.build(replace(config, model=model))


def build_services(config: VoiceConfig):
    return build("stt", config.stt), build("llm", config.llm), build("tts", config.tts)


def build_classifier(config: VoiceConfig):
    """The configured classifier, or None when it is off or its key is missing."""
    if config.classifier is not None and config.classifier.provider not in PROVIDERS["classifier"]:
        known = ", ".join(PROVIDERS["classifier"])
        raise ValueError(f"Unknown classifier provider '{config.classifier.provider}'. Known: {known}")
    return build("classifier", config.classifier) if classifier_enabled(config) else None


# ------------------------------------------------------------------- STT


@register("stt", "deepgram-flux", keys=("DEEPGRAM_API_KEY",), default_model="flux-general-en")
def _deepgram_flux(c: ServiceConfig):
    # Flux does speech recognition and end-of-turn detection in one model.
    from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

    return DeepgramFluxSTTService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramFluxSTTService.Settings(model=c.model, **c.options),
    )


@register("stt", "deepgram", keys=("DEEPGRAM_API_KEY",), default_model="nova-3")
def _deepgram(c: ServiceConfig):
    from pipecat.services.deepgram.stt import DeepgramSTTService

    return DeepgramSTTService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramSTTService.Settings(model=c.model, **c.options),
    )


# ------------------------------------------------------------------- LLM


@register("llm", "openai", keys=("OPENAI_API_KEY",), default_model="gpt-6-luna")
def _openai_llm(c: ServiceConfig):
    options = dict(c.options)
    base_url = options.pop("base_url", None)
    effort = options.pop("reasoning_effort", None)
    if base_url:
        # OpenAI-compatible endpoints generally speak Chat Completions only.
        from pipecat.services.openai.llm import OpenAILLMService

        return OpenAILLMService(
            api_key=os.environ["OPENAI_API_KEY"],
            base_url=base_url,
            settings=OpenAILLMService.Settings(
                model=c.model, extra={"reasoning_effort": effort} if effort else {}, **options
            ),
        )
    # The Responses API over a WebSocket: Pipecat's recommended path for real-time
    # voice, and the only OpenAI API where Luna models take tools *and* reasoning.
    # With no effort set, Pipecat sends the model's lowest (``none`` for Luna).
    from pipecat.services.openai.responses.llm import (
        OpenAIResponsesLLMService,
        OpenAIResponsesReasoningConfig,
    )

    if effort:
        options["reasoning"] = OpenAIResponsesReasoningConfig(effort=effort)
    return OpenAIResponsesLLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAIResponsesLLMService.Settings(model=c.model, **options),
    )


@register("llm", "anthropic", keys=("ANTHROPIC_API_KEY",), default_model="claude-haiku-5-5")
def _anthropic_llm(c: ServiceConfig):
    from pipecat.services.anthropic.llm import AnthropicLLMService

    options = {k: v for k, v in c.options.items() if k not in {"reasoning_effort", "base_url"}}
    return AnthropicLLMService(
        api_key=os.environ["ANTHROPIC_API_KEY"],
        settings=AnthropicLLMService.Settings(model=c.model, **options),
    )


# ------------------------------------------------------------------- TTS


@register("tts", "elevenlabs", keys=("ELEVENLABS_API_KEY",), default_model="eleven_v4_turbo")
def _elevenlabs(c: ServiceConfig):
    voice = c.voice or "21m00Tcm4TlvDq8ikWAM"
    if c.model.startswith(("eleven_v3", "eleven_v4")):
        # v3/v4 models are only served by the Text-to-Dialogue WebSocket.
        from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService

        return ElevenLabsDialogueTTSService(
            api_key=os.environ["ELEVENLABS_API_KEY"],
            settings=ElevenLabsDialogueTTSService.Settings(model=c.model, voice=voice, **c.options),
        )
    from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

    return ElevenLabsTTSService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        settings=ElevenLabsTTSService.Settings(model=c.model, voice=voice, **c.options),
    )


@register("tts", "openai", keys=("OPENAI_API_KEY",), default_model="gpt-4o-mini-tts")
def _openai_tts(c: ServiceConfig):
    from pipecat.services.openai.tts import OpenAITTSService

    return OpenAITTSService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAITTSService.Settings(model=c.model, voice=c.voice or "alloy", **c.options),
    )


# ------------------------------------------------------------ classifier


@register("classifier", "jev", keys=("TYPESAFE_API_KEY",))
def _jev(c: ServiceConfig):
    # TypeSafe's Jev: typed answers with calibrated probabilities in a few hundred ms.
    from pipecat.classifiers.typesafe.jev.classifier import JevClassifier

    kwargs = {"model": c.model} if c.model else {}
    return JevClassifier(api_key=os.environ["TYPESAFE_API_KEY"], **kwargs, **c.options)
