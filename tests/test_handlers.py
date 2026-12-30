"""Tests for reusable event handlers and EventPublisher validation."""

from __future__ import annotations

from custom_components.ha_event_bridge.event_publisher import EventPublisher
from custom_components.ha_event_bridge.handlers import HandlerManager
from custom_components.ha_event_bridge.models import DeviceContext, EmittedEvent, RawSignal
from tests.conftest import make_profile_manager


def _make_dev(device_id: str, model_id: str, manufacturer: str, sw: str | None) -> DeviceContext:
    return DeviceContext(
        device_id=device_id,
        name="Test Device",
        identifiers=frozenset({("mqtt", f"zigbee2mqtt_{device_id}")}),
        integrations=frozenset({"mqtt"}),
        manufacturer=manufacturer,
        model=model_id,
        model_id=model_id,
        sw_version=sw,
    )


def test_action_mapper_dedup_and_firmware_gating() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_mini_zb2gs")
    assert profile is not None

    # Firmware 1.0.7: double_click_l1 & long_press_l1 MUST NOT fire.
    old_dev = _make_dev("duo_old", "MINI-ZB2GS", "SONOFF", "1.0.7")
    pub_old = EventPublisher(old_dev.device_id)
    for inp in profile.inputs:
        pub_old.register_input(inp.id, mgr.effective_event_types(inp, old_dev.sw_version))
    received_old: list[tuple[str, str, dict]] = []
    pub_old.subscribe("channel_1", lambda et, a: received_old.append(("channel_1", et, a)))
    pub_old.subscribe("channel_2", lambda et, a: received_old.append(("channel_2", et, a)))

    hm_old = HandlerManager(old_dev, profile, pub_old)
    hm_old.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "toggle_l1", 1.0))
    hm_old.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "double_click_l1", 2.0))
    hm_old.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "long_press_l2", 3.0))
    assert len(received_old) == 1
    assert received_old[0][0] == "channel_1"
    assert received_old[0][1] == "single_press"

    # Firmware 1.1.2: independent channels + dedup within 80ms window.
    new_dev = _make_dev("duo_new", "MINI-ZB2GS", "SONOFF", "1.1.2")
    pub_new = EventPublisher(new_dev.device_id)
    for inp in profile.inputs:
        pub_new.register_input(inp.id, mgr.effective_event_types(inp, new_dev.sw_version))
    ch1_events: list[tuple[str, dict]] = []
    ch2_events: list[tuple[str, dict]] = []
    pub_new.subscribe("channel_1", lambda et, a: ch1_events.append((et, a)))
    pub_new.subscribe("channel_2", lambda et, a: ch2_events.append((et, a)))

    hm_new = HandlerManager(new_dev, profile, pub_new)
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "toggle_l1", 10.00))
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "toggle_l1", 10.04))  # duplicate
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "double_click_l1", 10.50))
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "long_press_l2", 11.00))
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "unknown_signal", 11.50))
    hm_new.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", None, 12.00))

    assert [e[0] for e in ch1_events] == ["single_press", "multi_press"]
    assert ch1_events[1][1]["press_count"] == 2
    assert [e[0] for e in ch2_events] == ["long_press_start"]


def test_directional_hold_handler_full_state_machine() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("ikea_e1743")
    assert profile is not None

    dev = _make_dev("e1743_1", "E1743", "IKEA", "2.3.079")
    pub = EventPublisher(dev.device_id)
    for inp in profile.inputs:
        pub.register_input(inp.id, inp.event_types)

    events: list[tuple[str, str, dict]] = []
    pub.subscribe("button_on", lambda et, a: events.append(("button_on", et, a)))
    pub.subscribe("button_off", lambda et, a: events.append(("button_off", et, a)))

    hm = HandlerManager(dev, profile, pub)
    # Single clicks map to correct independent button
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "on", 1.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "off", 2.0))
    # Duplicate move_up ignored while already active
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 3.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 3.2))
    # Stop attributes release to button_on and clears state
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 4.5))
    # Stop without preceding move MUST be ignored (no fabricated event!)
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 5.0))
    # Direction change without stop clears stale 'down' and starts 'up' without fake release
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_down", 6.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 6.5))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 7.0))

    assert [(b, e) for b, e, _ in events] == [
        ("button_on", "single_press"),
        ("button_off", "single_press"),
        ("button_on", "long_press_start"),
        ("button_on", "long_press_end"),
        ("button_off", "long_press_start"),
        ("button_on", "long_press_start"),
        ("button_on", "long_press_end"),
    ]
    assert events[3][2]["hold_duration_ms"] == 1500
    assert events[3][2]["software_inferred"] is True

    # Disconnect during active hold clears stale state safely (no release emitted)
    count_before = len(events)
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_down", 10.0))
    hm.on_availability_change(False)
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 11.0))
    assert len(events) == count_before + 1  # only the start event

    # Stale timeout (> 60s) clears active state before stop
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 20.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 95.0))
    assert len(events) == count_before + 2  # only the start event

    # Cleanup resets handler cleanly (simulates reload)
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 100.0))
    hm.cleanup()
    assert hm.handlers == {}


def test_ikea_e2002_shared_hold_and_arrow_mappings() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("ikea_e2002")
    assert profile is not None

    dev = _make_dev("e2002_1", "E2002", "IKEA", "2.4.17")
    pub = EventPublisher(dev.device_id)
    for inp in profile.inputs:
        pub.register_input(inp.id, inp.event_types)

    events: list[tuple[str, str, dict]] = []
    for iid in ("button_on", "button_off", "arrow_left", "arrow_right"):
        pub.subscribe(iid, lambda et, a, input_id=iid: events.append((input_id, et, a)))

    hm = HandlerManager(dev, profile, pub)
    # ON/OFF single presses and holds share the directional_hold group.
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "on", 1.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 2.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 3.5))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "off", 4.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_down", 5.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 6.0))
    # Arrow double press sends two identical click frames; both must pass (dedup 0).
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "arrow_left_click", 7.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "arrow_left_click", 7.001))
    # Arrow hold/release are hardware-reported, never software-inferred.
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "arrow_right_hold", 8.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "arrow_right_release", 9.0))
    # Unmapped signals on one handler group must not leak into other inputs.
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_move_up", 10.0))
    hm.handle_signal(RawSignal("z2m_json_action", "mqtt_z2m", "brightness_stop", 11.0))

    assert [(b, e) for b, e, _ in events] == [
        ("button_on", "single_press"),
        ("button_on", "long_press_start"),
        ("button_on", "long_press_end"),
        ("button_off", "single_press"),
        ("button_off", "long_press_start"),
        ("button_off", "long_press_end"),
        ("arrow_left", "single_press"),
        ("arrow_left", "single_press"),
        ("arrow_right", "long_press_start"),
        ("arrow_right", "long_press_end"),
        ("button_on", "long_press_start"),
        ("button_on", "long_press_end"),
    ]
    assert events[2][2]["hold_duration_ms"] == 1500
    assert events[2][2]["software_inferred"] is True
    # Hardware-reported arrow release carries no software_inferred attribute.
    assert "software_inferred" not in events[9][2]


def test_event_publisher_rejects_invalid_and_deprecated_events() -> None:
    pub = EventPublisher("dev_1")
    pub.register_input("btn", ("single_press", "multi_press"))
    seen: list[tuple[str, dict]] = []
    unsub = pub.subscribe("btn", lambda et, a: seen.append((et, a)))

    assert pub.publish(EmittedEvent("btn", "single_press")) is True
    assert pub.publish(EmittedEvent("btn", "long_press_start")) is False  # not declared
    assert pub.publish(EmittedEvent("btn", "multi_press_end")) is False  # deprecated
    assert pub.publish(EmittedEvent("btn", "multi_press", {})) is False  # missing press_count
    assert pub.publish(EmittedEvent("btn", "multi_press", {"multi_press_count": 2})) is False
    assert pub.publish(EmittedEvent("btn", "multi_press", {"press_count": 2})) is True
    assert pub.publish(EmittedEvent("unknown_input", "single_press")) is False

    assert len(seen) == 2
    assert pub.get_published_count("btn") == 2

    unsub()
    assert pub.publish(EmittedEvent("btn", "single_press")) is True
    assert len(seen) == 2
