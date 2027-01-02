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

## IKEA `E2002` (STYRBAR Remote Control)
- **Reference**: https://www.zigbee2mqtt.io/devices/E2001_E2002_E2313.html
- **Profile**: `ikea_e2002.yaml`
- **Family coverage**: Zigbee2MQTT documents the remote under the model designation `E2001`/`E2002`/`E2313` ("STYRBAR remote control"); the profile matches all three identically.
- **Virtual entities**: 4 independent entities — `On Button (I)` and `Off Button (O)` share one `directional_hold` handler instance; `Left Arrow (<)` and `Right Arrow (>)` use independent `action_mapper` handlers.
- **Event mapping**:
  - `on` → `button_on` `single_press`; long press → `brightness_move_up` + shared `brightness_stop` → `long_press_start` / software-inferred `long_press_end`.
  - `off` → `button_off` `single_press`; long press → `brightness_move_down` + shared `brightness_stop` → `long_press_start` / software-inferred `long_press_end`.
  - `arrow_*_click` → `arrow_*` `single_press`; `arrow_*_hold` → `long_press_start`; `arrow_*_release` → `long_press_end` (hardware-reported, never software-inferred).
- **Hardware settings**: None required. Documentation verified on E2313 firmware `2.4.17` against Zigbee2MQTT `v2.4.16` with no mapping differences, so no firmware gating is declared.
- **Key limitations**:
  - ON/OFF buttons are heavily debounced at firmware level and cannot be double-pressed (no `multi_press`).
  - Arrow double press sends **two identical `arrow_*_click` frames immediately** with no click count, so it is indistinguishable from two single presses; the arrow mappers use `dedup_window_ms: 0` so both frames are reported.
  - `brightness_stop` is shared between ON/OFF; release attribution relies on tracking the active hold direction.

## EnOcean `PTM 215Z` (Green Power Pushbutton)
- **Reference**: https://www.zigbee2mqtt.io/devices/PTM_215Z.html
- **Profile**: `enocean_ptm_215z.yaml`
- **Physical buttons**: 4 (`1 = A0` top left, `2 = A1` bottom left, `3 = B0` top right, `4 = B1` bottom right); a press is registered by holding the contact and then pushing the energy bar.
- **Virtual entities**: 6 independent entities — the four single buttons plus the two documented combinations (`press_1_and_3` / `release_1_and_3` = A0 + B0, `press_2_and_4` / `release_2_and_4` = A1 + B1).
- **Event mapping**: `press_*` → `press_start` and `release_*` → `press_end` are hardware frames. Because the hardware transmits **no hold frame**, holding a button for at least `long_press_threshold_ms` (1000 ms) synthesizes `long_press_start` at the threshold and `long_press_end` at release; both are marked `software_inferred: true` and carry `threshold_ms` / `hold_duration_ms`. Short presses keep emitting the hardware `press_end` unchanged. `single_press` and `multi_press` are never fabricated.
- **Lost-release watchdog**: the device may fail to transmit the release frame (low battery / lost Green Power frame) and may retransmit press frames while held. Repeated press frames never restart an active hold window or re-fire `long_press_start`; if no release arrives within `long_press_max_hold_ms` (5000 ms) after `long_press_start`, a watchdog synthesizes `long_press_end` carrying `timeout: true`, and a late hardware release is then discarded.
- **Hardware settings**: None — the `action` value is read-only (no `/get` or `/set` endpoints).
- **Key limitations**:
  - `long_press_start` / `long_press_end` are software-synthesized from press/release timing, not reported by the hardware; the 1000 ms threshold and the 5000 ms release watchdog are profile parameters pending hardware validation.
  - The documented `press_energy_bar` action is intentionally not mapped to any virtual entity.
  - Whether individual single-button frames accompany the combined `press_1_and_3` / `press_2_and_4` frames is unverified.
  - Green Power messages must be translated by a Hue / IKEA Tradfri device; Green Power devices do not support binding and are absent from network scans. Pairing holds the button for the target channel for 7 s; factory reset presses all buttons simultaneously for 7 s.
  - White-label variants (Niko 91004, NodOn CWS-4-1-01_HUE, Vimar 03906, Sunricher SR-ZGP2801K4-FOH-E, Sunricher SR-ZG2833PAC, LED-Trading 9125, Feller 4120.2.S.FMI.61, Namron 4512727, Senic & Gira 100120) share this hardware but are intentionally **not** auto-matched until their exact model IDs are hardware-verified.
