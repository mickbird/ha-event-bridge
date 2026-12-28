"""Reusable directional movement/hold/stop handler.

Designed for multi-button remotes such as the IKEA E1743 TRÅDFRI on/off switch
and other devices that report:
- discrete press actions (`on`, `off`, ...)
- directional hold starts (`brightness_move_up`, `brightness_move_down`, ...)
- shared stop/release signals (`brightness_stop`, ...) that do not identify
  which button was released on their own.

State machine safety guarantees:
- Tracks active direction + timestamp per handler instance.
- Ignores repeated move signals for the already-active direction (no duplicate
  `long_press_start` events).
- On direction change without an intervening stop: clears stale prior direction
  and emits `long_press_start` for the new direction (never fabricates a release
  event that the device did not send).
- On stop without an active direction: ignores safely (no fabricated release).
- On disconnect, cleanup, reload, or stale timeout (`max_hold_seconds`): clears
  active direction without emitting a false release event.
"""

from __future__ import annotations

import logging
from typing import Any

from ..const import ATTR_RAW_SIGNAL, ATTR_SOURCE_TYPE, DEFAULT_MAX_HOLD_SECONDS
from ..event_types import (
    BUTTON_EVENT_LONG_PRESS_END,
    BUTTON_EVENT_LONG_PRESS_START,
    BUTTON_EVENT_SINGLE_PRESS,
)
from ..models import EmittedEvent, RawSignal
from .base import EventHandler, HandlerContext

_LOGGER = logging.getLogger(__name__)


class DirectionalHoldHandler(EventHandler):
    """Stateful handler resolving shared stop signals via tracked active direction."""

    def __init__(self, context: HandlerContext, params: dict[str, Any] | None = None) -> None:
        super().__init__(context, params)
        # Example params:
        #   click_signals: {"on": "button_on", "off": "button_off"}
        #   move_signals:  {"brightness_move_up": {"direction": "up", "input_id": "button_on"}, ...}
        #   stop_signals:  ["brightness_stop"]
        #   max_hold_seconds: 60
        #   dedup_window_ms: 100
        self._click_signals: dict[str, str] = {
            str(k): str(v) for k, v in (self._params.get("click_signals") or {}).items()
        }
        self._move_signals: dict[str, tuple[str, str]] = {}
        for raw_sig, cfg in (self._params.get("move_signals") or {}).items():
            if isinstance(cfg, dict) and "direction" in cfg and "input_id" in cfg:
                self._move_signals[str(raw_sig)] = (str(cfg["direction"]), str(cfg["input_id"]))
        self._stop_signals: frozenset[str] = frozenset(
            str(s) for s in (self._params.get("stop_signals") or ())
        )
        self._max_hold_seconds: float = float(
            self._params.get("max_hold_seconds", DEFAULT_MAX_HOLD_SECONDS)
        )
        self._dedup_window_s: float = max(
            0.0,
            float(self._params.get("dedup_window_ms", context.dedup_window_ms)) / 1000.0,
        )

        # Active hold tracking
        self._active_direction: str | None = None
        self._active_input_id: str | None = None
        self._active_since: float | None = None
        self._last_click_seen: dict[str, float] = {}

    @property
    def active_direction(self) -> str | None:
        """Return currently active hold direction, if any (diagnostic/testing)."""
        return self._active_direction

    def _clear_active(self) -> None:
        self._active_direction = None
        self._active_input_id = None
        self._active_since = None

    def _expire_if_stale(self, now: float) -> None:
        if (
            self._active_since is not None
            and self._max_hold_seconds > 0
            and (now - self._active_since) > self._max_hold_seconds
        ):
            _LOGGER.warning(
                "Clearing stale active direction '%s' on device '%s' after %.1fs without stop.",
                self._active_direction,
                self._context.device_id,
                now - self._active_since,
            )
            self._clear_active()

    def handle_signal(self, signal: RawSignal) -> list[EmittedEvent]:
        """Handle click, directional move start, and shared stop signals."""
        if signal.value is None:
            return []
        raw_key = str(signal.value)
        if not raw_key:
            return []

        self._expire_if_stale(signal.timestamp)

        # 1. Discrete click signal (e.g. "on", "off")
        if raw_key in self._click_signals:
            input_id = self._click_signals[raw_key]
            if not self._source_allowed_for_input(signal.source_id, input_id):
                return []

            if self._dedup_window_s > 0.0:
                last_ts = self._last_click_seen.get(raw_key)
                if last_ts is not None and (signal.timestamp - last_ts) < self._dedup_window_s:
                    _LOGGER.debug(
                        "Deduplicated repeated click signal '%s' on device '%s'.",
                        raw_key,
                        self._context.device_id,
                    )
                    return []
            self._last_click_seen[raw_key] = signal.timestamp

            event = EmittedEvent(
                input_id=input_id,
                event_type=BUTTON_EVENT_SINGLE_PRESS,
                attributes={
                    ATTR_RAW_SIGNAL: raw_key,
                    ATTR_SOURCE_TYPE: signal.source_type,
                },
            )
            return [event] if self._context.publish(event) else []

        # 2. Directional hold start signal (e.g. "brightness_move_up", "brightness_move_down")
        if raw_key in self._move_signals:
            direction, input_id = self._move_signals[raw_key]
            if not self._source_allowed_for_input(signal.source_id, input_id):
                return []

            # Repeated signal for the same active direction: ignore duplicate start.
            if self._active_direction == direction and self._active_input_id == input_id:
                _LOGGER.debug(
                    "Ignoring repeated directional move '%s' (direction '%s' already active).",
                    raw_key,
                    direction,
                )
                return []

            # Direction changed without a stop: clear stale state without fabricating a release.
            if self._active_direction is not None and self._active_direction != direction:
                _LOGGER.debug(
                    "Direction changed from '%s' to '%s' on device '%s' without stop signal; "
                    "clearing previous active direction.",
                    self._active_direction,
                    direction,
                    self._context.device_id,
                )
                self._clear_active()

            self._active_direction = direction
            self._active_input_id = input_id
            self._active_since = signal.timestamp

            event = EmittedEvent(
                input_id=input_id,
                event_type=BUTTON_EVENT_LONG_PRESS_START,
                attributes={
                    ATTR_RAW_SIGNAL: raw_key,
                    ATTR_SOURCE_TYPE: signal.source_type,
                    "direction": direction,
                },
            )
            if self._context.publish(event):
                return [event]
            self._clear_active()
            return []

        # 3. Shared stop/release signal (e.g. "brightness_stop")
        if raw_key in self._stop_signals:
            if self._active_input_id is None or self._active_direction is None:
                _LOGGER.debug(
                    "Ignoring stop signal '%s' on device '%s': no active hold direction.",
                    raw_key,
                    self._context.device_id,
                )
                return []

            target_input = self._active_input_id
            target_direction = self._active_direction
            started_at = self._active_since
            # Always clear active state after processing stop, even if publish drops it.
            self._clear_active()

            if not self._source_allowed_for_input(signal.source_id, target_input):
                return []

            attrs: dict[str, Any] = {
                ATTR_RAW_SIGNAL: raw_key,
                ATTR_SOURCE_TYPE: signal.source_type,
                "direction": target_direction,
            }
            if started_at is not None and signal.timestamp >= started_at:
                attrs["hold_duration_ms"] = int((signal.timestamp - started_at) * 1000)

            event = EmittedEvent(
                input_id=target_input,
                event_type=BUTTON_EVENT_LONG_PRESS_END,
                attributes=attrs,
                software_inferred=True,
            )
            return [event] if self._context.publish(event) else []

        _LOGGER.debug(
            "Unmapped signal '%s' on directional handler for device '%s'.",
            raw_key,
            self._context.device_id,
        )
        return []

    def _source_allowed_for_input(self, source_id: str, input_id: str) -> bool:
        input_spec = self._context.inputs.get(input_id)
        if input_spec is None:
            return False
        return source_id in input_spec.source_ids

    def on_disconnect(self) -> None:
        """Clear active hold and dedup state on device disconnection."""
        self._clear_active()
        self._last_click_seen.clear()

    def on_cleanup(self) -> None:
        """Clear active hold and dedup state on reload or removal."""
        self._clear_active()
        self._last_click_seen.clear()
