"""Diagnostic sensors: connection status, last error, last success."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MaiSpeechConfigEntry
from .const import STATUSES
from .entity import MaiSpeechStatusEntity
from .runtime import MaiSpeechRuntime

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaiSpeechConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the diagnostic sensors."""
    runtime = entry.runtime_data
    async_add_entities(
        [
            MaiSpeechStatusSensor(runtime),
            MaiSpeechLastErrorSensor(runtime),
            MaiSpeechLastSuccessSensor(runtime),
        ]
    )


class _DiagnosticSensor(MaiSpeechStatusEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime: MaiSpeechRuntime, key: str) -> None:
        super().__init__(runtime, key)
        self._attr_translation_key = key


class MaiSpeechStatusSensor(_DiagnosticSensor):
    """ok, auth_failed, quota_exceeded, rate_limited, unreachable or error."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "status")

    @property
    def native_value(self) -> str | None:
        return self._runtime.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        runtime = self._runtime
        attrs: dict[str, Any] = {
            "region": runtime.client.region,
            "endpoint": runtime.client.endpoint,
            "voices_source": runtime.voices_source,
        }
        if test := runtime.last_test:
            attrs.update(
                last_test_tts_ms=test.tts_ms,
                last_test_stt_ms=test.stt_ms,
                last_test_heard=test.heard,
            )
        return attrs


class MaiSpeechLastErrorSensor(_DiagnosticSensor):
    """The last error message (kept after recovery, with its time)."""

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "last_error")

    @property
    def native_value(self) -> str | None:
        return self._runtime.last_error

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        at = self._runtime.last_error_at
        return {"time": at.isoformat() if at else None}


class MaiSpeechLastSuccessSensor(_DiagnosticSensor):
    """When Azure last answered a request successfully."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, runtime: MaiSpeechRuntime) -> None:
        super().__init__(runtime, "last_success")

    @property
    def native_value(self) -> datetime | None:
        return self._runtime.last_success_at
