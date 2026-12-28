"""Generic stateless/deduplicating action-to-event mapping handler.

Shared by SONOFF MINI-ZBDIM, ZBMINIR2, MINI-ZB2GS, and manual profiles.
"""

from __future__ import annotations

import logging
from typing import Any

from ..const import ATTR_RAW_SIGNAL, ATTR_SOURCE_SIGNAL, ATTR_SOURCE_TYPE
from ..models import EmittedEvent, RawSignal, SignalMapping, version_gte
from .base import EventHandler, HandlerContext

_LOGGER = logging.getLogger(__name__)


class ActionMapperHandler(EventHandler):
    """Map discrete raw signal strings to declared standard HA button events.

    Features:
    - Exact value matching per input (no guessing or fuzzy mapping).
    - Firmware constraint enforcement (skips mappings whose min_firmware exceeds
      a known device firmware version).
    - Optional time-window deduplication (`dedup_window_ms`) to prevent
      duplicate event publication when brokers/sources repeat the same frame.
    - Clean attribute attachment (`raw_signal`, `source_type`, plus mapping attrs).
    """

    def __init__(self, context: HandlerContext, params: dict[str, Any] | None = None) -> None:
        super().__init__(context, params)
        self._dedup_window_s = max(
            0.0,
            float(self._params.get("dedup_window_ms", context.dedup_window_ms)) / 1000.0,
        )
        self._mapping_index: dict[str, list[tuple[str, SignalMapping]]] = {}
        self._last_seen: dict[tuple[str, str], float] = {}

        for input_id, input_spec in context.inputs.items():
            for mapping in input_spec.mappings:
                self._mapping_index.setdefault(mapping.raw_value, []).append(
                    (input_id, mapping)
                )

    def handle_signal(self, signal: RawSignal) -> list[EmittedEvent]:
        """Translate a discrete raw signal into zero or more validated button events."""
        if signal.value is None:
            return []

        raw_key = str(signal.value)
        if not raw_key:
            return []

        matches = self._mapping_index.get(raw_key)
        if not matches:
            _LOGGER.debug(
                "Unmapped signal '%s' from source '%s' on device '%s'.",
                raw_key,
                signal.source_id,
                self._context.device_id,
            )
            return []

        emitted: list[EmittedEvent] = []
        for input_id, mapping in matches:
            input_spec = self._context.inputs.get(input_id)
            if input_spec is None or signal.source_id not in input_spec.source_ids:
                continue

            # Enforce firmware constraint when device firmware is known.
            if (
                mapping.min_firmware
                and version_gte(self._context.sw_version, mapping.min_firmware) is False
            ):
                _LOGGER.debug(
                    "Skipping mapping '%s' -> '%s' on device '%s': "
                    "requires firmware >= %s (current: %s).",
                    raw_key,
                    mapping.event_type,
                    self._context.device_id,
                    mapping.min_firmware,
                    self._context.sw_version,
                )
                continue

            # Optional deduplication for repeated identical frames within window.
            dedup_key = (input_id, raw_key)
            if self._dedup_window_s > 0.0:
                last_ts = self._last_seen.get(dedup_key)
                if last_ts is not None and (signal.timestamp - last_ts) < self._dedup_window_s:
                    _LOGGER.debug(
                        "Deduplicated repeated signal '%s' on input '%s' (dt=%.3fs).",
                        raw_key,
                        input_id,
                        signal.timestamp - last_ts,
                    )
                    continue
            self._last_seen[dedup_key] = signal.timestamp

            attrs = dict(mapping.attributes)
            attrs[ATTR_RAW_SIGNAL] = raw_key
            attrs[ATTR_SOURCE_TYPE] = signal.source_type
            if self._params.get("source_signal_label"):
                attrs[ATTR_SOURCE_SIGNAL] = self._params["source_signal_label"]

            event = EmittedEvent(
                input_id=input_id,
                event_type=mapping.event_type,
                attributes=attrs,
                software_inferred=mapping.software_inferred,
            )
            if self._context.publish(event):
                emitted.append(event)

        return emitted

    def on_disconnect(self) -> None:
        """Clear dedup history on disconnect so post-reconnect events are never suppressed."""
        self._last_seen.clear()

    def on_cleanup(self) -> None:
        """Clear dedup history on unload/cleanup."""
        self._last_seen.clear()
