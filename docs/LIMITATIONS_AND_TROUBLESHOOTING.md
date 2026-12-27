# TestPilot AI — Known Limitations, Unsupported Scenarios & Troubleshooting

## 1. Known Detection Limitations (Confirmed by Blind 54-Scenario Holdout)
From our frozen, un-tuned blind evaluation (`eval/blind_holdout_results.json`, `TP=33, FP=1, FN=4, TN=16`, `P=97.1%`, `R=89.2%`, `F1=93.0%`):

| Case | Observed Behavior | Why / Guidance |
|---|---|---|
| Embedded single pipe (`Reference\|Code`) | **Missed (FN)** | Stray-symbol regex checks trailing punctuation/symbols, not single pipes between words. Review labels visually. |
| Misspelled words without dictionary (`Ordr Dtails`) | **Missed (FN)** | No spellchecker dictionary is bundled to keep the app offline and avoid false alarms on domain/multilingual terms. |
| Leading/trailing HTML spaces | **Missed (FN)** | Browsers trim unstyled leading/trailing spaces during HTML rendering; inspect source only when `white-space: pre` applies. |
| Clipped `<span>` badge (`overflow: hidden`) | **Missed (FN)** | `PHASE3_SCAN_SCRIPT` checks `button,input,select,textarea,a,div` for clipping, not inline-block `<span>`. Planned minor enhancement post-RC. |
| Normal `Order #4021` text | **False Positive (FP)** | `#` before digits can trigger the stray-symbol regex. Add a rule exception or review manually before logging a defect. |

## 2. Known Unsupported Scenarios (Out of Scope)
- **Production or unknown targets** (hard-blocked by policy).
- **CAPTCHA, MFA, or SSO bypass** (human completes login manually inside authorized scope).
- **Penetration testing, fuzzing, load/stress testing, or destructive mutations**.
- **Shadow DOM / cross-origin iframes / Canvas-rendered text / WebGL apps** (standard light DOM metadata only).
- **Full Postman script/expression compatibility** (pre-request/test JS scripts are never executed).
- **OpenAPI static import (`P4-08`)**, **OCR / vision LLM**, **native Android Appium / iOS testing**.
- **Autonomous bug filing to Jira/Azure DevOps/GitHub** (all bug reports are reviewable drafts/exports).
- **Unattended AI test generation (`NFR-07`)** — remains **EXPERIMENTAL** (`7/30` usable on `qwen2.5:1.5b`; `qwen3:4b` too slow on 4-thread CPU at `1.0–1.74 tok/s`).

## 3. Troubleshooting (Windows 10/11, 8 GB RAM)

| Symptom | Cause | Fix |
|---|---|---|
| Feature page shows warning *"disabled... Set `ENABLE_*=true`"* (`503`) | Default flags in `.env.example` are `false` | Copy `.env.example` to `.env`, set `ENABLE_BROWSER`, `ENABLE_UI_CHECKS`, `ENABLE_API_LAB`, `ENABLE_REPORTING`, `ENABLE_AGENT` to `true`, restart `.\scripts\start.ps1`. |
| Streamlit hangs waiting for `Email:` | Missing or read-only `~/.streamlit/credentials.toml` | Run: `New-Item -ItemType Directory -Force "$env:USERPROFILE\.streamlit"; "[general]`nemail = `"`"" \| Set-Content "$env:USERPROFILE\.streamlit\credentials.toml"`. |
| High RAM usage (>85%) | Browser + Ollama loaded simultaneously on 8 GB RAM | Set `AI_PROVIDER=disabled` during Playwright/API testing, and click **Close Browser & Release RAM** after finishing a session. |
| `400 approval_consumed` when re-running a workflow/API/agent plan | Single-use atomic approval already spent | Click **Approve** again to issue a fresh hash-bound approval. |
| `400 out_of_scope_url` / `out_of_scope_redirect` | Page, image, fetch, or 302 redirect left approved origin/path | Confirm target URL matches the environment's `base_url` / `allowed_origins` in **Project Settings**. |
| `400 mutation_denied` on `POST`/`PUT`/`PATCH`/`DELETE` | Mutations disabled by default | Enable `allow_mutations` on **both** the non-production environment and the single-run approval checkbox. |
| `422` when creating a Workflow | Missing `locator.value`, missing `role`, or absolute URL path | Use relative path (`/orders`) and typed locator (`{"by": "role", "role": "heading", "value": "Order details"}`). |
| Persistent session says *"no longer active"* | Idle timeout (`900 s` default), tab closed manually, or API restarted | Click **Close** if shown, then **Start Session** again. |
| Ollama slow or timing out | `qwen3:4b` on 4-thread CPU (`~1 tok/s`) | Use `AI_PROVIDER=disabled` for deterministic QA, or `OLLAMA_MODEL=qwen2.5:1.5b` with `AI_CASE_BATCH=2`. |
