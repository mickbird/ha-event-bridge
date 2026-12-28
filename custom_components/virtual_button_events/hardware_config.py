"""Safe hardware configuration lifecycle manager.

Implements the mandatory 7-step safety workflow for every device setting:
1. Read the current setting.
2. Verify that the desired value is supported by the exact model and firmware.
3. Persist the original value BEFORE making any change.
4. Explain the proposed change and require explicit user confirmation.
5. Apply the change ONLY after explicit confirmation.
6. Read the setting again and verify success.
7. Restore the original value on device removal (unless user keeps it).

Additional safety guarantees:
- Never modifies settings already set to the desired value.
- Never modifies hardware silently.
- Preserves original snapshots across restarts and reloads.
- Detects manual user modifications (conflicts) and never overwrites blindly.
- Tracks failed/pending restorations persistently for retry.
- Supports independent per-channel settings (e.g. nested dot paths).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .const import (
    HW_STATUS_ALREADY_SET,
    HW_STATUS_APPLIED,
    HW_STATUS_CONFLICT,
    HW_STATUS_FAILED,
    HW_STATUS_KEPT,
    HW_STATUS_PENDING,
    HW_STATUS_RESTORE_FAILED,
    HW_STATUS_RESTORE_PENDING,
    HW_STATUS_RESTORED,
)
from .models import (
    DeviceContext,
    HardwareSettingSnapshot,
    HardwareSettingSpec,
    get_nested_value,
    set_nested_payload,
    values_equal,
    version_gte,
)
from .persistence import PersistenceManager
from .sources.base import HardwareConfigAdapter

_LOGGER = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


__all__ = [
    "HardwareConfigManager",
    "SettingOperationResult",
    "SettingPlan",
    "get_nested_value",
    "set_nested_payload",
    "values_equal",
]


@dataclass(frozen=True)
class SettingPlan:
    """Inspection outcome for one hardware setting prior to user confirmation."""

    spec: HardwareSettingSpec
    current_value: Any
    needs_change: bool
    supported: bool
    reason: str
    already_verified: bool = False
    read_error: str | None = None


@dataclass(frozen=True)
class SettingOperationResult:
    """Outcome of applying or restoring one hardware setting."""

    setting_id: str
    status: str
    original_value: Any = None
    applied_value: Any = None
    verified_value: Any = None
    error: str | None = None
    conflict_observed_value: Any = None


class HardwareConfigManager:
    """Coordinate safe read/verify/snapshot/confirm/apply/restore operations."""

    def __init__(self, persistence: PersistenceManager) -> None:
        self._persistence = persistence

    async def async_plan_setting(
        self,
        device: DeviceContext,
        spec: HardwareSettingSpec,
        adapter: HardwareConfigAdapter | None,
    ) -> SettingPlan:
        """Steps 1-2: Read current value and verify model/firmware support."""
        # Step 2a: Firmware constraint check
        if spec.min_firmware:
            fw_ok = version_gte(device.sw_version, spec.min_firmware)
            if fw_ok is False:
                return SettingPlan(
                    spec=spec,
                    current_value=None,
                    needs_change=False,
                    supported=False,
                    reason=(
                        f"Requires firmware >= {spec.min_firmware}; "
                        f"device reports {device.sw_version}."
                    ),
                )

        # Step 2b: Desired value must be declared in allowed_values
        if not any(values_equal(spec.desired_value, av) for av in spec.allowed_values):
            return SettingPlan(
                spec=spec,
                current_value=None,
                needs_change=False,
                supported=False,
                reason=f"Desired value {spec.desired_value!r} is not in allowed values.",
            )

        # Manual-only / non-adapter-writable settings (e.g. Z2M state_action option)
        if not spec.writable_via_adapter:
            return SettingPlan(
                spec=spec,
                current_value=None,
                needs_change=False,
                supported=True,
                reason=spec.manual_instruction or "Requires manual configuration.",
            )

        if adapter is None:
            return SettingPlan(
                spec=spec,
                current_value=None,
                needs_change=False,
                supported=False,
                reason="No hardware configuration adapter available for this source.",
            )

        # Step 1: Read current setting
        try:
            current_value = await adapter.async_read_setting(spec.setting_path)
        except Exception as err:
            return SettingPlan(
                spec=spec,
                current_value=None,
                needs_change=False,
                supported=True,
                reason=f"Failed to read current value: {err}",
                read_error=str(err),
            )

        if values_equal(current_value, spec.desired_value):
            return SettingPlan(
                spec=spec,
                current_value=current_value,
                needs_change=False,
                supported=True,
                already_verified=True,
                reason="Already set to desired value; no change needed.",
            )

        return SettingPlan(
            spec=spec,
            current_value=current_value,
            needs_change=True,
            supported=True,
            reason=(
                f"Change '{spec.setting_path}' from {current_value!r} "
                f"to {spec.desired_value!r}."
            ),
        )

    async def async_apply_setting(
        self,
        device: DeviceContext,
        spec: HardwareSettingSpec,
        adapter: HardwareConfigAdapter,
        *,
        user_confirmed: bool,
    ) -> SettingOperationResult:
        """Steps 3-6: Snapshot original, require confirmation, write, verify."""
        if not user_confirmed:
            _LOGGER.info(
                "Skipping hardware setting '%s' on device '%s': user confirmation not granted.",
                spec.id,
                device.device_id,
            )
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_PENDING,
                error="Explicit user confirmation is required before modifying hardware.",
            )

        if not spec.writable_via_adapter:
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_PENDING,
                error=spec.manual_instruction or "Setting cannot be written automatically.",
            )

        # Read and verify support first
        plan = await self.async_plan_setting(device, spec, adapter)
        if not plan.supported:
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_FAILED,
                error=plan.reason,
            )
        if plan.read_error is not None:
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_FAILED,
                error=plan.reason,
            )
        if plan.already_verified:
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_ALREADY_SET,
                original_value=plan.current_value,
                applied_value=plan.current_value,
                verified_value=plan.current_value,
            )

        # Check for existing snapshot to avoid overwriting the true original value
        existing_snapshot = self._persistence.get_snapshot(device.device_id, spec.id)
        if (
            existing_snapshot is not None
            and existing_snapshot.status in (HW_STATUS_APPLIED, HW_STATUS_CONFLICT)
            and not values_equal(plan.current_value, existing_snapshot.applied_value)
            and not values_equal(plan.current_value, spec.desired_value)
        ):
            # User modified the setting manually after our previous write!
            existing_snapshot.status = HW_STATUS_CONFLICT
            existing_snapshot.conflict_observed_value = plan.current_value
            existing_snapshot.updated_at = _utc_now_iso()
            existing_snapshot.error = (
                f"Manual user change detected: expected {existing_snapshot.applied_value!r}, "
                f"device reports {plan.current_value!r}."
            )
            await self._persistence.async_save_snapshot(existing_snapshot)
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_CONFLICT,
                original_value=existing_snapshot.original_value,
                applied_value=existing_snapshot.applied_value,
                conflict_observed_value=plan.current_value,
                error=existing_snapshot.error,
            )

        original_value = (
            existing_snapshot.original_value
            if existing_snapshot is not None and existing_snapshot.status != HW_STATUS_RESTORED
            else plan.current_value
        )

        # Step 3: Persist original value BEFORE writing!
        snapshot = HardwareSettingSnapshot(
            device_id=device.device_id,
            setting_id=spec.id,
            setting_path=spec.setting_path,
            source_type=spec.source_type,
            channel=spec.channel,
            original_value=original_value,
            applied_value=spec.desired_value,
            last_verified_value=plan.current_value,
            status=HW_STATUS_PENDING,
            restore_on_remove=spec.restore_on_remove,
            updated_at=_utc_now_iso(),
        )
        await self._persistence.async_save_snapshot(snapshot)

        # Step 5: Write desired value
        try:
            await adapter.async_write_setting(spec.setting_path, spec.desired_value)
        except Exception as err:
            snapshot.status = HW_STATUS_FAILED
            snapshot.error = f"Write failed: {err}"
            snapshot.updated_at = _utc_now_iso()
            await self._persistence.async_save_snapshot(snapshot)
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_FAILED,
                original_value=original_value,
                applied_value=spec.desired_value,
                error=snapshot.error,
            )

        # Step 6: Read back and verify success
        try:
            verified_value = await adapter.async_read_setting(spec.setting_path)
        except Exception as err:
            snapshot.status = HW_STATUS_FAILED
            snapshot.error = f"Post-write readback verification failed: {err}"
            snapshot.updated_at = _utc_now_iso()
            await self._persistence.async_save_snapshot(snapshot)
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_FAILED,
                original_value=original_value,
                applied_value=spec.desired_value,
                error=snapshot.error,
            )

        snapshot.last_verified_value = verified_value
        snapshot.updated_at = _utc_now_iso()

        if not values_equal(verified_value, spec.desired_value):
            # Catches firmware bugs like MINI-ZB2GS v1.1.2 reverting detach_relay_mode!
            snapshot.status = HW_STATUS_FAILED
            snapshot.error = (
                f"Verification mismatch: wrote {spec.desired_value!r} to "
                f"'{spec.setting_path}', read back {verified_value!r}."
            )
            await self._persistence.async_save_snapshot(snapshot)
            return SettingOperationResult(
                setting_id=spec.id,
                status=HW_STATUS_FAILED,
                original_value=original_value,
                applied_value=spec.desired_value,
                verified_value=verified_value,
                error=snapshot.error,
            )

        snapshot.status = HW_STATUS_APPLIED
        snapshot.error = None
        await self._persistence.async_save_snapshot(snapshot)
        return SettingOperationResult(
            setting_id=spec.id,
            status=HW_STATUS_APPLIED,
            original_value=original_value,
            applied_value=spec.desired_value,
            verified_value=verified_value,
        )

    async def async_restore_device(
        self,
        device_id: str,
        adapter_resolver: dict[str, HardwareConfigAdapter],
        *,
        keep_settings: bool = False,
        setting_ids: set[str] | None = None,
    ) -> list[SettingOperationResult]:
        """Step 7: Restore original settings for a device (independent per channel)."""
        snapshots = self._persistence.get_device_snapshots(device_id)
        results: list[SettingOperationResult] = []

        for setting_id, snapshot in snapshots.items():
            if setting_ids is not None and setting_id not in setting_ids:
                continue

            if keep_settings or not snapshot.restore_on_remove:
                snapshot.status = HW_STATUS_KEPT
                snapshot.updated_at = _utc_now_iso()
                await self._persistence.async_save_snapshot(snapshot)
                await self._persistence.async_remove_pending_restoration(device_id, setting_id)
                await self._persistence.async_delete_snapshot(device_id, setting_id)
                results.append(
                    SettingOperationResult(
                        setting_id=setting_id,
                        status=HW_STATUS_KEPT,
                        original_value=snapshot.original_value,
                        applied_value=snapshot.applied_value,
                    )
                )
                continue

            if snapshot.status in (HW_STATUS_ALREADY_SET, HW_STATUS_RESTORED, HW_STATUS_KEPT):
                await self._persistence.async_remove_pending_restoration(device_id, setting_id)
                await self._persistence.async_delete_snapshot(device_id, setting_id)
                continue

            adapter = adapter_resolver.get(snapshot.source_type)
            if adapter is None:
                error = f"No adapter available to restore '{snapshot.setting_path}'."
                await self._mark_restore_pending(snapshot, error, HW_STATUS_RESTORE_PENDING)
                results.append(
                    SettingOperationResult(
                        setting_id=setting_id,
                        status=HW_STATUS_RESTORE_PENDING,
                        original_value=snapshot.original_value,
                        applied_value=snapshot.applied_value,
                        error=error,
                    )
                )
                continue

            results.append(await self._async_restore_single(snapshot, adapter))

        return results

    async def _async_restore_single(
        self,
        snapshot: HardwareSettingSnapshot,
        adapter: HardwareConfigAdapter,
    ) -> SettingOperationResult:
        """Restore one setting with conflict detection and readback verification."""
        try:
            current_value = await adapter.async_read_setting(snapshot.setting_path)
        except Exception as err:
            error = f"Device unavailable while restoring '{snapshot.setting_path}': {err}"
            await self._mark_restore_pending(snapshot, error, HW_STATUS_RESTORE_PENDING)
            return SettingOperationResult(
                setting_id=snapshot.setting_id,
                status=HW_STATUS_RESTORE_PENDING,
                original_value=snapshot.original_value,
                applied_value=snapshot.applied_value,
                error=error,
            )

        # Already back to original value - clean up snapshot.
        if values_equal(current_value, snapshot.original_value):
            snapshot.status = HW_STATUS_RESTORED
            snapshot.last_verified_value = current_value
            snapshot.updated_at = _utc_now_iso()
            await self._persistence.async_remove_pending_restoration(
                snapshot.device_id, snapshot.setting_id
            )
            await self._persistence.async_delete_snapshot(snapshot.device_id, snapshot.setting_id)
            return SettingOperationResult(
                setting_id=snapshot.setting_id,
                status=HW_STATUS_RESTORED,
                original_value=snapshot.original_value,
                verified_value=current_value,
            )

        # Conflict detection: if the user changed the setting manually after we applied it,
        # NEVER overwrite their manual choice blindly.
        if not values_equal(current_value, snapshot.applied_value):
            error = (
                f"Conflict detected on '{snapshot.setting_path}': integration applied "
                f"{snapshot.applied_value!r}, but device currently reports {current_value!r}. "
                f"Original value {snapshot.original_value!r} was NOT written blindly."
            )
            snapshot.status = HW_STATUS_CONFLICT
            snapshot.conflict_observed_value = current_value
            snapshot.error = error
            snapshot.updated_at = _utc_now_iso()
            await self._persistence.async_save_snapshot(snapshot)
            await self._persistence.async_add_pending_restoration(snapshot.to_dict())
            return SettingOperationResult(
                setting_id=snapshot.setting_id,
                status=HW_STATUS_CONFLICT,
                original_value=snapshot.original_value,
                applied_value=snapshot.applied_value,
                conflict_observed_value=current_value,
                error=error,
            )

        # Safe to restore original value
        try:
            await adapter.async_write_setting(snapshot.setting_path, snapshot.original_value)
            verified_value = await adapter.async_read_setting(snapshot.setting_path)
        except Exception as err:
            error = f"Failed to restore '{snapshot.setting_path}': {err}"
            await self._mark_restore_pending(snapshot, error, HW_STATUS_RESTORE_FAILED)
            return SettingOperationResult(
                setting_id=snapshot.setting_id,
                status=HW_STATUS_RESTORE_FAILED,
                original_value=snapshot.original_value,
                applied_value=snapshot.applied_value,
                error=error,
            )

        if not values_equal(verified_value, snapshot.original_value):
            error = (
                f"Restore verification failed for '{snapshot.setting_path}': expected "
                f"{snapshot.original_value!r}, read back {verified_value!r}."
            )
            await self._mark_restore_pending(snapshot, error, HW_STATUS_RESTORE_FAILED)
            return SettingOperationResult(
                setting_id=snapshot.setting_id,
                status=HW_STATUS_RESTORE_FAILED,
                original_value=snapshot.original_value,
                applied_value=snapshot.applied_value,
                verified_value=verified_value,
                error=error,
            )

        await self._persistence.async_remove_pending_restoration(
            snapshot.device_id, snapshot.setting_id
        )
        await self._persistence.async_delete_snapshot(snapshot.device_id, snapshot.setting_id)
        return SettingOperationResult(
            setting_id=snapshot.setting_id,
            status=HW_STATUS_RESTORED,
            original_value=snapshot.original_value,
            applied_value=snapshot.applied_value,
            verified_value=verified_value,
        )

    async def _mark_restore_pending(
        self,
        snapshot: HardwareSettingSnapshot,
        error: str,
        status: str,
    ) -> None:
        snapshot.status = status
        snapshot.error = error
        snapshot.updated_at = _utc_now_iso()
        await self._persistence.async_save_snapshot(snapshot)
        await self._persistence.async_add_pending_restoration(snapshot.to_dict())

    async def async_retry_pending_restorations(
        self,
        adapters_by_device: dict[str, dict[str, HardwareConfigAdapter]],
    ) -> list[SettingOperationResult]:
        """Retry any pending/failed restorations (excluding unresolved conflicts)."""
        pending = self._persistence.list_pending_restorations()
        results: list[SettingOperationResult] = []
        for item in pending:
            if item.get("status") == HW_STATUS_CONFLICT:
                continue
            snapshot = HardwareSettingSnapshot.from_dict(item)
            adapter = adapters_by_device.get(snapshot.device_id, {}).get(snapshot.source_type)
            if adapter is None:
                continue
            results.append(await self._async_restore_single(snapshot, adapter))
        return results
