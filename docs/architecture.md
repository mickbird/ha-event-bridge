# Architecture Overview

Virtual Button Events separates declarative device definitions, source adapters, reusable event handlers, hardware safety, persistence, and Home Assistant entity integration into distinct modules.

## Components

| Component | Module | Responsibility |
| --- | --- | --- |
| Device Manager | `device_manager.py` | Resolves existing HA `DeviceEntry` objects, produces `DeviceInfo(identifiers=...)` without duplicating devices or mutating native metadata, tracks availability, and removes only own entities on removal. |
| Profile Manager | `profile_manager.py` | Discovers and validates YAML/JSON profiles, matches devices by integration/manufacturer/exact `model_id`/firmware, manages persisted manual profiles, and narrows effective event types based on known firmware. |
| Data Source Manager | `sources/` | Instantiates and manages one or more source adapters per device (`mqtt_z2m`, `mqtt_topic`, `ha_state`, `ha_attribute`, `ha_event`) using HA 2026.12 APIs (`ReceiveMessage`, event bus, state tracking). |
| Hardware Config Manager | `hardware_config.py` | Executes the mandatory 7-step safety workflow (read → verify → snapshot → confirm → write → readback verify → restore), detects manual user conflicts, and queues failed/pending restorations persistently. |
| Handler Manager | `handlers/` | Instantiates reusable event handlers (`action_mapper`, `directional_hold`), groups stateful inputs sharing stop signals, handles deduplication/timeouts/disconnect resets, and cleans up on reload/removal. |
| Event Publisher | `event_publisher.py` | Validates every event against HA 2026.12 `ButtonEventType` rules and entity declarations, rejects deprecated types/attributes, and dispatches events independently per input entity. |
| Persistence Manager | `persistence.py` | Wraps `homeassistant.helpers.storage.Store` for device records, manual profiles, hardware setting snapshots, and pending restoration operations. |
| Event Platform | `event.py` | Implements `VirtualButtonEventEntity` (`EventEntity`, `EventDeviceClass.BUTTON`, `RestoreEntity`) subscribing to `EventPublisher` and `DeviceManager` availability. |
| Config / Options Flow | `config_flow.py` | Guides users through device selection, profile auto-matching, generic manual profile editing, explicit hardware configuration review/confirmation, and options tuning (HA 2026.12 read-only `OptionsFlow.config_entry`). |

## Dependency Direction

```text
models.py / const.py / event_types.py   (pure zero-internal-import foundations)
        ▲
        ├── persistence.py
        ├── event_publisher.py
        ├── profile_manager.py
        ├── sources/ (base, mqtt_z2m, ha_state, ha_event, manager)
        ├── hardware_config.py
        ├── handlers/ (base, action_mapper, directional_hold, registry)
        └── device_manager.py
                ▲
                └── __init__.py / event.py / config_flow.py
```

## HA 2026.12 Event Model

All virtual entities use the `event` domain with `EventDeviceClass.BUTTON` and the standardized two-layer `ButtonEventType` vocabulary:

- **Physical layer**: `press_start`, `press_end`
- **Gesture layer**: `single_press`, `multi_press` (requires integer `press_count >= 2`), `long_press_start`, `long_press_end`

Deprecated identifiers (`multi_press_ongoing`, `multi_press_end`, `multi_press_count`) are explicitly rejected by `event_types.py` and `EventPublisher`.
