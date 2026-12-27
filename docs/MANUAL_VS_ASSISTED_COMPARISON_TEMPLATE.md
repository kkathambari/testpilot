# Manual vs. TestPilot-Assisted Testing — Pilot Comparison Template

Use this sheet to measure real value honestly on **one authorized non-production module** before adopting TestPilot AI across more workflows.

---

## 1. Pilot Session Metadata
- **Date / Timezone**: `YYYY-MM-DD (Asia/Kolkata)`
- **Project / Module**: `________________`
- **Build / Environment**: `________________` *(non-production only)*
- **Browser / Viewport(s)**: `Chromium · 1440×900, 768×1024, 390×844`
- **AI Mode**: `AI_PROVIDER=disabled` *(keep free-form AI generation marked EXPERIMENTAL)*
- **Tester**: `________________`

---

## 2. Side-by-Side Execution Metrics

| Metric | Pure Manual QA | TestPilot-Assisted QA | Delta (Assisted − Manual) | Notes |
|---|---:|---:|---:|---|
| **Total session time (min)** | | | | Include login, checks, triage, and bug writing |
| **Time to inspect UI/text/layout (min)** | | | | |
| **Time to run input validation checks (min)** | | | | |
| **Time to verify read-only API checks (min)** | | | | |
| **Time to draft & format bug reports (min)** | | | | |
| **Time to compile daily summary report (min)** | | | | |
| **Genuine defects found (verified by human)** | | | | Do NOT count unverified candidates |
| **False positives dismissed** | `N/A` | | | Track exact rules causing noise |
| **Defects missed (found by other method)** | | | | Note why (e.g., typo, Shadow DOM, `<span>` clip) |
| **Evidence screenshots / API excerpts captured** | | | | |
| **Peak laptop RAM observed (GB / %)** | | | | From Task Manager or soak log |

---

## 3. Finding-Level Accuracy Log (Fill During Triage)

| Finding ID | Source (`browser_live` / `ui_scan` / `field` / `api`) | Rule ID | Human Verdict (`CONFIRMED` / `FP` / `CLARIFY` / `BLOCKED`) | Time to Triage (s) | Notes |
|---|---|---|---|---:|---|
| `FND-001` | | | | | |
| `FND-002` | | | | | |
| `FND-003` | | | | | |
| `FND-004` | | | | | |
| `FND-005` | | | | | |

---

## 4. Safety & Privacy Audit
- [ ] Zero production or unapproved URLs contacted
- [ ] Zero passwords, cookies, or Bearer tokens visible in exports, logs, or screenshots
- [ ] Zero findings promoted to `CONFIRMED` without explicit human review
- [ ] Chromium closed cleanly (`Close Browser & Release RAM`) and laptop remained responsive

---

## 5. Pilot Outcome Summary
- **Time saved (minutes / %)**: `____`
- **Top 2 helpful capabilities**: `1. ______________  2. ______________`
- **Top 2 friction points / noise sources**: `1. ______________  2. ______________`
- **Recommendation**: `[ ] Expand to 2nd module   [ ] Tune specific rules first   [ ] Stay manual`
