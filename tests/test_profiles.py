"""Tests for declarative profile loading, validation, matching, and manual creation."""

from __future__ import annotations

from custom_components.ha_event_bridge.const import (
    HANDLER_ACTION_MAPPER,
    HANDLER_DIRECTIONAL_HOLD,
    SOURCE_TYPE_HA_STATE,
    SOURCE_TYPE_MQTT_Z2M,
)
from custom_components.ha_event_bridge.models import DeviceContext
from custom_components.ha_event_bridge.profile_manager import (
    ProfileValidationError,
    build_manual_profile_dict,
    parse_profile_dict,
)
from tests.conftest import make_profile_manager


def _raise_check(exc_type: type[Exception], fn) -> None:
    try:
        fn()
    except exc_type:
        return
    raise AssertionError(f"Expected {exc_type.__name__} to be raised.")


def test_builtin_yaml_profiles_load_and_validate() -> None:
    mgr = make_profile_manager()
    profiles = {p.id: p for p in mgr.list_profiles()}
    assert set(profiles) == {
        "sonoff_mini_zbdim",
        "sonoff_zbminir2",
        "sonoff_mini_zb2gs",
        "ikea_e1743",
        "ikea_e2002",
        "enocean_ptm_215z",
    }

    # MINI-ZBDIM must NOT claim following(on/off) or detach_relay_mode.
    zbdim = profiles["sonoff_mini_zbdim"]
    assert len(zbdim.inputs) == 1
    assert zbdim.inputs[0].event_types == ("single_press",)
    ext_cfg = next(s for s in zbdim.hardware_settings if s.id == "external_trigger_mode")
    assert "following(on)" not in ext_cfg.allowed_values
    assert "following(off)" not in ext_cfg.allowed_values
    assert "double pulse" in ext_cfg.allowed_values
    assert "triple pulse" in ext_cfg.allowed_values
    assert all("detach" not in s.setting_path for s in zbdim.hardware_settings)
    state_action_cfg = next(s for s in zbdim.hardware_settings if s.id == "z2m_state_action_option")
    assert state_action_cfg.writable_via_adapter is False

    # ZBMINIR2 exposes 1 physical input (all actions share S1/S2).
    zbminir2 = profiles["sonoff_zbminir2"]
    assert len(zbminir2.inputs) == 1
    assert "press_start" not in zbminir2.inputs[0].event_types
    assert "press_end" not in zbminir2.inputs[0].event_types
    assert "long_press_end" not in zbminir2.inputs[0].event_types

    # MINI-ZB2GS exposes 2 independent channels and independent detach settings.
    zb2gs = profiles["sonoff_mini_zb2gs"]
    assert [i.id for i in zb2gs.inputs] == ["channel_1", "channel_2"]
    hw_paths = {s.setting_path for s in zb2gs.hardware_settings}
    assert "detach_relay_mode.detach_relay_outlet1" in hw_paths
    assert "detach_relay_mode.detach_relay_outlet2" in hw_paths
    assert "external_trigger_mode_l1" in hw_paths
    assert "external_trigger_mode_l2" in hw_paths

    # IKEA E1743 exposes 2 independent buttons sharing directional_hold handler.
    e1743 = profiles["ikea_e1743"]
    assert [i.id for i in e1743.inputs] == ["button_on", "button_off"]
    assert e1743.hardware_settings == ()

    # IKEA E2002 exposes on/off (shared directional_hold) + 2 arrow action mappers.
    e2002 = profiles["ikea_e2002"]
    assert [i.id for i in e2002.inputs] == ["button_on", "button_off", "arrow_left", "arrow_right"]
    assert e2002.hardware_settings == ()
    by_id = {i.id: i for i in e2002.inputs}
    assert by_id["button_on"].handler.handler_type == HANDLER_DIRECTIONAL_HOLD
    assert by_id["button_off"].handler.handler_type == HANDLER_DIRECTIONAL_HOLD
    assert by_id["arrow_left"].handler.handler_type == HANDLER_ACTION_MAPPER
    assert by_id["arrow_right"].handler.handler_type == HANDLER_ACTION_MAPPER
    # Arrow mappers must not dedup so a double press emits both identical frames.
    assert by_id["arrow_left"].handler.params["dedup_window_ms"] == 0
    assert by_id["arrow_right"].handler.params["dedup_window_ms"] == 0
    # Arrow double press cannot be distinguished; no multi_press declared.
    assert "multi_press" not in by_id["arrow_left"].event_types
    assert "multi_press" not in by_id["button_on"].event_types

    # PTM 215Z exposes 6 logical buttons: hardware press/release frames plus
    # software-synthesized long-press events (the hardware sends no hold frame).
    ptm = profiles["enocean_ptm_215z"]
    assert [i.id for i in ptm.inputs] == [
        "top_left",
        "top_right",
        "top_left_right",
        "bottom_left",
        "bottom_right",
        "bottom_left_right",
    ]
    assert ptm.hardware_settings == ()
    for inp in ptm.inputs:
        assert inp.event_types == (
            "press_start",
            "press_end",
            "long_press_start",
            "long_press_end",
        )
        assert inp.handler.handler_type == HANDLER_ACTION_MAPPER
        # Every documented frame is unique; no dedup window may suppress presses.
        assert inp.handler.params["dedup_window_ms"] == 0
        # Long-press is synthesized from press/release timing at a 1s threshold.
        assert inp.handler.params["long_press_threshold_ms"] == 1000
        # A lost release frame is closed by the watchdog within 5s of start.
        assert inp.handler.params["long_press_max_hold_ms"] == 5000
        assert inp.software_inferred_events == ("long_press_start", "long_press_end")
    ptm_by_id = {i.id: i for i in ptm.inputs}
    assert [m.raw_value for m in ptm_by_id["top_left"].mappings] == ["press_1", "release_1"]
    assert [m.event_type for m in ptm_by_id["top_left"].mappings] == ["press_start", "press_end"]
    assert [m.raw_value for m in ptm_by_id["top_left_right"].mappings] == [
        "press_1_and_3",
        "release_1_and_3",
    ]
    assert [m.raw_value for m in ptm_by_id["bottom_left_right"].mappings] == [
        "press_2_and_4",
        "release_2_and_4",
    ]
    # press_energy_bar is documented but intentionally not mapped.
    all_raw = {m.raw_value for i in ptm.inputs for m in i.mappings}
    assert "press_energy_bar" not in all_raw


def test_device_matching_all_models() -> None:
    mgr = make_profile_manager()

    cases = [
        (
            DeviceContext(
                device_id="d1",
                name="Hall Dimmer",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x1")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="SONOFF",
                model="Zigbee smart dimmer switch",
                model_id="MINI-ZBDIM",
                sw_version="1.0.7",
            ),
            "sonoff_mini_zbdim",
        ),
        (
            DeviceContext(
                device_id="d2",
                name="Kitchen Relay",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x2")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="SONOFF",
                model="Zigbee smart switch",
                model_id="ZBMINIR2",
                sw_version="1.1.0",
            ),
            "sonoff_zbminir2",
        ),
        (
            DeviceContext(
                device_id="d3",
                name="Living Duo",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x3")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="SONOFF",
                model="Zigbee dual-channel smart switch",
                model_id="MINI-ZB2GS",
                sw_version="1.1.2",
            ),
            "sonoff_mini_zb2gs",
        ),
        (
            DeviceContext(
                device_id="d4",
                name="Desk Switch",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x4")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="IKEA",
                model="TRADFRI on/off switch",
                model_id="E1743",
                sw_version="2.3.079",
            ),
            "ikea_e1743",
        ),
        (
            DeviceContext(
                device_id="d6",
                name="Living Remote",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x6")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="IKEA of Sweden",
                model="STYRBAR remote control",
                model_id="E2002",
                sw_version="2.4.17",
            ),
            "ikea_e2002",
        ),
        (
            DeviceContext(
                device_id="d7",
                name="Wall Pushbutton",
                identifiers=frozenset({("mqtt", "zigbee2mqtt_0x7")}),
                integrations=frozenset({"mqtt"}),
                manufacturer="EnOcean",
                model="Pushbutton transmitter module",
                model_id="PTM 215Z",
                sw_version=None,
            ),
            "enocean_ptm_215z",
        ),
    ]

    for dev, expected_id in cases:
        matches = mgr.match_device(dev)
        assert matches, f"Expected match for {dev.model_id}"
        assert matches[0].id == expected_id, f"Got {matches[0].id}, expected {expected_id}"

    # Unverified variant MINI-ZB2GS-L must NOT be auto-matched as MINI-ZB2GS.
    unverified_l = DeviceContext(
        device_id="d5",
        name="No Neutral Duo",
        identifiers=frozenset({("mqtt", "zigbee2mqtt_0x5")}),
        integrations=frozenset({"mqtt"}),
        manufacturer="SONOFF",
        model="Zigbee dual-channel smart switch (no neutral)",
        model_id="MINI-ZB2GS-L",
        sw_version="1.0.0",
    )
    # Only exact model_id / exact model match should succeed (MINI-ZB2GS-L must not match).
    # is caught here if we verify! Let's assert carefully.
    matched_ids = [p.id for p in mgr.match_device(unverified_l)]
    assert matched_ids == [], f"MINI-ZB2GS-L should not auto-match MINI-ZB2GS, got {matched_ids}"


def test_firmware_constraints_narrow_effective_event_types() -> None:
    mgr = make_profile_manager()
    zb2gs = mgr.get_profile("sonoff_mini_zb2gs")
    assert zb2gs is not None
    ch1 = zb2gs.get_input("channel_1")
    assert ch1 is not None

    # Firmware below 1.1.2 supports only single_press (toggle_l1).
    assert mgr.effective_event_types(ch1, "1.0.7") == ["single_press"]
    # Firmware 1.1.2+ supports all three declared types.
    assert mgr.effective_event_types(ch1, "1.1.2") == [
        "single_press",
        "multi_press",
        "long_press_start",
    ]
    # Unknown firmware keeps declared types (documented as requiring validation).
    assert mgr.effective_event_types(ch1, None) == [
        "single_press",
        "multi_press",
        "long_press_start",
    ]


def test_reject_invalid_and_deprecated_event_types_in_profiles() -> None:
    # Deprecated event type `multi_press_end` must be rejected.
    _raise_check(
        ValueError,
        lambda: parse_profile_dict(
            {
                "id": "bad_deprecated",
                "version": "1.0.0",
                "name": "Bad",
                "sources": [{"id": "s1", "type": SOURCE_TYPE_MQTT_Z2M}],
                "inputs": [
                    {
                        "id": "b1",
                        "name": "B1",
                        "source_ids": ["s1"],
                        "event_types": ["multi_press_end"],
                        "handler": {"type": HANDLER_ACTION_MAPPER},
                    }
                ],
            }
        ),
    )

    # `multi_press` without integer `press_count >= 2` must be rejected.
    _raise_check(
        ValueError,
        lambda: parse_profile_dict(
            {
                "id": "bad_multipress",
                "version": "1.0.0",
                "name": "Bad",
                "sources": [{"id": "s1", "type": SOURCE_TYPE_MQTT_Z2M}],
                "inputs": [
                    {
                        "id": "b1",
                        "name": "B1",
                        "source_ids": ["s1"],
                        "event_types": ["multi_press"],
                        "handler": {"type": HANDLER_ACTION_MAPPER},
                        "mappings": [{"raw_value": "dbl", "event_type": "multi_press"}],
                    }
                ],
            }
        ),
    )

    # Hardware setting desired_value outside allowed_values must fail.
    _raise_check(
        ProfileValidationError,
        lambda: parse_profile_dict(
            {
                "id": "bad_hw",
                "version": "1.0.0",
                "name": "Bad",
                "sources": [{"id": "s1", "type": SOURCE_TYPE_MQTT_Z2M}],
                "inputs": [
                    {
                        "id": "b1",
                        "name": "B1",
                        "source_ids": ["s1"],
                        "event_types": ["single_press"],
                        "handler": {"type": HANDLER_ACTION_MAPPER},
                    }
                ],
                "hardware_settings": [
                    {
                        "id": "mode",
                        "setting_path": "external_trigger_mode",
                        "desired_value": "following(on)",
                        "allowed_values": ["edge", "pulse"],
                        "priority": "optional",
                        "source_type": SOURCE_TYPE_MQTT_Z2M,
                        "description": "Invalid desired value",
                    }
                ],
            }
        ),
    )


def test_manual_profile_builder_non_mqtt_source() -> None:
    raw = build_manual_profile_dict(
        profile_id="manual_custom_btn",
        name="Custom Wall Button",
        source_type=SOURCE_TYPE_HA_STATE,
        input_id="wall_button",
        input_name="Wall Button",
        entity_id="sensor.custom_button_action",
        mappings=[
            {"raw_value": "tap", "event_type": "single_press", "attributes": {}},
            {"raw_value": "dbl", "event_type": "multi_press", "attributes": {"press_count": 2}},
        ],
        event_types=["single_press", "multi_press"],
    )
    prof = parse_profile_dict(raw, is_manual=True)
    assert prof.is_manual is True
    assert prof.sources[0].source_type == SOURCE_TYPE_HA_STATE
    assert prof.sources[0].entity_id == "sensor.custom_button_action"
    assert len(prof.inputs[0].mappings) == 2
