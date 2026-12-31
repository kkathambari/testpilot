"""Integration tests for idempotent OpenAPI/Postman sync & guarded staging URL fetch (v1.1.0)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from app.runners.postman_import import MAX_COLLECTION_BYTES
from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.testclient import TestClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def spec_fixture_url() -> Generator[str, None, None]:
    fx = FastAPI()

    @fx.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    @fx.get("/custom-openapi.json")
    def oa_spec() -> JSONResponse:
        return JSONResponse(
            {
                "openapi": "3.0.3",
                "info": {"title": "Fixture Spec"},
                "paths": {
                    "/api/ping": {"get": {"summary": "Ping"}},
                    "/api/items": {
                        "post": {
                            "summary": "Create Item",
                            "requestBody": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "name": {"type": "string", "example": "A"}
                                            },
                                        }
                                    }
                                }
                            },
                        }
                    },
                },
            }
        )

    @fx.get("/redir-spec")
    def redir_spec() -> RedirectResponse:
        return RedirectResponse("https://evil.example.com/openapi.json", status_code=302)

    @fx.get("/huge-spec")
    def huge_spec() -> Response:
        return Response(content=b"x" * (MAX_COLLECTION_BYTES + 1024), media_type="application/json")

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(fx, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{url}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    yield url
    srv.should_exit = True
    th.join(timeout=5)


@pytest.mark.integration
def test_openapi_idempotent_sync_preserves_assertions_and_url_guard(
    tmp_path: Path, spec_fixture_url: str
) -> None:
    data_dir = tmp_path / "oa_sync"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_api_lab=True,
        app_token="oa-sync-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "OAS", "key": "OASY", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={
                    "name": "Staging",
                    "kind": "local",
                    "base_url": spec_fixture_url,
                    "allow_mutations": False,
                    "authorization_note": "OpenAPI sync test",
                },
            ).json()["data"]["id"]

            # 1) Initial OpenAPI import (2 endpoints)
            v1_spec = {
                "openapi": "3.0.3",
                "info": {"title": "Orders v1"},
                "paths": {
                    "/api/ping": {"get": {"summary": "Ping"}},
                    "/api/orders": {
                        "post": {
                            "summary": "Create Order",
                            "requestBody": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "qty": {"type": "integer", "example": 1}
                                            },
                                        }
                                    }
                                }
                            },
                        }
                    },
                },
            }
            imp1 = client.post(
                f"/api/v1/projects/{pid}/api-collections/import-openapi",
                headers=hdr,
                json={"spec": v1_spec},
            ).json()["data"]
            col_id = imp1["collection_id"]
            assert imp1["added"] == 2 and imp1["updated"] == 0 and imp1["unchanged"] == 0

            # 2) Tester adds assertion + custom header to POST /api/orders
            reqs = client.get(f"/api/v1/projects/{pid}/api-requests", headers=hdr).json()["data"]
            orders_req = next(r for r in reqs if r["path"] == "/api/orders")
            rev_resp = client.patch(
                f"/api/v1/projects/{pid}/api-requests/{orders_req['id']}",
                headers=hdr,
                json={
                    "expected_version": orders_req["version"],
                    "name": orders_req["name"],
                    "method": "POST",
                    "path": "/api/orders",
                    "headers": {"X-Custom-Tester": "keep-me"},
                    "body": {"qty": 1},
                    "assertions": [{"operator": "status_eq", "expected": 201}],
                    "allow_mutations": True,
                },
            )
            assert rev_resp.status_code == 200

            # 3) Re-sync v2 spec: /api/ping unchanged, /api/orders body updated, /api/refunds added
            v2_spec = {
                "openapi": "3.0.3",
                "info": {"title": "Orders v2"},
                "paths": {
                    "/api/ping": {"get": {"summary": "Ping"}},
                    "/api/orders": {
                        "post": {
                            "summary": "Create Order",
                            "requestBody": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "qty": {"type": "integer", "example": 2},
                                                "note": {"type": "string", "example": "rush"},
                                            },
                                        }
                                    }
                                }
                            },
                        }
                    },
                    "/api/refunds": {"get": {"summary": "List Refunds"}},
                },
            }
            imp2 = client.post(
                f"/api/v1/projects/{pid}/api-collections/import-openapi",
                headers=hdr,
                json={"spec": v2_spec, "collection_id": col_id, "mode": "sync"},
            ).json()["data"]
            assert imp2["added"] == 1
            assert imp2["updated"] == 1
            assert imp2["unchanged"] == 1

            # Verify tester's assertion AND custom header survived the re-sync!
            reqs_after = client.get(f"/api/v1/projects/{pid}/api-requests", headers=hdr).json()[
                "data"
            ]
            orders_after = next(r for r in reqs_after if r["path"] == "/api/orders")
            assert orders_after["assertions"] == [
                {"operator": "status_eq", "path": "", "expected": 201}
            ]
            assert orders_after["headers"]["X-Custom-Tester"] == "keep-me"
            assert orders_after["body"] == {"qty": 2, "note": "rush"}

            # 4) Postman idempotent re-sync
            pm_col = {
                "info": {"name": "PM Test"},
                "item": [{"name": "Health", "request": {"method": "GET", "url": "/api/pm-health"}}],
            }
            pm1 = client.post(
                f"/api/v1/projects/{pid}/api-collections/import",
                headers=hdr,
                json={"collection": pm_col},
            ).json()["data"]
            assert pm1["added"] == 1
            pm2 = client.post(
                f"/api/v1/projects/{pid}/api-collections/import",
                headers=hdr,
                json={"collection": pm_col, "collection_id": pm1["collection_id"], "mode": "sync"},
            ).json()["data"]
            assert pm2["added"] == 0 and pm2["updated"] == 0 and pm2["unchanged"] == 1

            # 5) Guarded URL fetch succeeds on approved /custom-openapi.json
            uf = client.post(
                f"/api/v1/projects/{pid}/api-collections/sync-openapi-url",
                headers=hdr,
                json={"environment_id": env_id, "spec_path_or_url": "/custom-openapi.json"},
            )
            assert uf.status_code == 200 and uf.json()["data"]["added"] == 2

            # 6) Guarded URL fetch blocks redirects, out-of-scope URLs, traversal, and oversized specs
            r_redir = client.post(
                f"/api/v1/projects/{pid}/api-collections/sync-openapi-url",
                headers=hdr,
                json={"environment_id": env_id, "spec_path_or_url": "/redir-spec"},
            )
            assert (
                r_redir.status_code == 400
                and r_redir.json()["error"]["code"] == "out_of_scope_redirect"
            )
            r_oos = client.post(
                f"/api/v1/projects/{pid}/api-collections/sync-openapi-url",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "spec_path_or_url": "https://evil.example.com/openapi.json",
                },
            )
            assert r_oos.status_code == 400 and r_oos.json()["error"]["code"] == "out_of_scope_url"
            r_trav = client.post(
                f"/api/v1/projects/{pid}/api-collections/sync-openapi-url",
                headers=hdr,
                json={"environment_id": env_id, "spec_path_or_url": "/../etc/passwd"},
            )
            assert (
                r_trav.status_code == 400 and r_trav.json()["error"]["code"] == "out_of_scope_url"
            )
            r_huge = client.post(
                f"/api/v1/projects/{pid}/api-collections/sync-openapi-url",
                headers=hdr,
                json={"environment_id": env_id, "spec_path_or_url": "/huge-spec"},
            )
            assert r_huge.status_code in {400, 422}
    finally:
        get_engine().dispose()
