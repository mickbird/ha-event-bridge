"""Declarative profile discovery, validation, matching, and manual creation."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .const import (
    HANDLER_ACTION_MAPPER,
    PRIORITY_OPTIONAL,
    PRIORITY_PREFERRED,
    PRIORITY_REQUIRED,
    SOURCE_TYPE_HA_ATTRIBUTE,
    SOURCE_TYPE_HA_EVENT,
    SOURCE_TYPE_HA_STATE,
    SOURCE_TYPE_MQTT_TOPIC,
    SOURCE_TYPE_MQTT_Z2M,
    SUPPORTED_HANDLER_TYPES,
    SUPPORTED_SOURCE_TYPES,
)
from .event_types import validate_event_attributes, validate_event_type
from .models import (
    DeviceContext,
    DeviceProfile,
    FirmwareConstraint,
    HandlerSpec,
    HardwareSettingSpec,
    InputSpec,
    ProfileMatchCriteria,
    SignalMapping,
    SourceSpec,
    version_gte,
    version_lte,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_PROFILES_DIR = Path(__file__).parent / "profiles"
_VALID_PRIORITIES = frozenset({PRIORITY_REQUIRED, PRIORITY_PREFERRED, PRIORITY_OPTIONAL})


class ProfileValidationError(ValueError):
    """Raised when a declarative profile fails schema validation."""


def _load_yaml_or_json(path: Path) -> dict[str, Any]:
    """Load a YAML or JSON profile file safely."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
    else:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:
            raise ProfileValidationError(
                f"PyYAML is required to load YAML profile {path.name}"
            ) from exc
        data = yaml.safe_load(text)

    if not isinstance(data, dict):
        raise ProfileValidationError(f"Profile {path.name} must define a mapping at root.")
    return data


def _require_str(mapping: dict[str, Any], key: str, ctx: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ProfileValidationError(f"{ctx}: missing or invalid string field '{key}'.")
    return val.strip()


def _parse_match(raw: dict[str, Any], ctx: str) -> ProfileMatchCriteria:
    fw_raw = raw.get("firmware")
    fw: FirmwareConstraint | None = None
    if isinstance(fw_raw, dict):
        fw = FirmwareConstraint(
            min_version=fw_raw.get("min_version"),
            max_version=fw_raw.get("max_version"),
        )
    elif fw_raw is not None:
        raise ProfileValidationError(f"{ctx}: 'match.firmware' must be a mapping.")

    return ProfileMatchCriteria(
        manufacturers=tuple(str(x) for x in raw.get("manufacturers", ())),
        models=tuple(str(x) for x in raw.get("models", ())),
        model_ids=tuple(str(x) for x in raw.get("model_ids", ())),
        integrations=tuple(str(x) for x in raw.get("integrations", ())),
        firmware=fw,
    )


def _parse_source(raw: dict[str, Any], ctx: str) -> SourceSpec:
    src_id = _require_str(raw, "id", ctx)
    src_type = _require_str(raw, "type", f"{ctx}.sources[{src_id}]")
    if src_type not in SUPPORTED_SOURCE_TYPES:
        raise ProfileValidationError(
            f"{ctx}.sources[{src_id}]: unsupported source type '{src_type}'."
        )
    return SourceSpec(
        id=src_id,
        source_type=src_type,
        topic_suffix=raw.get("topic_suffix"),
        topic=raw.get("topic"),
        json_key=raw.get("json_key", "action" if src_type == SOURCE_TYPE_MQTT_Z2M else None),
        entity_id=raw.get("entity_id"),
        attribute=raw.get("attribute"),
        event_type=raw.get("event_type"),
        ignore_empty=bool(raw.get("ignore_empty", True)),
        ignore_values=tuple(str(v) for v in raw.get("ignore_values", ())),
    )


def _parse_hardware_setting(raw: dict[str, Any], ctx: str) -> HardwareSettingSpec:
    sid = _require_str(raw, "id", ctx)
    sctx = f"{ctx}.hardware_settings[{sid}]"
    setting_path = _require_str(raw, "setting_path", sctx)
    priority = _require_str(raw, "priority", sctx)
    if priority not in _VALID_PRIORITIES:
        raise ProfileValidationError(f"{sctx}: invalid priority '{priority}'.")
    source_type = _require_str(raw, "source_type", sctx)
    if source_type not in SUPPORTED_SOURCE_TYPES:
        raise ProfileValidationError(f"{sctx}: unsupported source_type '{source_type}'.")
    allowed = tuple(raw.get("allowed_values", ()))
    if not allowed:
        raise ProfileValidationError(f"{sctx}: 'allowed_values' must not be empty.")
    desired = raw.get("desired_value")
    if desired not in allowed:
        raise ProfileValidationError(
            f"{sctx}: desired_value {desired!r} is not in allowed_values {allowed!r}."
        )
    return HardwareSettingSpec(
        id=sid,
        setting_path=setting_path,
        desired_value=desired,
        allowed_values=allowed,
        priority=priority,
        source_type=source_type,
        description=_require_str(raw, "description", sctx),
        channel=raw.get("channel"),
        min_firmware=raw.get("min_firmware"),
        restore_on_remove=bool(raw.get("restore_on_remove", True)),
        writable_via_adapter=bool(raw.get("writable_via_adapter", True)),
        manual_instruction=raw.get("manual_instruction"),
        value_type=raw.get("value_type"),
    )


def _parse_input(
    raw: dict[str, Any],
    known_sources: set[str],
    ctx: str,
) -> InputSpec:
    inp_id = _require_str(raw, "id", ctx)
    ictx = f"{ctx}.inputs[{inp_id}]"
    name = _require_str(raw, "name", ictx)
    translation_key = str(raw.get("translation_key") or inp_id)

    source_ids = tuple(str(s) for s in raw.get("source_ids", ()))
    if not source_ids:
        raise ProfileValidationError(f"{ictx}: 'source_ids' must reference at least one source.")
    for src_id in source_ids:
        if src_id not in known_sources:
            raise ProfileValidationError(f"{ictx}: unknown source_id '{src_id}'.")

    event_types_raw = raw.get("event_types", ())
    event_types = tuple(str(et) for et in event_types_raw)
    if not event_types:
        raise ProfileValidationError(f"{ictx}: 'event_types' must not be empty.")
    allowed_set = frozenset(event_types)
    for et in event_types:
        validate_event_type(et, allowed_set)

    handler_raw = raw.get("handler")
    if not isinstance(handler_raw, dict):
        raise ProfileValidationError(f"{ictx}: 'handler' must be a mapping.")
    handler_type = _require_str(handler_raw, "type", f"{ictx}.handler")
    if handler_type not in SUPPORTED_HANDLER_TYPES:
        raise ProfileValidationError(
            f"{ictx}.handler: unsupported handler type '{handler_type}'."
        )
    handler_params = handler_raw.get("params") or {}
    if not isinstance(handler_params, dict):
        raise ProfileValidationError(f"{ictx}.handler: 'params' must be a mapping.")

    mappings: list[SignalMapping] = []
    for mraw in raw.get("mappings", ()):
        if not isinstance(mraw, dict):
            raise ProfileValidationError(f"{ictx}.mappings: entries must be mappings.")
        raw_val = _require_str(mraw, "raw_value", f"{ictx}.mappings")
        ev_type = _require_str(mraw, "event_type", f"{ictx}.mappings[{raw_val}]")
        validate_event_type(ev_type, allowed_set)
        attrs = validate_event_attributes(ev_type, mraw.get("attributes"))
        mappings.append(
            SignalMapping(
                raw_value=raw_val,
                event_type=ev_type,
                attributes=attrs,
                min_firmware=mraw.get("min_firmware"),
                software_inferred=bool(mraw.get("software_inferred", False)),
                note=mraw.get("note"),
            )
        )

    return InputSpec(
        id=inp_id,
        name=name,
        translation_key=translation_key,
        source_ids=source_ids,
        event_types=event_types,
        handler=HandlerSpec(handler_type=handler_type, params=dict(handler_params)),
        mappings=tuple(mappings),
        channel=raw.get("channel"),
        software_inferred_events=tuple(str(x) for x in raw.get("software_inferred_events", ())),
        limitations=tuple(str(x) for x in raw.get("limitations", ())),
    )


def parse_profile_dict(data: dict[str, Any], *, is_manual: bool = False) -> DeviceProfile:
    """Validate and convert a raw dict into a strongly typed DeviceProfile."""
    profile_id = _require_str(data, "id", "profile")
    ctx = f"profile[{profile_id}]"
    version = _require_str(data, "version", ctx)
    name = _require_str(data, "name", ctx)
    description = str(data.get("description", ""))

    match_raw = data.get("match") or {}
    if not isinstance(match_raw, dict):
        raise ProfileValidationError(f"{ctx}: 'match' must be a mapping.")
    match = _parse_match(match_raw, ctx)

    sources_raw = data.get("sources") or []
    if not isinstance(sources_raw, list) or not sources_raw:
        raise ProfileValidationError(f"{ctx}: 'sources' must be a non-empty list.")
    sources = tuple(_parse_source(s, ctx) for s in sources_raw)
    source_ids = [s.id for s in sources]
    if len(source_ids) != len(set(source_ids)):
        raise ProfileValidationError(f"{ctx}: duplicate source ids found.")
    known_sources = set(source_ids)

    inputs_raw = data.get("inputs") or []
    if not isinstance(inputs_raw, list) or not inputs_raw:
        raise ProfileValidationError(f"{ctx}: 'inputs' must be a non-empty list.")
    inputs = tuple(_parse_input(i, known_sources, ctx) for i in inputs_raw)
    input_ids = [i.id for i in inputs]
    if len(input_ids) != len(set(input_ids)):
        raise ProfileValidationError(f"{ctx}: duplicate input ids found.")

    hw_raw = data.get("hardware_settings") or []
    if not isinstance(hw_raw, list):
        raise ProfileValidationError(f"{ctx}: 'hardware_settings' must be a list.")
    hw_settings = tuple(_parse_hardware_setting(h, ctx) for h in hw_raw)
    hw_ids = [h.id for h in hw_settings]
    if len(hw_ids) != len(set(hw_ids)):
        raise ProfileValidationError(f"{ctx}: duplicate hardware_settings ids found.")

    return DeviceProfile(
        id=profile_id,
        version=version,
        name=name,
        description=description,
        match=match,
        sources=sources,
        inputs=inputs,
        hardware_settings=hw_settings,
        limitations=tuple(str(x) for x in data.get("limitations", ())),
        hardware_validation_notes=tuple(str(x) for x in data.get("hardware_validation_notes", ())),
        documentation_url=data.get("documentation_url"),
        is_manual=is_manual or bool(data.get("is_manual", False)),
    )


def build_manual_profile_dict(
    *,
    profile_id: str,
    name: str,
    source_type: str,
    input_id: str,
    input_name: str,
    mappings: list[dict[str, Any]],
    event_types: list[str],
    topic: str | None = None,
    topic_suffix: str | None = None,
    json_key: str | None = "action",
    entity_id: str | None = None,
    attribute: str | None = None,
    event_name: str | None = None,
    handler_type: str = HANDLER_ACTION_MAPPER,
    handler_params: dict[str, Any] | None = None,
    ignore_empty: bool = True,
) -> dict[str, Any]:
    """Construct a validated declarative profile dict from manual UI editor fields."""
    source: dict[str, Any] = {
        "id": "manual_source",
        "type": source_type,
        "ignore_empty": ignore_empty,
    }
    if source_type in (SOURCE_TYPE_MQTT_Z2M, SOURCE_TYPE_MQTT_TOPIC):
        if topic:
            source["topic"] = topic
        if topic_suffix:
            source["topic_suffix"] = topic_suffix
        if json_key:
            source["json_key"] = json_key
    elif source_type == SOURCE_TYPE_HA_STATE:
        source["entity_id"] = entity_id
    elif source_type == SOURCE_TYPE_HA_ATTRIBUTE:
        source["entity_id"] = entity_id
        source["attribute"] = attribute
    elif source_type == SOURCE_TYPE_HA_EVENT:
        source["event_type"] = event_name
        if json_key:
            source["json_key"] = json_key

    data: dict[str, Any] = {
        "id": profile_id,
        "version": "1.0.0",
        "name": name,
        "description": "User-defined manual button profile.",
        "is_manual": True,
        "match": {},
        "sources": [source],
        "inputs": [
            {
                "id": input_id,
                "name": input_name,
                "translation_key": input_id,
                "source_ids": ["manual_source"],
                "event_types": event_types,
                "handler": {
                    "type": handler_type,
                    "params": dict(handler_params or {}),
                },
                "mappings": mappings,
            }
        ],
        "hardware_settings": [],
        "limitations": [
            "Manual profile created by user; verify raw signals against physical hardware."
        ],
    }
    # Validate eagerly so invalid manual definitions are rejected immediately.
    parse_profile_dict(data, is_manual=True)
    return data


def _norm(value: str | None) -> str:
    return (value or "").strip().lower()


def score_profile_match(profile: DeviceProfile, device: DeviceContext) -> int:
    """Return match specificity score (0 means no match)."""
    if profile.is_manual:
        return 0
    criteria = profile.match
    if not (
        criteria.manufacturers
        or criteria.models
        or criteria.model_ids
        or criteria.integrations
    ):
        return 0

    score = 0

    if criteria.integrations:
        allowed_integrations = {_norm(i) for i in criteria.integrations}
        device_integrations = {_norm(i) for i in device.integrations}
        if not (allowed_integrations & device_integrations):
            return 0
        score += 10

    if criteria.manufacturers:
        allowed_mfr = {_norm(m) for m in criteria.manufacturers}
        if _norm(device.manufacturer) not in allowed_mfr:
            return 0
        score += 20

    model_matched = False
    dev_model_id = _norm(device.model_id)
    dev_model = _norm(device.model)
    if criteria.model_ids:
        allowed_ids = {_norm(m) for m in criteria.model_ids}
        if dev_model_id:
            # When device reports an explicit model_id, require exact match so
            # variants like MINI-ZB2GS-L never falsely match MINI-ZB2GS.
            if dev_model_id in allowed_ids:
                score += 50
                model_matched = True
            else:
                return 0
        elif dev_model and dev_model in allowed_ids:
            score += 40
            model_matched = True

    if not model_matched and criteria.models:
        allowed_models = {_norm(m) for m in criteria.models}
        if dev_model and dev_model in allowed_models:
            score += 35
            model_matched = True

    if (criteria.model_ids or criteria.models) and not model_matched:
        return 0

    if criteria.firmware:
        if criteria.firmware.min_version:
            gte = version_gte(device.sw_version, criteria.firmware.min_version)
            if gte is False:
                return 0
            if gte is True:
                score += 5
        if criteria.firmware.max_version:
            lte = version_lte(device.sw_version, criteria.firmware.max_version)
            if lte is False:
                return 0
            if lte is True:
                score += 5

    return score


class ProfileManager:
    """Discover, cache, validate, and match declarative device profiles."""

    def __init__(
        self,
        profiles_dir: Path | None = None,
        loader: Any | None = None,
    ) -> None:
        self._profiles_dir = profiles_dir or DEFAULT_PROFILES_DIR
        self._loader = loader or _load_yaml_or_json
        self._profiles: dict[str, DeviceProfile] = {}
        self._manual_profiles: dict[str, DeviceProfile] = {}

    def load_builtin_profiles(self) -> dict[str, DeviceProfile]:
        """Discover and validate all declarative profile files in profiles_dir."""
        loaded: dict[str, DeviceProfile] = {}
        if not self._profiles_dir.exists():
            _LOGGER.warning("Profiles directory does not exist: %s", self._profiles_dir)
            self._profiles = loaded
            return loaded

        for path in sorted(self._profiles_dir.iterdir()):
            if path.suffix.lower() not in (".yaml", ".yml", ".json"):
                continue
            try:
                raw = self._loader(path)
                profile = parse_profile_dict(raw)
                if profile.id in loaded:
                    raise ProfileValidationError(
                        f"Duplicate profile id '{profile.id}' in {path.name}."
                    )
                loaded[profile.id] = profile
            except Exception as err:
                _LOGGER.error("Failed to load profile %s: %s", path.name, err)
                raise

        self._profiles = loaded
        return dict(loaded)

    def load_manual_profiles(self, raw_profiles: dict[str, dict[str, Any]]) -> None:
        """Load persisted manual user profiles into the registry."""
        parsed: dict[str, DeviceProfile] = {}
        for profile_id, raw in raw_profiles.items():
            try:
                profile = parse_profile_dict(raw, is_manual=True)
                parsed[profile.id] = profile
            except ProfileValidationError as err:
                _LOGGER.error("Skipping invalid manual profile '%s': %s", profile_id, err)
        self._manual_profiles = parsed

    def register_manual_profile(self, profile: DeviceProfile) -> None:
        """Register a validated manual profile in memory."""
        self._manual_profiles[profile.id] = profile

    def remove_manual_profile(self, profile_id: str) -> None:
        """Remove a manual profile from memory."""
        self._manual_profiles.pop(profile_id, None)

    def get_profile(self, profile_id: str) -> DeviceProfile | None:
        """Fetch a built-in or manual profile by ID."""
        return self._profiles.get(profile_id) or self._manual_profiles.get(profile_id)

    def list_profiles(self, *, include_manual: bool = True) -> list[DeviceProfile]:
        """Return all known profiles."""
        items = list(self._profiles.values())
        if include_manual:
            items.extend(self._manual_profiles.values())
        return items

    def match_device(self, device: DeviceContext) -> list[DeviceProfile]:
        """Return matching built-in profiles ordered by specificity score (best first)."""
        scored: list[tuple[int, DeviceProfile]] = []
        for profile in self._profiles.values():
            score = score_profile_match(profile, device)
            if score > 0:
                scored.append((score, profile))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [profile for _, profile in scored]

    def effective_event_types(
        self,
        input_spec: InputSpec,
        sw_version: str | None,
    ) -> list[str]:
        """Return declared event types supported for the device's firmware version.

        If `input_spec.mappings` exist and firmware is *known* to be below a
        mapping's `min_firmware`, event types that only come from unsupported
        mappings are excluded so unsupported events are never advertised.
        When firmware is unknown, declared types are kept with documentation warnings.
        """
        if not input_spec.mappings or not sw_version:
            return list(input_spec.event_types)

        supported_by_mapping: set[str] = set()
        constrained_types: set[str] = set()
        for mapping in input_spec.mappings:
            if mapping.min_firmware:
                constrained_types.add(mapping.event_type)
                if version_gte(sw_version, mapping.min_firmware) is True:
                    supported_by_mapping.add(mapping.event_type)
            else:
                supported_by_mapping.add(mapping.event_type)

        result: list[str] = []
        for event_type in input_spec.event_types:
            if event_type in constrained_types and event_type not in supported_by_mapping:
                continue
            result.append(event_type)
        return result or list(input_spec.event_types)
