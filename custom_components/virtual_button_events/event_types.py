"""Home Assistant 2026.12 standard button event type definitions and validation.

Uses `homeassistant.components.event.ButtonEventType` and `ATTR_PRESS_COUNT`
directly when running inside Home Assistant 2026.12+. Provides exact matching
fallback values for standalone testing outside HA Core.

Note on HA 2026.12 standard event types (two-layer model):
- Physical layer: `press_start`, `press_end`
- Gesture layer:  `single_press`, `multi_press` (requires `press_count` attr),
                  `long_press_start`, `long_press_end`

Deprecated constants (`multi_press_ongoing`, `multi_press_end`,
`multi_press_count`) are intentionally excluded and rejected.
"""

from __future__ import annotations

from typing import Any

try:
    from homeassistant.components.event import (  # type: ignore[attr-defined]
        ATTR_PRESS_COUNT,
        ButtonEventType,
    )

    BUTTON_EVENT_PRESS_START: str = str(ButtonEventType.PRESS_START)
    BUTTON_EVENT_PRESS_END: str = str(ButtonEventType.PRESS_END)
    BUTTON_EVENT_SINGLE_PRESS: str = str(ButtonEventType.SINGLE_PRESS)
    BUTTON_EVENT_MULTI_PRESS: str = str(ButtonEventType.MULTI_PRESS)
    BUTTON_EVENT_LONG_PRESS_START: str = str(ButtonEventType.LONG_PRESS_START)
    BUTTON_EVENT_LONG_PRESS_END: str = str(ButtonEventType.LONG_PRESS_END)
except ImportError:
    # Standalone / offline test fallback matching verified HA 2026.12 values.
    ATTR_PRESS_COUNT = "press_count"
    BUTTON_EVENT_PRESS_START = "press_start"
    BUTTON_EVENT_PRESS_END = "press_end"
    BUTTON_EVENT_SINGLE_PRESS = "single_press"
    BUTTON_EVENT_MULTI_PRESS = "multi_press"
    BUTTON_EVENT_LONG_PRESS_START = "long_press_start"
    BUTTON_EVENT_LONG_PRESS_END = "long_press_end"

STANDARD_BUTTON_EVENT_TYPES: frozenset[str] = frozenset(
    {
        BUTTON_EVENT_PRESS_START,
        BUTTON_EVENT_PRESS_END,
        BUTTON_EVENT_SINGLE_PRESS,
        BUTTON_EVENT_MULTI_PRESS,
        BUTTON_EVENT_LONG_PRESS_START,
        BUTTON_EVENT_LONG_PRESS_END,
    }
)

DEPRECATED_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "multi_press_ongoing",
        "multi_press_end",
    }
)


def validate_event_type(event_type: str, allowed_event_types: list[str] | frozenset[str]) -> None:
    """Validate that an event type is standard, non-deprecated, and declared."""
    if event_type in DEPRECATED_EVENT_TYPES:
        raise ValueError(
            f"Event type '{event_type}' is deprecated in Home Assistant 2026.12 "
            "and must not be used."
        )
    if event_type not in STANDARD_BUTTON_EVENT_TYPES:
        raise ValueError(
            f"Event type '{event_type}' is not a standard HA 2026.12 ButtonEventType. "
            f"Allowed standard values: {sorted(STANDARD_BUTTON_EVENT_TYPES)}"
        )
    if event_type not in allowed_event_types:
        raise ValueError(
            f"Event type '{event_type}' is not declared by this input entity. "
            f"Declared types: {sorted(allowed_event_types)}"
        )


def validate_event_attributes(event_type: str, attributes: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize event attributes per HA 2026.12 semantics."""
    normalized: dict[str, Any] = dict(attributes) if attributes else {}

    if "multi_press_count" in normalized:
        raise ValueError(
            "Attribute 'multi_press_count' is deprecated in Home Assistant 2026.12; "
            f"use '{ATTR_PRESS_COUNT}' instead."
        )

    if event_type == BUTTON_EVENT_MULTI_PRESS:
        count = normalized.get(ATTR_PRESS_COUNT)
        if not isinstance(count, int) or isinstance(count, bool) or count < 2:
            raise ValueError(
                f"Event type '{BUTTON_EVENT_MULTI_PRESS}' requires integer attribute "
                f"'{ATTR_PRESS_COUNT}' >= 2, got {count!r}."
            )

    return normalized
