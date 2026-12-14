"""Constants for the MAI Speech integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "mai_speech"

CONF_REGION: Final = "region"
CONF_ENDPOINT: Final = "endpoint"
CONF_STT_MODEL: Final = "stt_model"
CONF_VOICE: Final = "voice"
CONF_TTS_MODEL: Final = "tts_model"
CONF_STYLE: Final = "style"
CONF_RATE: Final = "rate"

DEFAULT_REGION: Final = "northeurope"
DEFAULT_TITLE: Final = "MAI Speech"

# Speech to text (MAI-Transcribe). See VERIFIED_API.md.
STT_API_VERSION: Final = "2025-10-15"
STT_MODELS: Final = ["MAI-Transcribe-2.5", "MAI-Transcribe-2"]
DEFAULT_STT_MODEL: Final = "MAI-Transcribe-2.5"
# HA language -> MAI locale code. The API takes one two-letter code.
STT_LANGUAGES: Final = {
    "cs-CZ": "cs",
    "sk-SK": "sk",
    "en-US": "en",
    "en-GB": "en",
    "de-DE": "de",
}
STT_SAMPLE_RATE: Final = 16000
STT_SAMPLE_WIDTH: Final = 2  # bytes, 16-bit
STT_CHANNELS: Final = 1
STT_MAX_SECONDS: Final = 60
STT_MAX_BYTES: Final = STT_MAX_SECONDS * STT_SAMPLE_RATE * STT_SAMPLE_WIDTH * STT_CHANNELS
STT_TIMEOUT: Final = 15

# Text to speech (MAI-Voice).
TTS_MODELS: Final = ["MAI-Voice-2.1-Flash", "MAI-Voice-2.1"]
DEFAULT_TTS_MODEL: Final = "MAI-Voice-2.1-Flash"
TTS_VOICES: Final = ["cs-CZ-Harper", "cs-CZ-Grant"]
DEFAULT_VOICE: Final = "cs-CZ-Harper"
DEFAULT_TTS_LANGUAGE: Final = "cs-CZ"
TTS_STYLES: Final = [
    "neutral",
    "agent",
    "audiobook",
    "customer_call_center",
    "educational",
    "narrator",
]
DEFAULT_STYLE: Final = "neutral"
DEFAULT_RATE: Final = 0  # percent; 0 means no <prosody> element
TTS_OUTPUT_FORMAT: Final = "audio-24khz-48kbitrate-mono-mp3"
TTS_TIMEOUT: Final = 30

VOICES_TIMEOUT: Final = 15

# Used when voices/list can't be fetched at startup (offline, 401).
FALLBACK_VOICES: Final = [
    ("cs-CZ", "Harper", "Female"),
    ("cs-CZ", "Grant", "Male"),
]

# Connection status shown by the status sensor.
STATUS_OK: Final = "ok"
STATUS_AUTH_FAILED: Final = "auth_failed"
STATUS_QUOTA_EXCEEDED: Final = "quota_exceeded"
STATUS_RATE_LIMITED: Final = "rate_limited"
STATUS_UNREACHABLE: Final = "unreachable"
STATUS_ERROR: Final = "error"
STATUSES: Final = [
    STATUS_OK,
    STATUS_AUTH_FAILED,
    STATUS_QUOTA_EXCEEDED,
    STATUS_RATE_LIMITED,
    STATUS_UNREACHABLE,
    STATUS_ERROR,
]

USER_AGENT: Final = "HomeAssistant-mai_speech/0.1.2"
