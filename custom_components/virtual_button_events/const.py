"""Constants for the Virtual Button Events integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "virtual_button_events"
PLATFORMS: Final = ["event"]

# Storage
STORAGE_VERSION: Final = 1
STORAGE_KEY: Final = f"{DOMAIN}.state"

# Config entry data keys
CONF_DEVICE_ID: Final = "device_id"
CONF_PROFILE_ID: Final = "profile_id"
CONF_PROFILE_MODE: Final = "profile_mode"
CONF_SOURCE_OVERRIDES: Final = "source_overrides"
CONF_HARDWARE_CONFIRMATIONS: Final = "hardware_confirmations"
CONF_SELECTED_CHANNELS: Final = "selected_channels"
CONF_MANUAL_PROFILE: Final = "manual_profile"
CONF_RESTORE_ON_REMOVE: Final = "restore_on_remove"
CONF_MQTT_BASE_TOPIC: Final = "mqtt_base_topic"
CONF_MQTT_TOPIC: Final = "mqtt_topic"
CONF_DEDUP_WINDOW_MS: Final = "dedup_window_ms"
CONF_MAX_HOLD_SECONDS: Final = "max_hold_seconds"

# Profile modes
PROFILE_MODE_AUTO: Final = "auto"
PROFILE_MODE_MANUAL: Final = "manual"

# Source types
SOURCE_TYPE_MQTT_Z2M: Final = "mqtt_z2m"
SOURCE_TYPE_MQTT_TOPIC: Final = "mqtt_topic"
SOURCE_TYPE_HA_STATE: Final = "ha_state"
SOURCE_TYPE_HA_ATTRIBUTE: Final = "ha_attribute"
SOURCE_TYPE_HA_EVENT: Final = "ha_event"

SUPPORTED_SOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {
        SOURCE_TYPE_MQTT_Z2M,
        SOURCE_TYPE_MQTT_TOPIC,
        SOURCE_TYPE_HA_STATE,
        SOURCE_TYPE_HA_ATTRIBUTE,
        SOURCE_TYPE_HA_EVENT,
    }
)

# Handler types
HANDLER_ACTION_MAPPER: Final = "action_mapper"
HANDLER_DIRECTIONAL_HOLD: Final = "directional_hold"

SUPPORTED_HANDLER_TYPES: Final[frozenset[str]] = frozenset(
    {
        HANDLER_ACTION_MAPPER,
        HANDLER_DIRECTIONAL_HOLD,
    }
)

# Hardware setting priority levels
PRIORITY_REQUIRED: Final = "required"
PRIORITY_PREFERRED: Final = "preferred"
PRIORITY_OPTIONAL: Final = "optional"

# Hardware operation / restoration states
HW_STATUS_PENDING: Final = "pending"
HW_STATUS_ALREADY_SET: Final = "already_set"
HW_STATUS_APPLIED: Final = "applied"
HW_STATUS_FAILED: Final = "failed"
HW_STATUS_RESTORED: Final = "restored"
HW_STATUS_RESTORE_PENDING: Final = "restore_pending"
HW_STATUS_RESTORE_FAILED: Final = "restore_failed"
HW_STATUS_CONFLICT: Final = "conflict"
HW_STATUS_KEPT: Final = "kept"

# Defaults
DEFAULT_MQTT_BASE_TOPIC: Final = "zigbee2mqtt"
DEFAULT_DEDUP_WINDOW_MS: Final = 0
DEFAULT_MAX_HOLD_SECONDS: Final = 60.0
DEFAULT_HW_READ_TIMEOUT: Final = 10.0

# Signal payload keys
ATTR_RAW_SIGNAL: Final = "raw_signal"
ATTR_SOURCE_TYPE: Final = "source_type"
ATTR_SOURCE_SIGNAL: Final = "source_signal"
ATTR_SWITCH_STATE: Final = "switch_state"
