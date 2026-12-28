# Supported Devices & Known Limitations

## SONOFF `MINI-ZBDIM`
- **Reference**: https://www.zigbee2mqtt.io/devices/MINI-ZBDIM.html
- **Profile**: `sonoff_mini_zbdim.yaml`
- **Virtual entities**: 1 (`External Switch`)
- **Verified exposes**: `light` (`state`, `brightness`), `current`, `voltage`, `power`, `external_trigger_mode` (`edge`, `pulse`, `double pulse`, `triple pulse`).
- **Not supported**: `detach_relay_mode`, `following(on)`, `following(off)`.
- **Key limitations**:
  - No native decoupled physical switch `action` property is documented in Zigbee2MQTT.
  - Requires manual Z2M device option `state_action: true` (cannot be set via MQTT `/set`).
  - `state_action` echoes **both** physical and remote state changes; emitted `single_press` events are marked `software_inferred: true` and `source_distinguishes_physical: false`.
  - No `multi_press`, `long_press_start`, `press_start`, or `press_end` events are fabricated.

## SONOFF `ZBMINIR2`
- **Reference**: https://www.zigbee2mqtt.io/devices/ZBMINIR2.html
- **Profile**: `sonoff_zbminir2.yaml`
- **Virtual entities**: 1 (`External Switch`) — all five actions (`toggle`, `double_click`, `long_press`, `switch_on`, `switch_off`) belong to the same S1/S2 physical input.
- **Event mapping**:
  - `toggle`, `switch_on`, `switch_off` → `single_press` (with `switch_state` attribute for follow modes)
  - `double_click` → `multi_press` (`press_count: 2`, firmware >= `1.1.0`)
  - `long_press` → `long_press_start` (firmware >= `1.1.0`)
- **Hardware settings**: `detach_relay_mode: true` (required), `external_trigger_mode: pulse` (preferred for momentary switches; keep `edge` for rocker switches).
- **Key limitations**:
  - No separate hardware press-start or button-release signal (`press_start`, `press_end`, `long_press_end` are NOT emitted).
  - Pulse mode multi-click detection may introduce ~400–500 ms debounce delay on single press.

## SONOFF `MINI-ZB2GS`
- **Reference**: https://www.zigbee2mqtt.io/devices/MINI-ZB2GS.html
- **Profile**: `sonoff_mini_zb2gs.yaml`
- **Virtual entities**: 2 independent entities (`Channel 1`, `Channel 2`) linked to the **same existing physical device**.
- **Event mapping**: symmetric per channel (`*_l1` → `channel_1`, `*_l2` → `channel_2`); `double_click_l*`, `long_press_l*`, `switch_on_l*`, and `switch_off_l*` are gated behind firmware >= `1.1.2`.
- **Hardware settings** (configured & restored independently per channel):
  - `detach_relay_mode.detach_relay_outlet1` / `detach_relay_outlet2` → `"ENABLE"` (required)
  - `external_trigger_mode_l1` / `external_trigger_mode_l2` → `"pulse"` (preferred)
- **Key limitations**:
  - Known community issue: on firmware `v1.1.2` with some Zigbee2MQTT versions, `detach_relay_mode` writes may revert to `DISABLE`. Post-write readback verification catches and reports this safely.
  - `MINI-ZB2GS-L` (no-neutral variant) is intentionally **not** auto-matched until hardware-verified.

## IKEA `E1743` (TRÅDFRI On/Off Switch)
- **Reference**: https://www.zigbee2mqtt.io/devices/E1743.html
- **Profile**: `ikea_e1743.yaml`
- **Why E1743 instead of E1524/E1810**: The 5-button `E1524/E1810` publishes `brightness_up_hold` / `brightness_up_release`, whereas the 2-button `E1743` publishes the exact verified `on`, `off`, `brightness_move_up`, `brightness_move_down`, and shared `brightness_stop` actions.
- **Virtual entities**: 2 independent entities (`On Button (I)`, `Off Button (O)`) sharing one `directional_hold` handler instance.
- **Hardware settings**: None required.
- **Key limitations**: `long_press_end` is marked `software_inferred: true` because `brightness_stop` carries no button identifier. Stale active state is cleared on disconnect, reload, direction change, or timeout (`max_hold_seconds`).
