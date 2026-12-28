"""Tests for MQTT/Z2M, HA state/attribute, and HA event bus data source adapters."""

from __future__ import annotations

import json

from custom_components.virtual_button_events.const import (
    SOURCE_TYPE_HA_ATTRIBUTE,
    SOURCE_TYPE_HA_EVENT,
    SOURCE_TYPE_HA_STATE,
    SOURCE_TYPE_MQTT_Z2M,
)
from custom_components.virtual_button_events.models import DeviceContext, RawSignal, SourceSpec
from custom_components.virtual_button_events.sources.ha_event import HaEventSourceAdapter
from custom_components.virtual_button_events.sources.ha_state import HaStateSourceAdapter
from custom_components.virtual_button_events.sources.mqtt_z2m import (
    MqttZ2mHardwareAdapter,
    MqttZ2mSourceAdapter,
    parse_mqtt_signal_payload,
)
from tests.conftest import FakeEvent, FakeHass, FakeMqttBroker, FakeState


async def test_mqtt_z2m_source_json_availability_and_cleanup() -> None:
    broker = FakeMqttBroker()
    spec = SourceSpec(id="s1", source_type=SOURCE_TYPE_MQTT_Z2M, json_key="action")
    adapter = MqttZ2mSourceAdapter(
        FakeHass(),
        spec,
        "zigbee2mqtt/living_switch",
        subscribe_fn=broker.async_subscribe,
    )

    signals: list[RawSignal] = []
    avail: list[bool] = []
    await adapter.async_start(signals.append, avail.append)

    broker.emit("zigbee2mqtt/living_switch", '{"state": "ON", "action": "toggle"}')
    broker.emit("zigbee2mqtt/living_switch", '{"action": ""}')  # suppressed
    broker.emit("zigbee2mqtt/living_switch", '{"state": "OFF"}')  # no action key
    broker.emit("zigbee2mqtt/living_switch", "not-json")  # ignored
    broker.emit("zigbee2mqtt/living_switch/availability", '{"state": "offline"}')
    broker.emit("zigbee2mqtt/living_switch/availability", "online")

    assert [s.value for s in signals] == ["toggle"]
    assert avail == [False, True]

    await adapter.async_stop()
    assert broker.unsub_count == 2
    broker.emit("zigbee2mqtt/living_switch", '{"action": "toggle"}')
    assert len(signals) == 1


def test_mqtt_attribute_subtopic_payload() -> None:
    spec = SourceSpec(
        id="s_attr",
        source_type=SOURCE_TYPE_MQTT_Z2M,
        topic_suffix="action",
        json_key="action",
    )
    sig = parse_mqtt_signal_payload(spec, "double_click", timestamp=1.0)
    assert sig is not None and sig.value == "double_click"


async def test_mqtt_z2m_hardware_adapter_read_write_nested() -> None:
    broker = FakeMqttBroker()
    adapter = MqttZ2mHardwareAdapter(
        FakeHass(),
        "zigbee2mqtt/kitchen_duo",
        subscribe_fn=broker.async_subscribe,
        publish_fn=broker.async_publish,
        timeout=1.0,
    )

    # Simulate Z2M answering /get asynchronously when published
    orig_pub = broker.async_publish

    async def _replying_pub(hass, topic, payload, qos=0, retain=False):
        await orig_pub(hass, topic, payload, qos, retain)
        if topic.endswith("/get"):
            broker.emit(
                "zigbee2mqtt/kitchen_duo",
                json.dumps(
                    {
                        "detach_relay_mode": {
                            "detach_relay_outlet1": "DISABLE",
                            "detach_relay_outlet2": "ENABLE",
                        }
                    }
                ),
            )

    adapter._publish_fn = _replying_pub
    val = await adapter.async_read_setting("detach_relay_mode.detach_relay_outlet1")
    assert val == "DISABLE"
    assert broker.published[0][0] == "zigbee2mqtt/kitchen_duo/get"
    assert json.loads(broker.published[0][1]) == {"detach_relay_mode": ""}

    await adapter.async_write_setting("detach_relay_mode.detach_relay_outlet1", "ENABLE")
    assert broker.published[1][0] == "zigbee2mqtt/kitchen_duo/set"
    assert json.loads(broker.published[1][1]) == {
        "detach_relay_mode": {"detach_relay_outlet1": "ENABLE"}
    }


async def test_ha_state_and_attribute_source_adapters() -> None:
    callbacks: dict[str, list] = {}

    def _fake_track(_hass, entity_ids, cb):
        for eid in entity_ids:
            callbacks.setdefault(eid, []).append(cb)

        def _unsub():
            for eid in entity_ids:
                callbacks[eid].remove(cb)

        return _unsub

    state_adapter = HaStateSourceAdapter(
        FakeHass(),
        SourceSpec(id="st", source_type=SOURCE_TYPE_HA_STATE, entity_id="sensor.btn"),
        track_state_fn=_fake_track,
    )
    attr_adapter = HaStateSourceAdapter(
        FakeHass(),
        SourceSpec(
            id="at",
            source_type=SOURCE_TYPE_HA_ATTRIBUTE,
            entity_id="event.remote",
            attribute="event_type",
        ),
        track_state_fn=_fake_track,
    )
    got: list[RawSignal] = []
    avail: list[bool] = []
    await state_adapter.async_start(got.append, avail.append)
    await attr_adapter.async_start(got.append)

    callbacks["sensor.btn"][0](
        FakeEvent("state_changed", {"old_state": None, "new_state": FakeState("idle")})
    )
    callbacks["sensor.btn"][0](
        FakeEvent(
            "state_changed",
            {"old_state": FakeState("idle"), "new_state": FakeState("single")},
        )
    )
    callbacks["sensor.btn"][0](
        FakeEvent(
            "state_changed",
            {"old_state": FakeState("single"), "new_state": FakeState("unavailable")},
        )
    )
    callbacks["event.remote"][0](
        FakeEvent(
            "state_changed",
            {
                "old_state": FakeState("t1", {"event_type": "a"}),
                "new_state": FakeState("t2", {"event_type": "b"}),
            },
        )
    )

    assert [(s.source_id, s.value) for s in got] == [("st", "single"), ("at", "b")]
    assert avail[-1] is False
    await state_adapter.async_stop()
    await attr_adapter.async_stop()


async def test_ha_event_source_filters_by_device_id() -> None:
    hass = FakeHass()
    dev = DeviceContext(
        device_id="target_dev",
        name="Remote",
        identifiers=frozenset({("zha", "abc")}),
        integrations=frozenset({"zha"}),
    )
    adapter = HaEventSourceAdapter(
        hass,
        SourceSpec(
            id="bus",
            source_type=SOURCE_TYPE_HA_EVENT,
            event_type="zha_event",
            json_key="command",
        ),
        dev,
    )
    got: list[RawSignal] = []
    await adapter.async_start(got.append)

    hass.bus.fire("zha_event", {"device_id": "other_dev", "command": "press"})
    hass.bus.fire("zha_event", {"device_id": "target_dev", "command": "press"})
    assert [s.value for s in got] == ["press"]

    await adapter.async_stop()
    hass.bus.fire("zha_event", {"device_id": "target_dev", "command": "press"})
    assert len(got) == 1
