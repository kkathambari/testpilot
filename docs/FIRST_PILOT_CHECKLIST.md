# First Supervised Pilot Checklist (One Authorized Non-Production Module)

**Target rule**: Pick **one** low-risk, non-production module (e.g., an internal QA order-view or search screen) before expanding to additional modules.

---

## A. Pre-Flight Authorization & Environment
- [ ] Written permission obtained from team lead / owner specifying exact **origin**, **allowed paths**, and **non-production environment** (`dev` / `qa` / `staging`).
- [ ] Dedicated **non-admin test account** prepared (no production credentials, no real customer PII).
- [ ] `.env` configured with `AI_PROVIDER=disabled` and the 5 `ENABLE_*=true` flags (`ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`).
- [ ] Online SQLite backup verified (`.\scripts\backup.ps1`).
- [ ] Start TestPilot AI (`.\scripts\start.ps1`) and confirm `http://127.0.0.1:8000/api/v1/health` shows `db_integrity_ok: true` and `db_migration: 09d1f585463f`.

## B. Supervised Browser Session (Website Inspector)
- [ ] Create isolated project and register the authorized environment (leave `allow_mutations=false` for read-only pilot).
- [ ] Launch **Persistent Live Browser** (headed Chromium visible on desktop).
- [ ] Log in manually inside Chromium with the approved test account (do not paste passwords into TestPilot forms or screenshots).
- [ ] Navigate through 3–5 representative pages in the chosen module.
- [ ] On each key screen, click **Capture Current Live Page**, **Scan Text & UI on Live Page**, and (on 1–2 form fields) **Check Field Without Reloading**.
- [ ] Confirm **no** out-of-scope redirects or unexpected external calls succeeded.
- [ ] Click **Close Browser & Release RAM** when finished.

## C. API Verification (Optional — Read-Only First)
- [ ] Import a small subset (2–5 `GET` requests) or author them manually in **API Lab**.
- [ ] Add explicit assertions (`status_eq`, `json_exists`, `json_type`, `header_exists`).
- [ ] Supply any required Bearer token only in the ephemeral password input.
- [ ] Approve and run each request once; verify token is absent from response excerpt, DB, and exported CSV.

## D. Human Triage & Defect Drafting
- [ ] Open **Reports & Workspace → Unified Findings Inbox**.
- [ ] Confirm every automated finding starts in `NEW` status (nothing auto-confirmed).
- [ ] Dismiss intentional design/punctuation false positives and record rule exceptions where appropriate.
- [ ] Convert **only genuinely verified** defects to **Draft Bug** reports; fill missing expected behavior manually before sharing.
- [ ] Export daily Markdown / CSV report and verify counts match actual session work.

## E. Post-Pilot Go / No-Go Review
- [ ] Record elapsed time, defects found, false positives, missed defects, and peak laptop RAM in [MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md](MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md).
- [ ] Confirm zero secrets leaked, zero unauthorized requests, and clean Chromium exit.
- [ ] Decide: expand to module #2, tune specific heuristic rules (e.g., `Order #` FP / clipped `<span>` FN), or keep manual-only.
