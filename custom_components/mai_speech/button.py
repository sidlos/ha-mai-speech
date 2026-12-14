"""Diagnostic button: test the connection with a TTS -> STT round trip."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MaiSpeechConfigEntry
from .api import MaiSpeechError
from .const import DOMAIN
from .entity import MaiSpeechStatusEntity
from .runtime import MaiSpeechRuntime

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaiSpeechConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the test button."""
    async_add_entities([MaiSpeechTestButton(entry.runtime_data)])


class MaiSpeechTestButton(MaiSpeechStatusEntity, ButtonEntity):
    """Synthesize a short phrase and transcribe it back."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "test_connection"

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "test_connection")

    async def async_press(self) -> None:
        """Run the test; show the result as a notification or an error."""
        runtime = self._runtime
        try:
            result = await runtime.async_self_test()
        except MaiSpeechError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="test_failed",
                translation_placeholders={"error": err.message, "stage": err.stage or "setup"},
            ) from err
        persistent_notification.async_create(
            self.hass,
            (
                f"Text to speech: {result.tts_ms} ms\n\n"
                f"Speech to text: {result.stt_ms} ms\n\n"
                f"Heard: “{result.heard}”"
            ),
            title=f"{runtime.entry.title}: connection test passed",
            notification_id=f"{DOMAIN}_test_{runtime.entry.entry_id}",
        )
