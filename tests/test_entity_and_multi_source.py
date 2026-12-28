"""Tests for VirtualButtonEventEntity, multi-source devices, and reload idempotency."""

from __future__ import annotations

from custom_components.virtual_button_events.const import (
    HANDLER_ACTION_MAPPER,
    SOURCE_TYPE_HA_EVENT,
    SOURCE_TYPE_MQTT_Z2M,
)
from custom_components.virtual_button_events.device_manager import DeviceManager
from custom_components.virtual_button_events.event import VirtualButtonEventEntity
from custom_components.virtual_button_events.event_publisher import EventPublisher
from custom_components.virtual_button_events.handlers import HandlerManager
from custom_components.virtual_button_events.models import DeviceContext, EmittedEvent
from custom_components.virtual_button_events.profile_manager import parse_profile_dict
from custom_components.virtual_button_events.sources import DataSourceManager
from tests.conftest import FakeHass, make_profile_manager


async def test_virtual_button_event_entity_lifecycle_and_device_link() -> None:
    mgr = make_profile_manager()
    profile = mgr.get_profile("sonoff_mini_zb2gs")
    assert profile is not None

    dev = DeviceContext(
        device_id="phys_duo_1",
        name="Bedroom Duo",
        identifiers=frozenset({("mqtt", "zigbee2mqtt_0x123456")}),
        integrations=frozenset({"mqtt"}),
        manufacturer="SONOFF",
        model="MINI-ZB2GS",
        model_id="MINI-ZB2GS",
        sw_version="1.1.2",
    )
    pub = EventPublisher(dev.device_id)
    dev_mgr = DeviceManager(dev)

    entities: list[VirtualButtonEventEntity] = []
    for inp in profile.inputs:
        eff_types = mgr.effective_event_types(inp, dev.sw_version)
        pub.register_input(inp.id, eff_types)
        ent = VirtualButtonEventEntity(
            config_entry_id="entry_1",
            device=dev,
            profile_id=profile.id,
            input_spec=inp,
            event_types=eff_types,
            subscribe_event=pub.subscribe,
            subscribe_availability=dev_mgr.subscribe_availability,
        )
        ent.entity_id = f"event.bedroom_duo_{inp.id}"
        await ent.async_added_to_hass()
        entities.append(ent)

    # Both entities target the SAME existing physical device via native identifiers only.
    assert entities[0]._attr_device_info == {"identifiers": {("mqtt", "zigbee2mqtt_0x123456")}}
    assert entities[1]._attr_device_info == {"identifiers": {("mqtt", "zigbee2mqtt_0x123456")}}
    assert entities[0]._attr_unique_id != entities[1]._attr_unique_id
    assert entities[0]._attr_device_class == "button"

    # Publishing to channel_1 triggers ONLY entity 0.
    pub.publish(EmittedEvent("channel_1", "single_press", {"raw_signal": "toggle_l1"}))
    assert entities[0]._triggered == [("single_press", {"raw_signal": "toggle_l1"})]
    assert entities[0]._state_writes == 1
    assert getattr(entities[1], "_triggered", []) == []

    # Availability mirrors to both entities.
    dev_mgr.set_available(False)
    assert entities[0]._attr_available is False
    assert entities[1]._attr_available is False
    assert entities[0]._state_writes == 2

    # Teardown unsubscribes listeners cleanly so reload produces zero duplicates.
    for ent in entities:
        await ent.async_will_remove_from_hass()
    pub.publish(EmittedEvent("channel_1", "single_press"))
    assert len(entities[0]._triggered) == 1


async def test_multi_source_single_device_and_reload_cleanup() -> None:
    profile = parse_profile_dict(
        {
            "id": "multi_src_demo",
            "version": "1.0.0",
            "name": "Multi Source Demo",
            "sources": [
                {"id": "src_mqtt", "type": SOURCE_TYPE_MQTT_Z2M, "json_key": "action"},
                {
                    "id": "src_bus",
                    "type": SOURCE_TYPE_HA_EVENT,
                    "event_type": "custom_button_event",
                    "json_key": "action",
                },
            ],
            "inputs": [
                {
                    "id": "btn_1",
                    "name": "Button 1",
                    "source_ids": ["src_mqtt", "src_bus"],
                    "event_types": ["single_press"],
                    "handler": {"type": HANDLER_ACTION_MAPPER},
                    "mappings": [
                        {"raw_value": "press", "event_type": "single_press"},
                    ],
                }
            ],
        }
    )
    hass = FakeHass()
    dev = DeviceContext(
        device_id="multi_dev",
        name="multi_dev",
        identifiers=frozenset({("custom", "multi_1")}),
        integrations=frozenset({"custom", "mqtt"}),
    )
    pub = EventPublisher(dev.device_id)
    pub.register_input("btn_1", ("single_press",))
    seen: list[str] = []
    pub.subscribe("btn_1", lambda et, a: seen.append(et))

    hm = HandlerManager(dev, profile, pub)
    sm = DataSourceManager(hass, dev, profile)
    assert len(sm.adapters) == 2

    # Start HA event bus adapter directly (avoid needing live mqtt component in FakeHass)
    bus_adapter = next(a for a in sm.adapters if a.source_id == "src_bus")
    await bus_adapter.async_start(hm.handle_signal)
    hass.bus.fire("custom_button_event", {"device_id": "multi_dev", "action": "press"})
    assert seen == ["single_press"]

    # Simulate reload: stop -> cleanup -> start again; single fire must emit EXACTLY 1 event.
    await bus_adapter.async_stop()
    hm.cleanup()
    hm2 = HandlerManager(dev, profile, pub)
    await bus_adapter.async_start(hm2.handle_signal)
    hass.bus.fire("custom_button_event", {"device_id": "multi_dev", "action": "press"})
    assert seen == ["single_press", "single_press"]

    await bus_adapter.async_stop()
    hm2.cleanup()
    pub.clear()
