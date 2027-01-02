# HA Event Bridge

[![CI](https://github.com/mickbird/ha-event-bridge/actions/workflows/ci.yaml/badge.svg)](https://github.com/mickbird/ha-event-bridge/actions/workflows/ci.yaml)
[![Release](https://github.com/mickbird/ha-event-bridge/actions/workflows/release.yaml/badge.svg)](https://github.com/mickbird/ha-event-bridge/actions/workflows/release.yaml)
[![Latest Release](https://img.shields.io/github/v/release/mickbird/ha-event-bridge)](https://github.com/mickbird/ha-event-bridge/releases/latest)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://www.hacs.xyz/)

**HA Event Bridge** is a HACS-compatible custom integration for **Home Assistant 2026.12** that exposes physical buttons and switches from existing devices as standard Home Assistant `event` entities (`EventDeviceClass.BUTTON`) using declarative YAML profiles and reusable event handlers.

> **Important:** Hardware profiles in this repository are built strictly from verified official Home Assistant 2026.12 and Zigbee2MQTT documentation. No profile has been tested against physical hardware in this environment. See [Hardware Validation Checklist](docs/hardware_validation.md) for every behavior requiring live hardware verification.

## Compatibility

- **Minimum Home Assistant version:** `2026.12.0` (declared in `hacs.json`)
- **Python runtime:** Python `3.14` (official runtime for Home Assistant 2026.12); offline unit tests also remain compatible with Python `3.12+`
- **HACS category:** `Integration` (distributed as a **Custom Repository**)
- **IoT class:** `local_push`
- **External Python dependencies:** None (`requirements: []`; `mqtt` is listed under `after_dependencies`, so non-MQTT sources work without Zigbee2MQTT)

## Key Features

- **Standard Home Assistant 2026.12 `event` entities** using `ButtonEventType` (`press_start`, `press_end`, `single_press`, `multi_press` with `press_count`, `long_press_start`, `long_press_end`). Never uses the `button` domain or deprecated multi-press constants.
- **Zero duplicate devices**: virtual event entities attach directly to your **existing physical device** in the Home Assistant Device Registry, preserving all native entities and metadata.
- **Declarative YAML profiles** separated from Python handler code. Adding a new device requires only a YAML profile, not changes to the core engine.
- **Multiple data source adapters** (no hard dependency on Zigbee2MQTT):
  - MQTT / Zigbee2MQTT (`mqtt_z2m`, `mqtt_topic`)
  - Home Assistant entity state & attribute changes (`ha_state`, `ha_attribute`)
  - Home Assistant event bus (`ha_event`)
- **Reusable event handlers**:
  - `action_mapper`: exact discrete signal mapping with firmware gating and duplicate suppression.
  - `directional_hold`: stateful movement/hold/stop handler for remotes with shared stop signals (such as IKEA `E1743`).
- **Safe 7-step hardware configuration workflow**:
  1. Read current setting
  2. Verify model & firmware support
  3. Persist original snapshot **before** writing
  4. Explain proposed change and require **explicit user confirmation**
  5. Write only after approval
  6. Read back and verify success (catches firmware revert bugs such as `MINI-ZB2GS` v1.1.2)
  7. Restore original values on device removal (unless you choose to keep them), with **manual-change conflict detection** and persistent retry queue.
- **Generic Manual Profile Editor** in the UI for unsupported devices (no Python required).
- **Localized UI & event labels**: English (`en`) and French (`fr`).

## Installation

### Via HACS Custom Repository (Recommended)

This repository is distributed exclusively as a **HACS Custom Repository**.

1. Open **HACS** in Home Assistant.
2. Open the menu (`⋮`) in the top-right corner and select **Custom repositories**.
3. Paste the GitHub URL of this repository: `https://github.com/mickbird/ha-event-bridge`
4. Under **Category**, select **Integration**.
5. Click **Add**, then search for **HA Event Bridge** and click **Download**.
6. Restart Home Assistant.
7. Go to **Settings → Devices & Services → Add Integration → HA Event Bridge**.

### Manual Installation

1. Download the latest release archive from **GitHub Releases** (or clone this repository).
2. Copy `custom_components/ha_event_bridge` into your Home Assistant `<config>/custom_components/` directory.
3. Restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration → HA Event Bridge**.

## Updating

### Via HACS
1. Open **HACS** in Home Assistant.
2. When a new GitHub Release (`vMAJOR.MINOR.PATCH`) is published, an update notification appears for **HA Event Bridge**.
3. Click **Update**, then restart Home Assistant to load the new version.

### Manual Update
1. Download the latest release from GitHub Releases.
2. Replace `<config>/custom_components/ha_event_bridge` with the new version.
3. Restart Home Assistant.

## Initial Supported Profiles

| Model | Manufacturer | Inputs | Handler | Hardware Changes | Notes |
| --- | --- | --- | --- | --- | --- |
| `MINI-ZBDIM` | SONOFF | 1 (`switch_input`) | `action_mapper` | Optional `external_trigger_mode`; manual Z2M `state_action: true` | **Cannot** distinguish physical vs remote commands; see [Supported Devices](docs/supported_devices.md) |
| `ZBMINIR2` | SONOFF | 1 (`channel_1`) | `action_mapper` | `detach_relay_mode` (required), `external_trigger_mode` (preferred) | No release signal after `long_press`; multi-click depends on firmware >= 1.1.0 |
| `MINI-ZB2GS` | SONOFF | 2 (`channel_1`, `channel_2`) | `action_mapper` | Independent per-channel `detach_relay_outlet1/2` & `external_trigger_mode_l1/l2` | `double_click_l*`/`long_press_l*`/Follow ON/OFF require firmware >= 1.1.2 |
| `E1743` | IKEA | 2 (`button_on`, `button_off`) | `directional_hold` | None | `brightness_stop` attributed via active hold direction (software-inferred) |
| `E2002` (also `E2001`/`E2313`) | IKEA | 4 (`button_on`, `button_off`, `arrow_left`, `arrow_right`) | `directional_hold` + `action_mapper` | None | Arrow double press sends two identical click frames (reported as two single presses); ON/OFF firmware-debounced |
| `PTM 215Z` | EnOcean | 6 (`top_left`, `top_right`, `top_left_right`, `bottom_left`, `bottom_right`, `bottom_left_right`) | `action_mapper` | None (`action` is read-only) | Green Power pushbutton; hardware `press_start`/`press_end` frames, holds >= 1 s synthesize `long_press_start`/`long_press_end` (software-inferred); 5 s watchdog synthesizes `long_press_end` (`timeout`) if the release frame is lost; `press_energy_bar` documented but unmapped |

## Reporting Bugs & Issues

If you encounter a bug, unexpected device payload, or hardware validation mismatch:

1. Check the [Hardware Validation Checklist](docs/hardware_validation.md) and [Supported Devices](docs/supported_devices.md) to verify known limitations.
2. Open an issue on [GitHub Issues](https://github.com/mickbird/ha-event-bridge/issues).
3. Include:
   - Home Assistant version and integration version (`manifest.json`).
   - Device manufacturer, exact `model_id`, and firmware version (`sw_version`).
   - Data source used (e.g., Zigbee2MQTT version + raw MQTT payload) and relevant Home Assistant logs.

## Documentation

- [Architecture Overview](docs/architecture.md)
- [Declarative Profiles Guide](docs/profiles.md)
- [Supported Devices & Limitations](docs/supported_devices.md)
- [Hardware Validation Checklist](docs/hardware_validation.md)
- [CI/CD, GitHub Flow & Versioning](docs/ci_cd.md)
- [First Release Guide](docs/first_release.md)

## Testing

Run the full automated suite with `pytest`:

```bash
pytest
```

Verify version and HACS metadata consistency:

```bash
python scripts/check_version.py
```

Or run the zero-dependency offline validator & async test runner:

```bash
python scripts/run_tests.py
```

## License

MIT License. See [LICENSE](LICENSE).
