"""MAI Speech (Azure): MAI-Transcribe STT and MAI-Voice TTS for Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MaiSpeechClient
from .const import CONF_ENDPOINT, CONF_REGION
from .runtime import MaiSpeechRuntime

PLATFORMS: list[Platform] = [Platform.STT, Platform.TTS]

type MaiSpeechConfigEntry = ConfigEntry[MaiSpeechRuntime]


async def async_setup_entry(hass: HomeAssistant, entry: MaiSpeechConfigEntry) -> bool:
    """Set up MAI Speech from a config entry.

    Setup never fails on a 401 or a network error: the entities load with the
    built-in voice list, so the integration recovers by itself once Azure
    accepts the key again (for example after the budget kill switch is reset).
    """
    try:
        client = MaiSpeechClient(
            async_get_clientsession(hass),
            entry.data[CONF_API_KEY],
            entry.data[CONF_REGION],
            entry.data[CONF_ENDPOINT],
        )
    except ValueError as err:
        raise ConfigEntryError(f"Invalid endpoint: {err}") from err

    runtime = MaiSpeechRuntime(hass, entry, client)
    await runtime.async_load_voices()
    entry.runtime_data = runtime

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MaiSpeechConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
