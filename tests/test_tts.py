"""Tests for the TTS entity."""

from __future__ import annotations

from homeassistant.components import tts
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mai_speech.const import (
    CONF_RATE,
    CONF_STYLE,
    CONF_TTS_MODEL,
    CONF_VOICE,
)
from custom_components.mai_speech.tts import MaiSpeechTTSEntity, format_rate

from .conftest import TTS_URL, VOICES_URL, setup_entry

ENTITY_ID = "tts.mai_speech"


async def get_entity(hass: HomeAssistant, entry: MockConfigEntry) -> MaiSpeechTTSEntity:
    await setup_entry(hass, entry)
    ent = hass.data[tts.DATA_COMPONENT].get_entity(ENTITY_ID)
    assert isinstance(ent, MaiSpeechTTSEntity)
    return ent


def entry_with_options(entry: MockConfigEntry, options: dict) -> MockConfigEntry:
    return MockConfigEntry(
        domain=entry.domain,
        data=entry.data,
        unique_id=entry.unique_id,
        title=entry.title,
        options=options,
    )


def sent_ssml(aioclient_mock: AiohttpClientMocker) -> str:
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]) == TTS_URL]
    return calls[-1][2].decode("utf-8")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (0, None),
        (20, "+20%"),
        (-15, "-15%"),
        (12.5, "+12.5%"),
        ("20", "+20%"),
        ("+20%", "+20%"),
        ("1.2", "1.2"),
        ("fast", "fast"),
    ],
)
def test_format_rate(value, expected) -> None:
    assert format_rate(value) == expected


@pytest.mark.parametrize("value", ["fast; drop", "20%%", True])
def test_format_rate_invalid(value) -> None:
    with pytest.raises(ValueError):
        format_rate(value)


async def test_entity_attributes(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    ent = await get_entity(hass, config_entry)
    assert ent.default_language == "cs-CZ"
    assert ent.supported_languages == ["cs-CZ", "de-DE", "en-US"]
    assert ent.supported_options == ["voice", "style", "rate"]
    voices = ent.async_get_supported_voices("cs-CZ")
    assert [v.voice_id for v in voices] == [
        "cs-CZ-Grant:MAI-Voice-2.1-Flash",
        "cs-CZ-Harper:MAI-Voice-2.1-Flash",
        "cs-CZ-Grant:MAI-Voice-2.1",
        "cs-CZ-Harper:MAI-Voice-2.1",
    ]
    assert voices[1].name == "Harper (MAI-Voice-2.1-Flash)"
    assert ent.async_get_supported_voices("fr-FR") is None


async def test_tts_default(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    ent = await get_entity(hass, config_entry)
    mock_voices.post(TTS_URL, content=b"ID3audio")
    result = await ent.async_get_tts_audio("Ahoj & vítej", "cs-CZ", dict(ent.default_options))
    assert result == ("mp3", b"ID3audio")
    ssml = sent_ssml(mock_voices)
    assert '<voice name="cs-CZ-Harper:MAI-Voice-2.1-Flash">Ahoj &amp; vítej</voice>' in ssml
    assert "express-as" not in ssml  # neutral is the default delivery
    assert "prosody" not in ssml


async def test_tts_options(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    ent = await get_entity(
        hass,
        entry_with_options(
            config_entry,
            {
                CONF_VOICE: "cs-CZ-Grant",
                CONF_TTS_MODEL: "MAI-Voice-2.1",
                CONF_STYLE: "narrator",
                CONF_RATE: 10,
            },
        ),
    )
    mock_voices.post(TTS_URL, content=b"ID3audio")
    await ent.async_get_tts_audio("Ahoj", "cs-CZ", dict(ent.default_options))
    ssml = sent_ssml(mock_voices)
    assert '<voice name="cs-CZ-Grant:MAI-Voice-2.1">' in ssml
    assert '<mstts:express-as style="narrator"><prosody rate="+10%">Ahoj</prosody>' in ssml

    # Per-call options override the defaults.
    await ent.async_get_tts_audio(
        "Ahoj",
        "cs-CZ",
        {"voice": "cs-CZ-Harper:MAI-Voice-2.1-Flash", CONF_STYLE: "neutral", CONF_RATE: "-10%"},
    )
    ssml = sent_ssml(mock_voices)
    assert '<voice name="cs-CZ-Harper:MAI-Voice-2.1-Flash"><prosody rate="-10%">' in ssml
    assert "express-as" not in ssml


async def test_tts_other_language_uses_same_persona(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    ent = await get_entity(hass, config_entry)
    mock_voices.post(TTS_URL, content=b"ID3audio")
    await ent.async_get_tts_audio("Hallo", "de-DE", {})
    ssml = sent_ssml(mock_voices)
    assert '<voice name="de-DE-Harper:MAI-Voice-2.1-Flash">' in ssml
    assert 'xml:lang="de-DE"' in ssml


async def test_tts_auth_error(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ent = await get_entity(hass, config_entry)
    mock_voices.post(TTS_URL, status=401)
    for _ in range(2):
        with pytest.raises(HomeAssistantError) as info:
            await ent.async_get_tts_audio("Ahoj", "cs-CZ", {})
        assert info.value.translation_key == "auth_failed"
    await hass.async_block_till_done()
    assert caplog.text.count("Azure rejected the API key (401)") == 1
    assert "test-key" not in caplog.text
    assert any(
        f["context"]["source"] == "reauth"
        for f in hass.config_entries.flow.async_progress_by_handler("mai_speech")
    )


@pytest.mark.parametrize(
    ("status", "key"),
    [(429, "rate_limited"), (400, "tts_failed"), (500, "tts_failed")],
)
async def test_tts_other_errors(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_voices: AiohttpClientMocker,
    status: int,
    key: str,
) -> None:
    ent = await get_entity(hass, config_entry)
    mock_voices.post(TTS_URL, status=status)
    with pytest.raises(HomeAssistantError) as info:
        await ent.async_get_tts_audio("Ahoj", "cs-CZ", {})
    assert info.value.translation_key == key


async def test_fallback_voices_when_offline(
    hass: HomeAssistant, config_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(VOICES_URL, exc=TimeoutError())
    ent = await get_entity(hass, config_entry)
    assert ent.supported_languages == ["cs-CZ"]
    assert {v.voice_id for v in ent.async_get_supported_voices("cs-CZ")} == {
        "cs-CZ-Harper:MAI-Voice-2.1-Flash",
        "cs-CZ-Harper:MAI-Voice-2.1",
        "cs-CZ-Grant:MAI-Voice-2.1-Flash",
        "cs-CZ-Grant:MAI-Voice-2.1",
    }


async def test_tts_through_manager(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_voices: AiohttpClientMocker
) -> None:
    """Go through HA's TTS manager, as Assist and "Try voice" do.

    Calling the entity directly skipped the manager's checks (v0.1.0 failed
    with "TTS engine name is not set" in HA).
    """
    await setup_entry(hass, config_entry)
    mock_voices.post(TTS_URL, content=b"ID3audio")
    stream = tts.async_create_stream(
        hass, ENTITY_ID, "cs-CZ", {"voice": "cs-CZ-Harper:MAI-Voice-2.1"}
    )
    stream.async_set_message("Jak to zní?")
    data = b"".join([chunk async for chunk in stream.async_stream_result()])
    assert stream.extension == "mp3"
    assert data.endswith(b"ID3audio") or data == b"ID3audio"
    assert '<voice name="cs-CZ-Harper:MAI-Voice-2.1">Jak to zní?</voice>' in sent_ssml(mock_voices)
