# Defect Observations Log — Phase 4 Pilots & Prior Audits

| ID | Source | Severity | Observation | Resolution Status |
|---|---|---|---|---|
| **D-01** | Post-push clean-env audit | High (CI) | `test_memory_safeguards.py` leaked `os.environ` | **FIXED** (`8963b9c`) |
| **D-02** | Post-push clean-env audit | High (CI) | `test_srs_v2_phase1.py` leaked `os.environ` | **FIXED** (`8963b9c`) |
| **D-03** | Post-push remote check | High (CI) | `TestPilot CI` never ran on `feat/*` | **FIXED** (PR #1 green) |
| **D-04** | 30-min soak run | Medium | Global `ctypes.windll` singleton collision | **FIXED** (`8963b9c`) |
| **D-05** | 30-min soak run | Medium | Soak swallowed HTTP `429` silently | **FIXED** (`8963b9c`) |
| **D-06** | 30-min soak run | Medium | Soak required manual `PYTHONPATH=.` | **FIXED** (`8963b9c`) |
| **D-07** | Live Ollama `qwen2.5:1.5b` | Medium | `2` `privacy_email_disclosure` contradictions + `1` timeout + vague assertions | **MITIGATED** in `consistency.py` & `v3.2`; **`NFR-07` remains `FAIL / EXPERIMENTAL`** |
| **D-08** | E2E screenshot review | Low | `5_Bugs.py` defaulted to AI tab when AI disabled | **FIXED** (`2937f9d`) |
| **D-09** | E2E finding review | Low | `a11y.missing_label` had `category="layout_candidate"` | **FIXED** (`2937f9d`) |
| **D-10** | E2E health screenshot | Low | Empty `Model: `` ` & misleading monitoring-only shutdown text | **FIXED** (`2937f9d`) |
| **D-11** | Full pytest warnings | Low | Deprecated `Image.getdata()` in `test_screenshot_masking.py` | **FIXED** (`2937f9d`) |
| **D-12** | Phase 3 `dev_30` check | Low | `test_design.py` labeled error/accessibility requirement primary cases as `positive` | **FIXED** (Phase 3 commit) |
