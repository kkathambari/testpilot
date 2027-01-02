# Security Audit Report — TestPilot AI (`v1.2.0` candidate)

**Date:** 2027-01-01
**Branch:** `feat/release-quality-hardening`
**Baseline Audited:** `2937f9d`

---

## 1. Repository & Git-History Secret Audit

Scanned active source, configuration, templates, docs, workflows, scripts, eval artifacts, and full Git history for API keys, tokens, private keys, database credentials, and tracked sensitive files:

- **Tracked `.env`, `data/`, `*.pem`, `*.key`, `*.db` files:** **`0`** (none tracked).
- **Active-file secret regex scan** (`app/`, `ui/`, `demo/`, `scripts/`, `docs/`, `.github/`, `eval/`): **`0` real secrets found**.
- **Full git-history scan** (`BEGIN PRIVATE KEY`, `AIzaSy`, `ghp_`, `AKIA`): **`0` real secrets found**. The sole match was `app/policy/redaction.py` containing the redaction regex definitions themselves.
- **Hardening added in Phase 2:**
  - Added PEM private-key block redaction (`[REDACTED_PRIVATE_KEY]`) to `app/policy/redaction.py`.
  - Added pinned **Gitleaks `v8.24.2`** CI job (`secret-scan`) in `.github/workflows/ci.yml` with `fetch-depth: 0`, `--verbose --redact` (secrets never printed in CI logs), `--config .gitleaks.toml`, and `--exit-code 1` (fails CI on detection).
  - First remote Gitleaks scan (`44` commits, `2.55 MB` in `260 ms`) returned `7` findings — **all `7` triaged and verified as false positives** (`3×` SHA-256 hash of `app/inspections/api_assertions.py` inside `eval/*_results.json`; `2×` synthetic `sub:1234567890` JWT unit-test fixtures; `1×` `tok1234567890`; `1×` `pilot-sec-token-12345678`). Tightly scoped, justified allowlists added to `.gitleaks.toml` (zero broad directory ignores).

---

## 2. Dependency Security & `CVE-2026-137940` Review

Executed `pip-audit --desc` on `requirements.lock` (`pillow==13.0.0`, `pypdf==7.4.2`, `pytest==9.2.0`):

| Package | Version | Advisory | Upstream Fix Version | Status |
|---|---|---|---|---|
| `pypdf` | `7.4.2` | None | — | **CLEAN** (upgraded from `5.9.0`, resolved `104` advisories) |
| `pytest` | `9.2.0` | None | — | **CLEAN** (upgraded from `8.4.2`, resolved `2` advisories) |
| `pillow` | `13.0.0` | **`CVE-2026-137940`** | **None available yet** | **DOCUMENTED EXCEPTION** (upgraded from `11.3.0`, resolved `77` advisories) |

### Detailed Exception Record: `CVE-2026-137940`
- **Affected component:** `pillow==13.0.0` (`src/_imagingmath.c`: `DIV_I` / `MOD_I` macros checking `v2 != 0` without guarding `INT32_MIN / -1` and `INT32_MIN % -1`, causing CWE-190 integer overflow / `SIGFPE` crash on signed 32-bit mode-`I` images such as crafted TIFFs).
- **Dependency path:** Direct runtime dependency (`pillow>=13.0.0,<14.0`) used for screenshot masking (`apply_manual_masks`) and visual diffing (`app/inspections/visual_diff.py`).
- **Reachability assessment:** TestPilot **never imports `PIL.ImageMath`** anywhere in `app/`, `ui/`, `demo/`, `scripts/`, or `tests/`. Images are normalized via `convert("RGB")` before pixel comparisons/masking, and no `ImageMath.lambda_eval` / divide / modulo operations exist. *Caveat:* unused imports do not eliminate risk if a future feature starts calling `PIL.ImageMath` or accepting untrusted TIFF mode-`I` files directly into `ImageMath`.
- **Owner:** Repository maintainer (`kkathambari`).
- **Removal condition:** Remove `--ignore-vuln CVE-2026-137940` from `.github/workflows/ci.yml` and upgrade `pillow` immediately when upstream releases a patched version.

---

## 3. Automated Security Gates in CI

| Gate | Tool & Configuration | Blocks CI? |
|---|---|---|
| Static security analysis | `bandit -r app -ll -q` | **YES** (Medium/High fail CI) |
| Dependency vulnerabilities | `pip-audit --desc --ignore-vuln CVE-2026-137940` | **YES** (any new CVE fails CI) |
| Secret scanning | `gitleaks v8.24.2` (`detect` full history + `dir` working tree, `--redact`) | **YES** (any detected secret fails CI) |

No security gate uses `continue-on-error: true`.
