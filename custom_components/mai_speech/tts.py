"""Text to speech with MAI-Voice."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from homeassistant.components.tts import (
    ATTR_VOICE,
    TextToSpeechEntity,
    TtsAudioType,
    Voice,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MaiSpeechConfigEntry
from .api import (
    MaiSpeechAuthError,
    MaiSpeechError,
    MaiSpeechQuotaError,
    MaiSpeechRateLimitError,
)
from .const import CONF_RATE, CONF_STYLE, DEFAULT_TTS_LANGUAGE, DOMAIN
from .entity import MaiSpeechEntity
from .runtime import MaiSpeechRuntime

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

_RATE_RE = re.compile(
    r"^(?:[+-]?\d{1,3}(?:\.\d+)?%|\d(?:\.\d+)?|x-slow|slow|medium|fast|x-fast|default)$"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaiSpeechConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the TTS entity."""
    async_add_entities([MaiSpeechTTSEntity(entry.runtime_data)])


def format_rate(value: Any) -> str | None:
    """Turn a rate option into an SSML prosody rate, or None for the default.

    Numbers are percent changes (20 -> "+20%"). Strings that SSML accepts
    ("+20%", "1.2", "fast") pass through.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("rate must be a number or an SSML rate")
    if isinstance(value, (int, float)):
        return None if value == 0 else f"{value:+g}%"
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        pass
    else:
        # A bare number from a service call ("20") means percent, like the
        # options slider; SSML relative multipliers need a decimal ("1.2").
        if "." not in text:
            return None if number == 0 else f"{number:+g}%"
    if not _RATE_RE.match(text):
        raise ValueError(f"Unsupported rate: {text}")
    return text


class MaiSpeechTTSEntity(MaiSpeechEntity, TextToSpeechEntity):
    """MAI-Voice text-to-speech entity."""

    _attr_supported_options = [ATTR_VOICE, CONF_STYLE, CONF_RATE]

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "tts")
        languages = runtime.tts_languages
        if DEFAULT_TTS_LANGUAGE not in languages:
            languages = sorted({*languages, DEFAULT_TTS_LANGUAGE})
        self._attr_supported_languages = languages
        self._attr_default_language = DEFAULT_TTS_LANGUAGE
        self._attr_default_options = {CONF_STYLE: runtime.style, CONF_RATE: runtime.rate}

    @callback
    def async_get_supported_voices(self, language: str) -> list[Voice] | None:
        """Return the MAI voices for a language."""
        return [
            Voice(voice.name, voice.display_name) for voice in self._runtime.voices_for(language)
        ] or None

    async def async_get_tts_audio(
        self, message: str, language: str, options: dict[str, Any]
    ) -> TtsAudioType:
        """Synthesize the message as MP3."""
        runtime = self._runtime
        voice = runtime.resolve_voice(language, options.get(ATTR_VOICE))
        style = options.get(CONF_STYLE, runtime.style) or None
        if style == "neutral":
            style = None  # neutral is the voice's default delivery
        try:
            rate = format_rate(options.get(CONF_RATE, runtime.rate))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

        _LOGGER.debug(
            "TTS request: voice=%s language=%s style=%s rate=%s, %d characters",
            voice,
            language,
            style,
            rate,
            len(message),
        )
        started = time.monotonic()
        try:
            audio = await runtime.client.tts(
                message, voice, language=language, style=style, rate=rate
            )
        except MaiSpeechError as err:
            runtime.handle_error(err, "synthesizing speech")
            if isinstance(err, MaiSpeechAuthError):
                key = "auth_failed"
            elif isinstance(err, MaiSpeechQuotaError):
                key = "quota_exceeded"
            elif isinstance(err, MaiSpeechRateLimitError):
                key = "rate_limited"
            else:
                key = "tts_failed"
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders={"error": err.message, "voice": voice},
            ) from err

        runtime.mark_ok()
        _LOGGER.debug(
            "TTS done: %d bytes of MP3 in %.0f ms", len(audio), (time.monotonic() - started) * 1000
        )
        return "mp3", audio
