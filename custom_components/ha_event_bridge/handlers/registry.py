"""Handler Manager: instantiates, routes signals to, and cleans up reusable handlers."""

from __future__ import annotations

import json
import logging
from typing import Any

from ..const import HANDLER_ACTION_MAPPER, HANDLER_DIRECTIONAL_HOLD
from ..event_publisher import EventPublisher
from ..models import DeviceContext, DeviceProfile, EmittedEvent, InputSpec, RawSignal
from .action_mapper import ActionMapperHandler
from .base import EventHandler, HandlerContext, ScheduleCallback
from .directional_hold import DirectionalHoldHandler

_LOGGER = logging.getLogger(__name__)

_HANDLER_CLASSES: dict[str, type[EventHandler]] = {
    HANDLER_ACTION_MAPPER: ActionMapperHandler,
    HANDLER_DIRECTIONAL_HOLD: DirectionalHoldHandler,
}


def _handler_group_key(input_spec: InputSpec) -> str:
    """Group inputs sharing a stateful handler (e.g. directional_hold group_id)."""
    group_id = input_spec.handler.params.get("group_id")
    if group_id:
        return f"{input_spec.handler.handler_type}:group:{group_id}"
    if input_spec.handler.handler_type == HANDLER_DIRECTIONAL_HOLD:
        # Stateful directional hold handlers MUST share state across buttons that
        # share stop signals unless explicitly separated by group_id.
        params_key = json.dumps(input_spec.handler.params, sort_keys=True)
        return f"{input_spec.handler.handler_type}:shared:{params_key}"
    return f"{input_spec.handler.handler_type}:input:{input_spec.id}"


class HandlerManager:
    """Manage reusable handler instances for a device profile."""

    def __init__(
        self,
        device: DeviceContext,
        profile: DeviceProfile,
        publisher: EventPublisher,
        *,
        dedup_window_ms: int = 0,
        max_hold_seconds: float | None = None,
        schedule_fn: ScheduleCallback | None = None,
    ) -> None:
        self._device = device
        self._profile = profile
        self._publisher = publisher
        self._dedup_window_ms = dedup_window_ms
        self._max_hold_seconds = max_hold_seconds
        self._schedule_fn = schedule_fn
        self._handlers: dict[str, EventHandler] = {}
        self._source_to_handlers: dict[str, list[EventHandler]] = {}
        self._setup_handlers()

    def _setup_handlers(self) -> None:
        grouped_inputs: dict[str, tuple[str, dict[str, Any], dict[str, InputSpec]]] = {}
        for input_spec in self._profile.inputs:
            key = _handler_group_key(input_spec)
            if key not in grouped_inputs:
                params = dict(input_spec.handler.params)
                if (
                    input_spec.handler.handler_type == HANDLER_DIRECTIONAL_HOLD
                    and self._max_hold_seconds is not None
                    and "max_hold_seconds" not in params
                ):
                    params["max_hold_seconds"] = self._max_hold_seconds
                grouped_inputs[key] = (
                    input_spec.handler.handler_type,
                    params,
                    {},
                )
            grouped_inputs[key][2][input_spec.id] = input_spec

        for key, (handler_type, params, inputs_map) in grouped_inputs.items():
            cls = _HANDLER_CLASSES.get(handler_type)
            if cls is None:
                raise ValueError(f"Unsupported handler type '{handler_type}'.")
            extra: dict[str, Any] = {}
            if self._schedule_fn is not None:
                extra["schedule_fn"] = self._schedule_fn
            ctx = HandlerContext(
                device_id=self._device.device_id,
                sw_version=self._device.sw_version,
                inputs=inputs_map,
                publish=self._publisher.publish,
                dedup_window_ms=self._dedup_window_ms,
                extra=extra,
            )
            handler = cls(ctx, params)
            self._handlers[key] = handler

            # Route every source referenced by any input in this handler group.
            linked_sources: set[str] = set()
            for inp in inputs_map.values():
                linked_sources.update(inp.source_ids)
            for source_id in linked_sources:
                self._source_to_handlers.setdefault(source_id, []).append(handler)

    @property
    def handlers(self) -> dict[str, EventHandler]:
        """Expose instantiated handlers for diagnostics and testing."""
        return dict(self._handlers)

    def handle_signal(self, signal: RawSignal) -> list[EmittedEvent]:
        """Route a normalized signal to every handler subscribed to its source."""
        emitted: list[EmittedEvent] = []
        for handler in self._source_to_handlers.get(signal.source_id, ()):
            emitted.extend(handler.handle_signal(signal))
        return emitted

    def on_availability_change(self, available: bool) -> None:
        """Reset transient state when a device becomes unavailable."""
        if not available:
            _LOGGER.debug(
                "Device '%s' unavailable; resetting %d handler(s).",
                self._device.device_id,
                len(self._handlers),
            )
            for handler in self._handlers.values():
                handler.on_disconnect()

    def cleanup(self) -> None:
        """Clean up all handlers and routing tables."""
        for handler in self._handlers.values():
            handler.on_cleanup()
        self._handlers.clear()
        self._source_to_handlers.clear()
