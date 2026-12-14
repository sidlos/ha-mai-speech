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
        ({"status": 400}, None, "tts_test_failed", "HTTP 400"),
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
    add_self_test_mocks(mock_voices)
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


def selector_options(result: dict, key: str) -> list[str]:
    for marker, selector in result["data_schema"].schema.items():
        if marker == key:
            return selector.config["options"]
    raise KeyError(key)


def selector_config(result: dict, key: str) -> dict:
    for marker, selector in result["data_schema"].schema.items():
        if marker == key:
            return selector.config
    raise KeyError(key)


OPTIONS_INPUT = {
    CONF_STT_MODEL: "MAI-Transcribe-2.5",
    CONF_VOICE: "cs-CZ-Harper",
    CONF_TTS_MODEL: "MAI-Voice-2.1-Flash",
    CONF_STYLE: "neutral",
    CONF_RATE: 0,
}


async def test_options_model_lists(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    voices_payload: list,
) -> None:
    """A newer MAI-Voice model listed by Azure shows up; both model fields take typed values."""
    newer = dict(next(v for v in voices_payload if v["ShortName"] == "cs-CZ-Harper:MAI-Voice-2.1"))
    newer["ShortName"] = newer["Name"] = "cs-CZ-Harper:MAI-Voice-3"
    newer["VoiceTag"] = {**newer["VoiceTag"], "ModelSeries": ["MAI-Voice-3"]}
    other_language = dict(newer, Locale="de-DE", ShortName="de-DE-Harper:MAI-Voice-9")
    other_language["VoiceTag"] = {**newer["VoiceTag"], "ModelSeries": ["MAI-Voice-9"]}
    payload = [*voices_payload, newer, other_language]
    aioclient_mock.get(VOICES_URL, json=payload)
    await setup_entry(hass, config_entry)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert selector_options(result, CONF_TTS_MODEL) == [
        "MAI-Voice-2.1-Flash",
        "MAI-Voice-2.1",
        "MAI-Voice-3",
    ]
    assert selector_options(result, CONF_STT_MODEL) == ["MAI-Transcribe-2.5", "MAI-Transcribe-2"]
    assert selector_config(result, CONF_STT_MODEL)["custom_value"] is True
    assert selector_config(result, CONF_TTS_MODEL)["custom_value"] is True


async def test_options_custom_stt_model(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    """A typed newer model is tested with Azure, then saved and used."""
    await setup_entry(hass, config_entry)
    add_self_test_mocks(mock_voices)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_STT_MODEL: " MAI-Transcribe-3 "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_STT_MODEL] == "MAI-Transcribe-3"
    stt_call = next(c for c in mock_voices.mock_calls if str(c[1]) == STT_URL)
    fields = {f[0]["name"]: f[2] for f in stt_call[2]._fields}
    assert '"model": "MAI-Transcribe-3"' in fields["definition"]

    # The typed value stays selectable next time.
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert "MAI-Transcribe-3" in selector_options(result, CONF_STT_MODEL)


async def test_options_rejected_model(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    """A model Azure does not know is not saved; the form shows Azure's message."""
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, content=make_wav())
    mock_voices.post(
        STT_URL,
        status=400,
        json={
            "code": "InvalidRequest",
            "message": "Requested MAI transcription model 'MAI-Transcribe-3x' is not supported.",
        },
    )
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_STT_MODEL: "MAI-Transcribe-3x"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "stt_test_failed"}
    placeholders = result["description_placeholders"]
    assert placeholders["model"] == "MAI-Transcribe-3x"
    # Azure's own words, without our "rejected the request (400)" prefix.
    assert placeholders["error"] == (
        "Requested MAI transcription model 'MAI-Transcribe-3x' is not supported."
    )
    assert CONF_STT_MODEL not in config_entry.options


async def test_options_rejected_tts_model(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, status=400)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_TTS_MODEL: "MAI-Voice-7"}
    )
    assert result["errors"] == {"base": "tts_test_failed"}
    assert result["description_placeholders"]["voice"] == "cs-CZ-Harper:MAI-Voice-7"
    assert result["description_placeholders"]["error"] == "HTTP 400"
    tts_call = next(c for c in mock_voices.mock_calls if str(c[1]) == TTS_URL)
    assert b"cs-CZ-Harper:MAI-Voice-7" in tts_call[2]


async def test_options_saved_when_azure_unreachable(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A network problem says nothing about the choice: save it anyway."""
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, exc=aiohttp.ClientError())
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_STT_MODEL: "MAI-Transcribe-3"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "saving them anyway" in caplog.text


async def test_options_unchanged_models_not_tested(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    """Changing only style or rate costs nothing."""
    await setup_entry(hass, config_entry)
    calls = len(mock_voices.mock_calls)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_STYLE: "narrator", CONF_RATE: 15}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # Only the reload's voices/list call, no TTS/STT test.
    new_urls = {str(c[1]) for c in mock_voices.mock_calls[calls:]}
    assert TTS_URL not in new_urls
    assert STT_URL not in new_urls


async def test_options_empty_value(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, CONF_TTS_MODEL: "  "}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_TTS_MODEL: "required"}
