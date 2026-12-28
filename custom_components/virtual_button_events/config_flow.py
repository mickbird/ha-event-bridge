"""Config flow and options flow for Virtual Button Events (Home Assistant 2026.12)."""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

from . import async_get_shared_persistence, async_get_shared_profile_manager
from .const import (
    CONF_DEDUP_WINDOW_MS,
    CONF_DEVICE_ID,
    CONF_HARDWARE_CONFIRMATIONS,
    CONF_MANUAL_PROFILE,
    CONF_MAX_HOLD_SECONDS,
    CONF_MQTT_BASE_TOPIC,
    CONF_MQTT_TOPIC,
    CONF_PROFILE_ID,
    CONF_PROFILE_MODE,
    CONF_RESTORE_ON_REMOVE,
    DEFAULT_DEDUP_WINDOW_MS,
    DEFAULT_MAX_HOLD_SECONDS,
    DEFAULT_MQTT_BASE_TOPIC,
    DOMAIN,
    HANDLER_ACTION_MAPPER,
    HANDLER_DIRECTIONAL_HOLD,
    HW_STATUS_ALREADY_SET,
    HW_STATUS_APPLIED,
    PROFILE_MODE_AUTO,
    PROFILE_MODE_MANUAL,
    SOURCE_TYPE_HA_ATTRIBUTE,
    SOURCE_TYPE_HA_EVENT,
    SOURCE_TYPE_HA_STATE,
    SOURCE_TYPE_MQTT_TOPIC,
    SOURCE_TYPE_MQTT_Z2M,
)
from .device_manager import build_device_context, discover_candidate_devices
from .event_types import STANDARD_BUTTON_EVENT_TYPES, validate_event_attributes, validate_event_type
from .hardware_config import HardwareConfigManager, SettingPlan
from .models import DeviceContext, DeviceProfile
from .profile_manager import (
    ProfileValidationError,
    build_manual_profile_dict,
    parse_profile_dict,
)
from .sources.mqtt_z2m import MqttZ2mHardwareAdapter, resolve_z2m_device_topic

_LOGGER = logging.getLogger(__name__)


def _slugify_id(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_")
    return cleaned or "input_1"


def _parse_mappings_text(raw_text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse line-based mapping syntax: `raw_signal = event_type[:press_count]`.

    Example lines:
      toggle = single_press
      double_click = multi_press:2
      long_press = long_press_start
    """
    mappings: list[dict[str, Any]] = []
    event_types: list[str] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ValueError(f"Line {lineno}: expected 'raw_value = event_type'.")
        left, right = stripped.split("=", 1)
        raw_value = left.strip()
        target = right.strip()
        if not raw_value or not target:
            raise ValueError(f"Line {lineno}: empty raw value or event type.")
        attrs: dict[str, Any] = {}
        if ":" in target:
            event_type, count_str = target.split(":", 1)
            event_type = event_type.strip()
            count = int(count_str.strip())
            attrs["press_count"] = count
        else:
            event_type = target
        validate_event_type(event_type, STANDARD_BUTTON_EVENT_TYPES)
        attrs = validate_event_attributes(event_type, attrs)
        mappings.append(
            {
                "raw_value": raw_value,
                "event_type": event_type,
                "attributes": attrs,
            }
        )
        if event_type not in event_types:
            event_types.append(event_type)
    if not mappings:
        raise ValueError("Provide at least one mapping line (e.g. 'toggle = single_press').")
    return mappings, event_types


def _format_mappings_text(profile: DeviceProfile) -> str:
    """Render first input's mappings back to editable lines for OptionsFlow."""
    if not profile.inputs:
        return ""
    lines: list[str] = []
    for mapping in profile.inputs[0].mappings:
        if "press_count" in mapping.attributes:
            lines.append(
                f"{mapping.raw_value} = {mapping.event_type}:{mapping.attributes['press_count']}"
            )
        else:
            lines.append(f"{mapping.raw_value} = {mapping.event_type}")
    return "\n".join(lines)


class VirtualButtonEventsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config flow for Virtual Button Events."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._device: DeviceContext | None = None
        self._profile: DeviceProfile | None = None
        self._manual_profile_dict: dict[str, Any] | None = None
        self._mqtt_base_topic: str = DEFAULT_MQTT_BASE_TOPIC
        self._mqtt_topic: str = ""
        self._plans: list[SettingPlan] = []
        self._hw_confirmations: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> VirtualButtonEventsOptionsFlow:
        """Return options flow handler (HA 2025.12+/2026.12: no config_entry arg)."""
        return VirtualButtonEventsOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Select an existing physical device from the HA device registry."""
        candidates = discover_candidate_devices(self.hass)
        if not candidates:
            return self.async_abort(reason="no_devices_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID]
            device = build_device_context(self.hass, device_id)
            if device is None:
                errors["base"] = "device_not_found"
            else:
                await self.async_set_unique_id(f"{DOMAIN}_{device.device_id}")
                self._abort_if_unique_id_configured()
                self._device = device
                self._mqtt_base_topic = str(
                    user_input.get(CONF_MQTT_BASE_TOPIC, DEFAULT_MQTT_BASE_TOPIC)
                )
                return await self.async_step_profile()

        device_options = {
            dev.device_id: (
                f"{dev.name}"
                + (f" ({dev.manufacturer} {dev.model_id or dev.model})" if dev.manufacturer else "")
            )
            for dev in candidates
        }
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): vol.In(device_options),
                vol.Optional(
                    CONF_MQTT_BASE_TOPIC, default=DEFAULT_MQTT_BASE_TOPIC
                ): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_profile(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Auto-match or manually select a declarative profile."""
        assert self._device is not None
        profile_manager = await async_get_shared_profile_manager(self.hass)
        matched = profile_manager.match_device(self._device)
        all_profiles = profile_manager.list_profiles(include_manual=True)

        if user_input is not None:
            selection = user_input[CONF_PROFILE_ID]
            self._mqtt_topic = str(user_input.get(CONF_MQTT_TOPIC, "")).strip()
            if selection == PROFILE_MODE_MANUAL:
                return await self.async_step_manual_profile()
            selected = profile_manager.get_profile(selection)
            if selected is not None:
                self._profile = selected
                return await self.async_step_review_hardware()

        options: dict[str, str] = {}
        for prof in matched:
            options[prof.id] = f"[Recommended] {prof.name}"
        for prof in all_profiles:
            if prof.id not in options:
                options[prof.id] = prof.name
        options[PROFILE_MODE_MANUAL] = "Manual profile editor (custom device)"

        default_choice = matched[0].id if matched else PROFILE_MODE_MANUAL
        suggested_topic = resolve_z2m_device_topic(
            self._device, base_topic=self._mqtt_base_topic
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_PROFILE_ID, default=default_choice): vol.In(options),
                vol.Optional(CONF_MQTT_TOPIC, default=suggested_topic): str,
            }
        )
        return self.async_show_form(
            step_id="profile",
            data_schema=schema,
            description_placeholders={
                "device_name": self._device.name,
                "manufacturer": self._device.manufacturer or "unknown",
                "model": self._device.model_id or self._device.model or "unknown",
                "firmware": self._device.sw_version or "unknown",
            },
        )

    async def async_step_manual_profile(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Generic manual profile editor for unsupported devices (no Python required)."""
        assert self._device is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                mappings, event_types = _parse_mappings_text(user_input["mappings_text"])
                profile_id = f"manual_{_slugify_id(self._device.name)}_{self._device.device_id[:8]}"
                input_id = _slugify_id(user_input["input_name"])
                profile_dict = build_manual_profile_dict(
                    profile_id=profile_id,
                    name=user_input["profile_name"].strip() or f"{self._device.name} (Manual)",
                    source_type=user_input["source_type"],
                    input_id=input_id,
                    input_name=user_input["input_name"].strip(),
                    mappings=mappings,
                    event_types=event_types,
                    topic=user_input.get("topic") or None,
                    json_key=user_input.get("json_key") or None,
                    entity_id=user_input.get("entity_id") or None,
                    attribute=user_input.get("attribute") or None,
                    event_name=user_input.get("event_name") or None,
                    handler_type=user_input.get("handler_type", HANDLER_ACTION_MAPPER),
                )
                profile = parse_profile_dict(profile_dict, is_manual=True)
            except (ValueError, ProfileValidationError) as err:
                _LOGGER.warning("Manual profile validation failed: %s", err)
                errors["base"] = "invalid_manual_profile"
            else:
                self._manual_profile_dict = profile_dict
                self._profile = profile
                return await self.async_step_summary()

        source_options = {
            SOURCE_TYPE_MQTT_Z2M: "MQTT / Zigbee2MQTT (JSON action)",
            SOURCE_TYPE_MQTT_TOPIC: "MQTT raw topic",
            SOURCE_TYPE_HA_STATE: "Home Assistant entity state change",
            SOURCE_TYPE_HA_ATTRIBUTE: "Home Assistant entity attribute change",
            SOURCE_TYPE_HA_EVENT: "Home Assistant event bus",
        }
        handler_options = {
            HANDLER_ACTION_MAPPER: "Discrete action mapper",
            HANDLER_DIRECTIONAL_HOLD: "Directional hold/stop state machine",
        }
        schema = vol.Schema(
            {
                vol.Required("profile_name", default=f"{self._device.name} Custom"): str,
                vol.Required("source_type", default=SOURCE_TYPE_MQTT_Z2M): vol.In(source_options),
                vol.Required("input_name", default="Button 1"): str,
                vol.Required(
                    "mappings_text",
                    default=(
                        "single = single_press\n"
                        "double = multi_press:2\n"
                        "hold = long_press_start"
                    ),
                ): str,
                vol.Optional("topic", default=self._mqtt_topic): str,
                vol.Optional("json_key", default="action"): str,
                vol.Optional("entity_id", default=""): str,
                vol.Optional("attribute", default=""): str,
                vol.Optional("event_name", default=""): str,
                vol.Optional("handler_type", default=HANDLER_ACTION_MAPPER): vol.In(
                    handler_options
                ),
            }
        )
        return self.async_show_form(
            step_id="manual_profile",
            data_schema=schema,
            errors=errors,
            description_placeholders={"device_name": self._device.name},
        )

    async def async_step_review_hardware(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: Inspect current HW settings and require explicit user confirmation."""
        assert self._device is not None
        assert self._profile is not None

        if not self._profile.hardware_settings:
            return await self.async_step_summary()

        persistence = await async_get_shared_persistence(self.hass)
        hw_mgr = HardwareConfigManager(persistence)
        topic = resolve_z2m_device_topic(
            self._device,
            base_topic=self._mqtt_base_topic,
            explicit_topic=self._mqtt_topic or None,
        )
        mqtt_adapter = MqttZ2mHardwareAdapter(self.hass, topic)

        if user_input is None:
            self._plans = []
            for spec in self._profile.hardware_settings:
                adapter = mqtt_adapter if spec.source_type == SOURCE_TYPE_MQTT_Z2M else None
                plan = await hw_mgr.async_plan_setting(self._device, spec, adapter)
                self._plans.append(plan)

            schema_dict: dict[Any, Any] = {}
            summary_lines: list[str] = []
            for plan in self._plans:
                status_note = plan.reason
                summary_lines.append(
                    f"- **{plan.spec.id}** ({plan.spec.priority}): {status_note}"
                )
                if plan.spec.writable_via_adapter and plan.supported and plan.needs_change:
                    schema_dict[vol.Optional(f"apply_{plan.spec.id}", default=False)] = bool

            schema_dict[vol.Optional(CONF_RESTORE_ON_REMOVE, default=True)] = bool

            return self.async_show_form(
                step_id="review_hardware",
                data_schema=vol.Schema(schema_dict),
                description_placeholders={
                    "device_name": self._device.name,
                    "profile_name": self._profile.name,
                    "settings_summary": "\n".join(summary_lines),
                },
            )

        # User explicitly answered the confirmation form!
        self._hw_confirmations = {}
        restore_on_remove = bool(user_input.get(CONF_RESTORE_ON_REMOVE, True))
        for plan in self._plans:
            if not (plan.spec.writable_via_adapter and plan.supported and plan.needs_change):
                continue
            approved = bool(user_input.get(f"apply_{plan.spec.id}", False))
            if approved:
                result = await hw_mgr.async_apply_setting(
                    self._device,
                    plan.spec,
                    mqtt_adapter,
                    user_confirmed=True,
                )
                self._hw_confirmations[plan.spec.id] = result.status
                if result.status not in (HW_STATUS_APPLIED, HW_STATUS_ALREADY_SET):
                    _LOGGER.warning(
                        "Hardware config '%s' on '%s' ended with status %s: %s",
                        plan.spec.id,
                        self._device.name,
                        result.status,
                        result.error,
                    )
            else:
                self._hw_confirmations[plan.spec.id] = "rejected_by_user"

        self._restore_on_remove = restore_on_remove
        return await self.async_step_summary()

    async def async_step_summary(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 4: Show inputs, event types, limitations, and create the entry."""
        assert self._device is not None
        assert self._profile is not None

        if user_input is not None:
            persistence = await async_get_shared_persistence(self.hass)
            if self._manual_profile_dict is not None:
                await persistence.async_save_manual_profile(
                    self._profile.id, self._manual_profile_dict
                )

            data: dict[str, Any] = {
                CONF_DEVICE_ID: self._device.device_id,
                CONF_PROFILE_ID: self._profile.id,
                CONF_PROFILE_MODE: (
                    PROFILE_MODE_MANUAL if self._profile.is_manual else PROFILE_MODE_AUTO
                ),
                CONF_MQTT_BASE_TOPIC: self._mqtt_base_topic,
                CONF_MQTT_TOPIC: self._mqtt_topic,
                CONF_HARDWARE_CONFIRMATIONS: dict(self._hw_confirmations),
                CONF_RESTORE_ON_REMOVE: getattr(self, "_restore_on_remove", True),
            }
            if self._manual_profile_dict is not None:
                data[CONF_MANUAL_PROFILE] = self._manual_profile_dict

            return self.async_create_entry(
                title=f"{self._device.name} - {self._profile.name}",
                data=data,
            )

        inputs_text = "\n".join(
            f"- **{inp.name}**: {', '.join(inp.event_types)}"
            for inp in self._profile.inputs
        )
        limitations_text = "\n".join(
            f"- {lim}" for lim in self._profile.limitations
        ) or "- None documented."

        return self.async_show_form(
            step_id="summary",
            data_schema=vol.Schema({}),
            description_placeholders={
                "device_name": self._device.name,
                "profile_name": self._profile.name,
                "inputs_summary": inputs_text,
                "limitations_summary": limitations_text,
            },
        )


class VirtualButtonEventsOptionsFlow(OptionsFlow):
    """Options flow for tuning Virtual Button Events entries (HA 2026.12 compliant)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit topic override, dedup window, hold timeout, and removal restoration."""
        errors: dict[str, str] = {}
        entry = self.config_entry

        current_manual = entry.options.get(CONF_MANUAL_PROFILE) or entry.data.get(
            CONF_MANUAL_PROFILE
        )
        is_manual = isinstance(current_manual, dict)

        if user_input is not None:
            new_options: dict[str, Any] = {
                CONF_MQTT_BASE_TOPIC: user_input[CONF_MQTT_BASE_TOPIC],
                CONF_MQTT_TOPIC: user_input.get(CONF_MQTT_TOPIC, "").strip(),
                CONF_DEDUP_WINDOW_MS: int(user_input[CONF_DEDUP_WINDOW_MS]),
                CONF_MAX_HOLD_SECONDS: float(user_input[CONF_MAX_HOLD_SECONDS]),
                CONF_RESTORE_ON_REMOVE: bool(user_input[CONF_RESTORE_ON_REMOVE]),
            }

            if is_manual and "mappings_text" in user_input:
                try:
                    mappings, event_types = _parse_mappings_text(user_input["mappings_text"])
                    updated_profile = dict(current_manual)
                    inputs_list = list(updated_profile.get("inputs", []))
                    if inputs_list:
                        first = dict(inputs_list[0])
                        first["mappings"] = mappings
                        first["event_types"] = event_types
                        inputs_list[0] = first
                        updated_profile["inputs"] = inputs_list
                    parse_profile_dict(updated_profile, is_manual=True)
                    new_options[CONF_MANUAL_PROFILE] = updated_profile
                    persistence = await async_get_shared_persistence(self.hass)
                    await persistence.async_save_manual_profile(
                        updated_profile["id"], updated_profile
                    )
                except (ValueError, ProfileValidationError) as err:
                    _LOGGER.warning("Invalid updated manual mappings: %s", err)
                    errors["base"] = "invalid_manual_profile"

            if not errors:
                return self.async_create_entry(title="", data=new_options)

        schema_fields: dict[Any, Any] = {
            vol.Optional(
                CONF_MQTT_BASE_TOPIC,
                default=entry.options.get(
                    CONF_MQTT_BASE_TOPIC,
                    entry.data.get(CONF_MQTT_BASE_TOPIC, DEFAULT_MQTT_BASE_TOPIC),
                ),
            ): str,
            vol.Optional(
                CONF_MQTT_TOPIC,
                default=entry.options.get(
                    CONF_MQTT_TOPIC, entry.data.get(CONF_MQTT_TOPIC, "")
                ),
            ): str,
            vol.Optional(
                CONF_DEDUP_WINDOW_MS,
                default=int(
                    entry.options.get(
                        CONF_DEDUP_WINDOW_MS,
                        entry.data.get(CONF_DEDUP_WINDOW_MS, DEFAULT_DEDUP_WINDOW_MS),
                    )
                ),
            ): vol.All(int, vol.Range(min=0, max=5000)),
            vol.Optional(
                CONF_MAX_HOLD_SECONDS,
                default=float(
                    entry.options.get(
                        CONF_MAX_HOLD_SECONDS,
                        entry.data.get(CONF_MAX_HOLD_SECONDS, DEFAULT_MAX_HOLD_SECONDS),
                    )
                ),
            ): vol.All(vol.Coerce(float), vol.Range(min=1.0, max=600.0)),
            vol.Optional(
                CONF_RESTORE_ON_REMOVE,
                default=bool(
                    entry.options.get(
                        CONF_RESTORE_ON_REMOVE,
                        entry.data.get(CONF_RESTORE_ON_REMOVE, True),
                    )
                ),
            ): bool,
        }

        if is_manual:
            manual_prof = parse_profile_dict(current_manual, is_manual=True)
            schema_fields[
                vol.Optional("mappings_text", default=_format_mappings_text(manual_prof))
            ] = str

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema_fields),
            errors=errors,
        )
