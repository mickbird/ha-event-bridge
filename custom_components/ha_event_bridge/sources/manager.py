"""Data Source Manager: builds, starts, tracks, and stops multiple adapters per device."""

from __future__ import annotations

import logging
from typing import Any

from ..const import (
    DEFAULT_MQTT_BASE_TOPIC,
    SOURCE_TYPE_HA_ATTRIBUTE,
    SOURCE_TYPE_HA_EVENT,
    SOURCE_TYPE_HA_STATE,
    SOURCE_TYPE_MQTT_TOPIC,
    SOURCE_TYPE_MQTT_Z2M,
)
from ..models import DeviceContext, DeviceProfile, SourceSpec
from .base import AvailabilityCallback, DataSourceAdapter, HardwareConfigAdapter, SignalCallback
from .ha_event import HaEventSourceAdapter
from .ha_state import HaStateSourceAdapter
from .mqtt_z2m import MqttZ2mHardwareAdapter, MqttZ2mSourceAdapter, resolve_z2m_device_topic

_LOGGER = logging.getLogger(__name__)


class DataSourceManager:
    """Manage one or more independent data source adapters for a physical device."""

    def __init__(
        self,
        hass: Any,
        device: DeviceContext,
        profile: DeviceProfile,
        *,
        mqtt_base_topic: str = DEFAULT_MQTT_BASE_TOPIC,
        mqtt_topic_override: str | None = None,
        source_overrides: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._hass = hass
        self._device = device
        self._profile = profile
        self._mqtt_base_topic = mqtt_base_topic
        self._mqtt_topic_override = mqtt_topic_override
        self._source_overrides = source_overrides or {}
        self._adapters: list[DataSourceAdapter] = []
        self._hw_adapters: dict[str, HardwareConfigAdapter] = {}
        self._build_adapters()

    def _build_adapters(self) -> None:
        device_topic = resolve_z2m_device_topic(
            self._device,
            base_topic=self._mqtt_base_topic,
            explicit_topic=self._mqtt_topic_override,
        )

        for spec in self._profile.sources:
            override = self._source_overrides.get(spec.id, {})
            adapter = self._create_adapter(spec, device_topic, override)
            if adapter is not None:
                self._adapters.append(adapter)

            if (
                spec.source_type == SOURCE_TYPE_MQTT_Z2M
                and SOURCE_TYPE_MQTT_Z2M not in self._hw_adapters
            ):
                self._hw_adapters[SOURCE_TYPE_MQTT_Z2M] = MqttZ2mHardwareAdapter(
                    self._hass,
                    override.get("topic") or device_topic,
                )

    def _create_adapter(
        self,
        spec: SourceSpec,
        device_topic: str,
        override: dict[str, Any],
    ) -> DataSourceAdapter | None:
        if spec.source_type in (SOURCE_TYPE_MQTT_Z2M, SOURCE_TYPE_MQTT_TOPIC):
            eff_spec = spec
            if override.get("topic"):
                eff_spec = SourceSpec(
                    id=spec.id,
                    source_type=spec.source_type,
                    topic=override["topic"],
                    topic_suffix=spec.topic_suffix,
                    json_key=override.get("json_key", spec.json_key),
                    ignore_empty=spec.ignore_empty,
                    ignore_values=spec.ignore_values,
                )
            return MqttZ2mSourceAdapter(
                self._hass,
                eff_spec,
                device_topic,
                subscribe_availability=(spec.source_type == SOURCE_TYPE_MQTT_Z2M),
            )
        if spec.source_type in (SOURCE_TYPE_HA_STATE, SOURCE_TYPE_HA_ATTRIBUTE):
            return HaStateSourceAdapter(
                self._hass,
                spec,
                entity_id=override.get("entity_id") or spec.entity_id,
            )
        if spec.source_type == SOURCE_TYPE_HA_EVENT:
            return HaEventSourceAdapter(self._hass, spec, self._device)

        _LOGGER.warning("Unsupported source type '%s' for source '%s'.", spec.source_type, spec.id)
        return None

    @property
    def adapters(self) -> list[DataSourceAdapter]:
        """Return instantiated source adapters."""
        return list(self._adapters)

    @property
    def hardware_adapters(self) -> dict[str, HardwareConfigAdapter]:
        """Return hardware configuration adapters keyed by source_type."""
        return dict(self._hw_adapters)

    async def async_start(
        self,
        on_signal: SignalCallback,
        on_availability: AvailabilityCallback | None = None,
    ) -> None:
        """Start all source adapters for this device."""
        for adapter in self._adapters:
            await adapter.async_start(on_signal, on_availability)

    async def async_stop(self) -> None:
        """Stop and unsubscribe all source adapters cleanly."""
        for adapter in self._adapters:
            try:
                await adapter.async_stop()
            except Exception:
                _LOGGER.exception("Failed to stop adapter '%s'.", adapter.source_id)
