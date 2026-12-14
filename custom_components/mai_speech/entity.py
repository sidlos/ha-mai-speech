"""Shared entity base for MAI Speech."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .runtime import MaiSpeechRuntime


class MaiSpeechEntity(Entity):
    """Base entity: one service device per config entry.

    The STT and TTS entities carry their own name (the entry title) instead of
    borrowing the device name with `_attr_name = None`: HA's TTS manager needs
    a non-None `entity.name` ("TTS engine name is not set" otherwise).
    Diagnostic entities set `_attr_has_entity_name = True` and a
    translation_key, so they are named "<device> <entity>".
    """

    _attr_has_entity_name = False

    def __init__(self, runtime: MaiSpeechRuntime, key: str) -> None:
        self._runtime = runtime
        entry = runtime.entry
        if not self._attr_has_entity_name:
            self._attr_name = entry.title
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Microsoft",
            model="Azure Speech (MAI-Voice, MAI-Transcribe)",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://ai.azure.com",
        )


class MaiSpeechStatusEntity(MaiSpeechEntity):
    """Diagnostic entity that follows the runtime's connection status."""

    _attr_has_entity_name = True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._runtime.async_add_listener(self.async_write_ha_state))
