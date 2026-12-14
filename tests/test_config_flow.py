"""Tests for the config, reauth and options flows."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import aiohttp
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.const import (
    CONF_ENDPOINT,
    CONF_RATE,
    CONF_REGION,
    CONF_STT_MODEL,
    CONF_STYLE,
    CONF_TTS_MODEL,
    CONF_VOICE,
    DOMAIN,
)

from .conftest import (
    API_KEY,
    ENDPOINT,
    ENDPOINT_VOICES_URL,
    ERROR_401,
    REGION,
    STT_URL,
    TTS_URL,
    VOICES_URL,
    add_self_test_mocks,
    make_wav,
    setup_entry,
)

USER_INPUT = {
    CONF_API_KEY: f" {API_KEY} ",
    CONF_REGION: "NorthEurope",
    CONF_ENDPOINT: f"{ENDPOINT}/",
}


@pytest.fixture
def mock_setup_entry():
    with patch(
        "custom_components.mai_speech.async_setup_entry", new=AsyncMock(return_value=True)
    ) as mock:
        yield mock


async def test_user_flow_success(
    hass: HomeAssistant,
    mock_voices: AiohttpClientMocker,
    mock_self_test: AiohttpClientMocker,
    mock_setup_entry: AsyncMock,
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "MAI Speech"
    assert result["data"] == {
        CONF_API_KEY: API_KEY,
        CONF_REGION: REGION,
        CONF_ENDPOINT: ENDPOINT,
    }
    assert result["result"].unique_id == "test-resource.cognitiveservices.azure.com"
    # Both hosts were checked, then a real TTS -> STT round trip.
    urls = {str(call[1]) for call in mock_voices.mock_calls}
    assert urls == {VOICES_URL, ENDPOINT_VOICES_URL, TTS_URL, STT_URL}
    tts_call = next(c for c in mock_voices.mock_calls if str(c[1]) == TTS_URL)
    assert tts_call[3]["X-Microsoft-OutputFormat"] == "riff-16khz-16bit-mono-pcm"
    assert b"cs-CZ-Harper:MAI-Voice-2.1-Flash" in tts_call[2]
    assert len(mock_setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("regional", "endpoint", "error"),
    [
        ({"status": 401}, {"status": 200, "json": []}, "invalid_auth"),
        ({"status": 200, "json": []}, {"status": 401, "json": ERROR_401}, "invalid_auth"),
        ({"status": 403}, {"status": 200, "json": []}, "invalid_auth"),
        ({"exc": aiohttp.ClientError()}, {"status": 200, "json": []}, "cannot_connect"),
        ({"exc": TimeoutError()}, {"status": 200, "json": []}, "cannot_connect"),
        ({"status": 200, "json": []}, {"status": 404}, "invalid_endpoint"),
        ({"status": 400}, {"status": 200, "json": []}, "unknown"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    voices_payload: list,
    mock_setup_entry: AsyncMock,
    regional: dict,
    endpoint: dict,
    error: str,
) -> None:
    aioclient_mock.get(VOICES_URL, **regional)
    aioclient_mock.get(ENDPOINT_VOICES_URL, **endpoint)
    add_self_test_mocks(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    # The form recovers once Azure accepts the key.
    aioclient_mock.clear_requests()
    aioclient_mock.get(VOICES_URL, json=voices_payload)
    aioclient_mock.get(ENDPOINT_VOICES_URL, json=voices_payload)
    add_self_test_mocks(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("tts", "stt", "error", "message"),
    [
        ({"status": 400}, None, "tts_test_failed", "Azure Speech rejected the request (400)"),
        (
            {"content": make_wav()},
            {
                "status": 400,
                "json": {
                    "code": "InvalidRequest",
                    "message": "Requested MAI transcription model 'MAI-Transcribe-2.5' is not supported.",
                },
            },
            "stt_test_failed",
            "is not supported",
        ),
        (
            {
                "status": 403,
                "json": {"error": {"code": "403", "message": "Out of call volume quota."}},
            },
            None,
            "quota_exceeded",
            "Out of call volume quota.",
        ),
        ({"status": 429}, None, "rate_limited", None),
    ],
)
async def test_user_flow_self_test_errors(
    hass: HomeAssistant,
    mock_voices: AiohttpClientMocker,
    mock_setup_entry: AsyncMock,
    tts: dict,
    stt: dict | None,
    error: str,
    message: str | None,
) -> None:
    """The key works, but a model does not: say which half failed and why."""
    mock_voices.post(TTS_URL, **tts)
    if stt is not None:
        mock_voices.post(STT_URL, **stt)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    if message:
        assert message in result["description_placeholders"]["error"]


async def test_user_flow_invalid_endpoint_format(
    hass: HomeAssistant, mock_setup_entry: AsyncMock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_ENDPOINT: "http://insecure.example"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ENDPOINT: "invalid_endpoint"}


async def test_user_flow_already_configured(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    mock_setup_entry: AsyncMock,
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_flow(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    voices_payload: list,
    mock_setup_entry: AsyncMock,
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    aioclient_mock.get(VOICES_URL, status=401)
    aioclient_mock.get(ENDPOINT_VOICES_URL, status=401, json=ERROR_401)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "still-disabled"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(VOICES_URL, json=voices_payload)
    aioclient_mock.get(ENDPOINT_VOICES_URL, json=voices_payload)
    add_self_test_mocks(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-key"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_API_KEY] == "new-key"
    assert config_entry.data[CONF_ENDPOINT] == ENDPOINT


async def test_options_flow(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_STT_MODEL: "MAI-Transcribe-2",
            CONF_VOICE: " cs-CZ-Grant ",
            CONF_TTS_MODEL: "MAI-Voice-2.1",
            CONF_STYLE: "narrator",
            CONF_RATE: 10.0,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_STT_MODEL: "MAI-Transcribe-2",
        CONF_VOICE: "cs-CZ-Grant",
        CONF_TTS_MODEL: "MAI-Voice-2.1",
        CONF_STYLE: "narrator",
        CONF_RATE: 10,
    }
    await hass.async_block_till_done()
    assert config_entry.state is config_entries.ConfigEntryState.LOADED
    assert config_entry.runtime_data.tts_model == "MAI-Voice-2.1"
