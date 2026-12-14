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
            "status": runtime.status,
            "quota_failed": runtime.quota_failed,
            "last_error": runtime.last_error,
            "last_error_at": runtime.last_error_at.isoformat() if runtime.last_error_at else None,
            "last_success_at": (
                runtime.last_success_at.isoformat() if runtime.last_success_at else None
            ),
            "last_test": (
                {
                    "tts_ms": runtime.last_test.tts_ms,
                    "stt_ms": runtime.last_test.stt_ms,
                    "heard": runtime.last_test.heard,
                }
                if runtime.last_test
                else None
            ),
        },
    }
