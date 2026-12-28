"""Persistent storage manager for devices, profile assignments, and HW snapshots."""

from __future__ import annotations

import copy
from typing import Any, Protocol

from .const import STORAGE_KEY, STORAGE_VERSION
from .models import HardwareSettingSnapshot


class AsyncStoreProtocol(Protocol):
    """Minimal Home Assistant Store interface for clean testing."""

    async def async_load(self) -> dict[str, Any] | None:
        """Load persisted JSON payload."""

    async def async_save(self, data: dict[str, Any]) -> None:
        """Save JSON payload."""


def _default_state() -> dict[str, Any]:
    return {
        "devices": {},
        "manual_profiles": {},
        "hardware_snapshots": {},
        "pending_restorations": [],
    }


class PersistenceManager:
    """Manage persistent state across restarts and integration reloads."""

    def __init__(self, store: AsyncStoreProtocol) -> None:
        self._store = store
        self._data: dict[str, Any] = _default_state()
        self._loaded = False

    @classmethod
    def create_ha_store(cls, hass: Any) -> PersistenceManager:
        """Create a PersistenceManager backed by Home Assistant Store."""
        from homeassistant.helpers.storage import Store

        return cls(Store(hass, STORAGE_VERSION, STORAGE_KEY))

    async def async_load(self) -> None:
        """Load persisted data once from disk."""
        if self._loaded:
            return
        raw = await self._store.async_load()
        if isinstance(raw, dict):
            merged = _default_state()
            for key in merged:
                if key in raw and isinstance(raw[key], type(merged[key])):
                    merged[key] = copy.deepcopy(raw[key])
            self._data = merged
        self._loaded = True

    async def async_save(self) -> None:
        """Persist current state to disk."""
        await self._store.async_save(copy.deepcopy(self._data))

    # --- Device assignment records ---

    def get_device_record(self, device_id: str) -> dict[str, Any] | None:
        """Return persisted metadata for a configured device."""
        rec = self._data["devices"].get(device_id)
        return copy.deepcopy(rec) if isinstance(rec, dict) else None

    async def async_set_device_record(self, device_id: str, record: dict[str, Any]) -> None:
        """Persist metadata for a configured device."""
        await self.async_load()
        self._data["devices"][device_id] = copy.deepcopy(record)
        await self.async_save()

    async def async_remove_device_record(self, device_id: str) -> None:
        """Remove a device assignment record (snapshots handled separately)."""
        await self.async_load()
        self._data["devices"].pop(device_id, None)
        await self.async_save()

    def list_device_records(self) -> dict[str, dict[str, Any]]:
        """Return a copy of all device records."""
        return copy.deepcopy(self._data["devices"])

    # --- Manual profiles ---

    def get_manual_profile(self, profile_id: str) -> dict[str, Any] | None:
        """Return a saved manual profile dict."""
        prof = self._data["manual_profiles"].get(profile_id)
        return copy.deepcopy(prof) if isinstance(prof, dict) else None

    def list_manual_profiles(self) -> dict[str, dict[str, Any]]:
        """Return all saved manual profile dicts."""
        return copy.deepcopy(self._data["manual_profiles"])

    async def async_save_manual_profile(self, profile_id: str, data: dict[str, Any]) -> None:
        """Save or update a user-created manual profile."""
        await self.async_load()
        self._data["manual_profiles"][profile_id] = copy.deepcopy(data)
        await self.async_save()

    async def async_delete_manual_profile(self, profile_id: str) -> None:
        """Delete a user-created manual profile."""
        await self.async_load()
        self._data["manual_profiles"].pop(profile_id, None)
        await self.async_save()

    # --- Hardware configuration snapshots ---

    def get_snapshot(self, device_id: str, setting_id: str) -> HardwareSettingSnapshot | None:
        """Load a hardware configuration snapshot if present."""
        dev_snaps = self._data["hardware_snapshots"].get(device_id, {})
        raw = dev_snaps.get(setting_id)
        if not isinstance(raw, dict):
            return None
        return HardwareSettingSnapshot.from_dict(raw)

    def get_device_snapshots(self, device_id: str) -> dict[str, HardwareSettingSnapshot]:
        """Return all hardware configuration snapshots for one device."""
        dev_snaps = self._data["hardware_snapshots"].get(device_id, {})
        return {
            sid: HardwareSettingSnapshot.from_dict(raw)
            for sid, raw in dev_snaps.items()
            if isinstance(raw, dict)
        }

    async def async_save_snapshot(self, snapshot: HardwareSettingSnapshot) -> None:
        """Save a hardware configuration snapshot."""
        await self.async_load()
        dev_snaps = self._data["hardware_snapshots"].setdefault(snapshot.device_id, {})
        dev_snaps[snapshot.setting_id] = snapshot.to_dict()
        await self.async_save()

    async def async_delete_snapshot(self, device_id: str, setting_id: str) -> None:
        """Delete a snapshot after confirmed restoration or explicit keep."""
        await self.async_load()
        dev_snaps = self._data["hardware_snapshots"].get(device_id)
        if isinstance(dev_snaps, dict):
            dev_snaps.pop(setting_id, None)
            if not dev_snaps:
                self._data["hardware_snapshots"].pop(device_id, None)
        await self.async_save()

    # --- Pending restoration queue ---

    def list_pending_restorations(self) -> list[dict[str, Any]]:
        """Return all pending/failed restoration operations."""
        return copy.deepcopy(self._data["pending_restorations"])

    async def async_add_pending_restoration(self, op: dict[str, Any]) -> None:
        """Add or update a pending restoration operation."""
        await self.async_load()
        device_id = op.get("device_id")
        setting_id = op.get("setting_id")
        items = [
            item
            for item in self._data["pending_restorations"]
            if not (item.get("device_id") == device_id and item.get("setting_id") == setting_id)
        ]
        items.append(copy.deepcopy(op))
        self._data["pending_restorations"] = items
        await self.async_save()

    async def async_remove_pending_restoration(self, device_id: str, setting_id: str) -> None:
        """Remove a completed restoration operation from the queue."""
        await self.async_load()
        self._data["pending_restorations"] = [
            item
            for item in self._data["pending_restorations"]
            if not (item.get("device_id") == device_id and item.get("setting_id") == setting_id)
        ]
        await self.async_save()
