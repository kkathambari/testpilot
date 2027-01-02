"""Independent security regression tests: zip-slip, gzip bombs, DNS rebinding, DB secret scan."""

from __future__ import annotations

import gzip
import socket
import threading
import time
import zipfile
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from app.config import Settings
from app.domain.enums import ValidationError
from app.policy.ssrf import validate_url_safety
from app.runners.api import execute_api_request
from app.services.reporting_service import verify_backup_staged


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def bomb_server() -> Generator[str, None, None]:
    port = _free_port()
    # Small compressed payload (~1 KB) expanding to 1 MB of 'Z' (decompression bomb)
    bomb_bytes = gzip.compress(b"Z" * (1024 * 1024))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/gzip-bomb":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(bomb_bytes)))
                self.end_headers()
                self.wfile.write(bomb_bytes)
                return
            if self.path == "/br-encoded":
                body = b"fake-br"
                self.send_response(200)
                self.send_header("Content-Encoding", "br")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.unit
def test_backup_zip_slip_prefix_and_traversal_blocked(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    stage.mkdir()
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        # Attempt sibling-prefix escape (e.g. ../stage_evil/pwn.txt)
        zf.writestr("../stage_evil/pwn.txt", "pwned")

    with pytest.raises(ValidationError, match="Unsafe path"):
        verify_backup_staged(bad_zip, stage)
    assert not (tmp_path / "stage_evil" / "pwn.txt").exists()


@pytest.mark.integration
def test_api_runner_blocks_gzip_bomb_and_unknown_encoding(bomb_server: str) -> None:
    res = execute_api_request(
        base_origin=bomb_server,
        allowed_origins=[bomb_server],
        allowed_paths=None,
        method="GET",
        path="/gzip-bomb",
        max_response_bytes=4096,
    )
    assert res.outcome == "blocked"
    assert res.error_category == "response_too_large"
    assert res.content_length <= 4096

    res_br = execute_api_request(
        base_origin=bomb_server,
        allowed_origins=[bomb_server],
        allowed_paths=None,
        method="GET",
        path="/br-encoded",
    )
    assert res_br.outcome == "blocked"
    assert res_br.error_category == "decompression_guard"


@pytest.mark.unit
def test_dns_rebinding_guard_blocks_metadata_and_loopback() -> None:
    fake_meta = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]
    with patch("socket.getaddrinfo", return_value=fake_meta):
        res = validate_url_safety(
            "http://evil-rebind.example/latest/meta-data/",
            allow_loopback=True,
            allow_private=True,
            resolve_dns=True,
        )
    assert res.safe is False
    assert res.code == "dns_ssrf_metadata"

    fake_loop = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
    with patch("socket.getaddrinfo", return_value=fake_loop):
        res_l = validate_url_safety(
            "http://evil-loop.example/admin",
            allow_loopback=False,
            allow_private=False,
            resolve_dns=True,
        )
    assert res_l.safe is False
    assert res_l.code == "dns_ssrf_loopback"


@pytest.mark.integration
def test_canary_secret_absent_from_raw_sqlite_db_bytes(
    client: Any,
    auth_headers: dict[str, str],
    temp_settings: Settings,
) -> None:
    canary = "RAW_DB_CANARY_BEARER_77665544"
    pid = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "DB Canary", "key": "DBCN", "scope_acknowledged": True},
    ).json()["data"]["id"]

    created = client.post(
        f"/api/v1/projects/{pid}/bugs",
        headers=auth_headers,
        json={
            "title": f"Leak test password={canary}",
            "actual": f"Header Authorization: Bearer {canary}",
            "expected": f"Should hide api_key={canary}",
            "steps": [f"Send token={canary}"],
            "severity": "High",
            "severity_rationale": "Canary check",
            "priority": "P1",
            "priority_rationale": "Canary check",
        },
    )
    assert created.status_code == 201
    bug_id = created.json()["data"]["id"]
    ver = created.json()["data"]["version"]
    client.patch(
        f"/api/v1/projects/{pid}/bugs/{bug_id}",
        headers=auth_headers,
        json={"expected_version": ver, "retest_note": f"Retest with Bearer {canary}"},
    )

    # Flush/scan raw SQLite DB and WAL bytes!
    for candidate in temp_settings.resolved_data_dir.glob("testpilot.db*"):
        raw = candidate.read_bytes()
        assert canary.encode("utf-8") not in raw, f"Canary leaked in {candidate.name}!"
