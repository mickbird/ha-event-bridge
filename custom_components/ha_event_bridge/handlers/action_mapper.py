"""Generic action-to-event mapping handler with optional long-press synthesis.

Shared by SONOFF MINI-ZBDIM, ZBMINIR2, MINI-ZB2GS, EnOcean PTM 215Z, and manual
profiles.

By default it is stateless: it maps discrete raw signal strings to declared
standard HA button events. When a profile sets `long_press_threshold_ms` on an
input whose mappings use the physical `press_start`/`press_end` frames and that
input also declares the `long_press_start`/`long_press_end` gesture events, the
handler synthesizes duration-based long-press events marked `software_inferred`
(for devices such as the EnOcean PTM 215Z that transmit no hold frames). Short
presses still emit the hardware-reported `press_end` unchanged.

Such devices may also fail to transmit the release frame (low battery or a
lost Green Power frame), and may retransmit press frames while the button is
held. Repeated press frames during an active hold window are ignored entirely
(no duplicate `press_start`, no window restart, no re-fired `long_press_start`),
and a watchdog (`long_press_max_hold_ms`, default 5000 ms) synthesizes
`long_press_end` with a `timeout` attribute when no release arrives shortly
after `long_press_start`, so the "button held" state cannot persist
indefinitely.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..const import ATTR_RAW_SIGNAL, ATTR_SOURCE_SIGNAL, ATTR_SOURCE_TYPE
from ..event_types import (
    BUTTON_EVENT_LONG_PRESS_END,
    BUTTON_EVENT_LONG_PRESS_START,
    BUTTON_EVENT_PRESS_END,
    BUTTON_EVENT_PRESS_START,
)
from ..models import EmittedEvent, RawSignal, SignalMapping, version_gte
from .base import EventHandler, HandlerContext, ScheduleCallback

_LOGGER = logging.getLogger(__name__)


@dataclass
class _PendingPress:
    """Tracks one in-progress physical press for long-press synthesis."""

    input_id: str
    raw_value: str
    source_type: str
    started_at: float
    timer: Callable[[], None] | None = None
    watchdog: Callable[[], None] | None = None
    long_press_started: bool = False
    synthetic_end: bool = False


class ActionMapperHandler(EventHandler):
    """Map discrete raw signal strings to declared standard HA button events.

    Features:
    - Exact value matching per input (no guessing or fuzzy mapping).
    - Firmware constraint enforcement (skips mappings whose min_firmware exceeds
      a known device firmware version).
    - Optional time-window deduplication (`dedup_window_ms`) to prevent
      duplicate event publication when brokers/sources repeat the same frame.
    - Optional duration-based long-press synthesis (`long_press_threshold_ms`)
      for physical press/release frames that carry no hold information.
    - Optional release watchdog (`long_press_max_hold_ms`, default 5000):
      synthesizes `long_press_end` with a `timeout` attribute when no release
      frame arrives shortly after `long_press_start`.
    - Clean attribute attachment (`raw_signal`, `source_type`, plus mapping attrs).
    """

    def __init__(self, context: HandlerContext, params: dict[str, Any] | None = None) -> None:
        super().__init__(context, params)
        self._dedup_window_s = max(
            0.0,
            float(self._params.get("dedup_window_ms", context.dedup_window_ms)) / 1000.0,
        )
        self._long_press_threshold_s = max(
            0.0,
            float(self._params.get("long_press_threshold_ms", 0) or 0) / 1000.0,
        )
        self._long_press_max_hold_s = max(
            0.0,
            float(self._params.get("long_press_max_hold_ms", 5000) or 0) / 1000.0,
        )
        self._schedule_fn: ScheduleCallback | None = context.extra.get("schedule_fn")
        self._mapping_index: dict[str, list[tuple[str, SignalMapping]]] = {}
        self._last_seen: dict[tuple[str, str], float] = {}
        self._pending_press: dict[str, _PendingPress] = {}
        # Inputs opted into duration-based long-press synthesis: they must declare
        # both gesture events so synthesized events are never dropped by the publisher.
        self._long_press_inputs: frozenset[str] = frozenset(
            input_id
            for input_id, spec in context.inputs.items()
            if BUTTON_EVENT_LONG_PRESS_START in spec.event_types
            and BUTTON_EVENT_LONG_PRESS_END in spec.event_types
        )

        for input_id, input_spec in context.inputs.items():
            for mapping in input_spec.mappings:
                self._mapping_index.setdefault(mapping.raw_value, []).append((input_id, mapping))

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

            synthesis_enabled = (
                self._long_press_threshold_s > 0.0 and input_id in self._long_press_inputs
            )

            if (
                synthesis_enabled
                and mapping.event_type == BUTTON_EVENT_PRESS_START
                and self._window_is_active(input_id)
            ):
                # Retransmitted press frame during an active hold: not a new
                # press. Emit nothing; keep the window and watchdog intact.
                _LOGGER.debug(
                    "Repeated press '%s' on input '%s' ignored while hold window is active.",
                    raw_key,
                    input_id,
                )
                continue

            if synthesis_enabled and mapping.event_type == BUTTON_EVENT_PRESS_END:
                emitted.extend(self._finish_press(input_id, raw_key, signal))
                continue

            event = self._publish_event(
                input_id,
                mapping.event_type,
                raw_key,
                signal.source_type,
                software_inferred=mapping.software_inferred,
                base_attrs=mapping.attributes,
            )
            if event is not None:
                emitted.append(event)
                if synthesis_enabled and mapping.event_type == BUTTON_EVENT_PRESS_START:
                    self._begin_press(input_id, raw_key, signal)

        return emitted

    def _publish_event(
        self,
        input_id: str,
        event_type: str,
        raw_key: str,
        source_type: str,
        *,
        software_inferred: bool = False,
        base_attrs: dict[str, Any] | None = None,
        extra_attrs: dict[str, Any] | None = None,
    ) -> EmittedEvent | None:
        """Build and publish one event; return it when accepted, else None."""
        attrs: dict[str, Any] = dict(base_attrs or {})
        attrs[ATTR_RAW_SIGNAL] = raw_key
        attrs[ATTR_SOURCE_TYPE] = source_type
        if self._params.get("source_signal_label"):
            attrs[ATTR_SOURCE_SIGNAL] = self._params["source_signal_label"]
        if extra_attrs:
            attrs.update(extra_attrs)

        event = EmittedEvent(
            input_id=input_id,
            event_type=event_type,
            attributes=attrs,
            software_inferred=software_inferred,
        )
        return event if self._context.publish(event) else None

    def _window_is_active(self, input_id: str) -> bool:
        """True when a press window is open for this input (watchdog may be armed)."""
        pending = self._pending_press.get(input_id)
        return pending is not None and not pending.synthetic_end

    def _begin_press(self, input_id: str, raw_key: str, signal: RawSignal) -> None:
        """Open a long-press tracking window for a freshly published press_start."""
        # Repeated press frames during an active window never reach here; any
        # entry present was already closed by the watchdog.
        self._pending_press.pop(input_id, None)

        pending = _PendingPress(
            input_id=input_id,
            raw_value=raw_key,
            source_type=signal.source_type,
            started_at=signal.timestamp,
        )
        if self._schedule_fn is not None:
            try:
                pending.timer = self._schedule_fn(
                    self._long_press_threshold_s,
                    lambda pid=input_id: self._fire_long_press_start(pid),
                )
            except Exception:
                _LOGGER.warning(
                    "Failed to schedule the long-press threshold timer for input "
                    "'%s'; synthesis will fall back to release-time detection.",
                    input_id,
                    exc_info=True,
                )
        self._pending_press[input_id] = pending

    def _finish_press(self, input_id: str, raw_key: str, signal: RawSignal) -> list[EmittedEvent]:
        """Resolve a press_end against any tracked press window."""
        pending = self._pending_press.pop(input_id, None)
        if pending is None:
            # No tracked window: the hardware release is authoritative.
            event = self._publish_event(
                input_id, BUTTON_EVENT_PRESS_END, raw_key, signal.source_type
            )
            return [event] if event is not None else []

        if pending.synthetic_end:
            # The watchdog already synthesized long_press_end; a late hardware
            # release must not emit a duplicate end event.
            _LOGGER.debug(
                "Discarding late release '%s' on input '%s' after the synthetic "
                "long-press timeout end.",
                raw_key,
                input_id,
            )
            return []

        if pending.timer is not None:
            pending.timer()
            pending.timer = None
        if pending.watchdog is not None:
            pending.watchdog()
            pending.watchdog = None

        duration = max(0.0, signal.timestamp - pending.started_at)
        is_long = pending.long_press_started or duration >= self._long_press_threshold_s

        if not is_long:
            # Short press: emit the hardware-reported press_end unchanged.
            event = self._publish_event(
                input_id, BUTTON_EVENT_PRESS_END, raw_key, signal.source_type
            )
            return [event] if event is not None else []

        emitted: list[EmittedEvent] = []
        if not pending.long_press_started:
            # No scheduler fired the timer (offline/manual context): synthesize the
            # start now so automation still observes a complete long-press pair.
            start_event = self._publish_event(
                input_id,
                BUTTON_EVENT_LONG_PRESS_START,
                pending.raw_value,
                pending.source_type,
                software_inferred=True,
                extra_attrs={"threshold_ms": int(self._long_press_threshold_s * 1000)},
            )
            if start_event is not None:
                emitted.append(start_event)

        end_event = self._publish_event(
            input_id,
            BUTTON_EVENT_LONG_PRESS_END,
            raw_key,
            signal.source_type,
            software_inferred=True,
            extra_attrs={"hold_duration_ms": int(duration * 1000)},
        )
        if end_event is not None:
            emitted.append(end_event)
        return emitted

    def _fire_long_press_start(self, input_id: str) -> None:
        """Timer callback: emit long_press_start once the threshold elapses."""
        pending = self._pending_press.get(input_id)
        if pending is None or pending.long_press_started:
            return
        pending.timer = None
        event = self._publish_event(
            input_id,
            BUTTON_EVENT_LONG_PRESS_START,
            pending.raw_value,
            pending.source_type,
            software_inferred=True,
            extra_attrs={"threshold_ms": int(self._long_press_threshold_s * 1000)},
        )
        if event is not None:
            pending.long_press_started = True
            if self._schedule_fn is not None and self._long_press_max_hold_s > 0.0:
                # Arm the release watchdog: if no release frame arrives within
                # the max-hold window, synthesize long_press_end so automations
                # never observe an open-ended "button held" state.
                try:
                    pending.watchdog = self._schedule_fn(
                        self._long_press_max_hold_s,
                        lambda pid=input_id: self._timeout_press(pid),
                    )
                except Exception:
                    _LOGGER.warning(
                        "Failed to schedule the long-press release watchdog for input '%s'.",
                        input_id,
                        exc_info=True,
                    )

    def _timeout_press(self, input_id: str) -> None:
        """Watchdog callback: synthesize long_press_end when no release arrives.

        Devices such as the EnOcean PTM 215Z may not transmit the release frame
        (low battery or a lost Green Power frame). Without this watchdog a fired
        long_press_start would never close and the "button held" state would
        persist (or re-trigger) indefinitely.
        """
        pending = self._pending_press.get(input_id)
        if pending is None or pending.synthetic_end or not pending.long_press_started:
            return
        pending.watchdog = None
        pending.synthetic_end = True
        event = self._publish_event(
            input_id,
            BUTTON_EVENT_LONG_PRESS_END,
            pending.raw_value,
            pending.source_type,
            software_inferred=True,
            extra_attrs={
                "hold_duration_ms": int(
                    (self._long_press_threshold_s + self._long_press_max_hold_s) * 1000
                ),
                "timeout": True,
            },
        )
        if event is None:
            _LOGGER.warning(
                "Synthetic long-press timeout end was rejected for input '%s'.",
                input_id,
            )

    def _clear_all_pending(self) -> None:
        """Cancel every pending timer and drop tracking state without emitting."""
        for pending in self._pending_press.values():
            if pending.timer is not None:
                pending.timer()
            if pending.watchdog is not None:
                pending.watchdog()
        self._pending_press.clear()

    def on_disconnect(self) -> None:
        """Clear dedup history and pending presses so events are never suppressed."""
        self._last_seen.clear()
        self._clear_all_pending()

    def on_cleanup(self) -> None:
        """Clear dedup history, pending presses, and timers on unload/cleanup."""
        self._last_seen.clear()
        self._clear_all_pending()
