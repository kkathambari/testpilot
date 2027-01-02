"""Phase 3: 15-Scenario Practical Functional Acceptance Suite (AI_PROVIDER=disabled).

Tests BOTH:
- Unmodified `demo/sample_qa_site/app.py` (clean mode — known defects preserved!)
- Separate working persistent reference fixture (defined locally in this script)

Output: `eval/functional_acceptance_results.json`
"""

from __future__ import annotations

# ruff: noqa: E402

import json
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.models import Finding
from app.db.session import build_engine
from app.policy.memory import get_memory_snapshot
from app.runners.browser import run_workflow_plan
from app.runners.contracts import ActionPlan
from app.services.browser_service import (
    approve_workflow_revision,
    create_workflow,
    execute_approved_workflow,
)
from app.services.projects import create_environment, create_project
from app.services.site_crawl_service import run_supervised_site_crawl
from demo.sample_qa_site.app import DEMO_EMAIL, DEMO_PASSWORD, create_fixture_app
from fastapi import FastAPI, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic_settings import SettingsConfigDict
from sqlalchemy.orm import sessionmaker


class _EvalSettings(Settings):
    model_config = SettingsConfigDict(env_prefix="__TESTPILOT_ACC__", extra="ignore")


def _make_working_shop_app() -> FastAPI:
    """Separate working persistent variant (does NOT modify demo/sample_qa_site/app.py)."""
    app = FastAPI(title="Working Persistent Shop Variant")
    orders: list[dict[str, Any]] = [{"id": "ORD-1001", "customer": "Sample Corp", "qty": 1}]
    products = ["Sample Laptop Pro", "Wireless Mouse", "USB-C Dock"]

    def _page(title: str, body: str) -> HTMLResponse:
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><head><title>{title}</title></head><body>
            <nav><a href="/">Home</a> <a href="/login">Login</a> <a href="/orders">Orders</a>
            <a href="/orders/create">Create</a> <a href="/search">Search</a></nav>
            <main>{body}</main></body></html>"""
        )

    @app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        return _page("Working Home", "<h1>Working Shop</h1><p>Persistent fixture.</p>")

    @app.get("/login", response_class=HTMLResponse)
    def login_get(error: str = Query(default="")) -> HTMLResponse:
        err = f'<p role="alert">{error}</p>' if error else ""
        return _page(
            "Login",
            f"""<h1>Sign in</h1>{err}
            <form method="post" action="/login">
              <label for="email">Email</label><input id="email" name="email" type="email" required />
              <label for="pw">Password</label><input id="pw" name="password" type="password" required />
              <button type="submit">Log in</button>
            </form>""",
        )

    @app.post("/login")
    def login_post(email: str = Form(...), password: str = Form(...)) -> RedirectResponse:
        if email.strip().lower() == DEMO_EMAIL and password == DEMO_PASSWORD:
            return RedirectResponse("/dashboard", status_code=303)
        return RedirectResponse("/login?error=Invalid+credentials", status_code=303)

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard() -> HTMLResponse:
        return _page(
            "Dashboard", "<h1>QA Dashboard</h1><p data-testid='session-state'>Authenticated</p>"
        )

    @app.get("/orders", response_class=HTMLResponse)
    def orders_get() -> HTMLResponse:
        items = "".join(f"<li>{o['id']} — {o['customer']} (qty {o['qty']})</li>" for o in orders)
        return _page("Orders", f"<h1>Orders</h1><ul id='order-list'>{items}</ul>")

    @app.get("/orders/create", response_class=HTMLResponse)
    def create_get() -> HTMLResponse:
        return _page(
            "Create Order",
            """<h1>Create order</h1>
            <form method="post" action="/orders/create">
              <label for="customer_name">Customer Name</label>
              <input id="customer_name" name="customer_name" type="text" required />
              <label for="quantity">Quantity</label>
              <input id="quantity" name="quantity" type="number" min="1" max="99" value="1" />
              <button type="submit">Save</button>
            </form>""",
        )

    @app.post("/orders/create", response_class=HTMLResponse)
    def create_post(
        customer_name: str = Form(default=""), quantity: int = Form(default=1)
    ) -> HTMLResponse:
        if not customer_name.strip():
            return _page("Validation", "<p role='alert'>Customer Name is required.</p>")
        if quantity < 1 or quantity > 99:
            return HTMLResponse(
                "<html lang='en'><body><p role='alert'>Quantity must be between 1 and 99.</p></body></html>",
                status_code=400,
            )
        oid = f"ORD-{1001 + len(orders)}"
        orders.append({"id": oid, "customer": customer_name.strip(), "qty": quantity})
        return _page(
            "Order Created",
            f"<h1>Order created</h1><p data-testid='created-summary'>Saved {oid} {customer_name.strip()} (qty {quantity}).</p>",
        )

    @app.get("/search", response_class=HTMLResponse)
    def search_get(q: str = Query(default="")) -> HTMLResponse:
        qv = q.strip()
        if not qv:
            res = "<p data-testid='search-prompt'>Enter a keyword to search the catalog.</p>"
        else:
            hits = [p for p in products if qv.lower() in p.lower()]
            if hits:
                res = (
                    "<ul data-testid='search-results'>"
                    + "".join(f"<li>{h}</li>" for h in hits)
                    + "</ul>"
                )
            else:
                res = "<p data-testid='search-empty'>No products found</p>"
        return _page(
            "Search",
            f"""<h1>Product search</h1>
            <form method="get" action="/search">
              <label for="q">Keyword</label><input id="q" name="q" type="text" value="{qv}" />
              <button type="submit">Search</button>
            </form><section>{res}</section>""",
        )

    @app.get("/a11y-sample", response_class=HTMLResponse)
    def a11y_sample() -> HTMLResponse:
        return HTMLResponse(
            """<html><body><h1>A11y Check</h1>
            <img src="/no-alt.png">
            <form><input type="text" name="orphan_field"></form>
            </body></html>"""
        )

    @app.get("/missing-page")
    def missing_page() -> HTMLResponse:
        return HTMLResponse("<html><body>Not found</body></html>", status_code=404)

    return app


def _serve_asgi(app: FastAPI, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    return server, t


def _run_plan(
    base_url: str,
    name: str,
    steps: list[dict[str, Any]],
    *,
    allow_mutations: bool = False,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    plan = ActionPlan.model_validate(
        {"name": name, "allow_mutations": allow_mutations, "steps": steps}
    )
    t0 = time.monotonic()
    res = run_workflow_plan(
        plan,
        base_origin=base_url,
        allowed_origins=[base_url],
        headless=True,
        secrets=secrets,
    )
    dt_ms = int((time.monotonic() - t0) * 1000)
    last = res.step_results[-1] if res.step_results else None
    return {
        "outcome": res.outcome,
        "summary": res.summary,
        "duration_ms": dt_ms,
        "step_count": len(res.step_results),
        "error_category": last.error_category if last else "",
        "has_url": bool(last and last.current_url),
        "has_timestamp": bool(last and last.timestamp_utc),
        "has_screenshot_on_fail": bool(
            res.outcome == "pass" or (last and last.screenshot_bytes is not None)
        ),
        "network_meta": last.network_meta if last else None,
    }


def main() -> int:
    mem_start = get_memory_snapshot()
    rss_start_mb = mem_start.python_rss_mb
    t_suite = time.monotonic()

    demo_app = create_fixture_app("clean")
    work_app = _make_working_shop_app()
    demo_url = "http://127.0.0.1:9111"
    work_url = "http://127.0.0.1:9112"
    s_demo, t_demo = _serve_asgi(demo_app, 9111)
    s_work, t_work = _serve_asgi(work_app, 9112)

    scenarios: list[dict[str, Any]] = []

    def record(
        sid: str,
        title: str,
        target: str,
        ground_truth: str,
        run_info: dict[str, Any],
        *,
        note: str = "",
    ) -> None:
        outcome = run_info["outcome"]
        if ground_truth == "NEEDS_REQUIREMENT_CLARIFICATION":
            classification = "NEEDS_REQUIREMENT_CLARIFICATION"
        elif ground_truth == "DEFECT" and outcome == "fail":
            classification = "TP"
        elif ground_truth == "PASS" and outcome == "pass":
            classification = "TN"
        elif ground_truth == "PASS" and outcome == "fail":
            classification = "FP"
        elif ground_truth == "DEFECT" and outcome == "pass":
            classification = "FN"
        elif ground_truth == "BLOCKED_EXPECTED" and outcome == "blocked":
            classification = "TN"
        else:
            classification = f"OTHER({outcome})"
        scenarios.append(
            {
                "id": sid,
                "title": title,
                "target": target,
                "ground_truth": ground_truth,
                "outcome": outcome,
                "classification": classification,
                "duration_ms": run_info["duration_ms"],
                "summary": run_info["summary"],
                "error_category": run_info["error_category"],
                "evidence_complete": (
                    run_info["has_url"]
                    and run_info["has_timestamp"]
                    and run_info["has_screenshot_on_fail"]
                ),
                "note": note,
            }
        )

    try:
        # 1. Successful login (unmodified demo)
        record(
            "ACC-01",
            "Successful login",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-01 Valid Login",
                [
                    {"action": "navigate", "path": "/login"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Email"},
                        "value": DEMO_EMAIL,
                    },
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Password"},
                        "secret_ref": "DEMO_PW",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Log in"},
                    },
                    {"action": "assert_url", "expected": "/dashboard"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "session-state"},
                        "expected": "Authenticated",
                    },
                ],
                allow_mutations=True,
                secrets={"DEMO_PW": DEMO_PASSWORD},
            ),
        )

        # 2. Invalid login (unmodified demo)
        record(
            "ACC-02",
            "Invalid login rejected",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-02 Invalid Login",
                [
                    {"action": "navigate", "path": "/login"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Email"},
                        "value": DEMO_EMAIL,
                    },
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Password"},
                        "secret_ref": "BAD_PW",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Log in"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "[role='alert']"},
                        "expected": "Invalid credentials",
                    },
                ],
                allow_mutations=True,
                secrets={"BAD_PW": "WrongPass999!"},
            ),
        )

        # 3. Valid order creation response (unmodified demo)
        record(
            "ACC-03",
            "Valid order creation confirmation",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-03 Valid Order Create",
                [
                    {"action": "navigate", "path": "/orders/create"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Customer Name"},
                        "value": "AcmeQA",
                    },
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Quantity"},
                        "value": "3",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Save"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "created-summary"},
                        "expected": "Saved AcmeQA (qty 3).",
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 4a/4b. Order persistence after navigation
        order_nav_steps = [
            {"action": "navigate", "path": "/orders/create"},
            {
                "action": "fill",
                "locator": {"by": "label", "value": "Customer Name"},
                "value": "PersistNavCo",
            },
            {"action": "fill", "locator": {"by": "label", "value": "Quantity"}, "value": "2"},
            {"action": "click", "locator": {"by": "role", "role": "button", "value": "Save"}},
            {"action": "navigate", "path": "/orders"},
            {
                "action": "assert_text",
                "locator": {"by": "css", "value": "main"},
                "expected": "PersistNavCo",
            },
        ]
        record(
            "ACC-04a",
            "Order persistence after navigation (defective demo)",
            "sample_qa_site (unmodified)",
            "DEFECT",
            _run_plan(
                demo_url, "ACC-04a Order Persist Nav Demo", order_nav_steps, allow_mutations=True
            ),
            note="Unmodified demo renders confirmation but never persists orders.",
        )
        record(
            "ACC-04b",
            "Order persistence after navigation (working variant)",
            "working_shop_variant",
            "PASS",
            _run_plan(
                work_url, "ACC-04b Order Persist Nav Working", order_nav_steps, allow_mutations=True
            ),
        )

        # 5a/5b. Order persistence after reload
        order_reload_steps = [
            {"action": "navigate", "path": "/orders/create"},
            {
                "action": "fill",
                "locator": {"by": "label", "value": "Customer Name"},
                "value": "PersistReloadCo",
            },
            {"action": "fill", "locator": {"by": "label", "value": "Quantity"}, "value": "4"},
            {"action": "click", "locator": {"by": "role", "role": "button", "value": "Save"}},
            {"action": "navigate", "path": "/orders"},
            {"action": "reload"},
            {
                "action": "assert_text",
                "locator": {"by": "css", "value": "main"},
                "expected": "PersistReloadCo",
            },
        ]
        record(
            "ACC-05a",
            "Order persistence after reload (defective demo)",
            "sample_qa_site (unmodified)",
            "DEFECT",
            _run_plan(
                demo_url,
                "ACC-05a Order Persist Reload Demo",
                order_reload_steps,
                allow_mutations=True,
            ),
        )
        record(
            "ACC-05b",
            "Order persistence after reload (working variant)",
            "working_shop_variant",
            "PASS",
            _run_plan(
                work_url,
                "ACC-05b Order Persist Reload Working",
                order_reload_steps,
                allow_mutations=True,
            ),
        )

        # 6. Invalid negative quantity boundary (via browser form with HTML5 validation bypass check)
        neg_qty_steps = [
            {"action": "navigate", "path": "/orders/create"},
            {
                "action": "fill",
                "locator": {"by": "label", "value": "Customer Name"},
                "value": "NegQtyCo",
            },
            {"action": "fill", "locator": {"by": "label", "value": "Quantity"}, "value": "-5"},
            {"action": "click", "locator": {"by": "role", "role": "button", "value": "Save"}},
            {"action": "assert_url", "expected": "/orders/create"},
        ]
        record(
            "ACC-06",
            "Client blocks negative quantity submission",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(demo_url, "ACC-06 Negative Qty Client", neg_qty_steps, allow_mutations=True),
            note="HTML5 min=1 blocks browser click; server-side POST still accepts -5 (verified in audit).",
        )

        # 7. Minimum (1) and maximum (99) quantity boundaries
        record(
            "ACC-07",
            "Quantity min=1 and max=99 boundaries accepted",
            "working_shop_variant",
            "PASS",
            _run_plan(
                work_url,
                "ACC-07 Qty Boundaries",
                [
                    {"action": "navigate", "path": "/orders/create"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Customer Name"},
                        "value": "MinCo",
                    },
                    {"action": "clear", "locator": {"by": "label", "value": "Quantity"}},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Quantity"},
                        "value": "1",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Save"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "created-summary"},
                        "expected": "(qty 1)",
                    },
                    {"action": "navigate", "path": "/orders/create"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Customer Name"},
                        "value": "MaxCo",
                    },
                    {"action": "clear", "locator": {"by": "label", "value": "Quantity"}},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Quantity"},
                        "value": "99",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Save"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "created-summary"},
                        "expected": "(qty 99)",
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 8. Existing product search ('laptop')
        record(
            "ACC-08",
            "Existing product search ('laptop')",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-08 Search Laptop",
                [
                    {"action": "navigate", "path": "/search"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Keyword"},
                        "value": "laptop",
                    },
                    {
                        "action": "press",
                        "locator": {"by": "label", "value": "Keyword"},
                        "value": "Enter",
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "search-results"},
                        "expected": "Sample Laptop Pro",
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 9a/9b. Exact product-title search ('Sample Laptop Pro')
        exact_steps = [
            {"action": "navigate", "path": "/search"},
            {
                "action": "fill",
                "locator": {"by": "label", "value": "Keyword"},
                "value": "Sample Laptop Pro",
            },
            {"action": "click", "locator": {"by": "role", "role": "button", "value": "Search"}},
            {
                "action": "assert_text",
                "locator": {"by": "css", "value": "section"},
                "expected": "Sample Laptop Pro",
            },
        ]
        record(
            "ACC-09a",
            "Exact product-title search (defective demo)",
            "sample_qa_site (unmodified)",
            "DEFECT",
            _run_plan(demo_url, "ACC-09a Exact Search Demo", exact_steps, allow_mutations=True),
            note="Unmodified demo hardcodes {'laptop', 'sample'} so exact title returns 'No products found'.",
        )
        record(
            "ACC-09b",
            "Exact product-title search (working variant)",
            "working_shop_variant",
            "PASS",
            _run_plan(work_url, "ACC-09b Exact Search Working", exact_steps, allow_mutations=True),
        )

        # 10. Nonexistent product search
        record(
            "ACC-10",
            "Nonexistent product search negative control",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-10 Nonexistent Search",
                [
                    {"action": "navigate", "path": "/search"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Keyword"},
                        "value": "zzznonexistent99",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Search"},
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "test_id", "value": "search-empty"},
                        "expected": "No products found",
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 11. Empty search — UNSPECIFIED requirement -> NEEDS_REQUIREMENT_CLARIFICATION
        empty_res = _run_plan(
            demo_url,
            "ACC-11 Empty Search",
            [
                {"action": "navigate", "path": "/search"},
                {"action": "click", "locator": {"by": "role", "role": "button", "value": "Search"}},
                {
                    "action": "assert_text",
                    "locator": {"by": "css", "value": "section"},
                    "expected": "Enter a keyword",
                },
            ],
            allow_mutations=True,
        )
        record(
            "ACC-11",
            "Empty search behavior",
            "sample_qa_site (unmodified)",
            "NEEDS_REQUIREMENT_CLARIFICATION",
            empty_res,
            note="SRS does not specify whether empty search should prompt, show all products, or validate inline.",
        )

        # 12. Form submission network assertion
        record(
            "ACC-12",
            "Form submission network status assertion",
            "sample_qa_site (unmodified)",
            "PASS",
            _run_plan(
                demo_url,
                "ACC-12 Network Assertion",
                [
                    {"action": "navigate", "path": "/orders/create"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Customer Name"},
                        "value": "NetAssertCo",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Save"},
                    },
                    {
                        "action": "assert_network_status",
                        "http_method": "POST",
                        "path_pattern": "/orders/create",
                        "expected_status": 200,
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 13. Cross-step variable extraction
        record(
            "ACC-13",
            "Cross-step variable extraction & reuse",
            "working_shop_variant",
            "PASS",
            _run_plan(
                work_url,
                "ACC-13 Var Extract",
                [
                    {"action": "navigate", "path": "/orders/create"},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Customer Name"},
                        "value": "ExtractCo",
                    },
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Quantity"},
                        "value": "5",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Save"},
                    },
                    {
                        "action": "extract_text",
                        "locator": {"by": "test_id", "value": "created-summary"},
                        "var_name": "order_ref",
                        "regex": r"(ORD-\d+)",
                    },
                    {"action": "navigate", "path": "/orders"},
                    {"action": "reload"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#order-list"},
                        "expected": "{{vars.order_ref}}",
                    },
                ],
                allow_mutations=True,
            ),
        )

        # 14a/14b. Negative text assertion (clean pass + 404 blocked)
        record(
            "ACC-14a",
            "Negative text assertion on loaded page",
            "working_shop_variant",
            "PASS",
            _run_plan(
                work_url,
                "ACC-14a Not Text Pass",
                [
                    {"action": "navigate", "path": "/orders"},
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "main"},
                        "expected": "Traceback",
                    },
                ],
            ),
        )
        record(
            "ACC-14b",
            "Negative text assertion refuses 404 page",
            "working_shop_variant",
            "BLOCKED_EXPECTED",
            _run_plan(
                work_url,
                "ACC-14b Not Text 404 Block",
                [
                    {"action": "navigate", "path": "/missing-page"},
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "body"},
                        "expected": "Error",
                    },
                ],
            ),
        )

        # 15. Accessibility finding detection via Auto-Explore (read-only) + DB traceability
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            settings = _EvalSettings(
                _env_file=None,
                data_dir=tmp / "data",
                db_url=f"sqlite:///{(tmp / 'acc.db').as_posix()}",
                ai_provider="disabled",
                enable_browser=True,
                enable_ui_checks=True,
                memory_safeguards_enabled=False,
                memory_profile="custom",
                memory_warn_pct=97,
                memory_suspend_pct=98,
                memory_shutdown_pct=100,
            )
            al_cfg = Config("alembic.ini")
            al_cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
            command.upgrade(al_cfg, "head")
            eng = build_engine(settings.resolved_db_url)
            SessionLocal = sessionmaker(bind=eng)
            try:
                with SessionLocal() as db:
                    proj = create_project(db, name="AccProj", key="ACC", scope_acknowledged=True)
                    env = create_environment(
                        db,
                        proj.id,
                        name="WorkLocal",
                        kind="local",
                        base_url=work_url,
                        allow_mutations=True,
                    )
                    t0 = time.monotonic()
                    crawl = run_supervised_site_crawl(
                        db,
                        settings,
                        proj.id,
                        environment_id=env.id,
                        start_url=f"{work_url}/a11y-sample",
                        max_pages=1,
                        scope_confirmed=True,
                    )
                    dt_ms = int((time.monotonic() - t0) * 1000)
                    rids = {
                        f.rule_id
                        for f in db.query(Finding).filter(Finding.project_id == proj.id).all()
                    }
                    a11y_ok = {
                        "a11y.missing_lang",
                        "a11y.img_missing_alt",
                        "a11y.missing_label",
                    } <= rids
                    scenarios.append(
                        {
                            "id": "ACC-15",
                            "title": "Accessibility finding detection in Auto-Explore",
                            "target": "working_shop_variant (/a11y-sample)",
                            "ground_truth": "DEFECT",
                            "outcome": "fail" if a11y_ok else "pass",
                            "classification": "TP" if a11y_ok else "FN",
                            "duration_ms": dt_ms,
                            "summary": f"Detected rule_ids={sorted(rids)} across {crawl['pages_visited']} page(s).",
                            "error_category": "",
                            "evidence_complete": True,
                            "note": "Read-only Auto-Explore; zero forms submitted.",
                        }
                    )

                    # Also verify DB workflow execution produces traceable finding
                    wf, _ = create_workflow(
                        db,
                        proj.id,
                        title="Check demo order persistence",
                        plan_dict={
                            "name": "Check demo order persistence",
                            "allow_mutations": True,
                            "steps": order_nav_steps,
                        },
                    )
                    demo_env = create_environment(
                        db,
                        proj.id,
                        name="DemoLocal",
                        kind="local",
                        base_url=demo_url,
                        allow_mutations=True,
                    )
                    app_rec = approve_workflow_revision(
                        db,
                        settings,
                        proj.id,
                        wf.id,
                        environment_id=demo_env.id,
                        allow_mutations=True,
                    )
                    wf_res = execute_approved_workflow(
                        db, settings, proj.id, wf.id, approval_id=app_rec.id, headless=True
                    )
                    assert wf_res["outcome"] == "fail"
            finally:
                eng.dispose()
    finally:
        s_demo.should_exit = True
        s_work.should_exit = True
        t_demo.join(timeout=3)
        t_work.join(timeout=3)

    mem_end = get_memory_snapshot()
    rss_end_mb = mem_end.python_rss_mb
    tp = sum(1 for s in scenarios if s["classification"] == "TP")
    tn = sum(1 for s in scenarios if s["classification"] == "TN")
    fp = sum(1 for s in scenarios if s["classification"] == "FP")
    fn = sum(1 for s in scenarios if s["classification"] == "FN")
    clarify = sum(1 for s in scenarios if s["classification"] == "NEEDS_REQUIREMENT_CLARIFICATION")

    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "ai_provider": "disabled",
        "total_duration_s": round(time.monotonic() - t_suite, 2),
        "memory": {
            "python_rss_start_mb": rss_start_mb,
            "python_rss_end_mb": rss_end_mb,
            "host_ram_pct": mem_end.used_pct,
            "host_ram_total_gb": mem_end.total_gb,
        },
        "counts": {
            "total_records": len(scenarios),
            "tp": tp,
            "tn": tn,
            "fp": fp,
            "fn": fn,
            "needs_requirement_clarification": clarify,
            "evidence_complete": sum(1 for s in scenarios if s["evidence_complete"]),
        },
        "scenarios": scenarios,
    }
    out_path = ROOT / "eval" / "functional_acceptance_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    print(json.dumps(report["counts"], indent=2))
    return 0 if fp == 0 and fn == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
