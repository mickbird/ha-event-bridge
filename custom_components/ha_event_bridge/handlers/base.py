"""Abstract base class and context for reusable event handlers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..models import EmittedEvent, InputSpec, RawSignal

PublishCallback = Callable[[EmittedEvent], bool]

ScheduleCallback = Callable[[float, Callable[[], None]], Callable[[], None]]


@dataclass
class HandlerContext:
    """Shared context provided to a handler instance."""

    device_id: str
    sw_version: str | None
    inputs: dict[str, InputSpec]
    publish: PublishCallback
    dedup_window_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class EventHandler(ABC):
    """Base class for reusable, device-agnostic event interpretation handlers."""

    def __init__(self, context: HandlerContext, params: dict[str, Any] | None = None) -> None:
        self._context = context
        self._params = dict(params or {})

    @abstractmethod
    def handle_signal(self, signal: RawSignal) -> list[EmittedEvent]:
        """Process a raw signal and return emitted events (also published via context)."""

    def on_disconnect(self) -> None:  # noqa: B027
        """Reset transient interaction state when the device disconnects or goes offline."""

    def on_cleanup(self) -> None:  # noqa: B027
        """Release timers and transient state during unload/reload/removal."""
