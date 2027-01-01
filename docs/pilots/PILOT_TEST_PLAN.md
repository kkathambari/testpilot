# Pilot Test Plan — TestPilot AI (`v1.2.0` candidate)

This plan defines **5 reproducible, non-production pilot scenarios** against controlled local fixtures (`scripts/run_pilot_scenarios.py` + `demo/sample_qa_site/app.py`). Zero external websites, zero real payment data, and zero real credentials are used.

> **Honesty notice:** Automated execution of these 5 scenarios validates **ground-truth detection & workflow correctness** only. It is **not** a substitute for independent human tester pilot sessions. Human feedback remains `NOT RUN` until actual participants execute the workflow.

## Pilot Scenarios & Ground Truth

| Pilot | Scope | Ground-Truth Checks | Mode Breakdown |
|---|---|---|---|
| **Pilot 1 — Login & Authentication** | `/pilot/login` | Valid/invalid case generation, password masking in PNG screenshot, generic error expectation | Deterministic design (auto), screenshot masking (auto), manual login UX (human) |
| **Pilot 2 — Registration & Form Validation** | `/pilot/register` | Boundary rules (`8-64`), missing label (`unlabeled_tax_id`) detected and classified as `accessibility_finding` (D-09) | Deterministic design + DOM scan (auto), review & approval (human) |
| **Pilot 3 — E-Commerce Workflow (Synthetic)** | `/orders/sample?mode=flawed` | Replacement char (`\uFFFD`), repeated punctuation (`Save@@`), broken image (`/missing-thumb.png`) | Read-only scan (auto), defect promotion & bug export (human) |
| **Pilot 4 — API Testing (Local Mock)** | `/api/*` | `GET` flawed (missing `id`), `POST` create (`201`), `PUT` update (`200`), `DELETE` (`200`), unauth (`401`), external redirect (`BLOCKED`) | Single-use approval + HTTPX streaming runner (auto), assertion authoring (human) |
| **Pilot 5 — Accessibility & Responsive UI** | `/pilot/a11y` (`1440×900`, `390×844`) | `missing_lang`, `img_missing_alt`, `missing_label`, `missing_accessible_name`, `duplicate_id`, `heading_level_skip`, `horizontal_overflow`, `broken_image`, `replacement_char`, `duplicate_word`, `repeated_punctuation`, **plus** zero false positives on Tamil/₹/™ text | Structural checks (auto), contrast/keyboard/screen-reader audit (human) |

## Reproducible Command
```powershell
.venv\Scripts\python.exe scripts/run_pilot_scenarios.py
```
Outputs JSON results to `eval/pilot_scenarios_results.json`.
