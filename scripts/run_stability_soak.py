"""Resource, memory-leak & repeated-browser-session stability soak runner (SRS v2.0 RC Priority 3).

Supports short in-session soak tests and full 30/60-minute runs on Windows 8 GB laptops:
    python scripts/run_stability_soak.py --cycles 12
    python scripts/run_stability_soak.py --minutes 30 --cycles 0
    python scripts/run_stability_soak.py --minutes 60 --cycles 0
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from demo.sample_qa_site.app import create_fixture_app
from fastapi.testclient import TestClient


class _MEMSTAT(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _sys_ram() -> dict[str, Any]:
    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {
        "total_gb": round(m.ullTotalPhys / 1024**3, 2),
        "avail_gb": round(m.ullAvailPhys / 1024**3, 2),
        "used_pct": int(m.dwMemoryLoad),
    }


def _own_rss_mb() -> float:
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wt.HANDLE
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [
        wt.HANDLE,
        ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
        wt.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wt.BOOL
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    handle = k32.GetCurrentProcess()
    psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb)
    return round(pmc.WorkingSetSize / (1024 * 1024), 1)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=12)
    ap.add_argument("--minutes", type=float, default=0.0)
    args = ap.parse_args()

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_fixture_app("clean"), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    tmp = Path(tempfile.mkdtemp(prefix="tp_soak_"))
    db = tmp / "testpilot.db"
    settings = Settings(
        data_dir=tmp,
        db_url=f"sqlite:///{db.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        app_token="soak-ephemeral-token-12345",  # noqa: S106
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    samples: list[dict[str, Any]] = []
    t0 = time.monotonic()
    cpu0 = time.process_time()
    rss_start = _own_rss_mb()
    sys_start = _sys_ram()
    deadline = (t0 + args.minutes * 60.0) if args.minutes > 0 else None

    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post("/api/v1/projects", headers=hdr, json={"name": "Soak", "key": "SOAK", "scope_acknowledged": True}).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False, "authorization_note": "Soak test"},
            ).json()["data"]["id"]

            # Open ONE persistent browser session and repeatedly navigate + capture + scan!
            sess = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={"environment_id": env_id, "scope_confirmed": True, "launch_live": True, "headless": True, "start_url": f"{base}/ui-showcase?mode=flawed"},
            ).json()["data"]
            sid = sess["id"]

            idx = 0
            while True:
                idx += 1
                ct0 = time.monotonic()
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/navigate", headers=hdr, json={"url": f"{base}/ui-showcase?mode={'flawed' if idx % 2 else 'clean'}"})
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture-current", headers=hdr)
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/scan-current", headers=hdr)
                samples.append(
                    {
                        "cycle": idx,
                        "cycle_ms": int((time.monotonic() - ct0) * 1000),
                        "python_rss_mb": _own_rss_mb(),
                        "sys_avail_gb": _sys_ram()["avail_gb"],
                        "sys_used_pct": _sys_ram()["used_pct"],
                    }
                )
                if deadline is not None:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(2.0)
                elif idx >= args.cycles:
                    break

            rss_before_close = _own_rss_mb()
            sys_before_close = _sys_ram()
            client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/stop", headers=hdr)
            time.sleep(1.5)
            rss_after_close = _own_rss_mb()
            sys_after_close = _sys_ram()
    finally:
        get_engine().dispose()
        srv.should_exit = True
        th.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)

    first_rss = samples[0]["python_rss_mb"] if samples else rss_start
    last_rss = samples[-1]["python_rss_mb"] if samples else rss_start
    peak_rss = max((s["python_rss_mb"] for s in samples), default=rss_start)
    out = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "cycles_completed": len(samples),
        "wall_seconds": round(time.monotonic() - t0, 2),
        "python_cpu_seconds": round(time.process_time() - cpu0, 2),
        "cpu_count": os.cpu_count() or 1,
        "python_rss_start_mb": rss_start,
        "python_rss_first_cycle_mb": first_rss,
        "python_rss_last_cycle_mb": last_rss,
        "python_rss_peak_mb": peak_rss,
        "python_rss_delta_per_cycle_mb": round((last_rss - first_rss) / max(1, len(samples) - 1), 3),
        "rss_before_close_mb": rss_before_close,
        "rss_after_close_mb": rss_after_close,
        "sys_ram_start": sys_start,
        "sys_ram_before_close": sys_before_close,
        "sys_ram_after_close": sys_after_close,
        "avg_cycle_ms": round(sum(s["cycle_ms"] for s in samples) / max(1, len(samples)), 1),
        "samples": samples,
    }
    Path("eval/stability_soak_results.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "samples"}, indent=2))


if __name__ == "__main__":
    main()
