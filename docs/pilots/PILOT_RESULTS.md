# Pilot Results — TestPilot AI (`v1.2.0` candidate)

**Date:** 2027-01-01
**Runner:** [scripts/run_pilot_scenarios.py](../../scripts/run_pilot_scenarios.py)
**Raw JSON:** [eval/pilot_scenarios_results.json](../../eval/pilot_scenarios_results.json)

> **CRITICAL DISTINCTION:**
> - **Automated ground-truth scenario runs:** **`5 / 5` PASSED** (`7.51 s` total, `AI_PROVIDER=disabled`)
> - **Independent human tester pilot sessions:** **`0` completed (`NOT RUN — no external participants tested yet`)**
>
> Preparing and automatically executing 5 synthetic pilot applications does **not** prove human-rated usefulness or daily time savings.

## Automated Ground-Truth Results

| Pilot | Setup | Automated Checks | Result | Human Session |
|---|---:|---|---|---|
| **Pilot 1 — Login & Authentication** | `2.28 s` | `2` deterministic cases generated; password field masked (`#1f2937`) in PNG (`>500` mask px) | **PASS** | `NOT RUN` |
| **Pilot 2 — Registration & Form Validation** | `1.48 s` | `2` deterministic cases; `a11y.missing_label` detected and classified as **`accessibility_finding`** (`D-09` verified) | **PASS** | `NOT RUN` |
| **Pilot 3 — E-Commerce Workflow (Synthetic)** | `1.32 s` | `3/3` TP, `0` FN (`100%` recall): `text.replacement_char`, `text.repeated_punctuation`, `layout.broken_image` | **PASS** | `NOT RUN` |
| **Pilot 4 — API Testing (Local Mock)** | `0.50 s` | `6/6` API runs: `GET` flawed (`fail`), `POST` (`pass`), `PUT` (`pass`), `DELETE` (`pass`), unauth `401` (`pass`), external redirect (`blocked`); `2` findings created | **PASS** | `NOT RUN` |
| **Pilot 5 — Accessibility & Responsive UI** | `1.65 s` | `11/11` TP, `0` FN (`100%` recall) across `a11y.*`, `layout.*`, `text.*`; **Tamil/₹/™ preserved** (`0` false positives) | **PASS** | `NOT RUN` |

## Limitations
- Real human pilot time-savings metrics (manual min vs assisted min), false-positive annoyance ratings, and trust scores remain **unmeasured** until consenting testers execute [PILOT_TEST_PLAN.md](PILOT_TEST_PLAN.md) and complete [USER_FEEDBACK.md](USER_FEEDBACK.md).
- Zero external/company web applications were accessed during this run.
