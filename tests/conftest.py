"""Shared test helpers, in-memory stores, and HA 2026.12 fakes.

Compatible with both `pytest` and `scripts/run_tests.py` (stdlib-only).
"""

from __future__ import annotations

import copy
import json
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _bootstrap_ha_stubs() -> None:
    """Install minimal HA 2026.12 stubs when running tests outside Home Assistant."""
    if "homeassistant.config_entries" in sys.modules:
        return
    import contextlib

    with contextlib.suppress(ImportError):
        import homeassistant.config_entries  # noqa: F401

        return

    from enum import StrEnum

    ha_mod = types.ModuleType("homeassistant")
    cfg_mod = types.ModuleType("homeassistant.config_entries")
    core_mod = types.ModuleType("homeassistant.core")
    exc_mod = types.ModuleType("homeassistant.exceptions")
    comp_mod = types.ModuleType("homeassistant.components")
    event_mod = types.ModuleType("homeassistant.components.event")
    helpers_mod = types.ModuleType("homeassistant.helpers")
    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
    ep_mod = types.ModuleType("homeassistant.helpers.entity_platform")
    storage_mod = types.ModuleType("homeassistant.helpers.storage")

    class ConfigEntry:
        def __class_getitem__(cls, item):
            return cls

    class ConfigFlow:
        def __init_subclass__(cls, domain: str | None = None, **kwargs):
            super().__init_subclass__(**kwargs)
            cls.domain = domain

    class OptionsFlow:
        pass

    class HomeAssistant:
        pass

    class ConfigEntryNotReady(Exception):
        pass

    def callback(fn):
        return fn

    class EventDeviceClass(StrEnum):
        BUTTON = "button"
        DOORBELL = "doorbell"
        MOTION = "motion"

    class ButtonEventType(StrEnum):
        PRESS_START = "press_start"
        PRESS_END = "press_end"
        SINGLE_PRESS = "single_press"
        MULTI_PRESS = "multi_press"
        LONG_PRESS_START = "long_press_start"
        LONG_PRESS_END = "long_press_end"

    class EventEntity:
        _attr_event_types: ClassVar[list[str]] = []
        extra_state_attributes: ClassVar[dict[str, Any]] = {}

        def __init__(self) -> None:
            self._triggered: list[tuple[str, dict[str, Any]]] = []
            self._state_writes = 0

        async def async_added_to_hass(self) -> None:
            return None

        async def async_will_remove_from_hass(self) -> None:
            return None

        def _trigger_event(
            self,
            event_type: str,
            event_attributes: dict[str, Any] | None = None,
        ) -> None:
            if event_type not in self._attr_event_types:
                raise ValueError(f"Invalid event_type '{event_type}'")
            if not hasattr(self, "_triggered"):
                self._triggered = []
            self._triggered.append((event_type, dict(event_attributes or {})))

        def async_write_ha_state(self) -> None:
            self._state_writes = getattr(self, "_state_writes", 0) + 1

    class FakeDeviceInfo(dict):
        pass

    class Store:
        def __init__(self, hass: Any, version: int, key: str) -> None:
            self.hass = hass
            self.version = version
            self.key = key

        async def async_load(self) -> Any:
            return None

        async def async_save(self, data: Any) -> None:
            return None

    cfg_mod.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    cfg_mod.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    cfg_mod.ConfigFlowResult = dict  # type: ignore[attr-defined]
    cfg_mod.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]
    core_mod.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    core_mod.callback = callback  # type: ignore[attr-defined]
    exc_mod.ConfigEntryNotReady = ConfigEntryNotReady  # type: ignore[attr-defined]
    event_mod.EventDeviceClass = EventDeviceClass  # type: ignore[attr-defined]
    event_mod.ButtonEventType = ButtonEventType  # type: ignore[attr-defined]
    event_mod.ATTR_PRESS_COUNT = "press_count"  # type: ignore[attr-defined]
    event_mod.EventEntity = EventEntity  # type: ignore[attr-defined]
    dr_mod.DeviceInfo = FakeDeviceInfo  # type: ignore[attr-defined]
    dr_mod.async_get = lambda h: h.device_registry  # type: ignore[attr-defined]
    er_mod.async_get = lambda h: h.entity_registry  # type: ignore[attr-defined]

    def _entries_for_device(
        reg: Any,
        device_id: str,
        include_disabled_entities: bool = False,
    ) -> list[Any]:
        return [e for e in reg.entities.values() if e.device_id == device_id]

    er_mod.async_entries_for_device = _entries_for_device  # type: ignore[attr-defined]
    ep_mod.AddEntitiesCallback = Any  # type: ignore[attr-defined]
    storage_mod.Store = Store  # type: ignore[attr-defined]

    sys.modules["homeassistant"] = ha_mod
    sys.modules["homeassistant.config_entries"] = cfg_mod
    sys.modules["homeassistant.core"] = core_mod
    sys.modules["homeassistant.exceptions"] = exc_mod
    sys.modules["homeassistant.components"] = comp_mod
    sys.modules["homeassistant.components.event"] = event_mod
    sys.modules["homeassistant.helpers"] = helpers_mod
    sys.modules["homeassistant.helpers.device_registry"] = dr_mod
    sys.modules["homeassistant.helpers.entity_registry"] = er_mod
    sys.modules["homeassistant.helpers.entity_platform"] = ep_mod
    sys.modules["homeassistant.helpers.storage"] = storage_mod


_bootstrap_ha_stubs()

from custom_components.ha_event_bridge.hardware_config import (  # noqa: E402
    get_nested_value,
    set_nested_payload,
)
from custom_components.ha_event_bridge.persistence import PersistenceManager  # noqa: E402
from custom_components.ha_event_bridge.profile_manager import ProfileManager  # noqa: E402
from scripts.yaml_subset import load_yaml_subset  # noqa: E402

PROFILES_DIR = ROOT / "custom_components" / "ha_event_bridge" / "profiles"
FIXTURES_DIR = ROOT / "tests" / "fixtures"


def load_yaml_profile_file(path: Path) -> dict[str, Any]:
    """Use PyYAML when available, otherwise our strict YAML-subset parser."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(text)
    except ImportError:
        data = load_yaml_subset(text)
    assert isinstance(data, dict), f"Profile {path.name} must be a dict"
    return data


def make_profile_manager() -> ProfileManager:
    """Create a ProfileManager loaded with all real declarative YAML profiles."""
    mgr = ProfileManager(profiles_dir=PROFILES_DIR, loader=load_yaml_profile_file)
    mgr.load_builtin_profiles()
    return mgr


def load_fixture(filename: str) -> dict[str, Any]:
    """Load a verified MQTT payload fixture JSON file."""
    return json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))


class MemoryStore:
    """In-memory async Store implementing Home Assistant's Store interface."""

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] | None = copy.deepcopy(initial)
        self.save_count = 0

    async def async_load(self) -> dict[str, Any] | None:
        return copy.deepcopy(self.data)

    async def async_save(self, data: dict[str, Any]) -> None:
        self.save_count += 1
        self.data = copy.deepcopy(data)


async def make_persistence(
    initial: dict[str, Any] | None = None,
) -> tuple[PersistenceManager, MemoryStore]:
    """Create a loaded PersistenceManager backed by MemoryStore."""
    store = MemoryStore(initial)
    mgr = PersistenceManager(store)
    await mgr.async_load()
    return mgr, store


def _deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], val)
        else:
            target[key] = copy.deepcopy(val)


class FakeHardwareAdapter:
    """Configurable in-memory hardware config adapter for safety workflow tests."""

    def __init__(
        self,
        initial_state: dict[str, Any],
        *,
        fail_read: bool = False,
        fail_write: bool = False,
        revert_paths: dict[str, Any] | None = None,
    ) -> None:
        self.state: dict[str, Any] = copy.deepcopy(initial_state)
        self.fail_read = fail_read
        self.fail_write = fail_write
        self.revert_paths = revert_paths or {}
        self.write_log: list[tuple[str, Any]] = []
        self.read_log: list[str] = []

    async def async_read_setting(self, setting_path: str) -> Any:
        self.read_log.append(setting_path)
        if self.fail_read:
            raise TimeoutError("device unavailable")
        found, val = get_nested_value(self.state, setting_path)
        if not found:
            raise KeyError(f"Setting '{setting_path}' not present")
        return copy.deepcopy(val)

    async def async_write_setting(self, setting_path: str, value: Any) -> None:
        self.write_log.append((setting_path, copy.deepcopy(value)))
        if self.fail_write:
            raise RuntimeError("write rejected")
        if setting_path in self.revert_paths:
            # Simulate firmware bug reverting the write (e.g. MINI-ZB2GS v1.1.2)
            reverted = set_nested_payload(setting_path, self.revert_paths[setting_path])
            _deep_merge(self.state, reverted)
            return
        _deep_merge(self.state, set_nested_payload(setting_path, value))


@dataclass
class FakeReceiveMessage:
    """Minimal replica of HA 2026.12 mqtt.models.ReceiveMessage."""

    topic: str
    payload: str | bytes
    qos: int = 0
    retain: bool = False


class FakeMqttBroker:
    """In-memory MQTT broker modeling HA 2026.12 subscribe(msg) and publish."""

    def __init__(self) -> None:
        self.subs: dict[str, list[Any]] = {}
        self.published: list[tuple[str, str, int, bool]] = []
        self.unsub_count = 0

    async def async_subscribe(self, hass: Any, topic: str, callback: Any, qos: int = 0):
        self.subs.setdefault(topic, []).append(callback)

        def _unsub() -> None:
            self.unsub_count += 1
            lst = self.subs.get(topic, [])
            if callback in lst:
                lst.remove(callback)

        return _unsub

    async def async_publish(
        self, hass: Any, topic: str, payload: str, qos: int = 0, retain: bool = False
    ) -> None:
        self.published.append((topic, payload, qos, retain))

    def emit(self, topic: str, payload: str | bytes) -> None:
        msg = FakeReceiveMessage(topic=topic, payload=payload)
        for cb in list(self.subs.get(topic, ())):
            cb(msg)


@dataclass
class FakeState:
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeEvent:
    event_type: str
    data: dict[str, Any]


class FakeBus:
    def __init__(self) -> None:
        self.listeners: dict[str, list[Any]] = {}

    def async_listen(self, event_type: str, callback: Any):
        self.listeners.setdefault(event_type, []).append(callback)

        def _unsub() -> None:
            lst = self.listeners.get(event_type, [])
            if callback in lst:
                lst.remove(callback)

        return _unsub

    def fire(self, event_type: str, data: dict[str, Any]) -> None:
        ev = FakeEvent(event_type=event_type, data=data)
        for cb in list(self.listeners.get(event_type, ())):
            cb(ev)


@dataclass
class FakeDeviceEntry:
    id: str
    name: str
    identifiers: set[tuple[str, str]]
    manufacturer: str | None = None
    model: str | None = None
    model_id: str | None = None
    sw_version: str | None = None
    name_by_user: str | None = None
    config_entry_id: str | None = None


class FakeDeviceRegistryView:
    """Mirrors HA 2026.12 `DeviceRegistry.devices`: iterate entries directly.

    Mapping-style access (`.values()`, id membership) is deprecated upstream;
    `__contains__` still accepts ids for test convenience.
    """

    def __init__(self, devices: dict[str, FakeDeviceEntry]) -> None:
        self._devices = devices

    def __iter__(self):
        return iter(self._devices.values())

    def __len__(self) -> int:
        return len(self._devices)

    def __contains__(self, obj: object) -> bool:
        if isinstance(obj, FakeDeviceEntry):
            return self._devices.get(obj.id) == obj
        if isinstance(obj, str):
            return obj in self._devices
        return False


@dataclass
class FakeEntityEntry:
    entity_id: str
    platform: str
    config_entry_id: str
    device_id: str


class FakeDeviceRegistry:
    def __init__(self, devices: list[FakeDeviceEntry]) -> None:
        self._devices: dict[str, FakeDeviceEntry] = {d.id: d for d in devices}

    @property
    def devices(self) -> FakeDeviceRegistryView:
        return FakeDeviceRegistryView(self._devices)

    def async_get(self, device_id: str) -> FakeDeviceEntry | None:
        return self._devices.get(device_id)


class FakeEntityRegistry:
    def __init__(self, entities: list[FakeEntityEntry]) -> None:
        self.entities: dict[str, FakeEntityEntry] = {e.entity_id: e for e in entities}

    def async_remove(self, entity_id: str) -> None:
        self.entities.pop(entity_id, None)


class FakeConfigEntry:
    def __init__(self, entry_id: str, domain: str) -> None:
        self.entry_id = entry_id
        self.domain = domain


class FakeConfigEntries:
    def __init__(self, entries: list[FakeConfigEntry]) -> None:
        self._entries = {e.entry_id: e for e in entries}

    def async_get_entry(self, entry_id: str) -> FakeConfigEntry | None:
        return self._entries.get(entry_id)


class FakeLoop:
    """Event loop stub: `call_soon_threadsafe` runs the callback synchronously."""

    def call_soon_threadsafe(self, fn: Any, *args: Any) -> None:
        fn(*args)


class FakeHass:
    def __init__(
        self,
        *,
        devices: list[FakeDeviceEntry] | None = None,
        entities: list[FakeEntityEntry] | None = None,
        config_entries: list[FakeConfigEntry] | None = None,
    ) -> None:
        self.bus = FakeBus()
        self.data: dict[str, Any] = {}
        self.loop = FakeLoop()
        self.device_registry = FakeDeviceRegistry(devices or [])
        self.entity_registry = FakeEntityRegistry(entities or [])
        self.config_entries = FakeConfigEntries(config_entries or [])


def install_ha_registry_stubs(hass: FakeHass) -> None:
    """Install lightweight HA helper stubs so device_manager & event tests run offline."""
    ha_mod = types.ModuleType("homeassistant")
    helpers_mod = types.ModuleType("homeassistant.helpers")
    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")

    def dr_async_get(_hass: Any) -> FakeDeviceRegistry:
        return _hass.device_registry

    class FakeDeviceInfo(dict):
        pass

    dr_mod.async_get = dr_async_get  # type: ignore[attr-defined]
    dr_mod.DeviceInfo = FakeDeviceInfo  # type: ignore[attr-defined]

    def er_async_get(_hass: Any) -> FakeEntityRegistry:
        return _hass.entity_registry

    def er_async_entries_for_device(
        reg: FakeEntityRegistry, device_id: str, include_disabled_entities: bool = False
    ) -> list[FakeEntityEntry]:
        return [e for e in reg.entities.values() if e.device_id == device_id]

    er_mod.async_get = er_async_get  # type: ignore[attr-defined]
    er_mod.async_entries_for_device = er_async_entries_for_device  # type: ignore[attr-defined]

    sys.modules.setdefault("homeassistant", ha_mod)
    sys.modules["homeassistant.helpers"] = helpers_mod
    sys.modules["homeassistant.helpers.device_registry"] = dr_mod
    sys.modules["homeassistant.helpers.entity_registry"] = er_mod
