"""Abstract interfaces for pluggable data source and hardware config adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from ..models import RawSignal

SignalCallback = Callable[[RawSignal], None]
AvailabilityCallback = Callable[[bool], None]


class DataSourceAdapter(ABC):
    """Source-agnostic adapter translating external inputs into RawSignal objects."""

    def __init__(self, source_id: str, source_type: str) -> None:
        self.source_id = source_id
        self.source_type = source_type

    @abstractmethod
    async def async_start(
        self,
        on_signal: SignalCallback,
        on_availability: AvailabilityCallback | None = None,
    ) -> None:
        """Start listening for signals from this source."""

    @abstractmethod
    async def async_stop(self) -> None:
        """Stop listening and release all subscriptions/resources."""


class HardwareConfigAdapter(ABC):
    """Adapter capable of reading and writing device hardware configuration safely."""

    @abstractmethod
    async def async_read_setting(self, setting_path: str) -> Any:
        """Read current value of a setting (dot paths supported for nested dicts)."""

    @abstractmethod
    async def async_write_setting(self, setting_path: str, value: Any) -> None:
        """Write a setting value (dot paths supported for nested dicts)."""
