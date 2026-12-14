"""Diagnostics for MAI Speech. The API key is always redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant

from . import MaiSpeechConfigEntry

TO_REDACT = {CONF_API_KEY}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MaiSpeechConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = entry.runtime_data
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "client": {
            "region": runtime.client.region,
            "endpoint": runtime.client.endpoint,
            "tts_url": runtime.client.tts_url,
            "stt_url": runtime.client.stt_url,
        },
        "state": {
            "auth_failed": runtime.auth_failed,
            "voices_source": runtime.voices_source,
            "voice_count": len(runtime.voices),
            "tts_languages": runtime.tts_languages,
            "czech_voices": [v.name for v in runtime.voices_for("cs-CZ")],
        },
    }
