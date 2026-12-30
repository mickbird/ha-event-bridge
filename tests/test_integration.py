"""End-to-end integration tests with documented MQTT payload fixtures."""

from __future__ import annotations

from custom_components.ha_event_bridge.const import DOMAIN
from custom_components.ha_event_bridge.device_manager import (
    build_device_context,
    build_existing_device_info,
    discover_candidate_devices,
    remove_own_entities_for_device,
)
from custom_components.ha_event_bridge.event_publisher import EventPublisher
from custom_components.ha_event_bridge.handlers import HandlerManager
from custom_components.ha_event_bridge.models import DeviceContext
from custom_components.ha_event_bridge.sources.mqtt_z2m import MqttZ2mSourceAdapter
from tests.conftest import (
    FakeConfigEntry,
    FakeDeviceEntry,
    FakeEntityEntry,
    FakeHass,
    FakeMqttBroker,
    install_ha_registry_stubs,
    load_fixture,
    make_profile_manager,
)


async def _replay_fixture(
    profile_id: str,
    fixture_name: str,
    sequence: list[str],
    sw_version: str | None,
) -> dict[str, list[tuple[str, dict]]]:
    mgr = make_profile_manager()
    profile = mgr.get_profile(profile_id)
    assert profile is not None
    dev = DeviceContext(
        device_id=f"id_{profile_id}",
        name="fixture_device",
        identifiers=frozenset({("mqtt", f"zigbee2mqtt_{profile_id}")}),
        integrations=frozenset({"mqtt"}),
        sw_version=sw_version,
    )
    pub = EventPublisher(dev.device_id)
    results: dict[str, list[tuple[str, dict]]] = {}
    for inp in profile.inputs:
        eff_types = mgr.effective_event_types(inp, sw_version)
        pub.register_input(inp.id, eff_types)
        results[inp.id] = []
        pub.subscribe(inp.id, lambda et, a, iid=inp.id: results[iid].append((et, a)))

    hm = HandlerManager(dev, profile, pub)
    broker = FakeMqttBroker()
    adapter = MqttZ2mSourceAdapter(
        FakeHass(),
        profile.sources[0],
        "zigbee2mqtt/fixture_device",
        subscribe_fn=broker.async_subscribe,
    )
    await adapter.async_start(hm.handle_signal)

    fixture = load_fixture(fixture_name)
    for key in sequence:
        broker.emit("zigbee2mqtt/fixture_device", fixture["payloads"][key])

    await adapter.async_stop()
    hm.cleanup()
    pub.clear()
    return results


async def test_fixture_replay_sonoff_mini_zbdim() -> None:
    res = await _replay_fixture(
        "sonoff_mini_zbdim",
        "sonoff_mini_zbdim_mqtt.json",
        ["state_only_no_action", "state_action_on", "empty_action_clear", "state_action_off"],
        "1.0.7",
    )
    assert [e for e, _ in res["switch_input"]] == ["single_press", "single_press"]
    assert res["switch_input"][0][1]["software_inferred"] is True
    assert res["switch_input"][0][1]["source_distinguishes_physical"] is False


async def test_fixture_replay_sonoff_zbminir2() -> None:
    res = await _replay_fixture(
        "sonoff_zbminir2",
        "sonoff_zbminir2_mqtt.json",
        [
            "toggle",
            "double_click",
            "long_press",
            "switch_on",
            "switch_off",
            "unknown_action",
            "empty_action_clear",
        ],
        "1.1.0",
    )
    assert [e for e, _ in res["channel_1"]] == [
        "single_press",
        "multi_press",
        "long_press_start",
        "single_press",
        "single_press",
    ]
    assert res["channel_1"][1][1]["press_count"] == 2


async def test_fixture_replay_sonoff_mini_zb2gs_two_independent_entities() -> None:
    res = await _replay_fixture(
        "sonoff_mini_zb2gs",
        "sonoff_mini_zb2gs_mqtt.json",
        ["toggle_l1", "double_click_l2", "long_press_l1", "switch_on_l2", "switch_off_l1"],
        "1.1.2",
    )
    assert [e for e, _ in res["channel_1"]] == ["single_press", "long_press_start", "single_press"]
    assert [e for e, _ in res["channel_2"]] == ["multi_press", "single_press"]


async def test_fixture_replay_ikea_e1743() -> None:
    res = await _replay_fixture(
        "ikea_e1743",
        "ikea_e1743_mqtt.json",
        [
            "battery_only",
            "on",
            "brightness_move_up",
            "brightness_stop",
            "off",
            "brightness_move_down",
            "brightness_stop",
            "empty_action_clear",
        ],
        "2.3.079",
    )
    assert [e for e, _ in res["button_on"]] == [
        "single_press",
        "long_press_start",
        "long_press_end",
    ]
    assert [e for e, _ in res["button_off"]] == [
        "single_press",
        "long_press_start",
        "long_press_end",
    ]


async def test_fixture_replay_ikea_e2002() -> None:
    res = await _replay_fixture(
        "ikea_e2002",
        "ikea_e2002_mqtt.json",
        [
            "battery_only",
            "on",
            "brightness_move_up",
            "brightness_stop",
            "off",
            "brightness_move_down",
            "brightness_stop",
            "arrow_left_click",
            "arrow_left_click",
            "arrow_right_hold",
            "arrow_right_release",
            "empty_action_clear",
        ],
        "2.4.17",
    )
    assert [e for e, _ in res["button_on"]] == [
        "single_press",
        "long_press_start",
        "long_press_end",
    ]
    assert [e for e, _ in res["button_off"]] == [
        "single_press",
        "long_press_start",
        "long_press_end",
    ]
    # Two identical click frames of a double press are both reported.
    assert [e for e, _ in res["arrow_left"]] == ["single_press", "single_press"]
    assert [e for e, _ in res["arrow_right"]] == ["long_press_start", "long_press_end"]


def test_device_registry_association_and_selective_entity_removal() -> None:
    dev_entry = FakeDeviceEntry(
        id="phys_123",
        name="Living Room Duo",
        identifiers={("mqtt", "zigbee2mqtt_0x00158d0001")},
        manufacturer="SONOFF",
        model="Zigbee dual-channel smart switch",
        model_id="MINI-ZB2GS",
        sw_version="1.1.2",
        config_entries={"mqtt_entry_1"},
    )
    native_sw1 = FakeEntityEntry("switch.living_duo_l1", "mqtt", "mqtt_entry_1", "phys_123")
    native_sw2 = FakeEntityEntry("switch.living_duo_l2", "mqtt", "mqtt_entry_1", "phys_123")
    virtual_ev1 = FakeEntityEntry("event.living_duo_channel_1", DOMAIN, "vbe_entry_1", "phys_123")
    virtual_ev2 = FakeEntityEntry("event.living_duo_channel_2", DOMAIN, "vbe_entry_1", "phys_123")
    unrelated = FakeEntityEntry("sensor.other", "mqtt", "mqtt_entry_1", "other_dev")

    hass = FakeHass(
        devices=[dev_entry],
        entities=[native_sw1, native_sw2, virtual_ev1, virtual_ev2, unrelated],
        config_entries=[
            FakeConfigEntry("mqtt_entry_1", "mqtt"),
            FakeConfigEntry("vbe_entry_1", DOMAIN),
        ],
    )
    install_ha_registry_stubs(hass)

    candidates = discover_candidate_devices(hass)
    assert len(candidates) == 1
    ctx = build_device_context(hass, "phys_123")
    assert ctx is not None
    assert "mqtt" in ctx.integrations

    # DeviceInfo uses ONLY existing native identifiers - never creates duplicates.
    info = build_existing_device_info(ctx)
    assert info == {"identifiers": {("mqtt", "zigbee2mqtt_0x00158d0001")}}

    removed = remove_own_entities_for_device(hass, "vbe_entry_1", "phys_123")
    assert removed == 2
    remaining = set(hass.entity_registry.entities)
    assert remaining == {"switch.living_duo_l1", "switch.living_duo_l2", "sensor.other"}
    assert "phys_123" in hass.device_registry.devices
