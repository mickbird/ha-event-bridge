"""Home Assistant event bus data source adapter."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from ..models import DeviceContext, RawSignal, SourceSpec
from .base import AvailabilityCallback, DataSourceAdapter, SignalCallback

_LOGGER = logging.getLogger(__name__)


class HaEventSourceAdapter(DataSourceAdapter):
    """Subscribe to arbitrary Home Assistant bus events filtered by device_id."""

    def __init__(
        self,
        hass: Any,
        source_spec: SourceSpec,
        device: DeviceContext,
    ) -> None:
        super().__init__(source_spec.id, source_spec.source_type)
        self._hass = hass
        self._spec = source_spec
        self._device = device
        self._unsub: Callable[[], None] | None = None

    async def async_start(
        self,
        on_signal: SignalCallback,
        on_availability: AvailabilityCallback | None = None,
    ) -> None:
        """Subscribe to the configured HA event bus event_type."""
        await self.async_stop()
        if not self._spec.event_type:
            _LOGGER.warning("HA event source '%s' has no event_type configured.", self.source_id)
            return

        def _handle_event(event: Any) -> None:
            data = event.data if isinstance(event.data, dict) else {}
            # Filter by device_id when the event carries one.
            event_device_id = data.get("device_id")
            if event_device_id is not None and event_device_id != self._device.device_id:
                return

            key = self._spec.json_key
            if not key or key not in data:
                return
            extracted = data[key]
            if extracted is None:
                return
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
                    raw_payload=dict(data),
                )
            )

        self._unsub = self._hass.bus.async_listen(self._spec.event_type, _handle_event)

    async def async_stop(self) -> None:
        """Stop listening on the Home Assistant event bus."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
