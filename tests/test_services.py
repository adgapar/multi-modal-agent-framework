import pytest

from call_companion.services import (
    PROVIDERS,
    ServiceConfig,
    VoiceConfig,
    build,
    build_classifier,
    missing_keys,
)

KEYS = ("OPENAI_API_KEY", "DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "ANTHROPIC_API_KEY", "TYPESAFE_API_KEY")
SETTINGS = ("STT_PROVIDER", "STT_MODEL", "LLM_PROVIDER", "LLM_MODEL", "LLM_REASONING_EFFORT",
            "LLM_BASE_URL", "TTS_PROVIDER", "TTS_MODEL", "TTS_VOICE", "CLASSIFIER_PROVIDER", "CLASSIFIER_MODEL")


@pytest.fixture
def env(monkeypatch):
    for k in KEYS + SETTINGS:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_defaults(env):
    config = VoiceConfig.from_env()
    assert config.describe() == {
        "stt": "deepgram-flux · flux-general-en",
        "llm": "openai · gpt-6-luna",
        "tts": "elevenlabs · eleven_v4_turbo",
        "classifier": "off",
    }
    assert config.llm.options == {}
    assert set(missing_keys(config)) == {"DEEPGRAM_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY"}


def test_env_and_flow_overrides(env):
    env.setenv("LLM_PROVIDER", "anthropic")
    env.setenv("TTS_MODEL", "eleven_flash_v2_5")
    config = VoiceConfig.from_env().merged({"stt": {"model": "flux-general-multi"}, "tts": {"voice": "abc"}})
    assert config.llm.provider == "anthropic" and config.describe()["llm"] == "anthropic · claude-haiku-5-5"
    assert config.stt == ServiceConfig("deepgram-flux", "flux-general-multi")
    assert config.tts.model == "eleven_flash_v2_5" and config.tts.voice == "abc"
    # Switching provider in a flow drops the env model meant for the old provider.
    assert VoiceConfig.from_env().merged({"tts": {"provider": "openai"}}).tts == ServiceConfig("openai")


def test_unknown_provider_is_reported(env):
    config = VoiceConfig.from_env().merged({"stt": {"provider": "nope"}})
    assert any("Unknown stt provider 'nope'" in p for p in missing_keys(config))


@pytest.mark.parametrize("stage,name", [(s, n) for s, ps in PROVIDERS.items() for n in ps])
def test_every_provider_builds(env, stage, name):
    for k in KEYS:
        env.setenv(k, "test")
    options = {"reasoning_effort": "low"} if stage == "llm" else {}
    service = build(stage, ServiceConfig(name, options=options))
    assert service is not None


def test_classifier_runs_whenever_its_key_is_set(env):
    config = VoiceConfig.from_env()
    assert build_classifier(config) is None  # no key: off, and never blocks a call
    assert "TYPESAFE_API_KEY" not in missing_keys(config)

    env.setenv("TYPESAFE_API_KEY", "test")
    config = VoiceConfig.from_env()
    assert config.describe()["classifier"] == "jev"
    assert type(build_classifier(config)).__name__ == "JevClassifier"

    assert build_classifier(config.merged({"classifier": {"provider": "none"}})) is None
    env.setenv("CLASSIFIER_PROVIDER", "off")
    assert build_classifier(VoiceConfig.from_env()) is None


def test_service_classes_match_the_models(env):
    for k in KEYS:
        env.setenv(k, "test")
    names = lambda stage, c: type(build(stage, c)).__name__
    assert names("llm", ServiceConfig("openai")) == "OpenAIResponsesLLMService"
    assert names("llm", ServiceConfig("openai", options={"base_url": "http://x/v1"})) == "OpenAILLMService"
    assert names("tts", ServiceConfig("elevenlabs")) == "ElevenLabsDialogueTTSService"
    assert names("tts", ServiceConfig("elevenlabs", "eleven_flash_v2_5")) == "ElevenLabsTTSService"
