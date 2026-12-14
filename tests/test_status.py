"""Tests for status sensors, the quota repair issue and the test button."""

from __future__ import annotations

from unittest.mock import patch

import aiohttp
from homeassistant.components import tts
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.const import DOMAIN
from custom_components.mai_speech.diagnostics import async_get_config_entry_diagnostics

from .conftest import ERROR_401, STT_URL, TTS_URL, add_self_test_mocks, make_wav, setup_entry

STATUS = "sensor.mai_speech_status"
LAST_ERROR = "sensor.mai_speech_last_error"
LAST_SUCCESS = "sensor.mai_speech_last_success"
BUTTON = "button.mai_speech_test_connection"
QUOTA_BODY = {
    "error": {
        "code": "403",
        "message": "Out of call volume quota. Quota will be replenished in 2 days.",
    }
}


async def speak(hass: HomeAssistant) -> None:
    entity = hass.data[tts.DATA_COMPONENT].get_entity("tts.mai_speech")
    await entity.async_get_tts_audio("Ahoj", "cs-CZ", {})


async def test_entities_after_setup(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    status = hass.states.get(STATUS)
    assert status.state == "ok"
    assert status.attributes["friendly_name"] == "MAI Speech Status"
    assert status.attributes["options"] == [
        "ok",
        "auth_failed",
        "quota_exceeded",
        "rate_limited",
        "unreachable",
        "error",
    ]
    assert status.attributes["voices_source"] == "api"
    assert hass.states.get(LAST_ERROR).state == STATE_UNKNOWN
    assert hass.states.get(LAST_SUCCESS).state != STATE_UNKNOWN
    assert hass.states.get(BUTTON) is not None


async def test_status_follows_errors_and_recovery(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, status=401, json=ERROR_401)
    with pytest.raises(HomeAssistantError):
        await speak(hass)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "auth_failed"
    last_error = hass.states.get(LAST_ERROR)
    assert last_error.state.startswith("synthesizing speech: Azure rejected the API key (401)")
    assert last_error.attributes["time"]

    mock_voices.clear_requests()
    mock_voices.post(TTS_URL, content=b"ID3audio")
    await speak(hass)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "ok"
    # The last error stays visible after recovery.
    assert "401" in hass.states.get(LAST_ERROR).state


@pytest.mark.parametrize(
    ("response", "status"),
    [
        ({"status": 429, "headers": {"Retry-After": "5"}}, "rate_limited"),
        ({"exc": aiohttp.ClientError()}, "unreachable"),
        ({"status": 503}, "unreachable"),
        ({"status": 400}, "error"),
    ],
)
async def test_status_values(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    response: dict,
    status: str,
) -> None:
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, **response)
    with pytest.raises(HomeAssistantError):
        await speak(hass)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == status


async def test_quota_repair_issue(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, status=403, json=QUOTA_BODY)
    for _ in range(2):
        with pytest.raises(HomeAssistantError) as info:
            await speak(hass)
        assert info.value.translation_key == "quota_exceeded"
    await hass.async_block_till_done()

    assert hass.states.get(STATUS).state == "quota_exceeded"
    assert caplog.text.count("Azure Speech quota is used up") == 1
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"quota_exceeded_{config_entry.entry_id}")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.ERROR
    assert "Out of call volume quota" in issue.translation_placeholders["error"]
    # A quota 403 is not a rejected key: no reauth prompt.
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    mock_voices.clear_requests()
    mock_voices.post(TTS_URL, content=b"ID3audio")
    await speak(hass)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "ok"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"quota_exceeded_{config_entry.entry_id}")
        is None
    )


async def test_test_button_success(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    add_self_test_mocks(mock_voices)
    with patch(
        "custom_components.mai_speech.button.persistent_notification.async_create"
    ) as notify:
        await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)
    await hass.async_block_till_done()

    notify.assert_called_once()
    assert "Test spojení." in notify.call_args.args[1]
    status = hass.states.get(STATUS)
    assert status.state == "ok"
    assert status.attributes["last_test_heard"] == "Test spojení."
    assert status.attributes["last_test_tts_ms"] >= 0


async def test_test_button_failure(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, content=make_wav())  # TTS works...
    mock_voices.post(  # ...STT does not
        STT_URL,
        status=400,
        json={
            "code": "InvalidRequest",
            "message": "Requested MAI transcription model 'X' is not supported.",
        },
    )
    with pytest.raises(HomeAssistantError) as info:
        await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)
    assert info.value.translation_key == "test_failed"
    assert info.value.translation_placeholders["stage"] == "stt"
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "error"
    assert hass.states.get(LAST_ERROR).state.startswith(
        "testing the connection (speech to text): Azure Speech rejected the request (400)"
    )


async def test_diagnostics_include_status(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["state"]["status"] == "ok"
    assert diag["state"]["last_success_at"]
    assert diag["state"]["last_error"] is None
