# Declarative Device Profiles

Profiles live in `custom_components/virtual_button_events/profiles/` as YAML files (JSON is also supported by `ProfileManager`). Adding a new device requires **no Python changes** when an existing handler (`action_mapper` or `directional_hold`) covers its signal pattern.

## Schema Reference

```yaml
id: vendor_model               # Required unique profile ID
version: "1.0.0"               # Required version string
name: "Vendor Model Name"      # Required display name
description: "..."             # Optional description
documentation_url: "https://..." # Optional official reference URL

match:
  manufacturers: ["SONOFF"]    # Case-insensitive exact match
  model_ids: ["MODEL-X"]       # Preferred exact match (prevents variant collisions like -L)
  models: ["MODEL-X"]          # Exact fallback when model_id is absent
  integrations: ["mqtt"]       # Native integration domain(s)
  firmware:                    # Optional constraint
    min_version: "1.0.0"
    max_version: "2.9.9"

sources:
  - id: z2m_json_action
    type: mqtt_z2m             # mqtt_z2m | mqtt_topic | ha_state | ha_attribute | ha_event
    json_key: action           # Field to extract from JSON payload or event data
    topic_suffix: null         # Optional MQTT suffix (e.g. "action")
    topic: null                # Optional explicit full MQTT topic
    entity_id: null            # For ha_state / ha_attribute
    attribute: null            # For ha_attribute
    event_type: null           # For ha_event
    ignore_empty: true         # Suppress empty clear payloads ("")
    ignore_values: []          # Optional list of ignored string values

inputs:
  - id: channel_1              # Unique per profile; becomes one independent EventEntity
    name: "Channel 1"
    translation_key: channel_1 # Matches strings.json / translations/*.json
    channel: l1                # Optional metadata
    source_ids:
      - z2m_json_action
    event_types:               # Only verified standard HA 2026.12 ButtonEventType values
      - single_press
      - multi_press
      - long_press_start
    software_inferred_events: [] # Explicitly flag any inferred event types
    handler:
      type: action_mapper      # action_mapper | directional_hold
      params:
        dedup_window_ms: 80
    mappings:
      - raw_value: toggle_l1
        event_type: single_press
      - raw_value: double_click_l1
        event_type: multi_press
        min_firmware: "1.1.2"
        attributes:
          press_count: 2       # Required integer >= 2 for multi_press
    limitations:
      - "Document any input-specific limitations."

hardware_settings:
  - id: detach_relay_outlet1
    setting_path: detach_relay_mode.detach_relay_outlet1  # Supports nested dot paths!
    desired_value: ENABLE
    allowed_values: [ENABLE, DISABLE]
    priority: required         # required | preferred | optional
    source_type: mqtt_z2m
    channel: l1
    min_firmware: null
    restore_on_remove: true
    writable_via_adapter: true
    description: "Human-readable explanation shown in the confirmation step."
    manual_instruction: null   # Shown when writable_via_adapter: false

limitations:
  - "Device-wide known limitations."

hardware_validation_notes:
  - "Items requiring verification on physical hardware."
```

## Example: Creating a Profile with `directional_hold`

Use `directional_hold` when a remote emits discrete clicks plus directional move-start signals (`brightness_move_up`, `brightness_move_down`) and a shared stop signal (`brightness_stop`). Give every button on the same remote the same `group_id` so they share hold-direction state:

```yaml
handler:
  type: directional_hold
  params:
    group_id: my_remote_hold
    max_hold_seconds: 60
    dedup_window_ms: 80
    click_signals:
      "on": button_on
      "off": button_off
    move_signals:
      brightness_move_up:
        direction: up
        input_id: button_on
      brightness_move_down:
        direction: down
        input_id: button_off
    stop_signals:
      - brightness_stop
```

## Manual Profile Editor (UI)

For devices without a built-in YAML profile, choose **Manual profile editor** during integration setup. Use one mapping per line:

```text
toggle = single_press
double_click = multi_press:2
long_press = long_press_start
```

Manual profiles are validated immediately against HA 2026.12 event type rules and persisted via Home Assistant `Store`.
