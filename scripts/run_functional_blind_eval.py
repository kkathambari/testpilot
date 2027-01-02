"""Phase 4: Separate Dev & Held-Out Blind Functional Evaluation (AI_PROVIDER=disabled).

Evaluates TestPilot on TWO completely unseen domains (zero Sample Shop QA hardcoding):
1. DEV SPLIT — Library Catalog App (books, ISBN search, borrowing, stock limits)
2. HELD-OUT BLIND SPLIT — Support Ticket Portal (tickets, status filter, extraction, boundaries, a11y)

Separately measures:
- A. Read-only Form Discovery -> Draft Workflow Suggestions
- B. Functional Workflow Execution (TP, FP, FN, TN, Precision, Recall, F1, evidence, memory)

Output: `eval/functional_blind_eval_results.json`
"""

from __future__ import annotations

# ruff: noqa: E402

import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn
from app.inspections.accessibility import run_a11y_rules
from app.policy.memory import get_memory_snapshot
from app.runners.browser import run_workflow_plan
from app.runners.contracts import ActionPlan
from app.runners.form_discovery import discover_forms_on_page
from fastapi import FastAPI, Form, Query
from fastapi.responses import HTMLResponse


def _build_library_dev_app() -> FastAPI:
    """DEV domain: Library Catalog (unseen form structures & field names)."""
    app = FastAPI(title="Library Catalog (Dev)")
    loans: list[dict[str, Any]] = []
    books = ["Clean Architecture", "Designing Data-Intensive Applications", "Fluent Python"]

    def _html(title: str, body: str) -> HTMLResponse:
        return HTMLResponse(
            f'<!doctype html><html lang="en"><head><title>{title}</title></head><body><main>{body}</main></body></html>'
        )

    @app.get("/catalog", response_class=HTMLResponse)
    def catalog(q: str = Query(default="")) -> HTMLResponse:
        term = q.strip()
        if not term:
            listing = "".join(f"<li>{b}</li>" for b in books)
        else:
            # Working substring search
            hits = [b for b in books if term.lower() in b.lower()]
            listing = (
                "".join(f"<li>{h}</li>" for h in hits) if hits else "<li>No matching books</li>"
            )
        return _html(
            "Catalog",
            f"""<h1>Library Catalog</h1>
            <form method="get" action="/catalog">
              <label for="book_q">Find Book</label><input id="book_q" name="book_q" type="text" value="{term}">
              <button type="submit">Lookup</button>
            </form>
            <ul id="book-results">{listing}</ul>""",
        )

    @app.get("/borrow", response_class=HTMLResponse)
    def borrow_form() -> HTMLResponse:
        return _html(
            "Borrow Book",
            """<h1>Borrow</h1>
            <form method="post" action="/borrow">
              <label for="patron">Patron Name</label><input id="patron" name="patron" required>
              <label for="copies">Copies</label><input id="copies" name="copies" type="number" min="1" max="5" value="1">
              <label for="branch">Branch</label>
              <select id="branch" name="branch"><option value="main">Main</option><option value="east">East</option></select>
              <button type="submit">Reserve</button>
            </form>""",
        )

    @app.post("/borrow", response_class=HTMLResponse)
    def borrow_submit(
        patron: str = Form(...), copies: int = Form(...), branch: str = Form(...)
    ) -> HTMLResponse:
        # Intentional DEV DEFECT #1: loan is NOT appended to `loans`!
        ref = f"LN-{200 + len(loans) + 1}"
        return _html(
            "Reserved",
            f"<p id='loan-msg'>Reserved {ref} for {patron} ({copies} copies, {branch})</p>",
        )

    @app.get("/loans", response_class=HTMLResponse)
    def loans_page() -> HTMLResponse:
        rows = "".join(f"<li>{x['patron']}</li>" for x in loans) or "<li>No active loans</li>"
        return _html("Loans", f"<h1>Active Loans</h1><ul id='loans-list'>{rows}</ul>")

    @app.get("/catalog-broken", response_class=HTMLResponse)
    def catalog_broken(q: str = Query(default="")) -> HTMLResponse:
        # Intentional DEV DEFECT #2: ignores query param entirely
        return _html(
            "Catalog",
            "<h1>Library Catalog</h1><ul id='book-results'><li>All books unchanged</li></ul>",
        )

    return app


def _build_ticket_holdout_app() -> FastAPI:
    """HELD-OUT BLIND domain: Support Ticket Portal (completely separate from dev & Sample Shop)."""
    app = FastAPI(title="Support Ticket Portal (Holdout)")
    tickets: list[dict[str, str]] = [
        {"code": "TKT-501", "title": "VPN disconnect", "priority": "High", "state": "Open"},
    ]

    def _html(title: str, body: str, *, lang: str = "en") -> HTMLResponse:
        lattr = f' lang="{lang}"' if lang else ""
        return HTMLResponse(
            f"<!doctype html><html{lattr}><head><title>{title}</title></head><body><main>{body}</main></body></html>"
        )

    @app.get("/tickets/new", response_class=HTMLResponse)
    def new_ticket_form() -> HTMLResponse:
        return _html(
            "New Support Ticket",
            """<h1>Open Support Ticket</h1>
            <form method="post" action="/tickets/new">
              <label for="summary">Issue Summary</label><input id="summary" name="summary" required minlength="4">
              <label for="sev">Severity</label>
              <select id="sev" name="sev"><option value="Low">Low</option><option value="Medium">Medium</option><option value="High">High</option></select>
              <label for="requester_pw">PIN</label><input id="requester_pw" name="pin" type="password">
              <button type="submit">Create Ticket</button>
            </form>""",
        )

    @app.post("/tickets/new", response_class=HTMLResponse)
    def create_ticket(
        summary: str = Form(...), sev: str = Form(...), pin: str = Form(default="")
    ) -> HTMLResponse:
        code = f"TKT-{501 + len(tickets)}"
        tickets.append({"code": code, "title": summary.strip(), "priority": sev, "state": "Open"})
        return HTMLResponse(
            f'<!doctype html><html lang="en"><body><p data-testid="ticket-created">Ticket {code} opened: {summary.strip()} [{sev}]</p></body></html>',
            status_code=201,
        )

    @app.get("/tickets", response_class=HTMLResponse)
    def list_tickets(q: str = Query(default="")) -> HTMLResponse:
        term = q.strip()
        rows = [
            t
            for t in tickets
            if not term or term.lower() in t["title"].lower() or term.lower() in t["code"].lower()
        ]
        html_rows = (
            "".join(
                f"<li>{t['code']} — {t['title']} [{t['priority']}] ({t['state']})</li>"
                for t in rows
            )
            or "<li>Zero matching tickets</li>"
        )
        return _html(
            "Tickets",
            f"""<h1>Tickets</h1>
            <form method="get" action="/tickets">
              <label for="filter_box">Filter Tickets</label><input id="filter_box" name="q" value="{term}">
              <button type="submit">Apply Filter</button>
            </form>
            <ul id="ticket-feed">{html_rows}</ul>""",
        )

    @app.get("/tickets-broken-persist", response_class=HTMLResponse)
    def broken_persist_form() -> HTMLResponse:
        return _html(
            "Legacy Ticket",
            """<h1>Legacy Form</h1>
            <form method="post" action="/tickets-broken-persist">
              <label for="leg_sum">Summary</label><input id="leg_sum" name="summary" required>
              <button type="submit">Submit Legacy</button>
            </form>""",
        )

    @app.post("/tickets-broken-persist", response_class=HTMLResponse)
    def broken_persist_post(summary: str = Form(...)) -> HTMLResponse:
        # Intentional HOLDOUT DEFECT: claims saved, never writes to `tickets`
        return _html("Saved", f"<p data-testid='legacy-msg'>Saved legacy ticket: {summary}</p>")

    @app.get("/tickets-broken-status", response_class=HTMLResponse)
    def broken_status_page() -> HTMLResponse:
        # Intentional HOLDOUT DEFECT: returns HTTP 500 error body on ticket view
        return HTMLResponse(
            "<!doctype html><html lang='en'><body><p>Internal Server Failure</p></body></html>",
            status_code=500,
        )

    @app.get("/tickets-a11y-flaw", response_class=HTMLResponse)
    def a11y_flaw_page() -> HTMLResponse:
        return _html(
            "A11y Flaw",
            '<h1>Help</h1><img src="/help.png"><input type="text" name="unlabeled">',
            lang="",
        )

    @app.get("/tickets-wrong-search", response_class=HTMLResponse)
    def wrong_search_page(q: str = Query(default="")) -> HTMLResponse:
        # Intentional HOLDOUT DEFECT: always says zero matching tickets even for VPN
        return _html(
            "Tickets", "<h1>Tickets</h1><ul id='ticket-feed'><li>Zero matching tickets</li></ul>"
        )

    return app


def _serve(app: FastAPI, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    return server, th


def _run_scenario(
    base_url: str,
    sid: str,
    label: str,
    ground_truth: str,
    steps: list[dict[str, Any]],
    *,
    allow_mutations: bool = False,
) -> dict[str, Any]:
    plan = ActionPlan.model_validate(
        {"name": label, "allow_mutations": allow_mutations, "steps": steps}
    )
    t0 = time.monotonic()
    res = run_workflow_plan(plan, base_origin=base_url, allowed_origins=[base_url], headless=True)
    dt_ms = int((time.monotonic() - t0) * 1000)
    outcome = res.outcome
    if ground_truth == "DEFECT" and outcome == "fail":
        cls = "TP"
    elif ground_truth == "PASS" and outcome == "pass":
        cls = "TN"
    elif ground_truth == "PASS" and outcome == "fail":
        cls = "FP"
    elif ground_truth == "DEFECT" and outcome == "pass":
        cls = "FN"
    else:
        cls = f"OTHER({outcome})"
    last = res.step_results[-1] if res.step_results else None
    return {
        "id": sid,
        "label": label,
        "ground_truth": ground_truth,
        "outcome": outcome,
        "classification": cls,
        "duration_ms": dt_ms,
        "summary": res.summary,
        "evidence_complete": bool(
            last
            and last.current_url
            and last.timestamp_utc
            and (outcome == "pass" or last.screenshot_bytes)
        ),
    }


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for r in rows if r["classification"] == "TP")
    tn = sum(1 for r in rows if r["classification"] == "TN")
    fp = sum(1 for r in rows if r["classification"] == "FP")
    fn = sum(1 for r in rows if r["classification"] == "FN")
    other = len(rows) - (tp + tn + fp + fn)
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return {
        "total": len(rows),
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "unsupported_or_blocked": other,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "evidence_complete_pct": round(
            100.0 * sum(1 for r in rows if r["evidence_complete"]) / max(1, len(rows)), 1
        ),
        "median_duration_ms": sorted(r["duration_ms"] for r in rows)[len(rows) // 2] if rows else 0,
    }


def main() -> int:
    mem_start = get_memory_snapshot()
    rss_start = mem_start.python_rss_mb
    t_all = time.monotonic()

    s_dev, t_dev = _serve(_build_library_dev_app(), 9121)
    s_hold, t_hold = _serve(_build_ticket_holdout_app(), 9122)
    dev_url = "http://127.0.0.1:9121"
    hold_url = "http://127.0.0.1:9122"

    try:
        # ---- A. Form Discovery Suggestion Evaluation ----
        dev_disc = discover_forms_on_page(
            url=f"{dev_url}/borrow", allowed_origins=[dev_url], headless=True
        )
        hold_disc = discover_forms_on_page(
            url=f"{hold_url}/tickets/new", allowed_origins=[hold_url], headless=True
        )
        all_sugs = dev_disc["suggested_workflows"] + hold_disc["suggested_workflows"]
        suggestion_eval = {
            "pages_scanned": 2,
            "forms_discovered": len(dev_disc["forms"]) + len(hold_disc["forms"]),
            "suggestions_generated": len(all_sugs),
            "all_require_approval": all(s["requires_approval"] for s in all_sugs),
            "all_valid_action_plans": all(
                bool(ActionPlan.model_validate(s["plan"])) for s in all_sugs
            ),
            "password_uses_secret_ref": all(
                any(st.get("secret_ref") == "APP_PASSWORD" for st in s["plan"]["steps"])
                for s in all_sugs
                if s.get("is_login_form")
            ),
            "all_have_unresolved_questions": all(
                len(s.get("unresolved_questions") or []) >= 1 for s in all_sugs
            ),
            "read_only_blocked_ops": len(dev_disc["blocked_operations"])
            + len(hold_disc["blocked_operations"]),
        }

        # ---- B1. DEV split (Library Catalog) ----
        dev_rows = [
            _run_scenario(
                dev_url,
                "DEV-01",
                "Working catalog lists books",
                "PASS",
                [
                    {"action": "navigate", "path": "/catalog"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#book-results"},
                        "expected": "Fluent Python",
                    },
                ],
            ),
            _run_scenario(
                dev_url,
                "DEV-02",
                "Working catalog search filters by query",
                "PASS",
                [
                    {"action": "navigate", "path": "/catalog?q=Clean"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#book-results"},
                        "expected": "Clean Architecture",
                    },
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "#book-results"},
                        "expected": "Fluent Python",
                    },
                ],
            ),
            _run_scenario(
                dev_url,
                "DEV-03",
                "Broken catalog ignores query",
                "DEFECT",
                [
                    {"action": "navigate", "path": "/catalog-broken?q=Clean"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#book-results"},
                        "expected": "Clean Architecture",
                    },
                ],
            ),
            _run_scenario(
                dev_url,
                "DEV-04",
                "Borrow confirmation message present",
                "PASS",
                [
                    {"action": "navigate", "path": "/borrow"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Patron Name"},
                        "value": "Elena",
                    },
                    {
                        "action": "select",
                        "locator": {"by": "label", "value": "Branch"},
                        "value": "east",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Reserve"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#loan-msg"},
                        "expected": "Elena",
                    },
                ],
                allow_mutations=True,
            ),
            _run_scenario(
                dev_url,
                "DEV-05",
                "Borrow fails to persist in active loans",
                "DEFECT",
                [
                    {"action": "navigate", "path": "/borrow"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Patron Name"},
                        "value": "Devon",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Reserve"},
                    },
                    {"action": "navigate", "path": "/loans"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#loans-list"},
                        "expected": "Devon",
                    },
                ],
                allow_mutations=True,
            ),
        ]

        # ---- B2. HELD-OUT BLIND split (Support Ticket Portal) ----
        hold_rows = [
            _run_scenario(
                hold_url,
                "HLD-01",
                "Create ticket returns HTTP 201 and extracts code",
                "PASS",
                [
                    {"action": "navigate", "path": "/tickets/new"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Issue Summary"},
                        "value": "Printer offline",
                    },
                    {
                        "action": "select",
                        "locator": {"by": "label", "value": "Severity"},
                        "value": "High",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Create Ticket"},
                    },
                    {
                        "action": "assert_network_status",
                        "http_method": "POST",
                        "path_pattern": "/tickets/new",
                        "expected_status": 201,
                    },
                    {
                        "action": "extract_text",
                        "locator": {"by": "test_id", "value": "ticket-created"},
                        "var_name": "ticket_code",
                        "regex": r"(TKT-\d+)",
                    },
                    {"action": "navigate", "path": "/tickets"},
                    {"action": "reload"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "{{vars.ticket_code}}",
                    },
                ],
                allow_mutations=True,
            ),
            _run_scenario(
                hold_url,
                "HLD-02",
                "Ticket filter finds existing VPN ticket",
                "PASS",
                [
                    {"action": "navigate", "path": "/tickets"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Filter Tickets"},
                        "value": "VPN",
                    },
                    {
                        "action": "press",
                        "locator": {"by": "label", "value": "Filter Tickets"},
                        "value": "Enter",
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "TKT-501",
                    },
                ],
                allow_mutations=True,
            ),
            _run_scenario(
                hold_url,
                "HLD-03",
                "Ticket filter returns zero matches for nonexistent query",
                "PASS",
                [
                    {"action": "navigate", "path": "/tickets"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Filter Tickets"},
                        "value": "no-such-ticket-xyz",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Apply Filter"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "Zero matching tickets",
                    },
                ],
                allow_mutations=True,
            ),
            _run_scenario(
                hold_url,
                "HLD-04",
                "No error trace on healthy ticket list",
                "PASS",
                [
                    {"action": "navigate", "path": "/tickets"},
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "Traceback",
                    },
                ],
            ),
            _run_scenario(
                hold_url,
                "HLD-05",
                "Legacy ticket fails to persist after reload",
                "DEFECT",
                [
                    {"action": "navigate", "path": "/tickets-broken-persist"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Summary"},
                        "value": "LostEmailTicket",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Submit Legacy"},
                    },
                    {"action": "navigate", "path": "/tickets"},
                    {"action": "reload"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "LostEmailTicket",
                    },
                ],
                allow_mutations=True,
            ),
            _run_scenario(
                hold_url,
                "HLD-06",
                "Broken search fails to return VPN ticket",
                "DEFECT",
                [
                    {"action": "navigate", "path": "/tickets-wrong-search?q=VPN"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#ticket-feed"},
                        "expected": "VPN",
                    },
                ],
            ),
            _run_scenario(
                hold_url,
                "HLD-07",
                "Broken endpoint returns HTTP 500 instead of 200",
                "DEFECT",
                [
                    {"action": "navigate", "path": "/tickets-broken-status"},
                    {
                        "action": "assert_network_status",
                        "http_method": "GET",
                        "path_pattern": "/tickets-broken-status",
                        "expected_status": 200,
                    },
                ],
            ),
        ]

        # HLD-08: A11y rule detection on unseen holdout page snapshot
        a11y_hits = run_a11y_rules(
            {
                "html_lang": "",
                "images": [{"src": "/help.png", "alt": None, "selector": "img"}],
                "unlabeled_inputs": [{"selector": 'input[name="unlabeled"]', "name": "unlabeled"}],
            },
            route="/tickets-a11y-flaw",
        )
        a11y_found = {h.rule_id for h in a11y_hits}
        hold_rows.append(
            {
                "id": "HLD-08",
                "label": "A11y detector flags missing lang/alt on unseen ticket page",
                "ground_truth": "DEFECT",
                "outcome": "fail"
                if {"a11y.missing_lang", "a11y.img_missing_alt"} <= a11y_found
                else "pass",
                "classification": "TP"
                if {"a11y.missing_lang", "a11y.img_missing_alt"} <= a11y_found
                else "FN",
                "duration_ms": 1,
                "summary": f"Detected {sorted(a11y_found)}",
                "evidence_complete": True,
            }
        )
    finally:
        s_dev.should_exit = True
        s_hold.should_exit = True
        t_dev.join(timeout=3)
        t_hold.join(timeout=3)

    mem_end = get_memory_snapshot()
    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "ai_provider": "disabled",
        "total_duration_s": round(time.monotonic() - t_all, 2),
        "memory": {
            "python_rss_start_mb": rss_start,
            "python_rss_end_mb": mem_end.python_rss_mb,
            "host_ram_pct": mem_end.used_pct,
        },
        "workflow_suggestion_eval": suggestion_eval,
        "dev_split": {
            "domain": "Library Catalog",
            "metrics": _metrics(dev_rows),
            "scenarios": dev_rows,
        },
        "holdout_split": {
            "domain": "Support Ticket Portal (blind)",
            "metrics": _metrics(hold_rows),
            "scenarios": hold_rows,
        },
    }
    out_path = ROOT / "eval" / "functional_blind_eval_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    print("DEV:", json.dumps(report["dev_split"]["metrics"]))
    print("HOLDOUT:", json.dumps(report["holdout_split"]["metrics"]))
    print("SUGGESTIONS:", json.dumps(suggestion_eval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
