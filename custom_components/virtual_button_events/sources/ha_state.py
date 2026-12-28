"""Home Assistant entity state and attribute change data source adapter."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from ..const import SOURCE_TYPE_HA_ATTRIBUTE
from ..models import RawSignal, SourceSpec
from .base import AvailabilityCallback, DataSourceAdapter, SignalCallback

_LOGGER = logging.getLogger(__name__)

_UNAVAILABLE_STATES = frozenset({"unavailable", "unknown"})


class HaStateSourceAdapter(DataSourceAdapter):
    """Subscribe to Home Assistant entity state or attribute transitions."""

    def __init__(
        self,
        hass: Any,
        source_spec: SourceSpec,
        *,
        entity_id: str | None = None,
        track_state_fn: Any | None = None,
    ) -> None:
        super().__init__(source_spec.id, source_spec.source_type)
        self._hass = hass
        self._spec = source_spec
        self._entity_id = entity_id or source_spec.entity_id
        self._track_state_fn = track_state_fn
        self._unsub: Callable[[], None] | None = None

    async def async_start(
        self,
        on_signal: SignalCallback,
        on_availability: AvailabilityCallback | None = None,
    ) -> None:
        """Start tracking state or attribute changes for the configured entity."""
        await self.async_stop()
        if not self._entity_id:
            _LOGGER.warning("HA state source '%s' has no entity_id configured.", self.source_id)
            return

        track_fn = self._track_state_fn
        if track_fn is None:
            from homeassistant.helpers.event import async_track_state_change_event

            track_fn = async_track_state_change_event

        def _handle_state_event(event: Any) -> None:
            data = event.data
            old_state = data.get("old_state")
            new_state = data.get("new_state")
            if new_state is None:
                if on_availability is not None:
                    on_availability(False)
                return

            if new_state.state in _UNAVAILABLE_STATES:
                if on_availability is not None:
                    on_availability(False)
                return

            if on_availability is not None:
                on_availability(True)

            # Avoid emitting on initial state when old_state is missing.
            if old_state is None:
                return

            if self._spec.source_type == SOURCE_TYPE_HA_ATTRIBUTE:
                attr_name = self._spec.attribute
                if not attr_name:
                    return
                old_val = old_state.attributes.get(attr_name)
                new_val = new_state.attributes.get(attr_name)
                if new_val == old_val or new_val is None:
                    return
                extracted = new_val
            else:
                if new_state.state == old_state.state:
                    return
                extracted = new_state.state

            str_val = str(extracted)
            if self._spec.ignore_empty and not str_val:
                return
            if str_val in self._spec.ignore_values:
                return

            on_signal(
                RawSignal(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    value=extracted,
                    timestamp=time.monotonic(),
                    raw_payload={"entity_id": self._entity_id, "value": extracted},
                )
            )

        self._unsub = track_fn(self._hass, [self._entity_id], _handle_state_event)

    async def async_stop(self) -> None:
        """Stop listening for entity state changes."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
