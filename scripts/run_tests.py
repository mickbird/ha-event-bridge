"""Zero-dependency validator & async test runner for offline Python 3.12."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import py_compile
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.yaml_subset import load_yaml_subset  # noqa: E402


def compile_all_python() -> list[str]:
    errors: list[str] = []
    targets = list((ROOT / "custom_components").rglob("*.py"))
    targets.extend(list((ROOT / "tests").rglob("*.py")))
    targets.extend(list((ROOT / "scripts").rglob("*.py")))
    for path in sorted(targets):
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as err:
            errors.append(f"COMPILE ERROR {path}: {err}")
    print(f"[compile] Checked {len(targets)} Python files ({len(errors)} errors).")
    return errors


def validate_json_and_yaml() -> list[str]:
    errors: list[str] = []
    json_files = [
        ROOT / "hacs.json",
        ROOT / "custom_components" / "virtual_button_events" / "manifest.json",
        ROOT / "custom_components" / "virtual_button_events" / "strings.json",
        ROOT / "custom_components" / "virtual_button_events" / "translations" / "en.json",
        ROOT / "custom_components" / "virtual_button_events" / "translations" / "fr.json",
        *sorted((ROOT / "tests" / "fixtures").glob("*.json")),
    ]
    for path in json_files:
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except Exception as err:
            errors.append(f"JSON ERROR {path}: {err}")
    print(f"[json] Validated {len(json_files)} JSON files ({len(errors)} errors).")

    yaml_files = sorted(
        [
            *(ROOT / "custom_components" / "virtual_button_events" / "profiles").glob("*.yaml"),
            *(ROOT / ".github" / "workflows").glob("*.yaml"),
            *(ROOT / ".github" / "workflows").glob("*.yml"),
            *(ROOT / ".github").glob("*.yml"),
            *(ROOT / ".github").glob("*.yaml"),
        ]
    )
    for path in yaml_files:
        try:
            parsed = load_yaml_subset(path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("YAML root must be a dict.")
        except Exception as err:
            errors.append(f"YAML ERROR {path}: {err}")
    print(f"[yaml] Validated {len(yaml_files)} YAML files ({len(errors)} errors).")
    return errors


def _load_module(path: Path):
    name = f"_vbe_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def run_test_modules() -> tuple[int, list[str]]:
    # Load conftest first so offline HA stubs are registered before test imports.
    conftest_path = ROOT / "tests" / "conftest.py"
    if conftest_path.exists():
        _load_module(conftest_path)

    test_files = sorted((ROOT / "tests").glob("test_*.py"))
    passed = 0
    failures: list[str] = []

    for path in test_files:
        module = _load_module(path)
        for attr_name in sorted(dir(module)):
            if not attr_name.startswith("test_"):
                continue
            fn = getattr(module, attr_name)
            if not callable(fn):
                continue
            label = f"{path.name}::{attr_name}"
            try:
                if inspect.iscoroutinefunction(fn):
                    asyncio.run(fn())
                else:
                    fn()
                passed += 1
                print(f"  PASS {label}")
            except Exception:
                failures.append(f"FAIL {label}\n{traceback.format_exc()}")
                print(f"  FAIL {label}")

    print(f"[tests] Passed: {passed}, Failed: {len(failures)}")
    return passed, failures


def main() -> int:
    errors: list[str] = []
    errors.extend(compile_all_python())
    errors.extend(validate_json_and_yaml())
    _, test_failures = run_test_modules()
    errors.extend(test_failures)
    if errors:
        print("\n=== FAILURES ===")
        for err in errors:
            print(err)
        return 1
    print("\nALL CHECKS AND TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
