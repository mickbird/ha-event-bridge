"""Event entity platform for HA Event Bridge (Home Assistant 2026.12)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import ATTR_RAW_SIGNAL, DOMAIN
from .device_manager import build_existing_device_info
from .models import DeviceContext, InputSpec

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create one independent EventEntity per physical input on the existing device."""
    runtime = entry.runtime_data
    entities: list[HaEventBridgeEventEntity] = []

    for input_spec in runtime.profile.inputs:
        effective_types = runtime.profile_manager.effective_event_types(
            input_spec,
            runtime.device.sw_version,
        )
        entities.append(
            HaEventBridgeEventEntity(
                config_entry_id=entry.entry_id,
                device=runtime.device,
                profile_id=runtime.profile.id,
                input_spec=input_spec,
                event_types=effective_types,
                subscribe_event=runtime.event_publisher.subscribe,
                subscribe_availability=runtime.device_manager.subscribe_availability,
            )
        )

    async_add_entities(entities)


class HaEventBridgeEventEntity(EventEntity):
    """Virtual button EventEntity attached to an existing physical device."""

    _attr_has_entity_name = True
    _attr_device_class = EventDeviceClass.BUTTON

    def __init__(
        self,
        *,
        config_entry_id: str,
        device: DeviceContext,
        profile_id: str,
        input_spec: InputSpec,
        event_types: list[str],
        subscribe_event: Callable[[str, Callable[[str, dict[str, Any]], None]], Callable[[], None]],
        subscribe_availability: Callable[[Callable[[bool], None]], Callable[[], None]],
    ) -> None:
        self._config_entry_id = config_entry_id
        self._device = device
        self._profile_id = profile_id
        self._input_spec = input_spec
        self._subscribe_event = subscribe_event
        self._subscribe_availability = subscribe_availability
        self._unsubs: list[Callable[[], None]] = []

        self._attr_unique_id = f"{DOMAIN}_{device.device_id}_{input_spec.id}"
        self._attr_name = input_spec.name
        self._attr_translation_key = input_spec.translation_key
        self._attr_event_types = list(event_types)
        # Attach strictly to the EXISTING physical device using ONLY native identifiers.
        # Never pass manufacturer/model/name/sw_version so native metadata is untouched.
        self._attr_device_info = DeviceInfo(**build_existing_device_info(device))
        self._attr_available = True

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose non-volatile diagnostic metadata about the virtual input."""
        attrs = dict(super().extra_state_attributes or {})
        attrs["profile_id"] = self._profile_id
        attrs["input_id"] = self._input_spec.id
        if self._input_spec.channel:
            attrs["channel"] = self._input_spec.channel
        if self._input_spec.software_inferred_events:
            attrs["software_inferred_events"] = list(self._input_spec.software_inferred_events)
        if self._input_spec.limitations:
            attrs["limitations"] = list(self._input_spec.limitations)
        return attrs

    async def async_added_to_hass(self) -> None:
        """Restore state (via EventEntity/RestoreEntity) and attach listeners."""
        await super().async_added_to_hass()
        self._unsubs.append(self._subscribe_event(self._input_spec.id, self._handle_button_event))
        self._unsubs.append(self._subscribe_availability(self._handle_availability_change))

    async def async_will_remove_from_hass(self) -> None:
        """Unsubscribe all listeners cleanly on unload, reload, or removal."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_button_event(self, event_type: str, attributes: dict[str, Any]) -> None:
        """Publish a verified standard event and write HA state immediately."""
        if event_type not in self._attr_event_types:
            _LOGGER.warning(
                "Entity '%s' ignored undeclared event type '%s'.",
                self.entity_id,
                event_type,
            )
            return
        _LOGGER.debug(
            "Firing event '%s' for entity '%s' (raw=%r).",
            event_type,
            self.entity_id,
            attributes.get(ATTR_RAW_SIGNAL),
        )
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()

    @callback
    def _handle_availability_change(self, available: bool) -> None:
        """Mirror source/device availability."""
        if self._attr_available == available:
            return
        self._attr_available = available
        self.async_write_ha_state()
