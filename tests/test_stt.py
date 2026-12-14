"""Tests for the STT entity."""

from __future__ import annotations

from collections.abc import AsyncIterator
import io
import json
import wave

from homeassistant.components import stt
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.const import CONF_STT_MODEL, STT_MAX_BYTES
from custom_components.mai_speech.stt import MaiSpeechSTTEntity, mai_locale

from .conftest import ERROR_401, STT_URL, load_fixture, setup_entry

ENTITY_ID = "stt.mai_speech"


def metadata(language: str = "cs-CZ") -> stt.SpeechMetadata:
    return stt.SpeechMetadata(
        language=language,
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )


async def audio_stream(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


def sent_form(aioclient_mock: AiohttpClientMocker, index: int = -1) -> dict:
    data = aioclient_mock.mock_calls[index][2]
    return {f[0]["name"]: f[2] for f in data._fields}


@pytest.fixture
async def entity(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> MaiSpeechSTTEntity:
    await setup_entry(hass, config_entry)
    ent = hass.data[stt.DATA_COMPONENT].get_entity(ENTITY_ID)
    assert isinstance(ent, MaiSpeechSTTEntity)
    return ent


@pytest.mark.parametrize(
    ("language", "code"),
    [
        ("cs-CZ", "cs"),
        ("sk-SK", "sk"),
        ("en-US", "en"),
        ("en-GB", "en"),
        ("de-DE", "de"),
        ("fr_FR", "fr"),
    ],
)
def test_mai_locale(language: str, code: str) -> None:
    assert mai_locale(language) == code


async def test_supported(entity: MaiSpeechSTTEntity) -> None:
    assert entity.supported_languages == ["cs-CZ", "sk-SK", "en-US", "en-GB", "de-DE"]
    assert entity.check_metadata(metadata())
    assert not entity.check_metadata(metadata("fr-FR"))


async def test_transcribe_pcm_stream(
    entity: MaiSpeechSTTEntity, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription.json"))
    pcm = b"\x01\x00" * 16000  # 1 s
    result = await entity.async_process_audio_stream(
        metadata(), audio_stream(pcm[:4096], pcm[4096:])
    )
    assert result.result is stt.SpeechResultState.SUCCESS
    assert result.text == "Rozsviť světlo v obýváku a nastav topení na 22 stupňů."

    form = sent_form(aioclient_mock)
    with wave.open(io.BytesIO(form["audio"]), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 16000
        assert wav.readframes(wav.getnframes()) == pcm
    assert json.loads(form["definition"]) == {
        "enhancedMode": {"enabled": True, "model": "MAI-Transcribe-2.5"},
        "locales": ["cs"],
    }


async def test_wav_passthrough(
    entity: MaiSpeechSTTEntity, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription.json"))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 1600)
    await entity.async_process_audio_stream(metadata(), audio_stream(buf.getvalue()))
    assert sent_form(aioclient_mock)["audio"] == buf.getvalue()


async def test_cap_at_60_seconds(
    entity: MaiSpeechSTTEntity,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription.json"))
    chunk = b"\x00" * 64000  # 2 s
    chunks = [chunk] * 35  # 70 s
    result = await entity.async_process_audio_stream(metadata(), audio_stream(*chunks))
    assert result.result is stt.SpeechResultState.SUCCESS
    with wave.open(io.BytesIO(sent_form(aioclient_mock)["audio"]), "rb") as wav:
        assert wav.getnframes() * 2 == STT_MAX_BYTES
    assert "only the first 60 s" in caplog.text


async def test_empty_transcript(
    entity: MaiSpeechSTTEntity, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription_silence.json"))
    result = await entity.async_process_audio_stream(metadata(), audio_stream(b"\x00\x00" * 32000))
    assert result == stt.SpeechResult("", stt.SpeechResultState.SUCCESS)


async def test_no_audio(entity: MaiSpeechSTTEntity, aioclient_mock: AiohttpClientMocker) -> None:
    calls = len(aioclient_mock.mock_calls)
    result = await entity.async_process_audio_stream(metadata(), audio_stream())
    assert result == stt.SpeechResult(None, stt.SpeechResultState.ERROR)
    assert len(aioclient_mock.mock_calls) == calls


async def test_model_option(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
) -> None:
    config_entry = MockConfigEntry(
        domain=config_entry.domain,
        data=config_entry.data,
        unique_id=config_entry.unique_id,
        title=config_entry.title,
        options={CONF_STT_MODEL: "MAI-Transcribe-2"},
    )
    await setup_entry(hass, config_entry)
    mock_voices.post(STT_URL, json=load_fixture("transcription.json"))
    ent = hass.data[stt.DATA_COMPONENT].get_entity(ENTITY_ID)
    await ent.async_process_audio_stream(metadata("de-DE"), audio_stream(b"\x00\x00" * 100))
    definition = json.loads(sent_form(mock_voices)["definition"])
    assert definition["enhancedMode"]["model"] == "MAI-Transcribe-2"
    assert definition["locales"] == ["de"]


async def test_auth_error_logged_once_and_recovers(
    hass: HomeAssistant,
    entity: MaiSpeechSTTEntity,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.post(STT_URL, status=401, json=ERROR_401)
    for _ in range(3):
        result = await entity.async_process_audio_stream(
            metadata(), audio_stream(b"\x00\x00" * 100)
        )
        assert result == stt.SpeechResult(None, stt.SpeechResultState.ERROR)
    await hass.async_block_till_done()

    assert caplog.text.count("Azure rejected the API key (401)") == 1
    assert "budget kill switch" in caplog.text
    flows = hass.config_entries.flow.async_progress_by_handler("mai_speech")
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"

    # Key auth re-enabled: the next call works without a restart.
    aioclient_mock.clear_requests()
    aioclient_mock.post(STT_URL, json=load_fixture("transcription.json"))
    result = await entity.async_process_audio_stream(metadata(), audio_stream(b"\x00\x00" * 100))
    assert result.result is stt.SpeechResultState.SUCCESS
    assert "recovered" in caplog.text
    assert entity._runtime.auth_failed is False


async def test_other_errors(
    entity: MaiSpeechSTTEntity,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.post(
        STT_URL,
        status=400,
        json={
            "code": "InvalidRequest",
            "message": "Requested MAI transcription model 'X' is not supported.",
        },
    )
    result = await entity.async_process_audio_stream(metadata(), audio_stream(b"\x00\x00" * 100))
    assert result == stt.SpeechResult(None, stt.SpeechResultState.ERROR)
    assert "is not supported" in caplog.text


async def test_rate_limited(
    entity: MaiSpeechSTTEntity,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.post(STT_URL, status=429, headers={"Retry-After": "2"})
    result = await entity.async_process_audio_stream(metadata(), audio_stream(b"\x00\x00" * 100))
    assert result.result is stt.SpeechResultState.ERROR
    assert "rate limit reached (429)" in caplog.text
    assert "retry after 2 s" in caplog.text
