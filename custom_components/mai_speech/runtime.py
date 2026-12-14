"""Runtime data shared by the entities of one config entry.

Besides the client and voice catalog it tracks the connection status (last
error, last success), which the diagnostic sensors show and which drives the
reauth prompt and the "quota exceeded" repair issue.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import logging
from typing import TYPE_CHECKING

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .api import (
    MaiSpeechAuthError,
    MaiSpeechClient,
    MaiSpeechConnectionError,
    MaiSpeechError,
    MaiSpeechQuotaError,
    MaiSpeechRateLimitError,
    MaiVoice,
    SelfTestResult,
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
    DEFAULT_TTS_LANGUAGE,
    DEFAULT_TTS_MODEL,
    DEFAULT_VOICE,
    DOMAIN,
    FALLBACK_VOICES,
    STATUS_AUTH_FAILED,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_QUOTA_EXCEEDED,
    STATUS_RATE_LIMITED,
    STATUS_UNREACHABLE,
    TTS_MODELS,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__package__)

AUTH_ERROR_LOG = (
    "Azure rejected the API key (%s). Key auth may have been disabled by the "
    "budget kill switch, or the key was rotated."
)
QUOTA_ERROR_LOG = "Azure Speech quota is used up (%s): %s"
MAX_STATE_LENGTH = 255


def quota_issue_id(entry_id: str) -> str:
    return f"quota_exceeded_{entry_id}"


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
    quota_failed: bool = False
    status: str | None = None
    last_error: str | None = None
    last_error_action: str | None = None
    last_error_at: datetime | None = None
    last_success_at: datetime | None = None
    last_test: SelfTestResult | None = None
    _listeners: list[Callable[[], None]] = field(default_factory=list, repr=False)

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

    def tts_models_for(self, language: str) -> list[str]:
        """MAI-Voice models for a language: known ones first, then any newer
        model that Azure lists (for example a future MAI-Voice-3)."""
        found = {v.model for v in self.voices if v.model and v.locale.lower() == language.lower()}
        known = [m for m in TTS_MODELS if m in found or not found]
        return [*known, *sorted(found - set(TTS_MODELS), reverse=True)]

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

    # Status -----------------------------------------------------------------

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `update` whenever the status changes. Returns a remover."""
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    async def async_self_test(self) -> SelfTestResult:
        """Run a TTS -> STT round trip with the configured voice and model."""
        voice = self.resolve_voice(DEFAULT_TTS_LANGUAGE, None)
        try:
            result = await self.client.self_test(
                voice, language=DEFAULT_TTS_LANGUAGE, locale="cs", stt_model=self.stt_model
            )
        except MaiSpeechError as err:
            stage = {"tts": "text to speech", "stt": "speech to text"}.get(err.stage or "", "")
            self.handle_error(err, f"testing the connection ({stage or 'setup'})")
            raise
        self.last_test = result
        self.mark_ok()
        _LOGGER.info(
            "Connection test passed with %s and %s: TTS %s ms, STT %s ms, heard %r",
            voice,
            self.stt_model,
            result.tts_ms,
            result.stt_ms,
            result.heard,
        )
        return result

    # Errors ---------------------------------------------------------------

    @callback
    def handle_error(self, err: MaiSpeechError, action: str) -> None:
        """Record and log an API error.

        Auth and quota errors are logged once per outage; auth starts reauth,
        quota raises a repair issue. Every error updates the status sensors.
        """
        self.last_error = f"{action}: {err.message}"[:MAX_STATE_LENGTH]
        self.last_error_action = action
        self.last_error_at = dt_util.utcnow()

        if isinstance(err, MaiSpeechAuthError):
            self.status = STATUS_AUTH_FAILED
            if not self.auth_failed:
                self.auth_failed = True
                _LOGGER.error(AUTH_ERROR_LOG, err.status)
                self.entry.async_start_reauth(self.hass)
            else:
                _LOGGER.debug("Azure still rejects the API key (%s)", err.status)
        elif isinstance(err, MaiSpeechQuotaError):
            self.status = STATUS_QUOTA_EXCEEDED
            if not self.quota_failed:
                self.quota_failed = True
                _LOGGER.error(QUOTA_ERROR_LOG, err.status, err.message)
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    quota_issue_id(self.entry.entry_id),
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key="quota_exceeded",
                    translation_placeholders={"title": self.entry.title, "error": err.message},
                )
            else:
                _LOGGER.debug("Azure Speech quota still used up")
        elif isinstance(err, MaiSpeechRateLimitError):
            self.status = STATUS_RATE_LIMITED
            _LOGGER.warning(
                "Azure Speech rate limit reached (429) while %s%s",
                action,
                f"; retry after {err.retry_after} s" if err.retry_after else "",
            )
        elif isinstance(err, MaiSpeechConnectionError):
            self.status = STATUS_UNREACHABLE
            _LOGGER.error("Error while %s: %s", action, err.message)
        else:
            self.status = STATUS_ERROR
            _LOGGER.error("Error while %s: %s", action, err.message)
        self._notify()

    @callback
    def mark_ok(self) -> None:
        """Record a successful call; logs recovery after an outage."""
        self.status = STATUS_OK
        self.last_success_at = dt_util.utcnow()
        if self.auth_failed:
            self.auth_failed = False
            _LOGGER.info("Azure accepted the API key again; MAI Speech has recovered")
        if self.quota_failed:
            self.quota_failed = False
            ir.async_delete_issue(self.hass, DOMAIN, quota_issue_id(self.entry.entry_id))
            _LOGGER.info("Azure Speech quota is available again; MAI Speech has recovered")
        self._notify()
