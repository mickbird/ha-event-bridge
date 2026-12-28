# First Release Guide

Follow this checklist step-by-step to initialize Git, push to GitHub, verify CI, and publish the first HACS-installable release.

---

## Step 1: Update Placeholder Metadata

Before committing, replace the placeholder repository URL and codeowner:

1. In `custom_components/virtual_button_events/manifest.json`:
   - `codeowners`: replace `"@virtual-button-events"` with `["@<YOUR_GITHUB_USERNAME>"]`.
   - `documentation`: replace `https://github.com/example/ha-event-bridge` with `https://github.com/<OWNER>/<REPO>`.
   - `issue_tracker`: replace `https://github.com/example/ha-event-bridge/issues` with `https://github.com/<OWNER>/<REPO>/issues`.
2. In `README.md`:
   - Replace every `example/ha-event-bridge` occurrence with `<OWNER>/<REPO>`.
   - Remove the temporary "Replace `example/ha-event-bridge`" note.
3. Decide your initial release version:
   - The repository currently declares **`1.0.0`** in both `manifest.json` and `pyproject.toml`.
   - If you prefer to start at **`0.1.0`** before physical hardware validation, update **both** files to `"0.1.0"`.
4. Run local metadata verification:
   ```bash
   python scripts/check_version.py
   ```

---

## Step 2: Initialize Git and Push to GitHub

*(The local folder is not yet a Git repository.)*

1. Create an empty **public** GitHub repository named `<REPO>` (do **not** initialize with README/LICENSE since they already exist).
2. Configure the repository description, **Issues = Enabled**, and **Topics** (e.g., `home-assistant`, `hacs`, `custom-integration`, `event`, `zigbee2mqtt`).
3. Initialize Git locally and push `main`:
   ```bash
   git init -b main
   git add .
   git commit -m "chore: initial commit with integration and CI/CD"
   git remote add origin https://github.com/<OWNER>/<REPO>.git
   git push -u origin main
   ```

---

## Step 3: Verify CI & Configure Repository Protection

1. Open the **Actions** tab on GitHub and wait for the **CI** workflow on `main` to pass all 5 jobs:
   - `Code Quality (Ruff & Syntax)`
   - `Tests (Python 3.12)`
   - `Tests (Python 3.14)`
   - `Home Assistant Hassfest`
   - `HACS Validation`
   > If `ruff format --check` reports formatting adjustments (for example line wrapping), fix them on a `chore/format-ruff` branch and merge via Pull Request.
2. Apply the recommended settings from [CI/CD Guide §6](ci_cd.md#6-recommended-github-repository-settings) (squash merge only, auto-delete merged branches, protect `main` with required CI checks).
3. *(Recommended)* Pin action SHAs on a `chore/pin-action-shas` branch via PR using the commands in [CI/CD Guide §5](ci_cd.md#5-security--action-pinning).

---

## Step 4: Publish the First Release

Assuming `manifest.json` and `pyproject.toml` are set to `0.1.0` (or `1.0.0`):

1. Ensure your local `main` is clean and up to date:
   ```bash
   git checkout main
   git pull origin main
   python scripts/check_version.py --tag v1.0.0   # replace v1.0.0 if using v0.1.0
   ```
2. Create an annotated SemVer tag and push it:
   ```bash
   git tag -a v1.0.0 -m "Release v1.0.0"
   git push origin v1.0.0
   ```
3. Monitor the **Release** workflow in the **Actions** tab:
   - Runs `validate`, `hassfest`, and `hacs` on the exact tag.
   - Only if all pass, creates and publishes the GitHub Release `v1.0.0` with auto-generated notes.
4. Confirm the release appears under **GitHub → Releases** with the exact tag `v1.0.0`.

---

## Step 5: Verify HACS Custom Repository Installation

1. In Home Assistant (**2026.12.0+**), open **HACS → `⋮` → Custom repositories**.
2. Add `https://github.com/<OWNER>/<REPO>` with category **Integration**.
3. Verify **Virtual Button Events** is discovered and shows version `v1.0.0` (or `v0.1.0`).
4. Install it, restart Home Assistant, and confirm the integration appears under **Settings → Devices & Services → Add Integration**.

---

## Subsequent Releases (GitHub Flow)

1. Branch from `main`: `git checkout -b chore/release-0.2.0`
2. Bump `version` in **both** `custom_components/virtual_button_events/manifest.json` and `pyproject.toml`.
3. Verify: `python scripts/check_version.py --tag v0.2.0`
4. Open a PR, wait for green CI, and **squash merge** into `main`.
5. Pull `main`, tag, and push:
   ```bash
   git checkout main && git pull origin main
   git tag -a v0.2.0 -m "Release v0.2.0"
   git push origin v0.2.0
   ```
