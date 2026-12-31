"""Synthetic localhost QA target supporting clean and flawed modes (SRS v2.0 Section 10).

Run standalone:
    python -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001

Zero external network dependencies, zero real credentials, zero company data.
"""

from __future__ import annotations

import os
import secrets

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

DEMO_EMAIL = "qa.tester@example.test"
DEMO_PASSWORD = "DemoPass123!"  # noqa: S105 - synthetic localhost fixture account only
_SESSIONS: set[str] = set()


def _is_flawed(mode: str | None) -> bool:
    if mode in {"clean", "flawed"}:
        return mode == "flawed"
    return os.environ.get("QA_SITE_MODE", "clean").strip().lower() == "flawed"


def _page(title: str, body: str, *, extra_head: str = "") -> HTMLResponse:
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 24px; line-height: 1.5; }}
    nav a {{ margin-right: 14px; }}
    .card {{ border: 1px solid #cbd5e1; padding: 16px; border-radius: 6px; max-width: 560px; }}
    label {{ display: block; margin-top: 10px; font-weight: 600; }}
    input, textarea, select {{ width: 100%; padding: 6px; box-sizing: border-box; }}
    button {{ margin-top: 12px; padding: 8px 16px; cursor: pointer; }}
    .err {{ color: #b91c1c; font-weight: 600; }}
  </style>
  {extra_head}
</head>
<body>
  <nav>
    <a href="/">Home</a>
    <a href="/login">Login</a>
    <a href="/dashboard">Dashboard</a>
    <a href="/orders">Orders</a>
    <a href="/orders/create">Create Order</a>
    <a href="/search">Search</a>
  </nav>
  <main>{body}</main>
</body>
</html>"""
    return HTMLResponse(content=html)


def create_fixture_app(default_mode: str = "clean") -> FastAPI:
    fixture = FastAPI(title="Sample Shop QA Fixture", version="2.0.0")

    def _mode(param: str | None) -> bool:
        if param in {"clean", "flawed"}:
            return param == "flawed"
        env_val = os.environ.get("QA_SITE_MODE", default_mode).strip().lower()
        return env_val == "flawed"

    @fixture.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @fixture.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        return _page(
            "Sample Shop QA — Home",
            """
            <h1>Sample Shop QA</h1>
            <p>Authorized synthetic localhost website for TestPilot AI testing.</p>
            <div class="card">
              <p>Use <a href="/login">Login</a> or inspect <a href="/orders">Orders</a>.</p>
            </div>
            """,
        )

    @fixture.get("/login", response_class=HTMLResponse)
    def login_form(error: str = Query(default="")) -> HTMLResponse:
        err_html = f'<p class="err" role="alert">{error}</p>' if error else ""
        return _page(
            "Sample Shop QA — Login",
            f"""
            <h1>Sign in</h1>
            {err_html}
            <form method="post" action="/login" class="card">
              <label for="email">Email</label>
              <input id="email" name="email" type="email" required />
              <label for="password">Password</label>
              <input id="password" name="password" type="password" required minlength="8" maxlength="64" />
              <button type="submit">Log in</button>
            </form>
            """,
        )

    @fixture.post("/login")
    def login_submit(email: str = Form(...), password: str = Form(...)) -> Response:
        if email.strip().lower() == DEMO_EMAIL and password == DEMO_PASSWORD:
            token = secrets.token_urlsafe(16)
            _SESSIONS.add(token)
            resp = RedirectResponse(url="/dashboard", status_code=303)
            resp.set_cookie("fixture_session", token, httponly=True, samesite="lax")
            return resp
        return RedirectResponse(url="/login?error=Invalid+credentials", status_code=303)

    @fixture.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        tok = request.cookies.get("fixture_session", "")
        user_note = "Authenticated synthetic session" if tok in _SESSIONS else "Guest preview"
        return _page(
            "Sample Shop QA — Dashboard",
            f"""
            <h1>QA Dashboard</h1>
            <p data-testid="session-state">{user_note}</p>
            <div class="card">
              <a href="/orders">View Orders</a> ·
              <a href="/orders/create">Create Order</a> ·
              <a href="/search">Search Products</a>
            </div>
            """,
        )

    @fixture.get("/orders", response_class=HTMLResponse)
    def orders_list(mode: str | None = Query(default=None)) -> HTMLResponse:
        suffix = f"?mode={mode}" if mode in {"clean", "flawed"} else ""
        return _page(
            "Sample Shop QA — Orders",
            f"""
            <h1>Orders</h1>
            <div class="card">
              <ul>
                <li><a href="/orders/sample{suffix}">Sample order</a> — ORD-1001</li>
                <li><a href="/orders/create{suffix}">Create new order</a></li>
              </ul>
            </div>
            """,
        )

    @fixture.get("/orders/sample", response_class=HTMLResponse)
    def order_detail(mode: str | None = Query(default=None)) -> HTMLResponse:
        if _mode(mode):
            return _page(
                "Sample Shop QA — Order Flawed",
                """
                <h1>Unexpected Error Page</h1>
                <div class="card" style="width: 900px;">
                  <p>Order ID: <span data-testid="order-id">ORD-1001</span></p>
                  <p>Status: Processing&#xFFFD;</p>
                  <img src="/missing-thumb.png" alt="Order thumbnail" />
                  <button type="button">Save@@</button>
                </div>
                <script>
                  console.error("Seeded fixture client error on order detail");
                  fetch("/api/broken-widget").catch(() => {});
                </script>
                """,
            )
        return _page(
            "Sample Shop QA — Order Details",
            """
            <h1>Order details</h1>
            <div class="card">
              <p>Order ID: <span data-testid="order-id">ORD-1001</span></p>
              <p>Customer: Sample Corp</p>
              <p>Total: <span data-testid="order-total">149.50</span></p>
              <button type="button">Save</button>
            </div>
            """,
        )

    @fixture.get("/orders/create", response_class=HTMLResponse)
    def create_order_form(mode: str | None = Query(default=None)) -> HTMLResponse:
        req_attr = "" if _mode(mode) else "required"
        return _page(
            "Sample Shop QA — Create Order",
            f"""
            <h1>Create order</h1>
            <form method="post" action="/orders/create" class="card" data-testid="create-order-form">
              <label for="customer_name">Customer Name</label>
              <input id="customer_name" name="customer_name" type="text" {req_attr} maxlength="100" />
              <label for="quantity">Quantity</label>
              <input id="quantity" name="quantity" type="number" min="1" max="99" value="1" />
              <label for="notes">Notes</label>
              <textarea id="notes" name="notes" rows="2"></textarea>
              <button type="submit">Save</button>
            </form>
            """,
        )

    @fixture.post("/orders/create", response_class=HTMLResponse)
    def create_order_submit(
        customer_name: str = Form(default=""),
        quantity: int = Form(default=1),
    ) -> HTMLResponse:
        if not customer_name.strip():
            return _page(
                "Sample Shop QA — Validation Error",
                '<h1>Create order</h1><p class="err" role="alert">Customer Name is required.</p>',
            )
        return _page(
            "Sample Shop QA — Order Created",
            f'<h1>Order created</h1><p data-testid="created-summary">Saved {customer_name} (qty {quantity}).</p>',
        )

    @fixture.get("/search", response_class=HTMLResponse)
    def search_page(q: str = Query(default="")) -> HTMLResponse:
        query_val = q.strip()
        if not query_val:
            result_html = "<p>Enter a keyword to search the catalog.</p>"
        elif query_val.lower() in {"laptop", "sample"}:
            result_html = (
                f'<ul data-testid="search-results"><li>Sample Laptop Pro ({query_val})</li></ul>'
            )
        else:
            result_html = '<p data-testid="search-empty">No products found</p>'
        return _page(
            "Sample Shop QA — Search",
            f"""
            <h1>Product search</h1>
            <form method="get" action="/search" class="card">
              <label for="q">Keyword</label>
              <input id="q" name="q" type="text" value="{query_val}" maxlength="100" />
              <button type="submit">Search</button>
            </form>
            <section>{result_html}</section>
            """,
        )

    @fixture.get("/api/orders/sample")
    def api_sample_order(mode: str | None = Query(default=None)) -> JSONResponse:
        if _mode(mode):
            return JSONResponse({"customer": "Sample Corp", "total": "149.50"}, status_code=200)
        return JSONResponse(
            {"id": "ORD-1001", "customer": "Sample Corp", "total": 149.5}, status_code=200
        )

    @fixture.get("/api/orders/invalid-json")
    def api_invalid_json() -> Response:
        return Response(content="{not-valid-json", media_type="application/json", status_code=200)

    @fixture.get("/api/orders/redirect-outside")
    def api_redirect_outside() -> RedirectResponse:
        return RedirectResponse(url="https://example.invalid/blocked", status_code=302)

    @fixture.get("/api/auth-echo")
    def api_auth_echo(request: Request) -> JSONResponse:
        auth_hdr = request.headers.get("authorization", "")
        if not auth_hdr.startswith("Bearer ") or len(auth_hdr) < 12:
            return JSONResponse({"error": "missing_bearer"}, status_code=401)
        # Deliberately NEVER echo the bearer token back in the response!
        return JSONResponse({"ok": True, "auth_present": True}, status_code=200)

    @fixture.post("/api/orders/create")
    async def api_create_order(request: Request) -> JSONResponse:
        payload = await request.json()
        name = str(payload.get("customer_name") or "").strip()
        qty = payload.get("quantity", 0)
        if not name or not isinstance(qty, int) or qty < 1:
            return JSONResponse({"error": "invalid_order_payload"}, status_code=422)
        return JSONResponse(
            {"id": "ORD-NEW-1", "customer_name": name, "quantity": qty, "status": "created"},
            status_code=201,
        )

    @fixture.get("/api/orders/slow")
    def api_slow_order() -> JSONResponse:
        import time

        time.sleep(0.12)
        return JSONResponse({"id": "ORD-SLOW", "ok": True}, status_code=200)

    @fixture.get("/api/broken-widget")
    def api_broken_widget() -> JSONResponse:
        return JSONResponse({"error": "seeded_widget_failure"}, status_code=500)

    @fixture.get("/redirect-outside")
    def redirect_outside() -> RedirectResponse:
        return RedirectResponse(url="https://example.invalid/blocked", status_code=302)

    @fixture.get("/ui-showcase", response_class=HTMLResponse)
    def ui_showcase(mode: str | None = Query(default=None)) -> HTMLResponse:
        if _mode(mode):
            return _page(
                "Sample Shop QA — UI Flawed",
                """
                <h1>Order Details@@</h1>
                <p>வணக்கம் வாடிக்கையாளர் — Price ₹100 · SampleShop™</p>
                <p>Status: Pending&#xFFFD; order order</p>
                <div style="width: 520px; border: 1px solid #999; padding: 8px;">
                  Wide box causing overflow at 390px viewport.
                </div>
                <div style="width: 80px; overflow: hidden; white-space: nowrap;">
                  Very long clipped heading label text
                </div>
                <img src="/missing-ui-icon.png" alt="Broken UI icon" />
                <input type="text" name="unlabeled_code" placeholder="" />
                <button type="button">Submit!!</button>
                """,
            )
        return _page(
            "Sample Shop QA — UI Clean",
            """
            <h1>Order Details</h1>
            <p>வணக்கம் வாடிக்கையாளர் — Price ₹100 · SampleShop™</p>
            <div class="card">
              <label for="promo_ok">Promo code</label>
              <input id="promo_ok" name="promo_ok" type="text" maxlength="20" />
              <button type="button">Save</button>
            </div>
            """,
        )

    return fixture


app = create_fixture_app()
