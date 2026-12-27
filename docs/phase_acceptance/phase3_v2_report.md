# TestPilot AI — SRS v2.0 Phase 3 Acceptance Report

**Phase**: Phase 3 — UI, Text and Input Validation Testing (`P3-01`–`P3-10`)
**Date**: 27 December 2026
**Base commit**: `dd4d429` (`phase2: SRS v2.0 Website Testing Engine (P2-01..P2-10)`)
**Migration**: `e48de3e61c1b -> 5a29894e88fe` (`phase3 visual baselines and rule exceptions`) applied forward-only to `data/testpilot.db`
**Phase 4 status**: **Not started** (awaiting product owner review & approval)

## 1. Delivered Components
- **Deterministic inspection modules (`app/inspections/`)**:
  - `text_rules.py` (`P3-01`, `P3-02`) — detects `U+FFFD` replacement characters, repeated punctuation (`!!`, `@@`), stray symbols (`Save@`), consecutive whitespace, duplicate words, and project terminology preferences while preserving Tamil Unicode (`வணக்கம் வாடிக்கையாளர்`), currency (`₹100`), and trademarks (`SampleShop™`). Supports allowlisted terms and ignored regex patterns.
  - `ui_rules.py` (`P3-03`, `P3-04`) — detects horizontal overflow, off-viewport controls, clipped content (`overflow: hidden`), broken displayed images (`naturalWidth === 0`), and inputs missing accessible labels, tagged with exact viewport (`1440x900`, `768x1024`, `390x844`).
  - `visual_diff.py` (`P3-05`) — Pillow pixel comparison using `diff.tobytes()`, rectangular dynamic-region masks, tolerance threshold, red highlight overlay PNG, and strict `incomparable` guard when dimensions differ.
  - `input_cases.py` (`P3-06`) — finite benign field-validation matrix (`valid`, `blank`, `whitespace`, min/max boundary `±1`, email format, Tamil Unicode, ordinary punctuation). Never invents unstated limits when bounds are omitted.
- **Playwright Phase 3 runner (`app/runners/ui_runner.py`)**:
  - `run_ui_scan()` — read-only multi-viewport DOM text/layout scan + full-page PNG screenshot reusing `_install_scope_guard()` (pre-DNS redirect abort, popup/download/service-worker blocking).
  - `run_field_validation_matrix()` — triggers HTML5 `checkValidity()` **without submitting the form** (`allow_submit=True` blocked with `400 submit_not_allowed`, `P3-08`).
- **Database migration (`5a29894e88fe`)**: Added `visual_baselines`, `finding_rule_exceptions`, and nullable indexed `findings.fingerprint` for repeated-scan deduplication (`P3-10`).
- **Domain service & gated API (`ENABLE_UI_CHECKS=true`)**: `app/services/inspections_service.py`, `app/api/inspections_routes.py` (mounted in `app/main.py`; returns `503 capability_unavailable` when disabled). All generated findings enter the review queue with `status="NEW"` and are never auto-confirmed (`P3-09`).
- **Synthetic fixture update** (`demo/sample_qa_site/app.py`): Added `/ui-showcase?mode=clean|flawed` with seeded `Order Details@@`, `Pending\uFFFD order order`, `Submit!!`, `520px` overflow div, `80px` clipped div, broken `/missing-ui-icon.png`, unlabeled input, and preserved Tamil/currency/trademark text.
- **Streamlit UI**: `ui/pages/11_UI_Text_Checks.py` (Quick & Responsive Scan, Visual Baselines & Diff, Rule Exceptions & Allowlist) and `ui/pages/12_Input_Validation.py` (matrix preview & non-submitting run).

## 2. Acceptance Matrix (`AT3-01` – `AT3-05`, Real Playwright Chromium)

| Test | Result | Observed Evidence |
|---|---|---|
| `AT3-01` Text anomaly detection + Tamil/currency/TM preservation + clean mode | **PASS** | Flawed `/ui-showcase` surfaced `text.repeated_punctuation`, `text.replacement_char`, `text.duplicate_word`; `வணக்கம்`, `₹100`, `SampleShop™` produced zero findings; clean mode produced `[]` text and `[]` layout findings |
| `AT3-02` Responsive layout (`1440×900` vs `390×844`) & a11y checks | **PASS** | `layout.horizontal_overflow` triggered **only** at `390×844` (not `1440×900`); `layout.broken_image`, `layout.clipped_content`, and `a11y.missing_label` detected; cross-project evidence returned `404` |
| `AT3-03` Visual baseline approve & diff (`match`, `diff`, `incomparable`) | **PASS** | Identical capture = **`match`** (`0.0%`); different capture = **`diff_detected`** / **`incomparable`**; mismatched viewport (`390×844` vs `1440×900`) = **`incomparable`** (`comparable=False`) |
| `AT3-04` Non-submitting field validation matrix (`/orders/create`) | **PASS** | Previewed `min=1, max=99` boundary including `100`; `allow_submit=True` blocked with HTTP **`400`** (`submit_not_allowed`); live checks on `#customer_name` and `#quantity` ran with `submitted=False`, recording `pass` and `candidate` outcomes |
| `AT3-05` AI-off operation, deduplication & rule exceptions | **PASS** | Executed end-to-end with `ai_provider="disabled"`; rescan produced **`0` new / `>0` deduplicated** findings; adding rule exception for `Submit!!` suppressed it on rescan; cross-project delete returned `404`; all findings remained `status="NEW"` until human review |

## 3. Verification Results
- **`pytest -m "not ollama" --cov=app --cov-report=term-missing`**: **`62 passed, 1 deselected, 1 warning in 81.01s`** (**`90%` total coverage**, `4,640` stmts).
  - `app/inspections/ui_rules.py`: **`100%`**
  - `app/inspections/visual_diff.py`: **`100%`**
  - `app/inspections/text_rules.py`: **`97%`**
  - `app/inspections/input_cases.py`: **`96%`**
  - `app/api/inspections_routes.py`: **`98%`**
  - `app/services/inspections_service.py`: **`89%`**
  - `app/db/models.py`: **`100%`**
  - `app/runners/ui_runner.py`: **`37%`** (Playwright greenlet/callback execution frames are not counted by default coverage tracing; same as `app/runners/browser.py` at `41%`).
- **`ruff check --ignore E501,UP047 app ui demo tests`**: **`All checks passed!`**
- **`mypy app`**: **`Success: no issues found in 53 source files`**.

## 4. Issues Found & Fixed During Phase 3
1. **Duplicate model definitions in `app/db/models.py`**: Removed accidental duplicate `VisualBaseline` and `FindingRuleException` classes between `Workflow` and `WorkflowRevision`, retaining the single canonical copy after `Finding`.
2. **Pillow `ImagingCore` mypy error (`app/inspections/visual_diff.py`)**: Replaced `diff.getdata()` iteration with `diff.tobytes()` indexing (faster and resolves mypy typing).
3. **Allow-submit status code in E2E test (`tests/integration/test_phase3_ui_e2e.py`)**: Aligned assertion with `PolicyDeniedError`'s actual HTTP `400` (`error.code="submit_not_allowed"`).

## 5. Known Limitations & Next Step
- **External company websites**: Not tested yet — synthetic localhost fixture only until an authorized QA origin is provided.
- **No OCR / local vision model**: Deterministic DOM bounds and Pillow pixel diff are complete without vision inference (consistent with 8 GB RAM CPU-only budget).
- **Form submission**: Intentionally blocked in field-matrix mode (`P3-08`); submission testing requires an explicitly approved Phase 2 Workflow.
- **Independent AI quality gate (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** (unchanged; Phase 3 does not depend on Ollama).
- **Recommended next phase**: **Phase 4 — API Testing Laboratory (`P4-01`–`P4-10`)** — editable requests, safe collection import, JSON/schema/status/timing assertions, sanitized observations, and UI/API correlation.
