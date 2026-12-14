"""Fixtures for MAI Speech tests. HTTP responses come from VERIFIED_API.md."""

from __future__ import annotations

from collections.abc import Generator
import io
import json
from pathlib import Path
from typing import Any
import wave

from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.const import CONF_ENDPOINT, CONF_REGION, DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"

API_KEY = "test-key-0123456789abcdef"
REGION = "northeurope"
ENDPOINT = "https://test-resource.cognitiveservices.azure.com"

TTS_URL = f"https://{REGION}.tts.speech.microsoft.com/cognitiveservices/v1"
VOICES_URL = f"https://{REGION}.tts.speech.microsoft.com/cognitiveservices/voices/list"
ENDPOINT_VOICES_URL = f"{ENDPOINT}/tts/cognitiveservices/voices/list"
STT_URL = f"{ENDPOINT}/speechtotext/transcriptions:transcribe?api-version=2025-10-15"

ERROR_401 = {
    "error": {
        "code": "401",
        "message": "Access denied due to invalid subscription key or wrong API endpoint. "
        "Make sure to provide a valid key for an active subscription and use a correct "
        "regional API endpoint for your resource.",
    }
}


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components in every test."""


@pytest.fixture(autouse=True)
def tmp_config_dir(hass: HomeAssistant, tmp_path: Path) -> Generator[None]:
    """Keep the TTS cache out of the test harness package."""
    hass.config.config_dir = str(tmp_path)
    yield


@pytest.fixture
def voices_payload() -> list[dict[str, Any]]:
    return load_fixture("voices_list.json")


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="MAI Speech",
        unique_id="test-resource.cognitiveservices.azure.com",
        data={CONF_API_KEY: API_KEY, CONF_REGION: REGION, CONF_ENDPOINT: ENDPOINT},
        options={},
    )


@pytest.fixture
def mock_voices(aioclient_mock: AiohttpClientMocker, voices_payload: list) -> AiohttpClientMocker:
    """voices/list answers 200 on both hosts."""
    aioclient_mock.get(VOICES_URL, json=voices_payload)
    aioclient_mock.get(ENDPOINT_VOICES_URL, json=voices_payload)
    return aioclient_mock


def make_wav(seconds: float = 0.5) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


def add_self_test_mocks(aioclient_mock: AiohttpClientMocker) -> None:
    """TTS returns a WAV and STT hears the test phrase."""
    aioclient_mock.post(TTS_URL, content=make_wav())
    aioclient_mock.post(
        STT_URL,
        json={
            "durationMilliseconds": 900,
            "combinedPhrases": [{"text": "Test spojení."}],
            "phrases": [],
        },
    )


@pytest.fixture
def mock_self_test(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    add_self_test_mocks(aioclient_mock)
    return aioclient_mock


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
