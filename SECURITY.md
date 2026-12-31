# Security Policy & Honest Threat Model — TestPilot AI

## 1. Security Posture

TestPilot AI is designed as a **local-first, single-user QA workstation** running strictly on loopback (`127.0.0.1`) against explicitly authorized **non-production** targets.

It is **not** hardened for multi-tenant SaaS hosting, public internet exposure, untrusted multi-user access, penetration testing, or production data mutation.

### Non-Negotiable Safety Rails (Enforced in Code)
- **Loopback-only API & UI binding:** `APP_HOST` validates loopback (`127.0.0.1`, `localhost`, `::1`); `.streamlit/config.toml` binds `127.0.0.1`.
- **Per-install bearer authentication:** Generated via `secrets.token_urlsafe(32)`, stored in `data/.app_token` (`0o600` on POSIX), verified with `hmac.compare_digest`.
- **Strict project & environment isolation:** Every domain entity carries `project_id` and returns `404` on cross-project access. Reusable Playwright auth state is keyed by `(project_id, environment_id)` in RAM only; cross-environment session reuse in crawling is blocked (`cross_environment_session_denied`).
- **Hard-disabled telemetry & production execution:** `ENABLE_TELEMETRY=false` and `ALLOW_PRODUCTION=false` raise validation errors if set to `true`. `EMERGENCY_CLEANUP_ENABLED=true` cannot be disabled in production mode.
- **Offline-first default:** `AI_PROVIDER=disabled` by default; no external cloud AI calls are required or made.

---

## 2. Threat Model & Implemented Mitigations

| Threat | Mitigation | Residual Risk / Honest Limitation |
|---|---|---|
| **Mutating requests during read-only crawling** | 4-mode network policy (`app/policy/network_policy.py`) separating `readonly_discovery`, `readonly_inspection`, `approved_execution`, and `authorized_mutation`. Read-only discovery blocks `POST`/`PUT`/`PATCH`/`DELETE`, GraphQL mutations (POST & GET query), WebSockets (`ws://`/`wss://`, `route_web_socket`), `sendBeacon`/ping, and form submissions at both DOM (`READONLY_INIT_SCRIPT`) and Playwright route layers; fails closed on guard errors. | Manual interactive login sessions (`PersistentBrowserSession`) intentionally permit in-scope form `POST` so human testers can log in. |
| **SSRF, cloud metadata, & redirect bypasses** | `app/policy/ssrf.py` blocks unsafe schemes (`file:`, `gopher:`, `ftp:`, `javascript:`, `data:`, `blob:`), embedded credentials (`user:pass@host`), control chars/backslashes, raw & double-encoded path traversal (`..`, `%2e%2e`), percent-encoded hosts, alternate IP encodings (hex, octal, decimal integer, short dotted, IPv4-mapped IPv6), link-local/unspecified/multicast/reserved IPs, and cloud metadata (`169.254.169.254`, `metadata.google.internal`, `fd00:ec2::254`) unconditionally. Loopback/private hosts are blocked unless explicitly configured on the approved origin. Playwright uses pre-DNS `route.fetch(max_redirects=0)`; HTTPX uses `follow_redirects=False`. | DNS rebinding between validation and socket connect is mitigated on DNS-check calls, not guaranteed globally without an OS/proxy pinning layer. |
| **Approval replay / TOCTOU tampering** | Canonical SHA-256 plan-hash approvals bound to `(env_id, origin, allow_mutations, plan)` with expiry TTL; consumed atomically via conditional SQL `UPDATE` prior to execution. | Single-operator local machine threat model assumes operator controls the host OS account. |
| **Secret leakage in DB, logs, exports, or AI prompts** | Centralized `app/policy/redaction.py`: exact runtime secret scrubbing, regex patterns (Bearer/Basic/JWT/AWS/OpenAI/GitHub/Google/key/password/token/session), configurable custom regex patterns, URL query redaction, header masking, HTML `<input>` secret scrubbing, `redact_for_export()` (redaction + CSV/XLSX formula-injection escaping), and `SanitizingLogFilter`. Auth state lives strictly in RAM and wipes on clear/shutdown/emergency cleanup. | Regex redaction cannot detect arbitrary unstructured secrets or novel proprietary token formats unless configured via custom patterns. |
| **Sensitive data in screenshots** | Compositor-level Playwright `mask` overlays (`SCREENSHOT_MASK_SENSITIVE=true`), auth/payment-route warnings (`is_auth_like_route`), manual rectangular masking (`apply_manual_masks`), and best-effort zero-overwrite deletion (`secure_delete_file`). | Automated CSS selector masking **cannot guarantee full PII removal** (e.g., PII rendered inside canvas, images, plain text labels, or custom widgets). Always review screenshots manually before sharing. SSD wear leveling limits physical erasure guarantees — enable OS full-disk encryption (BitLocker). |
| **Resource exhaustion (DoS / OOM)** | HTTPX API runner uses `client.stream(...)` aborting at `MAX_RESPONSE_BYTES` (256 KB) without buffering full oversized bodies; 1 MB request body cap; 50-header cap; 2 MB Postman/OpenAPI cap; 100 imported requests max; 20-page crawl cap; 10 MB document upload cap; 1 active browser/job limit; configurable RAM safeguards (`standard`/`low_memory`/`ultra_low`). | SQLite WAL files and accumulated screenshots grow on disk unless pruned under retention rules. |
| **Untrusted AI output / prompt injection** | Untrusted documents wrapped in `wrap_untrusted_content()` delimiters; strict Pydantic v2 validation; server-side requirement-ref checks; AI has zero shell, filesystem, network, or self-approval permissions. | Small local LLMs can still produce low-quality or incomplete drafts (`NFR-07` remains `FAILED / EXPERIMENTAL`). Human review is mandatory. |
| **Static/dependency vulnerability scanning** | Executed locally (`bandit==1.9.4`, `pip-audit==2.10.1`): Bandit scanned `21,484` LOC (`0` High, `0` Medium, `13` Low — all triaged false positives: mypy asserts & `B105` enum/typo-dict/counter literals). **`pip-audit` reduced from `183` advisories down to `0` actionable advisories (`1` ignored)** after upgrading `pypdf==5.9.0 → 7.4.2`, `pillow==11.3.0 → 13.0.0`, and `pytest==8.4.2 → 9.2.0` (`3f0e217`). `.github/workflows/ci.yml` now **fails CI** on new dependency vulnerabilities (`continue-on-error: true` removed). | **Documented exception:** `CVE-2026-137940` (unpatched upstream `pillow==13.0.0` `PIL.ImageMath` `INT32_MIN / -1` advisory — TestPilot never imports `PIL.ImageMath`). `gitleaks` was not installed locally. |
| **Backup archive & decompression bombs** | `verify_backup_staged()` uses `target.relative_to(base_resolved)` (fixes prefix-collision zip-slip), rejects backslashes/nulls, caps file count (`5,000`), and streams extraction capped at `250 MB`. `app/runners/api.py` sends `Accept-Encoding: identity`, streams `resp.iter_raw()`, bounds `gzip`/`deflate` decompression to `byte_cap`, and rejects unknown encodings (`br`, etc.). `fetch_openapi_spec_from_env()` enables `resolve_dns=True` for non-`local` targets. | `python-docx` / `openpyxl` still validate zip headers before parsing; `CVE-2026-137940` exception remains tracked until upstream Pillow releases a patch. |

---

## 3. Reporting a Vulnerability

Do **not** open public issues containing credentials, internal URLs, screenshots, or private company data. Keep local tokens (`data/.app_token`), `.env`, and `data/testpilot.db` strictly excluded from Git.
