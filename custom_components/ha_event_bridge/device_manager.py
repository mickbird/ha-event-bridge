"""Device Manager: resolves existing HA devices and manages lifecycle safely."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .const import DOMAIN
from .models import DeviceContext

_LOGGER = logging.getLogger(__name__)


def build_device_context(
    hass: Any,
    device_id: str,
) -> DeviceContext | None:
    """Resolve an existing Home Assistant DeviceEntry into a DeviceContext."""
    from homeassistant.helpers import device_registry as dr

    dev_reg = dr.async_get(hass)
    device_entry = dev_reg.async_get(device_id)
    if device_entry is None:
        return None

    integrations: set[str] = set()
    for ident_domain, _ in device_entry.identifiers:
        if ident_domain != DOMAIN:
            integrations.add(ident_domain)

    # Also inspect the config entry attached to this device to capture the native
    # integration domain (HA 2026.12: a device belongs to a single config entry).
    entry_id = getattr(device_entry, "config_entry_id", None)
    if entry_id and hasattr(hass, "config_entries"):
        cfg_entry = hass.config_entries.async_get_entry(entry_id)
        if cfg_entry is not None and cfg_entry.domain != DOMAIN:
            integrations.add(cfg_entry.domain)

    # Preserve ONLY existing native identifiers - never inject a custom domain identifier
    # that could conflict or create a duplicate device registry entry.
    native_identifiers = frozenset(
        (domain, ident) for domain, ident in device_entry.identifiers if domain != DOMAIN
    )

    name = device_entry.name_by_user or device_entry.name or device_entry.id
    return DeviceContext(
        device_id=device_entry.id,
        name=name,
        identifiers=native_identifiers,
        integrations=frozenset(integrations),
        manufacturer=device_entry.manufacturer,
        model=device_entry.model,
        model_id=getattr(device_entry, "model_id", None),
        sw_version=device_entry.sw_version,
        config_entry_id=getattr(device_entry, "config_entry_id", None),
    )


def build_existing_device_info(device: DeviceContext) -> dict[str, Any]:
    """Build DeviceInfo targeting the existing physical device without overwriting metadata.

    Only `identifiers` are supplied so Home Assistant links virtual `event`
    entities directly to the existing DeviceEntry without modifying its name,
    manufacturer, model, sw_version, or creating a duplicate entry.
    """
    return {"identifiers": set(device.identifiers)}


def discover_candidate_devices(hass: Any) -> list[DeviceContext]:
    """Return existing non-service physical devices eligible for ha-event-bridge."""
    from homeassistant.helpers import device_registry as dr

    dev_reg = dr.async_get(hass)
    candidates: list[DeviceContext] = []
    # HA 2026.12: iterate `devices` directly; mapping access is deprecated.
    for device_entry in dev_reg.devices:
        # Skip devices that have no identifiers outside our own domain.
        native_idents = [pair for pair in device_entry.identifiers if pair[0] != DOMAIN]
        if not native_idents:
            continue
        ctx = build_device_context(hass, device_entry.id)
        if ctx is not None:
            candidates.append(ctx)
    candidates.sort(key=lambda d: (d.manufacturer or "", d.name.lower()))
    return candidates


def remove_own_entities_for_device(hass: Any, config_entry_id: str, device_id: str) -> int:
    """Remove ONLY virtual entities owned by this integration for a device.

    Preserves the physical device registry entry and all native entities intact.
    """
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    removed = 0
    entries = er.async_entries_for_device(ent_reg, device_id, include_disabled_entities=True)
    for entity_entry in list(entries):
        if entity_entry.platform == DOMAIN and entity_entry.config_entry_id == config_entry_id:
            ent_reg.async_remove(entity_entry.entity_id)
            removed += 1
    _LOGGER.debug(
        "Removed %d virtual entity/entities for device '%s' (config entry '%s').",
        removed,
        device_id,
        config_entry_id,
    )
    return removed


class DeviceManager:
    """Manage active device context, availability state, and teardown hooks."""

    def __init__(self, device: DeviceContext) -> None:
        self._device = device
        self._available = True
        self._availability_callbacks: list[Callable[[bool], None]] = []

    @property
    def device(self) -> DeviceContext:
        """Return immutable device context."""
        return self._device

    @property
    def available(self) -> bool:
        """Return current availability status."""
        return self._available

    def subscribe_availability(self, callback: Callable[[bool], None]) -> Callable[[], None]:
        """Register listener notified when availability changes."""
        if callback not in self._availability_callbacks:
            self._availability_callbacks.append(callback)

        def _unsub() -> None:
            if callback in self._availability_callbacks:
                self._availability_callbacks.remove(callback)

        return _unsub

    def set_available(self, available: bool) -> None:
        """Update availability and notify listeners only on state transition."""
        if self._available == available:
            return
        self._available = available
        for callback in list(self._availability_callbacks):
            try:
                callback(available)
            except Exception:
                _LOGGER.exception(
                    "Availability callback error for device '%s'.",
                    self._device.device_id,
                )
