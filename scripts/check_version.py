"""Validate version synchronization and HACS/Home Assistant metadata consistency.

Usage:
    python scripts/check_version.py
    python scripts/check_version.py --tag v1.0.0
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "custom_components" / "virtual_button_events" / "manifest.json"
HACS_PATH = ROOT / "hacs.json"
PYPROJECT_PATH = ROOT / "pyproject.toml"
CUSTOM_COMPONENTS_DIR = ROOT / "custom_components"

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
TAG_RE = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
ALLOWED_HACS_KEYS = frozenset(
    {
        "name",
        "content_in_root",
        "country",
        "filename",
        "hacs",
        "hide_default_branch",
        "homeassistant",
        "persistent_directory",
        "render_readme",
        "zip_release",
    }
)


def _read_pyproject_version(path: Path) -> str | None:
    """Extract [project].version without requiring third-party TOML libraries."""
    in_project = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_project = line == "[project]"
            continue
        if in_project and line.startswith("version"):
            match = re.match(r'^version\s*=\s*["\']([^"\']+)["\']', line)
            if match:
                return match.group(1)
    return None


def validate_metadata(tag: str | None = None) -> list[str]:
    """Return a list of validation errors (empty list means valid)."""
    errors: list[str] = []

    if not MANIFEST_PATH.exists():
        return [f"Missing manifest.json at {MANIFEST_PATH}"]

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    domain = manifest.get("domain")
    manifest_name = manifest.get("name")
    manifest_version = manifest.get("version")

    # 1. Domain <-> directory structure consistency
    comp_dirs = [p for p in CUSTOM_COMPONENTS_DIR.iterdir() if p.is_dir()]
    if len(comp_dirs) != 1:
        errors.append(
            f"Expected exactly 1 integration directory under custom_components/, "
            f"found {[p.name for p in comp_dirs]}"
        )
    elif comp_dirs[0].name != domain:
        errors.append(
            f"Directory name '{comp_dirs[0].name}' does not match manifest domain '{domain}'."
        )

    # 2. SemVer validation on manifest.json version
    if not isinstance(manifest_version, str) or not SEMVER_RE.match(manifest_version):
        errors.append(
            f"manifest.json version '{manifest_version}' is not strict SemVer (MAJOR.MINOR.PATCH)."
        )

    # 3. manifest.json <-> pyproject.toml synchronization
    if PYPROJECT_PATH.exists():
        pyproject_version = _read_pyproject_version(PYPROJECT_PATH)
        if pyproject_version != manifest_version:
            errors.append(
                f"Version mismatch: manifest.json has '{manifest_version}', "
                f"pyproject.toml has '{pyproject_version}'."
            )

    # 4. hacs.json consistency and documented keys only
    if not HACS_PATH.exists():
        errors.append(f"Missing hacs.json at {HACS_PATH}")
    else:
        hacs = json.loads(HACS_PATH.read_text(encoding="utf-8"))
        if not isinstance(hacs, dict):
            errors.append("hacs.json root must be a JSON object.")
        else:
            unknown_keys = set(hacs.keys()) - ALLOWED_HACS_KEYS
            if unknown_keys:
                errors.append(f"Undocumented keys in hacs.json: {sorted(unknown_keys)}")
            if hacs.get("name") != manifest_name:
                errors.append(
                    f"Name mismatch: hacs.json has '{hacs.get('name')}', "
                    f"manifest.json has '{manifest_name}'."
                )

    # 5. Optional Git tag validation (mandatory in release.yaml)
    if tag is not None:
        match = TAG_RE.match(tag)
        if not match:
            errors.append(f"Git tag '{tag}' does not match required format vMAJOR.MINOR.PATCH.")
        else:
            tag_version = tag[1:]
            if tag_version != manifest_version:
                errors.append(
                    f"Tag/manifest mismatch: tag '{tag}' expects version '{tag_version}', "
                    f"but manifest.json declares '{manifest_version}'."
                )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify version and HACS metadata consistency.")
    parser.add_argument("--tag", help="Git tag to validate (format: vMAJOR.MINOR.PATCH).")
    args = parser.parse_args()

    errors = validate_metadata(tag=args.tag)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    print(
        f"OK: domain={manifest['domain']}, name='{manifest['name']}', "
        f"version={manifest['version']}" + (f", tag={args.tag}" if args.tag else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
