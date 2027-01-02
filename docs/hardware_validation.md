# Hardware Validation Checklist

All profiles and test fixtures were constructed strictly from verified official documentation and converter behavior. **No device below has been tested against physical hardware in this workspace.**

Complete the checks below on live hardware before declaring any device behavior field-verified:

## SONOFF `MINI-ZBDIM`
- [ ] Capture raw MQTT messages with `state_action: true` on Zigbee2MQTT 2.x for physical switch press vs Home Assistant turn_on/turn_off.
- [ ] Confirm exact `action` payload strings emitted by `state_action: true` (verify `"on"` / `"off"` vs brightness move actions).
- [ ] Confirm whether newer MINI-ZBDIM firmware exposes native decoupled physical switch events.
- [ ] Confirm whether changing `external_trigger_mode` (`edge`, `pulse`, `double pulse`, `triple pulse`) requires a mains power cycle.
- [ ] Verify behavior of `double pulse` and `triple pulse` modes with multi-button accessory switches.

## SONOFF `ZBMINIR2`
- [ ] Confirm exact firmware version introducing `double_click`, `long_press`, `switch_on`, and `switch_off`.
- [ ] Confirm `detach_relay_mode` JSON payload type (`true`/`false` boolean) on target Zigbee2MQTT version.
- [ ] Capture raw MQTT payloads in all four `external_trigger_mode` values (`edge`, `pulse`, `following(on)`, `following(off)`) with `detach_relay_mode: true`.
- [ ] Verify post-write readback timing (`DEFAULT_HW_READ_TIMEOUT = 10s`) and restoration back to original settings on removal.
- [ ] Confirm debounce latency on single press in `pulse` mode with multi-click enabled.

## SONOFF `MINI-ZB2GS`
- [ ] Confirm whether `detach_relay_mode.detach_relay_outlet1` and `detach_relay_outlet2` persist reliably after write on firmware `v1.1.2` with your Zigbee2MQTT version (known revert issue reported upstream).
- [ ] Confirm exact accepted enum values for `external_trigger_mode_l1` and `external_trigger_mode_l2`.
- [ ] Capture raw MQTT payloads for `toggle_l*`, `double_click_l*`, `long_press_l*`, `switch_on_l*`, and `switch_off_l*` on firmware `v1.1.2`.
- [ ] Test simultaneous S1 + S2 physical presses.
- [ ] Verify independent channel restoration (modify Channel 1 only, remove device, confirm Channel 2 is untouched).
- [ ] Separately validate `MINI-ZB2GS-L` (no-neutral variant) before adding it to `model_ids`.

## IKEA `E1743`
- [ ] Confirm whether target E1743 firmware emits repeated `brightness_move_up` / `brightness_move_down` frames while held.
- [ ] Test rapid direction switch (`I` hold → `O` hold) and simultaneous button press behavior.
- [ ] Confirm `brightness_stop` arrival timing and `hold_duration_ms` accuracy.

## IKEA `E2002` (STYRBAR Remote Control)
- [ ] Confirm the exact E2002 firmware version and that it emits the documented action set (`on`, `off`, `brightness_move_up`, `brightness_move_down`, `brightness_stop`, `arrow_*_click`, `arrow_*_hold`, `arrow_*_release`).
- [ ] Verify arrow double press sends two identical `arrow_*_click` frames immediately (no click-count distinction).
- [ ] Confirm ON/OFF firmware debounce behavior (double press cannot be reported).
- [ ] Test pressing and holding ON and OFF buttons simultaneously.
- [ ] Confirm `arrow_*_release` arrival timing after `arrow_*_hold` and `hold_duration_ms` accuracy.
- [ ] Separately validate `E2001` and `E2313` firmware variants before relying on family-wide coverage.

## EnOcean `PTM 215Z` (Green Power Pushbutton)
- [ ] Confirm the exact action set on target firmware (`press_1`..`press_4`, `release_1`..`release_4`, `press_1_and_3`, `release_1_and_3`, `press_2_and_4`, `release_2_and_4`, `press_energy_bar`).
- [ ] Verify whether individual single-button frames accompany the combined `press_1_and_3` / `press_2_and_4` frames.
- [ ] Verify Green Power translation via the Hue / IKEA Tradfri bridge (messages are not translated by arbitrary coordinators).
- [ ] Verify the 7 s pairing hold per channel and the 7 s all-buttons factory reset.
- [ ] Confirm whether `press_energy_bar` should be exposed as an additional virtual entity.
- [ ] Verify the synthesized long-press threshold (`long_press_threshold_ms: 1000`) matches a comfortable real-world hold duration and that `hold_duration_ms` / `threshold_ms` attributes are accurate.
- [ ] Verify the release watchdog (`long_press_max_hold_ms: 5000`): a held press whose release frame never arrives must still emit `long_press_end` with `timeout: true` within 5 s of `long_press_start`, and retransmitted press frames during a hold must not re-fire `long_press_start`.
- [ ] Separately validate white-label variants (Niko 91004, NodOn CWS-4-1-01_HUE, Vimar 03906, Sunricher SR-ZGP2801K4-FOH-E, Sunricher SR-ZG2833PAC, LED-Trading 9125, Feller 4120.2.S.FMI.61, Namron 4512727, Senic & Gira 100120) and add their exact model IDs to the profile once verified.

## Home Assistant 2026.12 Runtime
- [ ] Verify `HaEventBridgeEventEntity` registration, `EventDeviceClass.BUTTON` UI presentation, and `button.pressed` / automation triggers on live HA 2026.12.
- [ ] Verify `strings.json`, `translations/en.json`, and `translations/fr.json` render cleanly in ConfigFlow and OptionsFlow.
- [ ] Confirm `DeviceEntry` shows zero duplicate entries and all native Zigbee2MQTT entities remain intact after setup, reload, HA restart, and removal.
- [ ] Verify live `ConfigFlow` and `OptionsFlow` end-to-end with MQTT online and offline.
