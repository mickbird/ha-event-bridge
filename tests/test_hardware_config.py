"""Tests for safe 7-step hardware configuration workflow and restoration."""

from __future__ import annotations

from custom_components.virtual_button_events.const import (
    HW_STATUS_ALREADY_SET,
    HW_STATUS_APPLIED,
    HW_STATUS_CONFLICT,
    HW_STATUS_FAILED,
    HW_STATUS_KEPT,
    HW_STATUS_PENDING,
    HW_STATUS_RESTORE_PENDING,
    HW_STATUS_RESTORED,
    SOURCE_TYPE_MQTT_Z2M,
)
from custom_components.virtual_button_events.hardware_config import HardwareConfigManager
from custom_components.virtual_button_events.models import DeviceContext
from tests.conftest import FakeHardwareAdapter, make_persistence, make_profile_manager


def _zbminir2_device(sw: str = "1.1.0") -> DeviceContext:
    return DeviceContext(
        device_id="dev_zbminir2",
        name="Hallway Relay",
        identifiers=frozenset({("mqtt", "zigbee2mqtt_0xabc")}),
        integrations=frozenset({"mqtt"}),
        manufacturer="SONOFF",
        model="ZBMINIR2",
        model_id="ZBMINIR2",
        sw_version=sw,
    )


def _zb2gs_device(sw: str = "1.1.2") -> DeviceContext:
    return DeviceContext(
        device_id="dev_zb2gs",
        name="Kitchen Duo",
        identifiers=frozenset({("mqtt", "zigbee2mqtt_0xdef")}),
        integrations=frozenset({"mqtt"}),
        manufacturer="SONOFF",
        model="MINI-ZB2GS",
        model_id="MINI-ZB2GS",
        sw_version=sw,
    )


async def test_requires_explicit_confirmation_and_persists_snapshot_before_write() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_zbminir2")
    assert profile is not None
    detach_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_mode")

    persistence, store = await make_persistence()
    hw = HardwareConfigManager(persistence)
    adapter = FakeHardwareAdapter({"detach_relay_mode": False, "external_trigger_mode": "edge"})
    dev = _zbminir2_device()

    # Without explicit user confirmation: ZERO writes allowed!
    res_unconfirmed = await hw.async_apply_setting(
        dev, detach_spec, adapter, user_confirmed=False
    )
    assert res_unconfirmed.status == HW_STATUS_PENDING
    assert adapter.write_log == []

    # With explicit confirmation: snapshot persisted BEFORE write, readback verified!
    res_ok = await hw.async_apply_setting(dev, detach_spec, adapter, user_confirmed=True)
    assert res_ok.status == HW_STATUS_APPLIED
    assert res_ok.original_value is False
    assert res_ok.verified_value is True
    assert adapter.state["detach_relay_mode"] is True
    assert store.save_count >= 2  # pre-write snapshot + post-write verified state

    # Calling again when already set performs NO write.
    adapter.write_log.clear()
    res_noop = await hw.async_apply_setting(dev, detach_spec, adapter, user_confirmed=True)
    assert res_noop.status == HW_STATUS_ALREADY_SET
    assert adapter.write_log == []


async def test_post_write_verification_catches_zb2gs_revert_bug() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_mini_zb2gs")
    assert profile is not None
    ch1_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_outlet1")

    persistence, _ = await make_persistence()
    hw = HardwareConfigManager(persistence)
    # Simulate known v1.1.2 firmware bug where detach_relay_outlet1 snaps back to DISABLE!
    adapter = FakeHardwareAdapter(
        {
            "detach_relay_mode": {
                "detach_relay_outlet1": "DISABLE",
                "detach_relay_outlet2": "DISABLE",
            }
        },
        revert_paths={"detach_relay_mode.detach_relay_outlet1": "DISABLE"},
    )
    dev = _zb2gs_device("1.1.2")

    res = await hw.async_apply_setting(dev, ch1_spec, adapter, user_confirmed=True)
    assert res.status == HW_STATUS_FAILED
    assert res.verified_value == "DISABLE"
    assert res.error and "Verification mismatch" in res.error
    # Original snapshot is preserved for safety.
    snap = persistence.get_snapshot(dev.device_id, ch1_spec.id)
    assert snap is not None and snap.original_value == "DISABLE"


async def test_independent_channel_configuration_and_restoration() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_mini_zb2gs")
    assert profile is not None
    ch1_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_outlet1")
    ch2_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_outlet2")

    persistence, _ = await make_persistence()
    hw = HardwareConfigManager(persistence)
    adapter = FakeHardwareAdapter(
        {
            "detach_relay_mode": {
                "detach_relay_outlet1": "DISABLE",
                "detach_relay_outlet2": "ENABLE",  # already enabled on ch2!
            }
        }
    )
    dev = _zb2gs_device("1.1.2")

    r1 = await hw.async_apply_setting(dev, ch1_spec, adapter, user_confirmed=True)
    r2 = await hw.async_apply_setting(dev, ch2_spec, adapter, user_confirmed=True)
    assert r1.status == HW_STATUS_APPLIED
    assert r2.status == HW_STATUS_ALREADY_SET
    assert adapter.state["detach_relay_mode"] == {
        "detach_relay_outlet1": "ENABLE",
        "detach_relay_outlet2": "ENABLE",
    }

    # On removal: ONLY channel 1 (which we modified) is restored to DISABLE;
    # channel 2 stays ENABLE!
    restores = await hw.async_restore_device(dev.device_id, {SOURCE_TYPE_MQTT_Z2M: adapter})
    assert len(restores) == 1
    assert restores[0].setting_id == "detach_relay_outlet1"
    assert restores[0].status == HW_STATUS_RESTORED
    assert adapter.state["detach_relay_mode"] == {
        "detach_relay_outlet1": "DISABLE",
        "detach_relay_outlet2": "ENABLE",
    }


async def test_conflict_detection_never_overwrites_manual_user_change() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_zbminir2")
    assert profile is not None
    trig_spec = next(s for s in profile.hardware_settings if s.id == "external_trigger_mode")

    persistence, _ = await make_persistence()
    hw = HardwareConfigManager(persistence)
    adapter = FakeHardwareAdapter({"external_trigger_mode": "edge"})
    dev = _zbminir2_device()

    # Integration changes edge -> pulse
    res = await hw.async_apply_setting(dev, trig_spec, adapter, user_confirmed=True)
    assert res.status == HW_STATUS_APPLIED

    # User manually changes setting afterwards to following(on)
    adapter.state["external_trigger_mode"] = "following(on)"

    # On removal, conflict MUST be detected and user's value MUST NOT be overwritten!
    restores = await hw.async_restore_device(dev.device_id, {SOURCE_TYPE_MQTT_Z2M: adapter})
    assert len(restores) == 1
    assert restores[0].status == HW_STATUS_CONFLICT
    assert restores[0].conflict_observed_value == "following(on)"
    assert adapter.state["external_trigger_mode"] == "following(on)"
    assert len(persistence.list_pending_restorations()) == 1


async def test_pending_restoration_survives_restart_and_retries() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_zbminir2")
    assert profile is not None
    detach_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_mode")

    persistence, store = await make_persistence()
    hw = HardwareConfigManager(persistence)
    adapter = FakeHardwareAdapter({"detach_relay_mode": False})
    dev = _zbminir2_device()

    applied = await hw.async_apply_setting(dev, detach_spec, adapter, user_confirmed=True)
    assert applied.status == HW_STATUS_APPLIED

    # Device goes offline during removal -> queued persistently
    adapter.fail_read = True
    restores = await hw.async_restore_device(dev.device_id, {SOURCE_TYPE_MQTT_Z2M: adapter})
    assert restores[0].status == HW_STATUS_RESTORE_PENDING
    assert len(persistence.list_pending_restorations()) == 1

    # Simulate HA restart by constructing brand-new PersistenceManager over same store!
    persistence2, _ = await make_persistence(store.data)
    hw2 = HardwareConfigManager(persistence2)
    assert len(persistence2.list_pending_restorations()) == 1

    # Device comes back online -> retry succeeds and clears queue!
    adapter.fail_read = False
    retried = await hw2.async_retry_pending_restorations(
        {dev.device_id: {SOURCE_TYPE_MQTT_Z2M: adapter}}
    )
    assert len(retried) == 1
    assert retried[0].status == HW_STATUS_RESTORED
    assert adapter.state["detach_relay_mode"] is False
    assert persistence2.list_pending_restorations() == []


async def test_keep_settings_on_remove_skips_restore() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_zbminir2")
    assert profile is not None
    detach_spec = next(s for s in profile.hardware_settings if s.id == "detach_relay_mode")

    persistence, _ = await make_persistence()
    hw = HardwareConfigManager(persistence)
    adapter = FakeHardwareAdapter({"detach_relay_mode": False})
    dev = _zbminir2_device()

    await hw.async_apply_setting(dev, detach_spec, adapter, user_confirmed=True)
    restores = await hw.async_restore_device(
        dev.device_id, {SOURCE_TYPE_MQTT_Z2M: adapter}, keep_settings=True
    )
    assert restores[0].status == HW_STATUS_KEPT
    assert adapter.state["detach_relay_mode"] is True
    assert persistence.get_device_snapshots(dev.device_id) == {}
