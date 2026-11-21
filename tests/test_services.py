import pytest

from call_companion.services import PROVIDERS, ServiceConfig, VoiceConfig, build, missing_keys

KEYS = ("OPENAI_API_KEY", "DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "ANTHROPIC_API_KEY")
SETTINGS = ("STT_PROVIDER", "STT_MODEL", "LLM_PROVIDER", "LLM_MODEL", "LLM_REASONING_EFFORT",
            "LLM_BASE_URL", "TTS_PROVIDER", "TTS_MODEL", "TTS_VOICE")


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
    }
    assert config.llm.options == {"reasoning_effort": "low"}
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
