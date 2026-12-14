"""Tests for the API client, using response shapes from VERIFIED_API.md."""

from __future__ import annotations

import json

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.api import (
    MaiSpeechAuthError,
    MaiSpeechClient,
    MaiSpeechConnectionError,
    MaiSpeechError,
    MaiSpeechNotFoundError,
    MaiSpeechRateLimitError,
    build_ssml,
    normalize_endpoint,
    parse_error_message,
    parse_voices,
    split_voice_name,
)

from .conftest import (
    API_KEY,
    ENDPOINT,
    ERROR_401,
    REGION,
    STT_URL,
    TTS_URL,
    VOICES_URL,
    load_fixture,
)


def test_build_ssml_escapes_text() -> None:
    ssml = build_ssml('Teplota < 20 & "zima"', "cs-CZ-Harper:MAI-Voice-2.1-Flash", language="cs-CZ")
    assert 'Teplota &lt; 20 &amp; "zima"' in ssml
    assert '<voice name="cs-CZ-Harper:MAI-Voice-2.1-Flash">' in ssml
    assert 'xml:lang="cs-CZ"' in ssml
    assert "express-as" not in ssml
    assert "prosody" not in ssml


def test_build_ssml_style_and_rate() -> None:
    ssml = build_ssml("Ahoj", "v", language="cs-CZ", style="narrator", rate="+20%")
    assert (
        '<mstts:express-as style="narrator"><prosody rate="+20%">Ahoj</prosody></mstts:express-as>'
    ) in ssml


def test_build_ssml_attribute_injection() -> None:
    ssml = build_ssml("x", 'a"><evil/>', language="cs-CZ")
    assert "<evil/>" not in ssml


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://Res.services.ai.azure.com/", "https://res.services.ai.azure.com"),
        ("res.cognitiveservices.azure.com", "https://res.cognitiveservices.azure.com"),
        (
            "https://res.cognitiveservices.azure.com/some/path",
            "https://res.cognitiveservices.azure.com",
        ),
    ],
)
def test_normalize_endpoint(raw: str, expected: str) -> None:
    assert normalize_endpoint(raw) == expected


@pytest.mark.parametrize("raw", ["http://res.cognitiveservices.azure.com", "https://", ""])
def test_normalize_endpoint_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_endpoint(raw)


def test_split_voice_name() -> None:
    assert split_voice_name("cs-CZ-Harper:MAI-Voice-2.1") == ("cs-CZ", "Harper", "MAI-Voice-2.1")
    assert split_voice_name("cs-CZ-Harper") == ("cs-CZ", "Harper", None)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (json.dumps(ERROR_401), ERROR_401["error"]["message"]),
        (
            '{"code":"InvalidRequest","message":"Requested MAI transcription model '
            "'MAI-Transcribe-99' is not supported.\"}",
            "Requested MAI transcription model 'MAI-Transcribe-99' is not supported.",
        ),
        (
            'MAI service returned an error: BadRequest - {"error":{"code":"invalid_audio",'
            '"message":"Invalid or unsupported audio format: Error opening 65: Format not recognised."}}',
            "Invalid or unsupported audio format: Error opening 65: Format not recognised.",
        ),
        (
            '{"type":"https://tools.ietf.org/html/rfc9110#section-15.5.1","title":'
            '"One or more validation errors occurred.","status":400,'
            '"errors":{"Definition":["Invalid JSON format."]}}',
            "One or more validation errors occurred.",
        ),
        ("", ""),
        ("plain text", "plain text"),
    ],
)
def test_parse_error_message(body: str, expected: str) -> None:
    assert parse_error_message(body) == expected


def test_parse_voices_keeps_only_mai() -> None:
    voices = parse_voices(load_fixture("voices_list.json"))
    names = [v.name for v in voices]
    assert "cs-CZ-Harper:MAI-Voice-2.1-Flash" in names
    assert "cs-CZ-VlastaNeural" not in names
    assert "en-US-AvaNeural" not in names
    harper = next(v for v in voices if v.name == "cs-CZ-Harper:MAI-Voice-2.1-Flash")
    assert harper.locale == "cs-CZ"
    assert harper.persona == "Harper"
    assert harper.model == "MAI-Voice-2.1-Flash"
    assert harper.gender == "Female"
    assert harper.display_name == "Harper (MAI-Voice-2.1-Flash)"


async def test_client_repr_hides_key(hass: HomeAssistant) -> None:
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    assert API_KEY not in repr(client)


async def test_tts_request(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(TTS_URL, content=b"ID3mp3data")
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    audio = await client.tts("Ahoj", "cs-CZ-Harper:MAI-Voice-2.1-Flash", language="cs-CZ")
    assert audio == b"ID3mp3data"
    _, _, data, headers = aioclient_mock.mock_calls[0]
    assert headers["Ocp-Apim-Subscription-Key"] == API_KEY
    assert headers["Content-Type"] == "application/ssml+xml"
    assert headers["X-Microsoft-OutputFormat"] == "audio-24khz-48kbitrate-mono-mp3"
    assert b'<voice name="cs-CZ-Harper:MAI-Voice-2.1-Flash">Ahoj</voice>' in data


@pytest.mark.parametrize(
    ("status", "body", "exc"),
    [
        (401, b"", MaiSpeechAuthError),  # regional TTS host: empty body
        (403, b"", MaiSpeechAuthError),
        (429, b"", MaiSpeechRateLimitError),
        (400, b"", MaiSpeechError),
        (404, b'{"error":{"code":"404","message": "Resource not found"}}', MaiSpeechNotFoundError),
        (503, b"", MaiSpeechConnectionError),
    ],
)
async def test_tts_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    body: bytes,
    exc: type[Exception],
) -> None:
    aioclient_mock.post(TTS_URL, status=status, content=body)
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    with pytest.raises(exc) as info:
        await client.tts("Ahoj", "cs-CZ-Harper:MAI-Voice-2.1-Flash", language="cs-CZ")
    assert API_KEY not in str(info.value)
    assert info.value.status == status


async def test_rate_limit_retry_after(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(TTS_URL, status=429, headers={"Retry-After": "3"})
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    with pytest.raises(MaiSpeechRateLimitError) as info:
        await client.tts("Ahoj", "v", language="cs-CZ")
    assert info.value.retry_after == "3"


@pytest.mark.parametrize("exc", [aiohttp.ClientError(), TimeoutError()])
async def test_network_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.post(TTS_URL, exc=exc)
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    with pytest.raises(MaiSpeechConnectionError):
        await client.tts("Ahoj", "v", language="cs-CZ")


async def test_transcribe(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription.json"))
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    result = await client.transcribe(b"RIFF....WAVE", locale="cs", model="MAI-Transcribe-2.5")
    assert result.text == "Rozsviť světlo v obýváku a nastav topení na 22 stupňů."
    assert result.duration_ms == 4680
    _, url, data, headers = aioclient_mock.mock_calls[0]
    assert str(url) == STT_URL
    assert headers["Ocp-Apim-Subscription-Key"] == API_KEY
    assert isinstance(data, aiohttp.FormData)
    fields = {f[0]["name"]: f[2] for f in data._fields}
    assert fields["audio"] == b"RIFF....WAVE"
    assert json.loads(fields["definition"]) == {
        "enhancedMode": {"enabled": True, "model": "MAI-Transcribe-2.5"},
        "locales": ["cs"],
    }


async def test_transcribe_silence(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(STT_URL, json=load_fixture("transcription_silence.json"))
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    result = await client.transcribe(b"RIFF", locale=None, model="MAI-Transcribe-2.5")
    assert result.text == ""
    assert result.duration_ms == 2000


async def test_transcribe_bad_audio(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(
        STT_URL,
        status=400,
        text='MAI service returned an error: BadRequest - {"error":{"code":"invalid_audio",'
        '"message":"Invalid or unsupported audio format: Error opening 65: Format not recognised."}}',
    )
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    with pytest.raises(MaiSpeechError, match="Invalid or unsupported audio format"):
        await client.transcribe(b"junk", locale="cs", model="MAI-Transcribe-2.5")


async def test_list_voices(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, voices_payload: list
) -> None:
    aioclient_mock.get(VOICES_URL, json=voices_payload)
    client = MaiSpeechClient(async_get_clientsession(hass), API_KEY, REGION, ENDPOINT)
    voices = await client.list_voices()
    assert {v.locale for v in voices} == {"cs-CZ", "de-DE", "en-US"}
    assert len(voices) == 7
