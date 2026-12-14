"""Tests for setup, unload, 401 at startup and diagnostics."""

from __future__ import annotations

import json

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.diagnostics import async_get_config_entry_diagnostics

from .conftest import API_KEY, VOICES_URL, setup_entry


async def test_setup_and_unload(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.voices_source == "api"

    ent_reg = er.async_get(hass)
    stt_entry = ent_reg.async_get("stt.mai_speech")
    tts_entry = ent_reg.async_get("tts.mai_speech")
    assert stt_entry and stt_entry.unique_id == f"{config_entry.entry_id}_stt"
    assert tts_entry and tts_entry.unique_id == f"{config_entry.entry_id}_tts"
    assert hass.states.get("stt.mai_speech").attributes["friendly_name"] == "MAI Speech"

    device = dr.async_get(hass).async_get(stt_entry.device_id)
    assert device.name == "MAI Speech"
    assert device.entry_type is dr.DeviceEntryType.SERVICE

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_with_401_still_loads(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The kill switch must not break startup: entities load, reauth starts."""
    aioclient_mock.get(VOICES_URL, status=401)
    await setup_entry(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.voices_source == "fallback"
    assert config_entry.runtime_data.auth_failed is True
    assert hass.states.get("tts.mai_speech") is not None
    assert caplog.text.count("Azure rejected the API key (401)") == 1
    flows = hass.config_entries.flow.async_progress_by_handler("mai_speech")
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_diagnostics_redacts_key(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    await setup_entry(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    dumped = json.dumps(diag)
    assert API_KEY not in dumped
    assert diag["entry"]["data"]["api_key"] == "**REDACTED**"
    assert diag["state"]["voices_source"] == "api"
    assert "cs-CZ-Harper:MAI-Voice-2.1-Flash" in diag["state"]["czech_voices"]
