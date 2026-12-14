"""Runtime data shared by the STT and TTS entities of one config entry."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback

from .api import (
    MaiSpeechAuthError,
    MaiSpeechClient,
    MaiSpeechError,
    MaiSpeechRateLimitError,
    MaiVoice,
    split_voice_name,
)
from .const import (
    CONF_RATE,
    CONF_STT_MODEL,
    CONF_STYLE,
    CONF_TTS_MODEL,
    CONF_VOICE,
    DEFAULT_RATE,
    DEFAULT_STT_MODEL,
    DEFAULT_STYLE,
    DEFAULT_TTS_MODEL,
    DEFAULT_VOICE,
    FALLBACK_VOICES,
    TTS_MODELS,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__package__)

AUTH_ERROR_LOG = (
    "Azure rejected the API key (%s). Key auth may have been disabled by the "
    "budget kill switch, or the key was rotated."
)


def fallback_voices() -> list[MaiVoice]:
    """Voices known to exist (VERIFIED_API.md), for when voices/list fails."""
    return [
        MaiVoice(
            name=f"{locale}-{persona}:{model}",
            locale=locale,
            persona=persona,
            model=model,
            gender=gender,
        )
        for locale, persona, gender in FALLBACK_VOICES
        for model in TTS_MODELS
    ]


@dataclass
class MaiSpeechRuntime:
    """Client, voice catalog and auth-failure state for one config entry."""

    hass: HomeAssistant
    entry: ConfigEntry
    client: MaiSpeechClient
    voices: list[MaiVoice] = field(default_factory=fallback_voices)
    voices_source: str = "fallback"
    auth_failed: bool = False

    # Options --------------------------------------------------------------

    @property
    def stt_model(self) -> str:
        return self.entry.options.get(CONF_STT_MODEL, DEFAULT_STT_MODEL)

    @property
    def tts_model(self) -> str:
        return self.entry.options.get(CONF_TTS_MODEL, DEFAULT_TTS_MODEL)

    @property
    def voice(self) -> str:
        return (self.entry.options.get(CONF_VOICE) or DEFAULT_VOICE).strip()

    @property
    def style(self) -> str:
        return self.entry.options.get(CONF_STYLE, DEFAULT_STYLE)

    @property
    def rate(self) -> int:
        return int(self.entry.options.get(CONF_RATE, DEFAULT_RATE))

    # Voices ---------------------------------------------------------------

    async def async_load_voices(self) -> None:
        """Fetch the MAI voice catalog. Falls back to known voices on failure."""
        try:
            voices = await self.client.list_voices()
        except MaiSpeechError as err:
            self.handle_error(err, "loading the voice list")
            _LOGGER.warning("Using the built-in voice list until Azure is reachable")
            return
        if voices:
            self.voices = voices
            self.voices_source = "api"
        _LOGGER.debug(
            "Loaded %d MAI voices from Azure (%d languages)", len(voices), len(self.tts_languages)
        )
        self.mark_ok()

    @property
    def tts_languages(self) -> list[str]:
        return sorted({v.locale for v in self.voices})

    def voices_for(self, language: str) -> list[MaiVoice]:
        """Voices for a language, with the configured model first."""
        model = self.tts_model
        found = [v for v in self.voices if v.locale.lower() == language.lower()]
        return sorted(found, key=lambda v: (v.model != model, v.persona, v.model))

    def resolve_voice(self, language: str, requested: str | None) -> str:
        """Return the SSML voice name for a request.

        - A full name (`cs-CZ-Harper:MAI-Voice-2.1`) is used as is.
        - A name without a model (`cs-CZ-Harper`) gets the configured model.
        - Without a requested voice, the configured voice is used; for another
          language, the same persona in that language if it exists.
        """
        model = self.tts_model
        if requested:
            requested = requested.strip()
            return requested if ":" in requested else f"{requested}:{model}"

        configured = self.voice
        if ":" in configured:
            configured, _, model = configured.partition(":")
        locale, persona, _ = split_voice_name(configured)
        if not locale or locale.lower() == language.lower():
            return f"{configured}:{model}"

        names = {v.name for v in self.voices}
        same_persona = f"{language}-{persona}:{model}"
        if same_persona in names:
            return same_persona
        for voice in self.voices_for(language):
            if voice.model == model:
                return voice.name
        candidates = self.voices_for(language)
        if candidates:
            return candidates[0].name
        return f"{configured}:{model}"

    # Errors ---------------------------------------------------------------

    @callback
    def handle_error(self, err: MaiSpeechError, action: str) -> None:
        """Log an API error. An auth error is logged once per outage."""
        if isinstance(err, MaiSpeechAuthError):
            if not self.auth_failed:
                self.auth_failed = True
                _LOGGER.error(AUTH_ERROR_LOG, err.status)
                self.entry.async_start_reauth(self.hass)
            else:
                _LOGGER.debug("Azure still rejects the API key (%s)", err.status)
            return
        if isinstance(err, MaiSpeechRateLimitError):
            _LOGGER.warning(
                "Azure Speech rate limit reached (429) while %s%s",
                action,
                f"; retry after {err.retry_after} s" if err.retry_after else "",
            )
            return
        _LOGGER.error("Error while %s: %s", action, err.message)

    @callback
    def mark_ok(self) -> None:
        """Record a successful call; logs recovery after an auth outage."""
        if self.auth_failed:
            self.auth_failed = False
            _LOGGER.info("Azure accepted the API key again; MAI Speech has recovered")
