"""Regression tests for configurable compositor-level screenshot masking."""

from __future__ import annotations

import io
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
from app.evidence.storage import read_bytes_safe
from app.main import create_app
from app.runners.screenshot_privacy import capture_masked_screenshot
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from PIL import Image
from playwright.sync_api import sync_playwright

MASK_RGB = (31, 41, 55)  # #1f2937


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def mask_fixture_url() -> Generator[str, None, None]:
    fx = FastAPI()

    @fx.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    @fx.get("/secret-page", response_class=HTMLResponse)
    def secret_page() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html><head><meta charset="utf-8"/><title>Mask Test</title>
<style>
  body { font-family: Arial, sans-serif; background: #ffffff; color: #111111; margin: 20px; }
  input { display: block; margin: 12px 0; padding: 8px; width: 260px; font-size: 16px; background: #ffffff; color: #cc0000; border: 1px solid #ccc; }
  #tok-box { margin: 12px 0; padding: 12px; width: 320px; background: #fff0f0; color: #b91c1c; font-weight: bold; }
  #visible-ok { margin: 12px 0; padding: 12px; width: 320px; background: #e0f2fe; color: #0369a1; }
</style></head><body>
  <h1 id="hdr">Account Security</h1>
  <input id="pw" type="password" value="TOP_SECRET_PW_9876" />
  <input id="api-tok" type="text" name="api_token" value="SK_LIVE_MASK_TEST_4321" />
  <div id="tok-box" data-sensitive="true">SENSITIVE_TOKEN_DISPLAY_5555</div>
  <p id="visible-ok">Visible Non-Sensitive Heading</p>
</body></html>"""
        )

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


def _fraction_matching_rgb(
    img: Image.Image, box: dict[str, float], rgb: tuple[int, int, int]
) -> float:
    x0 = max(0, int(box["x"]) + 2)
    y0 = max(0, int(box["y"]) + 2)
    x1 = min(img.width, int(box["x"] + box["width"]) - 2)
    y1 = min(img.height, int(box["y"] + box["height"]) - 2)
    assert x1 > x0 and y1 > y0
    crop = img.crop((x0, y0, x1, y1)).convert("RGB")
    pixels = list(crop.get_flattened_data())
    exact = sum(1 for px in pixels if px == rgb)
    return exact / len(pixels)


@pytest.mark.integration
def test_screenshot_masking_hides_sensitive_pixels_and_preserves_safe_ui(
    mask_fixture_url: str,
) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 800, "height": 600}, device_scale_factor=1)
        page.goto(f"{mask_fixture_url}/secret-page", wait_until="load")

        boxes = {
            sel: page.locator(sel).bounding_box()
            for sel in ("#pw", "#api-tok", "#tok-box", "#visible-ok")
        }
        assert all(b is not None for b in boxes.values())

        masked_bytes, masked_count = capture_masked_screenshot(
            page,
            mask_enabled=True,
            selectors=[
                'input[type="password"]',
                'input[name*="token" i]',
                '[data-sensitive="true"]',
                "[[[invalid-css",  # invalid selector must be skipped safely
            ],
            full_page=True,
        )
        unmasked_bytes, unmasked_count = capture_masked_screenshot(
            page, mask_enabled=False, full_page=True
        )
        browser.close()

    assert masked_count == 3
    assert unmasked_count == 0

    masked_img = Image.open(io.BytesIO(masked_bytes))
    unmasked_img = Image.open(io.BytesIO(unmasked_bytes))

    for sel in ("#pw", "#api-tok", "#tok-box"):
        box = boxes[sel]
        assert box is not None
        assert _fraction_matching_rgb(masked_img, box, MASK_RGB) >= 0.99, (
            f"{sel} was not fully masked!"
        )
        assert _fraction_matching_rgb(unmasked_img, box, MASK_RGB) < 0.1, (
            f"{sel} unmasked control invalid!"
        )

    # Non-sensitive area MUST remain unmasked
    safe_box = boxes["#visible-ok"]
    assert safe_box is not None
    assert _fraction_matching_rgb(masked_img, safe_box, MASK_RGB) == 0.0


@pytest.mark.integration
def test_api_capture_and_ui_scan_mask_sensitive_fields_by_default(
    tmp_path: Path, mask_fixture_url: str
) -> None:
    data_dir = tmp_path / "mask_api"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        memory_safeguards_enabled=False,
        app_token="mask-api-token-12345678",
    )
    assert settings.screenshot_mask_sensitive is True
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
                json={"name": "MaskProj", "key": "MASK", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={
                    "name": "Local",
                    "kind": "local",
                    "base_url": mask_fixture_url,
                    "allow_mutations": False,
                    "authorization_note": "Masking regression",
                },
            ).json()["data"]["id"]

            # 1) Live session capture masks sensitive fields
            sess_id = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{mask_fixture_url}/secret-page",
                },
            ).json()["data"]["id"]
            cap = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{sess_id}/capture-current", headers=hdr
            ).json()["data"]
            assert cap["inventory"]["masked_elements_count"] >= 3
            cap_png = read_bytes_safe(settings.attachments_dir, cap["screenshot_key"])
            cap_img = Image.open(io.BytesIO(cap_png)).convert("RGB")
            mask_pixels = sum(1 for px in cap_img.get_flattened_data() if px == MASK_RGB)
            assert mask_pixels > 5000
            client.post(f"/api/v1/projects/{pid}/browser/sessions/{sess_id}/stop", headers=hdr)

            # 2) UI scan endpoint also masks sensitive fields
            scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "url": f"{mask_fixture_url}/secret-page",
                    "viewports": [[800, 600]],
                },
            ).json()["data"]["scans"][0]
            scan_png = read_bytes_safe(settings.attachments_dir, scan["screenshot_key"])
            scan_img = Image.open(io.BytesIO(scan_png)).convert("RGB")
            assert sum(1 for px in scan_img.get_flattened_data() if px == MASK_RGB) > 5000
    finally:
        get_engine().dispose()
