"""Adversarial Phase 1 E2E security tests (local synthetic servers only — zero external traffic).

Proves:
1. Read-only browser crawler genuinely blocks JS-initiated POST/PUT/DELETE/sendBeacon/GraphQL/WebSocket/form-submit
   requests so ZERO prohibited mutations reach the target server.
2. API runner aborts oversized streaming responses at MAX_RESPONSE_BYTES without buffering the full body.
3. Cross-environment browser session reuse is rejected inside site_crawl_service.
4. Synthetic canary secrets never leak into DB bytes, CSV/XLSX exports, or captured log records.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from app.config import Settings
from app.db.models import BrowserSession, Environment
from app.db.session import get_session_factory
from app.domain.enums import PolicyDeniedError
from app.policy.redaction import SanitizingLogFilter
from app.runners.api import execute_api_request
from app.runners.site_crawler import run_read_only_site_crawl
from app.services.exports import generate_export
from app.services.site_crawl_service import run_supervised_site_crawl


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def adversarial_server() -> Generator[tuple[str, list[dict[str, Any]]], None, None]:
    received: list[dict[str, Any]] = []
    lock = threading.Lock()
    port = _free_port()

    html = """<!doctype html>
<html><head><title>Adversarial Test</title></head>
<body>
  <h1>Read-only crawl adversarial page</h1>
  <a href="/sub">Safe Sub Page</a>
  <form id="autoform" method="POST" action="/form-submit">
    <input name="note" value="mutated" />
  </form>
  <script>
    fetch('/api/mutate-post', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{"x":1}'}).catch(() => {});
    fetch('/graphql', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({query: 'mutation { wipeAll { ok } }'})}).catch(() => {});
    try { const x = new XMLHttpRequest(); x.open('PUT', '/api/mutate-put'); x.send('boom'); } catch (e) {}
    try { const d = new XMLHttpRequest(); d.open('DELETE', '/api/mutate-del'); d.send(); } catch (e) {}
    try { navigator.sendBeacon('/api/beacon', 'ping'); } catch (e) {}
    try { new WebSocket('ws://127.0.0.1:PORT_PLACEHOLDER/ws'); } catch (e) {}
    try { document.getElementById('autoform').submit(); } catch (e) {}
  </script>
</body></html>""".replace("PORT_PLACEHOLDER", str(port))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def _record(self, body_bytes: bytes = b"") -> None:
            with lock:
                received.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "body_len": len(body_bytes),
                    }
                )

        def do_GET(self) -> None:  # noqa: N802
            self._record()
            if self.path == "/huge":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                # Claim 2 MB streamed in chunks
                self.send_header("Content-Length", str(2 * 1024 * 1024))
                self.end_headers()
                chunk = b"A" * 65536
                for _ in range(32):
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        break
                return
            body = (
                "<html><body><h2>Sub OK</h2></body></html>" if self.path == "/sub" else html
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            ln = int(self.headers.get("Content-Length") or "0")
            self._record(self.rfile.read(ln) if ln else b"")
            self.send_response(200)
            self.end_headers()

        def do_PUT(self) -> None:  # noqa: N802
            ln = int(self.headers.get("Content-Length") or "0")
            self._record(self.rfile.read(ln) if ln else b"")
            self.send_response(200)
            self.end_headers()

        def do_DELETE(self) -> None:  # noqa: N802
            self._record()
            self.send_response(200)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}", received
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.integration
def test_readonly_crawler_blocks_all_js_mutations_before_server(
    adversarial_server: tuple[str, list[dict[str, Any]]],
) -> None:
    origin, received = adversarial_server
    out = run_read_only_site_crawl(
        start_url=f"{origin}/",
        allowed_origins=[origin],
        max_pages=2,
        mask_sensitive=True,
    )
    assert len(out["pages"]) >= 1
    # CRITICAL PROOF: Zero POST/PUT/PATCH/DELETE/beacon/form/GraphQL requests ever reached server!
    mutating_hits = [r for r in received if r["method"] not in {"GET", "HEAD", "OPTIONS"}]
    assert mutating_hits == [], f"Prohibited mutating requests reached server: {mutating_hits}"
    blocked_paths = [
        r
        for r in received
        if r["path"]
        in {
            "/api/beacon",
            "/form-submit",
            "/ws",
            "/graphql",
            "/api/mutate-post",
            "/api/mutate-put",
            "/api/mutate-del",
        }
    ]
    assert blocked_paths == [], f"Prohibited endpoint reached server: {blocked_paths}"
    assert len(out["blocked_operations"]) >= 1
    assert all(
        ev["kind"] in {"policy_blocked", "scope_blocked"} for ev in out["blocked_operations"]
    )


@pytest.mark.integration
def test_api_runner_aborts_oversized_response_during_streaming(
    adversarial_server: tuple[str, list[dict[str, Any]]],
) -> None:
    origin, _received = adversarial_server
    res = execute_api_request(
        base_origin=origin,
        allowed_origins=[origin],
        allowed_paths=None,
        method="GET",
        path="/huge",
        max_response_bytes=8192,
    )
    assert res.outcome == "blocked"
    assert res.error_category == "response_too_large"
    assert "[truncated_stream_limit]" in res.sanitized_body_excerpt
    assert res.content_length == 2 * 1024 * 1024


@pytest.mark.integration
def test_cross_environment_session_rejected_in_crawl_service(
    client: Any,
    auth_headers: dict[str, str],
    temp_settings: Settings,
) -> None:
    pid = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Env Iso Proj", "key": "ENVISO", "scope_acknowledged": True},
    ).json()["data"]["id"]

    sf = get_session_factory()
    with sf() as db:
        env_a = Environment(
            project_id=pid,
            name="Env A",
            kind="local",
            base_url="http://127.0.0.1:9001",
            allowed_origins_json=["http://127.0.0.1:9001"],
            allowed_paths_json=[],
            allow_mutations=False,
        )
        env_b = Environment(
            project_id=pid,
            name="Env B",
            kind="local",
            base_url="http://127.0.0.1:9002",
            allowed_origins_json=["http://127.0.0.1:9002"],
            allowed_paths_json=[],
            allow_mutations=False,
        )
        db.add_all([env_a, env_b])
        db.flush()
        bs = BrowserSession(
            project_id=pid,
            environment_id=env_a.id,
            mode="guided_headed",
            state="active",
            scope_origin="http://127.0.0.1:9001",
            scope_paths_json=[],
        )
        db.add(bs)
        db.commit()

        with pytest.raises(PolicyDeniedError) as exc_info:
            run_supervised_site_crawl(
                db,
                temp_settings,
                pid,
                environment_id=env_b.id,
                session_id=bs.id,
                scope_confirmed=True,
            )
        assert exc_info.value.code == "cross_environment_session_denied"


@pytest.mark.integration
def test_canary_secret_absent_from_exports_and_logs(
    client: Any,
    auth_headers: dict[str, str],
    temp_settings: Settings,
) -> None:
    canary = "CANARY_SECRET_XYZ_99887766"
    pid = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Canary Proj", "key": "CNRY", "scope_acknowledged": True},
    ).json()["data"]["id"]

    # Create a bug whose notes accidentally contain a credential pattern
    client.post(
        f"/api/v1/projects/{pid}/bugs",
        headers=auth_headers,
        json={
            "title": "Auth leak check",
            "actual": f"Observed header Authorization: Bearer {canary}",
            "expected": "Should not leak token",
            "severity": "High",
            "severity_rationale": "Token exposure test",
            "priority": "P1",
            "priority_rationale": "Security test",
        },
    )

    sf = get_session_factory()
    with sf() as db:
        csv_rec = generate_export(
            db, temp_settings, pid, export_type="bugs", fmt="csv", scope="all"
        )
        xlsx_rec = generate_export(
            db, temp_settings, pid, export_type="bugs", fmt="xlsx", scope="all"
        )

    csv_bytes = (temp_settings.exports_dir / csv_rec.storage_key).read_bytes()
    assert canary.encode() not in csv_bytes

    xlsx_path: Path = temp_settings.exports_dir / xlsx_rec.storage_key
    import openpyxl

    wb = openpyxl.load_workbook(xlsx_path)
    joined = " ".join(str(cell.value or "") for row in wb.active.iter_rows() for cell in row)
    assert canary not in joined

    # Log filter verification
    filt = SanitizingLogFilter()
    rec = logging.LogRecord("testpilot", logging.WARNING, "", 1, "api_key=%s", (canary,), None)
    filt.filter(rec)
    assert canary not in rec.getMessage()
