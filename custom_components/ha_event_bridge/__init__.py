"""HA Event Bridge integration entry point (Home Assistant 2026.12)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import (
    CONF_DEDUP_WINDOW_MS,
    CONF_DEVICE_ID,
    CONF_MANUAL_PROFILE,
    CONF_MAX_HOLD_SECONDS,
    CONF_MQTT_BASE_TOPIC,
    CONF_MQTT_TOPIC,
    CONF_PROFILE_ID,
    CONF_RESTORE_ON_REMOVE,
    CONF_SOURCE_OVERRIDES,
    DEFAULT_DEDUP_WINDOW_MS,
    DEFAULT_MAX_HOLD_SECONDS,
    DEFAULT_MQTT_BASE_TOPIC,
    DOMAIN,
    PLATFORMS,
)
from .device_manager import (
    DeviceManager,
    build_device_context,
    remove_own_entities_for_device,
)
from .event_publisher import EventPublisher
from .handlers import HandlerManager
from .hardware_config import HardwareConfigManager
from .models import DeviceContext, DeviceProfile
from .persistence import PersistenceManager
from .profile_manager import ProfileManager, parse_profile_dict
from .sources import DataSourceManager

_LOGGER = logging.getLogger(__name__)


def _build_schedule_fn(
    hass: HomeAssistant,
) -> Callable[[float, Callable[[], None]], Callable[[], None]] | None:
    """Build the handler timer scheduler from the HA event loop, if available."""
    loop = getattr(hass, "loop", None)
    if loop is None:
        _LOGGER.warning("Home Assistant loop unavailable; timer-based synthesis disabled.")
        return None
    return lambda delay_s, fn: loop.call_later(delay_s, fn).cancel


@dataclass
class HaEventBridgeRuntimeData:
    """Typed runtime data stored on `ConfigEntry.runtime_data`."""

    device: DeviceContext
    profile: DeviceProfile
    profile_manager: ProfileManager
    persistence: PersistenceManager
    device_manager: DeviceManager
    event_publisher: EventPublisher
    handler_manager: HandlerManager
    source_manager: DataSourceManager
    hardware_config: HardwareConfigManager


type HaEventBridgeConfigEntry = ConfigEntry[HaEventBridgeRuntimeData]


async def async_get_shared_persistence(hass: HomeAssistant) -> PersistenceManager:
    """Return a shared PersistenceManager stored in hass.data[DOMAIN]."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    persistence: PersistenceManager | None = domain_data.get("persistence")
    if persistence is None:
        persistence = PersistenceManager.create_ha_store(hass)
        await persistence.async_load()
        domain_data["persistence"] = persistence
    return persistence


async def async_get_shared_profile_manager(hass: HomeAssistant) -> ProfileManager:
    """Return a shared ProfileManager with built-in and manual profiles loaded."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    manager: ProfileManager | None = domain_data.get("profile_manager")
    if manager is None:
        manager = ProfileManager()
        await hass.async_add_executor_job(manager.load_builtin_profiles)
        domain_data["profile_manager"] = manager
    persistence = await async_get_shared_persistence(hass)
    manager.load_manual_profiles(persistence.list_manual_profiles())
    return manager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaEventBridgeConfigEntry,
) -> bool:
    """Set up a HA Event Bridge device entry from config entry."""
    device_id: str = entry.data[CONF_DEVICE_ID]
    device = build_device_context(hass, device_id)
    if device is None:
        raise ConfigEntryNotReady(
            f"Target device '{device_id}' is not yet available in the device registry."
        )

    persistence = await async_get_shared_persistence(hass)
    profile_manager = await async_get_shared_profile_manager(hass)

    manual_raw = entry.options.get(CONF_MANUAL_PROFILE) or entry.data.get(CONF_MANUAL_PROFILE)
    profile_id: str | None = entry.options.get(CONF_PROFILE_ID) or entry.data.get(CONF_PROFILE_ID)

    profile: DeviceProfile | None = None
    if isinstance(manual_raw, dict):
        profile = parse_profile_dict(manual_raw, is_manual=True)
        profile_manager.register_manual_profile(profile)
    elif profile_id:
        profile = profile_manager.get_profile(profile_id)

    if profile is None:
        raise ConfigEntryNotReady(
            f"Profile '{profile_id}' could not be loaded for device '{device.name}'."
        )

    event_publisher = EventPublisher(device.device_id)
    for input_spec in profile.inputs:
        effective_types = profile_manager.effective_event_types(input_spec, device.sw_version)
        event_publisher.register_input(input_spec.id, effective_types)

    dedup_ms = int(
        entry.options.get(
            CONF_DEDUP_WINDOW_MS,
            entry.data.get(CONF_DEDUP_WINDOW_MS, DEFAULT_DEDUP_WINDOW_MS),
        )
    )
    max_hold = float(
        entry.options.get(
            CONF_MAX_HOLD_SECONDS,
            entry.data.get(CONF_MAX_HOLD_SECONDS, DEFAULT_MAX_HOLD_SECONDS),
        )
    )

    device_manager = DeviceManager(device)
    handler_manager = HandlerManager(
        device=device,
        profile=profile,
        publisher=event_publisher,
        dedup_window_ms=dedup_ms,
        max_hold_seconds=max_hold,
        schedule_fn=_build_schedule_fn(hass),
    )
    device_manager.subscribe_availability(handler_manager.on_availability_change)

    mqtt_base_topic = str(
        entry.options.get(
            CONF_MQTT_BASE_TOPIC,
            entry.data.get(CONF_MQTT_BASE_TOPIC, DEFAULT_MQTT_BASE_TOPIC),
        )
    )
    mqtt_topic = entry.options.get(CONF_MQTT_TOPIC) or entry.data.get(CONF_MQTT_TOPIC)
    source_overrides = entry.options.get(CONF_SOURCE_OVERRIDES) or entry.data.get(
        CONF_SOURCE_OVERRIDES
    )

    source_manager = DataSourceManager(
        hass,
        device,
        profile,
        mqtt_base_topic=mqtt_base_topic,
        mqtt_topic_override=mqtt_topic,
        source_overrides=source_overrides,
    )
    hardware_config = HardwareConfigManager(persistence)

    entry.runtime_data = HaEventBridgeRuntimeData(
        device=device,
        profile=profile,
        profile_manager=profile_manager,
        persistence=persistence,
        device_manager=device_manager,
        event_publisher=event_publisher,
        handler_manager=handler_manager,
        source_manager=source_manager,
        hardware_config=hardware_config,
    )

    await persistence.async_set_device_record(
        device.device_id,
        {
            "config_entry_id": entry.entry_id,
            "profile_id": profile.id,
            "profile_version": profile.version,
            "device_name": device.name,
        },
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    await source_manager.async_start(
        on_signal=handler_manager.handle_signal,
        on_availability=device_manager.set_available,
    )

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: HaEventBridgeConfigEntry,
) -> bool:
    """Unload a HA Event Bridge entry and clean up all listeners/handlers."""
    runtime: HaEventBridgeRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        await runtime.source_manager.async_stop()
        runtime.handler_manager.cleanup()
        runtime.event_publisher.clear()

    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(
    hass: HomeAssistant,
    entry: HaEventBridgeConfigEntry,
) -> None:
    """Reload config entry cleanly when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: HaEventBridgeConfigEntry,
) -> None:
    """Handle device removal: remove only own entities and restore hardware safely."""
    device_id: str | None = entry.data.get(CONF_DEVICE_ID)
    if not device_id:
        return

    persistence = await async_get_shared_persistence(hass)
    keep_settings = not bool(
        entry.options.get(CONF_RESTORE_ON_REMOVE, entry.data.get(CONF_RESTORE_ON_REMOVE, True))
    )

    # Restore hardware configuration if snapshots exist for this device.
    snapshots = persistence.get_device_snapshots(device_id)
    if snapshots:
        runtime: HaEventBridgeRuntimeData | None = getattr(entry, "runtime_data", None)
        adapters = runtime.source_manager.hardware_adapters if runtime is not None else {}
        if not adapters:
            # Build minimal MQTT/Z2M adapter if snapshots exist during cold removal.
            device = build_device_context(hass, device_id)
            if device is not None:
                from .const import SOURCE_TYPE_MQTT_Z2M
                from .sources.mqtt_z2m import MqttZ2mHardwareAdapter, resolve_z2m_device_topic

                topic = resolve_z2m_device_topic(
                    device,
                    base_topic=str(
                        entry.options.get(
                            CONF_MQTT_BASE_TOPIC,
                            entry.data.get(CONF_MQTT_BASE_TOPIC, DEFAULT_MQTT_BASE_TOPIC),
                        )
                    ),
                    explicit_topic=entry.options.get(CONF_MQTT_TOPIC)
                    or entry.data.get(CONF_MQTT_TOPIC),
                )
                adapters = {SOURCE_TYPE_MQTT_Z2M: MqttZ2mHardwareAdapter(hass, topic)}

        hw_mgr = HardwareConfigManager(persistence)
        results = await hw_mgr.async_restore_device(
            device_id,
            adapters,
            keep_settings=keep_settings,
        )
        for res in results:
            if res.error:
                _LOGGER.warning(
                    "Hardware restore issue for device '%s' setting '%s' (%s): %s",
                    device_id,
                    res.setting_id,
                    res.status,
                    res.error,
                )

    # Remove ONLY virtual entities created by this integration (never touch native device/entities).
    remove_own_entities_for_device(hass, entry.entry_id, device_id)
    await persistence.async_remove_device_record(device_id)
