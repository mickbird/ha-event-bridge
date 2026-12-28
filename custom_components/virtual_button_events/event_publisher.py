"""Event Publisher: validates and routes standard button events to EventEntity listeners."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .event_types import validate_event_attributes, validate_event_type
from .models import EmittedEvent

_LOGGER = logging.getLogger(__name__)

EventListener = Callable[[str, dict[str, Any]], None]


class EventPublisher:
    """Validate and publish standard HA 2026.12 button events independently per input."""

    def __init__(self, device_id: str) -> None:
        self._device_id = device_id
        self._declared_types: dict[str, frozenset[str]] = {}
        self._listeners: dict[str, list[EventListener]] = {}
        self._published_count: dict[str, int] = {}

    def register_input(self, input_id: str, event_types: list[str] | tuple[str, ...]) -> None:
        """Declare supported event types for a single physical input."""
        validated = frozenset(event_types)
        for event_type in validated:
            validate_event_type(event_type, validated)
        self._declared_types[input_id] = validated
        self._listeners.setdefault(input_id, [])
        self._published_count.setdefault(input_id, 0)

    def subscribe(self, input_id: str, listener: EventListener) -> Callable[[], None]:
        """Subscribe a virtual EventEntity callback to one physical input."""
        if input_id not in self._declared_types:
            raise KeyError(f"Input '{input_id}' is not registered for device '{self._device_id}'.")
        listeners = self._listeners.setdefault(input_id, [])
        if listener not in listeners:
            listeners.append(listener)

        def _unsub() -> None:
            current = self._listeners.get(input_id)
            if current and listener in current:
                current.remove(listener)

        return _unsub

    def publish(self, event: EmittedEvent) -> bool:
        """Validate and publish an EmittedEvent to listeners of its input only.

        Returns True if the event was valid and dispatched, False if rejected.
        """
        declared = self._declared_types.get(event.input_id)
        if declared is None:
            _LOGGER.warning(
                "Dropping event for unregistered input '%s' on device '%s'.",
                event.input_id,
                self._device_id,
            )
            return False

        try:
            validate_event_type(event.event_type, declared)
            attrs = validate_event_attributes(event.event_type, event.attributes)
        except ValueError as err:
            _LOGGER.warning(
                "Rejecting invalid event on device '%s' input '%s': %s",
                self._device_id,
                event.input_id,
                err,
            )
            return False

        if event.software_inferred:
            attrs.setdefault("software_inferred", True)

        self._published_count[event.input_id] = self._published_count.get(event.input_id, 0) + 1
        for listener in list(self._listeners.get(event.input_id, ())):
            try:
                listener(event.event_type, dict(attrs))
            except Exception:
                _LOGGER.exception(
                    "Listener error for device '%s' input '%s' event '%s'.",
                    self._device_id,
                    event.input_id,
                    event.event_type,
                )
        return True

    def get_declared_types(self, input_id: str) -> tuple[str, ...]:
        """Return declared event types for an input."""
        return tuple(sorted(self._declared_types.get(input_id, frozenset())))

    def get_published_count(self, input_id: str) -> int:
        """Return count of published events for diagnostics/testing."""
        return self._published_count.get(input_id, 0)

    def clear(self) -> None:
        """Remove all subscriptions on teardown."""
        self._listeners.clear()
        self._declared_types.clear()
