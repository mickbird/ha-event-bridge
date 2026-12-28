"""Tests for HACS metadata, manifest key order, and EN/FR translation parity."""

from __future__ import annotations

import json

from scripts.check_version import validate_metadata  # noqa: E402
from tests.conftest import ROOT, make_profile_manager

COMP_DIR = ROOT / "custom_components" / "virtual_button_events"


def _flatten_keys(obj: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for k, v in obj.items():
        path = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            keys.update(_flatten_keys(v, path))
        else:
            keys.add(path)
    return keys


def test_hacs_and_manifest_metadata() -> None:
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"] == "Virtual Button Events"
    assert hacs["homeassistant"] == "2026.12.0"

    manifest = json.loads((COMP_DIR / "manifest.json").read_text(encoding="utf-8"))
    keys = list(manifest.keys())
    assert keys[0] == "domain"
    assert keys[1] == "name"
    assert keys[2:] == sorted(keys[2:]), f"manifest keys not sorted: {keys[2:]}"
    assert manifest["domain"] == "virtual_button_events"
    assert manifest["config_flow"] is True
    assert "mqtt" not in manifest.get("dependencies", [])
    assert "mqtt" in manifest.get("after_dependencies", [])

    # Ensure directory name, manifest.json, pyproject.toml, and hacs.json stay aligned.
    assert validate_metadata() == []
    assert validate_metadata(tag=f"v{manifest['version']}") == []
    assert validate_metadata(tag="v0.0.1") != []
    assert validate_metadata(tag="1.0.0") != []


def test_translations_parity_and_profile_keys() -> None:
    strings = json.loads((COMP_DIR / "strings.json").read_text(encoding="utf-8"))
    en = json.loads((COMP_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
    fr = json.loads((COMP_DIR / "translations" / "fr.json").read_text(encoding="utf-8"))

    assert _flatten_keys(strings) == _flatten_keys(en), "strings.json and en.json differ"
    assert _flatten_keys(strings) == _flatten_keys(fr), "strings.json and fr.json differ"

    mgr = make_profile_manager()
    event_translations = strings["entity"]["event"]
    for profile in mgr.list_profiles():
        for inp in profile.inputs:
            assert inp.translation_key in event_translations, (
                f"Missing translation_key '{inp.translation_key}' for {profile.id}"
            )
            state_labels = event_translations[inp.translation_key]["state_attributes"][
                "event_type"
            ]["state"]
            for et in inp.event_types:
                assert et in state_labels, (
                    f"Missing event_type label '{et}' under '{inp.translation_key}'"
                )
