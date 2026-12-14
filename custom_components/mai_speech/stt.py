"""Speech to text with MAI-Transcribe."""

from __future__ import annotations

from collections.abc import AsyncIterable
import io
import logging
import wave

from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MaiSpeechConfigEntry
from .api import MaiSpeechError
from .const import (
    STT_CHANNELS,
    STT_LANGUAGES,
    STT_MAX_BYTES,
    STT_MAX_SECONDS,
    STT_SAMPLE_RATE,
    STT_SAMPLE_WIDTH,
)
from .entity import MaiSpeechEntity
from .runtime import MaiSpeechRuntime

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaiSpeechConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the STT entity."""
    async_add_entities([MaiSpeechSTTEntity(entry.runtime_data)])


def pcm_to_wav(pcm: bytes) -> bytes:
    """Wrap raw 16 kHz / 16-bit / mono PCM in a WAV header, in memory."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(STT_CHANNELS)
        wav.setsampwidth(STT_SAMPLE_WIDTH)
        wav.setframerate(STT_SAMPLE_RATE)
        wav.writeframes(pcm)
    return buf.getvalue()


def mai_locale(language: str) -> str:
    """Map an HA language (cs-CZ) to the MAI locale code (cs)."""
    return STT_LANGUAGES.get(language) or language.replace("_", "-").split("-")[0].lower()


class MaiSpeechSTTEntity(MaiSpeechEntity, SpeechToTextEntity):
    """MAI-Transcribe speech-to-text entity."""

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "stt")

    @property
    def supported_languages(self) -> list[str]:
        return list(STT_LANGUAGES)

    @property
    def supported_formats(self) -> list[AudioFormats]:
        return [AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[AudioCodecs]:
        return [AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[AudioBitRates]:
        return [AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[AudioChannels]:
        return [AudioChannels.CHANNEL_MONO]

    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Buffer the stream (up to 60 s), send it as WAV, return the text."""
        buffer = bytearray()
        truncated = False
        async for chunk in stream:
            if truncated:
                continue  # drain the rest so the sender isn't blocked
            buffer.extend(chunk)
            if len(buffer) > STT_MAX_BYTES:
                truncated = True
        if truncated:
            del buffer[STT_MAX_BYTES:]
            _LOGGER.warning(
                "Audio longer than %s s; only the first %s s is transcribed",
                STT_MAX_SECONDS,
                STT_MAX_SECONDS,
            )

        if not buffer:
            _LOGGER.debug("No audio received")
            return SpeechResult(None, SpeechResultState.ERROR)

        # Raw PCM from the Assist pipeline gets a header; a full WAV
        # (from the /api/stt HTTP endpoint) is sent as is.
        audio = bytes(buffer)
        if not (audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"):
            audio = pcm_to_wav(audio)

        runtime = self._runtime
        try:
            result = await runtime.client.transcribe(
                audio, locale=mai_locale(metadata.language), model=runtime.stt_model
            )
        except MaiSpeechError as err:
            runtime.handle_error(err, "transcribing speech")
            return SpeechResult(None, SpeechResultState.ERROR)

        runtime.mark_ok()
        _LOGGER.debug(
            "Transcribed %s ms of audio: %d characters",
            result.duration_ms,
            len(result.text),
        )
        # An empty transcript is a successful call with no speech, as in
        # google_cloud and elevenlabs; the pipeline reports "no text recognized".
        return SpeechResult(result.text, SpeechResultState.SUCCESS)
