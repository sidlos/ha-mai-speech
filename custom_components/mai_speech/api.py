"""Async client for MAI-Voice (TTS) and MAI-Transcribe (STT) on Azure Speech.

Follows VERIFIED_API.md. Has no Home Assistant imports so it can be tested on
its own. The API key is kept private and never included in exceptions, repr
or log output.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
import time
from typing import Any, NoReturn
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

import aiohttp

from .const import (
    STT_API_VERSION,
    STT_TIMEOUT,
    TTS_OUTPUT_FORMAT,
    TTS_TIMEOUT,
    USER_AGENT,
    VOICES_TIMEOUT,
)

SELF_TEST_TEXT = "Test spojení."
SELF_TEST_FORMAT = "riff-16khz-16bit-mono-pcm"

_LOGGER = logging.getLogger(__name__)

_MAX_ERROR_TEXT = 300


class MaiSpeechError(Exception):
    """Base error.

    `status` is the HTTP status, or None for network errors. `stage` is set by
    `self_test` to "tts" or "stt" so callers can say which half failed.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.stage: str | None = None


class MaiSpeechAuthError(MaiSpeechError):
    """Azure rejected the key (401/403): bad key, rotated key or key auth disabled."""


class MaiSpeechQuotaError(MaiSpeechError):
    """Azure says a quota is used up (403 or 429 whose message mentions quota).

    Not reproduced live (VERIFIED_API.md): detected from the message text.
    """


class MaiSpeechRateLimitError(MaiSpeechError):
    """Azure returned 429."""

    def __init__(self, message: str, retry_after: str | None = None) -> None:
        super().__init__(message, 429)
        self.retry_after = retry_after


class MaiSpeechConnectionError(MaiSpeechError):
    """Network error, timeout or a 5xx from Azure."""


class MaiSpeechNotFoundError(MaiSpeechError):
    """404: wrong endpoint, path or api-version."""


@dataclass(frozen=True, slots=True)
class MaiVoice:
    """A MAI voice as listed by voices/list."""

    name: str  # SSML name, e.g. cs-CZ-Harper:MAI-Voice-2.1-Flash
    locale: str
    persona: str
    model: str
    gender: str | None = None
    styles: tuple[str, ...] = field(default_factory=tuple)

    @property
    def display_name(self) -> str:
        return f"{self.persona} ({self.model})"


@dataclass(frozen=True, slots=True)
class SelfTestResult:
    """Outcome of a TTS -> STT round trip."""

    tts_ms: int
    stt_ms: int
    audio_bytes: int
    heard: str


@dataclass(frozen=True, slots=True)
class Transcription:
    """Result of a transcription call."""

    text: str
    duration_ms: int | None = None


def normalize_endpoint(endpoint: str) -> str:
    """Return scheme://host of a resource endpoint, without path or slash."""
    raw = endpoint.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("Endpoint must be an https URL")
    host = parts.hostname.lower()
    port = f":{parts.port}" if parts.port else ""
    return f"https://{host}{port}"


def split_voice_name(name: str) -> tuple[str, str, str | None]:
    """Split `cs-CZ-Harper:MAI-Voice-2.1` into (locale, persona, model)."""
    base, _, model = name.partition(":")
    parts = base.split("-")
    if len(parts) < 3:
        return "", base, model or None
    return "-".join(parts[:2]), "-".join(parts[2:]), model or None


def _attr(value: str) -> str:
    """Escape a value for use inside a double-quoted XML attribute."""
    return xml_escape(value, {'"': "&quot;"})


def build_ssml(
    text: str,
    voice: str,
    *,
    language: str,
    style: str | None = None,
    rate: str | None = None,
) -> str:
    """Build the SSML document. The text is XML-escaped."""
    body = xml_escape(text)
    if rate:
        body = f'<prosody rate="{_attr(rate)}">{body}</prosody>'
    if style:
        body = f'<mstts:express-as style="{_attr(style)}">{body}</mstts:express-as>'
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xmlns:mstts="http://www.w3.org/2001/mstts" '
        f'xml:lang="{_attr(language)}"><voice name="{_attr(voice)}">{body}</voice></speak>'
    )


def parse_error_message(text: str) -> str:
    """Pull a readable message out of the several Azure error body shapes."""
    text = (text or "").strip()
    if not text:
        return ""
    candidate = text
    # STT audio errors: "MAI service returned an error: BadRequest - {json}".
    brace = text.find("{")
    if brace > 0:
        candidate = text[brace:]
    try:
        data = json.loads(candidate)
    except ValueError:
        return text[:_MAX_ERROR_TEXT]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:_MAX_ERROR_TEXT]
        for key in ("message", "title"):
            if data.get(key):
                return str(data[key])[:_MAX_ERROR_TEXT]
    return text[:_MAX_ERROR_TEXT]


def parse_voices(payload: Any) -> list[MaiVoice]:
    """Keep only MAI voices from a voices/list payload."""
    voices: list[MaiVoice] = []
    if not isinstance(payload, list):
        return voices
    for item in payload:
        if not isinstance(item, dict):
            continue
        tag = item.get("VoiceTag") or {}
        if "MAI" not in (tag.get("Source") or []):
            continue
        name = item.get("ShortName") or item.get("Name")
        if not name or ":" not in name:
            continue
        locale, persona, model = split_voice_name(name)
        models = tag.get("ModelSeries") or []
        personas = tag.get("PersonaId") or []
        voices.append(
            MaiVoice(
                name=name,
                locale=item.get("Locale") or locale,
                persona=personas[0] if personas else persona,
                model=models[0] if models else (model or ""),
                gender=item.get("Gender"),
                styles=tuple(item.get("StyleList") or ()),
            )
        )
    return voices


class MaiSpeechClient:
    """Azure Speech client for MAI-Voice and MAI-Transcribe."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        region: str,
        endpoint: str,
    ) -> None:
        self._session = session
        self._api_key = api_key
        self.region = region.strip().lower()
        self.endpoint = normalize_endpoint(endpoint)

    def __repr__(self) -> str:
        return f"MaiSpeechClient(region={self.region!r}, endpoint={self.endpoint!r})"

    @property
    def tts_url(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1"

    @property
    def voices_url(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/voices/list"

    @property
    def endpoint_voices_url(self) -> str:
        return f"{self.endpoint}/tts/cognitiveservices/voices/list"

    @property
    def stt_url(self) -> str:
        return (
            f"{self.endpoint}/speechtotext/transcriptions:transcribe?api-version={STT_API_VERSION}"
        )

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Ocp-Apim-Subscription-Key": self._api_key,
            "User-Agent": USER_AGENT,
        }
        if extra:
            headers.update(extra)
        return headers

    async def _request(
        self,
        method: str,
        url: str,
        *,
        timeout: float,
        headers: dict[str, str] | None = None,
        data: Any = None,
    ) -> bytes:
        """Send a request and return the body, or raise a MaiSpeechError."""
        try:
            async with self._session.request(
                method,
                url,
                headers=self._headers(headers),
                data=data,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                body = await resp.read()
                if resp.status < 300:
                    return body
                self._raise_for_status(
                    resp.status,
                    body.decode("utf-8", errors="replace"),
                    resp.headers.get("Retry-After"),
                )
        except MaiSpeechError:
            raise
        except TimeoutError as err:
            raise MaiSpeechConnectionError(
                f"Timed out after {timeout:.0f} s talking to Azure Speech"
            ) from err
        except aiohttp.ClientError as err:
            raise MaiSpeechConnectionError(
                f"Cannot connect to Azure Speech: {type(err).__name__}"
            ) from err

    @staticmethod
    def _raise_for_status(status: int, text: str, retry_after: str | None) -> NoReturn:
        detail = parse_error_message(text)
        if status in (403, 429) and "quota" in f"{detail} {text}".lower():
            raise MaiSpeechQuotaError(
                f"Azure Speech quota exceeded ({status})" + (f": {detail}" if detail else ""),
                status,
            )
        if status in (401, 403):
            raise MaiSpeechAuthError(
                f"Azure rejected the API key ({status})" + (f": {detail}" if detail else ""),
                status,
            )
        if status == 429:
            raise MaiSpeechRateLimitError(
                "Azure Speech rate limit reached (429)", retry_after=retry_after
            )
        if status == 404:
            raise MaiSpeechNotFoundError("Azure Speech returned 404 (check the endpoint)", status)
        if status >= 500:
            raise MaiSpeechConnectionError(
                f"Azure Speech server error ({status})" + (f": {detail}" if detail else ""),
                status,
            )
        raise MaiSpeechError(
            f"Azure Speech rejected the request ({status})" + (f": {detail}" if detail else ""),
            status,
        )

    async def list_voices(self, *, via_endpoint: bool = False) -> list[MaiVoice]:
        """Return the MAI voices from voices/list."""
        url = self.endpoint_voices_url if via_endpoint else self.voices_url
        body = await self._request("GET", url, timeout=VOICES_TIMEOUT)
        try:
            payload = json.loads(body)
        except ValueError as err:
            raise MaiSpeechError("voices/list returned invalid JSON") from err
        return parse_voices(payload)

    async def validate(self) -> list[MaiVoice]:
        """Check the key on the TTS host and the endpoint, concurrently.

        Returns the MAI voices. Raises MaiSpeechAuthError,
        MaiSpeechConnectionError or MaiSpeechNotFoundError.
        """
        regional, _ = await asyncio.gather(
            self.list_voices(),
            self._request("GET", self.endpoint_voices_url, timeout=VOICES_TIMEOUT),
        )
        return regional

    async def tts(
        self,
        text: str,
        voice: str,
        *,
        language: str,
        style: str | None = None,
        rate: str | None = None,
        output_format: str = TTS_OUTPUT_FORMAT,
    ) -> bytes:
        """Synthesize text and return the audio bytes (MP3 by default)."""
        ssml = build_ssml(text, voice, language=language, style=style, rate=rate)
        audio = await self._request(
            "POST",
            self.tts_url,
            timeout=TTS_TIMEOUT,
            headers={
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": output_format,
            },
            data=ssml.encode("utf-8"),
        )
        if not audio:
            raise MaiSpeechError("Azure Speech returned no audio")
        return audio

    async def transcribe(
        self,
        wav: bytes,
        *,
        locale: str | None,
        model: str,
        timeout: float = STT_TIMEOUT,
    ) -> Transcription:
        """Transcribe a WAV file with MAI-Transcribe."""
        definition: dict[str, Any] = {"enhancedMode": {"enabled": True, "model": model}}
        if locale:
            definition["locales"] = [locale]
        form = aiohttp.FormData()
        form.add_field("audio", wav, filename="audio.wav", content_type="audio/wav")
        form.add_field("definition", json.dumps(definition))
        body = await self._request("POST", self.stt_url, timeout=timeout, data=form)
        try:
            payload = json.loads(body)
        except ValueError as err:
            raise MaiSpeechError("Transcription returned invalid JSON") from err
        text = ""
        phrases = payload.get("combinedPhrases") if isinstance(payload, dict) else None
        if isinstance(phrases, list) and phrases and isinstance(phrases[0], dict):
            text = str(phrases[0].get("text") or "")
        duration = payload.get("durationMilliseconds") if isinstance(payload, dict) else None
        return Transcription(
            text=text.strip(),
            duration_ms=duration if isinstance(duration, int) else None,
        )

    async def self_test(
        self,
        voice: str,
        *,
        language: str,
        locale: str | None,
        stt_model: str,
    ) -> SelfTestResult:
        """Synthesize a short phrase and transcribe it back.

        Proves the key, both hosts and both models work. Costs about a dozen
        characters of TTS and one second of STT. Errors carry `stage`.
        """
        started = time.monotonic()
        try:
            wav = await self.tts(
                SELF_TEST_TEXT, voice, language=language, output_format=SELF_TEST_FORMAT
            )
        except MaiSpeechError as err:
            err.stage = "tts"
            raise
        tts_done = time.monotonic()
        try:
            result = await self.transcribe(wav, locale=locale, model=stt_model)
        except MaiSpeechError as err:
            err.stage = "stt"
            raise
        return SelfTestResult(
            tts_ms=round((tts_done - started) * 1000),
            stt_ms=round((time.monotonic() - tts_done) * 1000),
            audio_bytes=len(wav),
            heard=result.text,
        )
