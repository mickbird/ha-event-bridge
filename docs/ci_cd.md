# CI/CD, GitHub Flow, and Versioning

This document explains the repository's Git workflow, GitHub Actions pipelines, version management strategy, security practices, and recommended GitHub repository settings.

---

## 1. Branching Strategy: GitHub Flow

The repository uses **GitHub Flow** (no `develop`, `release`, or `hotfix` branches):

- `main` is the single long-lived branch and must always remain stable and releasable.
- Every change starts in a dedicated branch created from `main` using one of the following prefixes:
  - `feature/<name>` — new functionality or device profile
  - `fix/<name>` — bug fix
  - `docs/<name>` — documentation only
  - `refactor/<name>` — internal refactoring without behavior change
  - `chore/<name>` — maintenance, dependencies, CI/CD
- Changes are merged into `main` **exclusively via Pull Request**.
- Every PR must pass all required CI checks before merge.
- Merge method: **squash merge only** (keeps `main` history linear and clean).
- Delete merged branches automatically after merge.

---

## 2. Continuous Integration (`.github/workflows/ci.yaml`)

Triggered on:
- Every `push` to any branch (`branches: ["**"]`)
- Every `pull_request` targeting `main`

Uses minimal workflow permissions (`contents: read`) and cancels superseded runs on the same branch/PR via `concurrency`.

### Jobs

| Job | Checks Executed |
| --- | --- |
| `Code Quality (Ruff & Syntax)` | `python -m compileall`, `ruff check`, `ruff format --check`, `python scripts/check_version.py` |
| `Tests (Python 3.12, 3.14)` | `pytest -v --tb=short` with JUnit XML uploaded as artifact on failure |
| `Home Assistant Hassfest` | Official `home-assistant/actions/hassfest@master` (validates `manifest.json`, translations, structure) |
| `HACS Validation` | Official `hacs/action@main` with `category: integration` |

### Why This Python Matrix?

- **Python `3.14`**: official runtime for **Home Assistant 2026.12** (HA switched to Python 3.14 in 2026.3).
- **Python `3.12`**: matches `requires-python = ">=3.12"` in `pyproject.toml` and allows running the offline stdlib test runner in Python 3.12 environments.

Python `3.13` is intentionally omitted because HA 2026.12 targets Python 3.14 and the pure-Python core is already covered at both boundaries (`3.12` and `3.14`).

### Note on HACS Custom Repository Checks

While this integration is distributed exclusively as a **HACS Custom Repository** (not submitted to `hacs/default`), `.github/workflows/ci.yaml` and `.github/workflows/release.yaml` pass:

```yaml
ignore: brands images
```

All other HACS checks (`hacsjson`, `information`, `license`, `issues`, `description`, `topics`, `archived`) remain strictly enforced. If you later decide to submit to the official HACS catalog, add brand assets to `home-assistant/brands` and README screenshots, then remove `ignore: brands images`.

---

## 3. Continuous Delivery (`.github/workflows/release.yaml`)

Triggered **exclusively** by pushing a SemVer Git tag matching `v[0-9]+.[0-9]+.[0-9]+` (e.g., `v0.1.0`, `v0.2.0`, `v1.0.0`). It **never** triggers on Pull Requests.

### Pipeline Flow

1. **Permissions**: `contents: read` at workflow level; `contents: write` **only** on the final `release` job.
2. **Pre-release jobs** (run in parallel on the exact tag ref):
   - `validate`: checks `scripts/check_version.py --tag "${GITHUB_REF_NAME}"`, `compileall`, `ruff check`, `ruff format --check`, and `pytest`.
   - `hassfest`: runs official Hassfest validation on the exact tag.
   - `hacs`: runs official HACS validation on the exact tag.
3. **Publish job** (`needs: [validate, hassfest, hacs]`):
   - Re-verifies the tag against `manifest.json` and `pyproject.toml`.
   - Uses the built-in GitHub CLI (`gh release create --verify-tag --generate-notes`) authenticated via `GITHUB_TOKEN` (no PAT, no extra third-party release action).
   - Aborts if a release already exists for that tag (prevents accidental overwrite).
   - Auto-generated release notes are categorized via `.github/release.yml`.
   - Does **not** open PRs or publish to `hacs/default`.

---

## 4. Versioning Strategy (SemVer)

Versions follow **Semantic Versioning** (`MAJOR.MINOR.PATCH`):
- `manifest.json` (`custom_components/virtual_button_events/manifest.json`) is the source of truth for Home Assistant and HACS.
- `pyproject.toml` (`[project].version`) must match `manifest.json`.
- Git tags must use `vMAJOR.MINOR.PATCH` matching `manifest.json` without the `v` prefix.

### Simple Script vs. Release Please

This project uses the lightweight zero-dependency script `scripts/check_version.py` instead of **Release Please**:

| Aspect | `scripts/check_version.py` (Current) | Release Please |
| --- | --- | --- |
| External dependencies / actions | None (pure Python stdlib) | Requires `googleapis/release-please-action` + extra permissions (`pull-requests: write`, `contents: write`) |
| Workflow complexity | Very low; single tag triggers release | Opens/maintains automated release PRs and requires strict Conventional Commits |
| Fit for solo / small HA integration | Ideal: simple, auditable, predictable | Helpful later when managing frequent multi-contributor releases |

If the repository later grows to many contributors and frequent releases, you can adopt Release Please configured with an `extra-files` updater for `manifest.json` and `pyproject.toml` without changing `hacs.json`.

---

## 5. Security & Action Pinning

- No secrets or personal access tokens (PAT) are required; only `GITHUB_TOKEN` is used.
- `github.ref_name` is accessed through the `${GITHUB_REF_NAME}` environment variable rather than inline `${{ ... }}` interpolation inside shell `run:` blocks.
- Actions used:
  - `actions/checkout@v7` (latest stable major, Node.js 24, safe fork PR handling)
  - `actions/setup-python@v7` (latest stable major, Node.js 24, ESM)
  - `actions/upload-artifact@v7` (latest stable major)
  - `home-assistant/actions/hassfest@master` (upstream documented ref)
  - `hacs/action@main` (upstream documented ref)

### Pinning Full Commit SHAs (Recommended After Creating the GitHub Repo)

Because this repository was prepared without GitHub API/network access, commit SHAs were **not** guessed. Once pushed to GitHub, pin every third-party action to its full 40-character SHA using `gh` or `pinact`:

```bash
# Example using GitHub CLI to inspect the current commit SHA of a ref:
gh api repos/actions/checkout/commits/v7 --jq '.sha'
gh api repos/actions/setup-python/commits/v7 --jq '.sha'
gh api repos/actions/upload-artifact/commits/v7 --jq '.sha'
gh api repos/home-assistant/actions/commits/master --jq '.sha'
gh api repos/hacs/action/commits/main --jq '.sha'
```

Replace `@v7` / `@master` / `@main` with `@<FULL_SHA> # v7` (keeping the version comment for readability and Dependabot updates).

---

## 6. Recommended GitHub Repository Settings

Configure these manually under **Settings** on GitHub (not modified automatically):

### General
- **Default branch**: `main`
- **Issues**: Enabled (required by HACS validation)
- **Repository description & topics**: Set a clear description and relevant topics such as `home-assistant`, `hacs`, `custom-integration`, `zigbee2mqtt`, `button`, `event` (required by HACS validation)
- **Pull Requests**:
  - Enable **Allow squash merging** (default commit message: PR title)
  - Disable **Allow merge commits** and **Allow rebase merging**
  - Enable **Automatically delete head branches**

### Branch Protection / Ruleset for `main`
- **Require a pull request before merging** (with at least 1 approval if multiple maintainers)
- **Require status checks to pass before merging**:
  - `Code Quality (Ruff & Syntax)`
  - `Tests (Python 3.12)`
  - `Tests (Python 3.14)`
  - `Home Assistant Hassfest`
  - `HACS Validation`
- **Require branches to be up to date before merging**
- **Block direct pushes** and **block force pushes / branch deletion**
- **Include administrators** (recommended)
