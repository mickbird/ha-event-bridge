"""MQTT and Zigbee2MQTT source adapter & hardware configuration adapter.

Uses Home Assistant 2026.12 `mqtt.async_subscribe` with the `ReceiveMessage`
callback signature (no deprecated `(topic, payload, qos)` callbacks).
Does NOT make the integration dependent on Zigbee2MQTT: MQTT is imported lazily
and declared under `after_dependencies` in `manifest.json`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from ..const import DEFAULT_HW_READ_TIMEOUT, DEFAULT_MQTT_BASE_TOPIC
from ..models import (
    DeviceContext,
    RawSignal,
    SourceSpec,
    get_nested_value,
    set_nested_payload,
)
from .base import AvailabilityCallback, DataSourceAdapter, HardwareConfigAdapter, SignalCallback

_LOGGER = logging.getLogger(__name__)


def _schedule_on_loop(hass: Any, fn: Callable[[], None]) -> None:
    """Run fn on the Home Assistant event loop, safely from any thread.

    HA 2026.12 delivers MQTT ReceiveMessage callbacks on a worker thread.
    Event bus firing and entity state writes must only touch the loop,
    otherwise automation scheduling stalls (observed ~30s delay).
    """
    loop = getattr(hass, "loop", None)
    if loop is None:
        fn()
    else:
        loop.call_soon_threadsafe(fn)


def resolve_z2m_device_topic(
    device: DeviceContext,
    *,
    base_topic: str = DEFAULT_MQTT_BASE_TOPIC,
    explicit_topic: str | None = None,
) -> str:
    """Resolve the Zigbee2MQTT MQTT base topic for a device."""
    if explicit_topic and explicit_topic.strip():
        return explicit_topic.strip().rstrip("/")
    clean_base = (base_topic or DEFAULT_MQTT_BASE_TOPIC).strip().strip("/")
    friendly_name = device.name.strip()
    return f"{clean_base}/{friendly_name}"


def parse_mqtt_signal_payload(
    source_spec: SourceSpec,
    payload: str | bytes,
    *,
    timestamp: float | None = None,
    topic: str | None = None,
) -> RawSignal | None:
    """Parse raw MQTT payload according to SourceSpec without guessing missing fields."""
    text = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(payload)
    stripped = text.strip()
    ts = time.monotonic() if timestamp is None else timestamp

    if not stripped:
        return (
            None
            if source_spec.ignore_empty
            else RawSignal(
                source_id=source_spec.id,
                source_type=source_spec.source_type,
                value="",
                timestamp=ts,
                topic=topic,
                raw_payload=text,
            )
        )

    raw_payload: dict[str, Any] | str = text
    extracted: Any = stripped

    if source_spec.json_key:
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError:
            # Support attribute subtopic payloads (e.g. z2m `<name>/action` -> "toggle")
            if (
                source_spec.topic_suffix
                and source_spec.topic_suffix.strip("/") == source_spec.json_key
            ):
                extracted = stripped
            else:
                _LOGGER.debug(
                    "Ignoring non-JSON payload on source '%s' expecting json_key '%s'.",
                    source_spec.id,
                    source_spec.json_key,
                )
                return None
        else:
            if not isinstance(decoded, dict):
                return None
            raw_payload = decoded
            if source_spec.json_key not in decoded:
                return None
            extracted = decoded[source_spec.json_key]

    if extracted is None:
        return None
    str_val = str(extracted)
    if source_spec.ignore_empty and not str_val:
        return None
    if str_val in source_spec.ignore_values:
        return None

    return RawSignal(
        source_id=source_spec.id,
        source_type=source_spec.source_type,
        value=extracted,
        timestamp=ts,
        topic=topic,
        raw_payload=raw_payload,
    )


class MqttZ2mSourceAdapter(DataSourceAdapter):
    """Listen to MQTT / Zigbee2MQTT topics using HA 2026.12 ReceiveMessage API."""

    def __init__(
        self,
        hass: Any,
        source_spec: SourceSpec,
        device_topic: str,
        *,
        subscribe_fn: Any | None = None,
        subscribe_availability: bool = True,
    ) -> None:
        super().__init__(source_spec.id, source_spec.source_type)
        self._hass = hass
        self._spec = source_spec
        self._device_topic = device_topic.rstrip("/")
        self._subscribe_fn = subscribe_fn
        self._subscribe_availability = subscribe_availability
        self._unsubs: list[Callable[[], None]] = []

    @property
    def topic(self) -> str:
        """Compute full MQTT topic subscribed by this adapter."""
        if self._spec.topic:
            return self._spec.topic
        if self._spec.topic_suffix:
            return f"{self._device_topic}/{self._spec.topic_suffix.lstrip('/')}"
        return self._device_topic

    async def async_start(
        self,
        on_signal: SignalCallback,
        on_availability: AvailabilityCallback | None = None,
    ) -> None:
        """Subscribe to MQTT signal topic (and optional Z2M availability topic)."""
        await self.async_stop()

        subscribe_fn = self._subscribe_fn
        if subscribe_fn is None:
            from homeassistant.components import mqtt

            subscribe_fn = mqtt.async_subscribe

        def _handle_message(msg: Any) -> None:
            # HA 2026.12 ReceiveMessage provides `.topic` and `.payload`.
            topic = getattr(msg, "topic", self.topic)
            payload = msg.payload
            _LOGGER.debug("MQTT signal received on '%s': %r", topic, payload)

            def _process() -> None:
                signal = parse_mqtt_signal_payload(self._spec, payload, topic=topic)
                if signal is not None:
                    on_signal(signal)

            _schedule_on_loop(self._hass, _process)

        unsub_sig = await subscribe_fn(self._hass, self.topic, _handle_message, qos=0)
        self._unsubs.append(unsub_sig)

        if self._subscribe_availability and on_availability is not None:
            avail_topic = f"{self._device_topic}/availability"

            def _handle_availability(msg: Any) -> None:
                raw = msg.payload

                def _process() -> None:
                    text = (
                        raw.decode("utf-8", errors="replace").strip()
                        if isinstance(raw, bytes)
                        else str(raw).strip()
                    )
                    state: str | None = None
                    if text.startswith("{"):
                        try:
                            parsed = json.loads(text)
                            if isinstance(parsed, dict) and "state" in parsed:
                                state = str(parsed["state"]).lower()
                        except json.JSONDecodeError:
                            return
                    else:
                        state = text.lower()
                    if state in ("online", "offline"):
                        on_availability(state == "online")

                _schedule_on_loop(self._hass, _process)

            unsub_avail = await subscribe_fn(self._hass, avail_topic, _handle_availability, qos=0)
            self._unsubs.append(unsub_avail)

    async def async_stop(self) -> None:
        """Unsubscribe from all MQTT topics."""
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception:
                _LOGGER.debug("Error unsubscribing MQTT topic for source '%s'.", self.source_id)
        self._unsubs.clear()


class MqttZ2mHardwareAdapter(HardwareConfigAdapter):
    """Read/write Zigbee2MQTT device settings via `<topic>/get` and `<topic>/set`."""

    def __init__(
        self,
        hass: Any,
        device_topic: str,
        *,
        subscribe_fn: Any | None = None,
        publish_fn: Any | None = None,
        timeout: float = DEFAULT_HW_READ_TIMEOUT,
    ) -> None:
        self._hass = hass
        self._device_topic = device_topic.rstrip("/")
        self._subscribe_fn = subscribe_fn
        self._publish_fn = publish_fn
        self._timeout = timeout

    async def _get_mqtt_fns(self) -> tuple[Any, Any]:
        sub = self._subscribe_fn
        pub = self._publish_fn
        if sub is None or pub is None:
            from homeassistant.components import mqtt

            sub = sub or mqtt.async_subscribe
            pub = pub or mqtt.async_publish
        return sub, pub

    async def async_read_setting(self, setting_path: str) -> Any:
        """Request setting via `/get` and await response on the device state topic."""
        subscribe_fn, publish_fn = await self._get_mqtt_fns()
        root_key = setting_path.split(".")[0]
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()

        def _handle_state(msg: Any) -> None:
            raw = msg.payload

            def _process() -> None:
                # Runs on the event loop: future.set_result is not thread-safe.
                if future.done():
                    return
                text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
                try:
                    decoded = json.loads(text)
                except json.JSONDecodeError:
                    return
                if not isinstance(decoded, dict):
                    return
                found, val = get_nested_value(decoded, setting_path)
                if found:
                    future.set_result(val)

            _schedule_on_loop(self._hass, _process)

        unsub = await subscribe_fn(self._hass, self._device_topic, _handle_state, qos=0)
        try:
            await publish_fn(
                self._hass,
                f"{self._device_topic}/get",
                json.dumps({root_key: ""}),
                qos=0,
                retain=False,
            )
            return await asyncio.wait_for(future, timeout=self._timeout)
        except TimeoutError as err:
            raise TimeoutError(
                f"Timed out reading '{setting_path}' from '{self._device_topic}' "
                f"after {self._timeout}s."
            ) from err
        finally:
            unsub()

    async def async_write_setting(self, setting_path: str, value: Any) -> None:
        """Publish minimal nested JSON payload to `<device_topic>/set`."""
        _, publish_fn = await self._get_mqtt_fns()
        payload = set_nested_payload(setting_path, value)
        await publish_fn(
            self._hass,
            f"{self._device_topic}/set",
            json.dumps(payload),
            qos=0,
            retain=False,
        )
