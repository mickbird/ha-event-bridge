"""Core declarative profile, signal, event, and configuration data models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FirmwareConstraint:
    """Optional semantic version range for profile or feature constraints."""

    min_version: str | None = None
    max_version: str | None = None


@dataclass(frozen=True)
class ProfileMatchCriteria:
    """Matching rules against Home Assistant device registry metadata."""

    manufacturers: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    model_ids: tuple[str, ...] = ()
    integrations: tuple[str, ...] = ()
    firmware: FirmwareConstraint | None = None


@dataclass(frozen=True)
class SourceSpec:
    """Declarative definition of a raw signal source."""

    id: str
    source_type: str
    topic_suffix: str | None = None
    topic: str | None = None
    json_key: str | None = "action"
    entity_id: str | None = None
    attribute: str | None = None
    event_type: str | None = None
    ignore_empty: bool = True
    ignore_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class SignalMapping:
    """Mapping from a raw signal value to a standard HA button event."""

    raw_value: str
    event_type: str
    attributes: dict[str, Any] = field(default_factory=dict)
    min_firmware: str | None = None
    software_inferred: bool = False
    note: str | None = None


@dataclass(frozen=True)
class HandlerSpec:
    """Reusable event handler selection and parameters."""

    handler_type: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HardwareSettingSpec:
    """Declarative specification for a device hardware configuration setting.

    `setting_path` supports dot-separated nested keys (e.g.
    `detach_relay_mode.detach_relay_outlet1`) so multi-channel devices can
    snapshot, write, verify, and restore each channel independently.
    """

    id: str
    setting_path: str
    desired_value: Any
    allowed_values: tuple[Any, ...]
    priority: str  # required | preferred | optional
    source_type: str
    description: str
    channel: str | None = None
    min_firmware: str | None = None
    restore_on_remove: bool = True
    writable_via_adapter: bool = True
    manual_instruction: str | None = None
    value_type: str | None = None


@dataclass(frozen=True)
class InputSpec:
    """Single independently identifiable physical input (one EventEntity)."""

    id: str
    name: str
    translation_key: str
    source_ids: tuple[str, ...]
    event_types: tuple[str, ...]
    handler: HandlerSpec
    mappings: tuple[SignalMapping, ...] = ()
    channel: str | None = None
    software_inferred_events: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeviceProfile:
    """Complete declarative device profile loaded from YAML/JSON or manual editor."""

    id: str
    version: str
    name: str
    description: str
    match: ProfileMatchCriteria
    sources: tuple[SourceSpec, ...]
    inputs: tuple[InputSpec, ...]
    hardware_settings: tuple[HardwareSettingSpec, ...] = ()
    limitations: tuple[str, ...] = ()
    hardware_validation_notes: tuple[str, ...] = ()
    documentation_url: str | None = None
    is_manual: bool = False

    def get_input(self, input_id: str) -> InputSpec | None:
        """Return an input spec by ID."""
        for inp in self.inputs:
            if inp.id == input_id:
                return inp
        return None

    def get_source(self, source_id: str) -> SourceSpec | None:
        """Return a source spec by ID."""
        for src in self.sources:
            if src.id == source_id:
                return src
        return None


@dataclass(frozen=True)
class DeviceContext:
    """Resolved runtime identity of an existing Home Assistant physical device."""

    device_id: str
    name: str
    identifiers: frozenset[tuple[str, str]]
    integrations: frozenset[str]
    manufacturer: str | None = None
    model: str | None = None
    model_id: str | None = None
    sw_version: str | None = None
    config_entry_id: str | None = None


@dataclass(frozen=True)
class RawSignal:
    """Normalized signal delivered by a DataSourceAdapter."""

    source_id: str
    source_type: str
    value: Any
    timestamp: float
    topic: str | None = None
    raw_payload: dict[str, Any] | str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EmittedEvent:
    """Validated standard button event emitted by a handler for one input."""

    input_id: str
    event_type: str
    attributes: dict[str, Any] = field(default_factory=dict)
    software_inferred: bool = False


@dataclass
class HardwareSettingSnapshot:
    """Persistent record for one hardware setting modification lifecycle."""

    device_id: str
    setting_id: str
    setting_path: str
    source_type: str
    channel: str | None
    original_value: Any
    applied_value: Any
    last_verified_value: Any
    status: str
    restore_on_remove: bool = True
    updated_at: str = ""
    error: str | None = None
    conflict_observed_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize snapshot to JSON-compatible dict."""
        return {
            "device_id": self.device_id,
            "setting_id": self.setting_id,
            "setting_path": self.setting_path,
            "source_type": self.source_type,
            "channel": self.channel,
            "original_value": self.original_value,
            "applied_value": self.applied_value,
            "last_verified_value": self.last_verified_value,
            "status": self.status,
            "restore_on_remove": self.restore_on_remove,
            "updated_at": self.updated_at,
            "error": self.error,
            "conflict_observed_value": self.conflict_observed_value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HardwareSettingSnapshot:
        """Deserialize snapshot from JSON dict."""
        return cls(
            device_id=data["device_id"],
            setting_id=data["setting_id"],
            setting_path=data["setting_path"],
            source_type=data["source_type"],
            channel=data.get("channel"),
            original_value=data.get("original_value"),
            applied_value=data.get("applied_value"),
            last_verified_value=data.get("last_verified_value"),
            status=data["status"],
            restore_on_remove=bool(data.get("restore_on_remove", True)),
            updated_at=str(data.get("updated_at", "")),
            error=data.get("error"),
            conflict_observed_value=data.get("conflict_observed_value"),
        )


def parse_version(version: str | None) -> tuple[int, ...] | None:
    """Parse a firmware version string like 'v1.1.2' or '1.1.2-beta' into ints."""
    if not version:
        return None
    cleaned = version.strip().lstrip("vV")
    parts: list[int] = []
    for token in cleaned.split("."):
        digits = ""
        for ch in token:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def version_gte(current: str | None, minimum: str | None) -> bool | None:
    """Return True/False if comparable, or None when firmware is unknown."""
    if not minimum:
        return True
    cur = parse_version(current)
    req = parse_version(minimum)
    if cur is None or req is None:
        return None
    max_len = max(len(cur), len(req))
    cur_padded = cur + (0,) * (max_len - len(cur))
    req_padded = req + (0,) * (max_len - len(req))
    return cur_padded >= req_padded


def version_lte(current: str | None, maximum: str | None) -> bool | None:
    """Return True/False if comparable, or None when firmware is unknown."""
    if not maximum:
        return True
    cur = parse_version(current)
    cap = parse_version(maximum)
    if cur is None or cap is None:
        return None
    max_len = max(len(cur), len(cap))
    cur_padded = cur + (0,) * (max_len - len(cur))
    cap_padded = cap + (0,) * (max_len - len(cap))
    return cur_padded <= cap_padded


def get_nested_value(payload: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Extract a value from a dict using a dot-separated setting path."""
    current: Any = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def set_nested_payload(path: str, value: Any) -> dict[str, Any]:
    """Build a minimal nested payload dict for a dot-separated setting path."""
    parts = path.split(".")
    result: Any = value
    for part in reversed(parts):
        result = {part: result}
    return result


def values_equal(left: Any, right: Any) -> bool:
    """Compare hardware setting values strictly (bool != int in Python)."""
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    return left == right
