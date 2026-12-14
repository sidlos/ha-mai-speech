"""Shared entity base for MAI Speech."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .runtime import MaiSpeechRuntime


class MaiSpeechEntity(Entity):
    """Base entity: one service device per config entry, named after it.

    The entity carries its own name (the entry title) instead of borrowing the
    device name with `_attr_name = None`: HA's TTS manager needs a non-None
    `entity.name` ("TTS engine name is not set" otherwise).
    """

    _attr_has_entity_name = False

    def __init__(self, runtime: MaiSpeechRuntime, key: str) -> None:
        self._runtime = runtime
        entry = runtime.entry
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
