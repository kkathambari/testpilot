"""Enhanced 30-minute persistent-browser stability soak runner (AI_PROVIDER=disabled).

Measures exact phase-separated timings (reconciling setup/launch, per-cycle nav/capture/scan,
and teardown), Python process RSS, Chromium child-process memory, peak host RAM usage,
memory growth slope, and post-close reclamation. Writes results incrementally every cycle.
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

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010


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


class _PMC(ctypes.Structure):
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


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


_K32 = ctypes.windll.kernel32
_K32.GetCurrentProcess.restype = wt.HANDLE
_K32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_K32.OpenProcess.restype = wt.HANDLE
_K32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_K32.CloseHandle.argtypes = [wt.HANDLE]
_K32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_K32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_PSAPI = ctypes.windll.psapi
_PSAPI.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(_PMC), wt.DWORD]
_PSAPI.GetProcessMemoryInfo.restype = wt.BOOL


def _sys_ram() -> dict[str, Any]:
    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(m)
    _K32.GlobalMemoryStatusEx(ctypes.byref(m))
    used_gb = (m.ullTotalPhys - m.ullAvailPhys) / 1024**3
    return {
        "total_gb": round(m.ullTotalPhys / 1024**3, 2),
        "used_gb": round(used_gb, 2),
        "avail_gb": round(m.ullAvailPhys / 1024**3, 2),
        "used_pct": int(m.dwMemoryLoad),
    }


def _pid_rss_mb(pid: int | None = None) -> float:
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    if pid is None:
        h = _K32.GetCurrentProcess()
        ok = _PSAPI.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
        return round(pmc.WorkingSetSize / (1024 * 1024), 1) if ok else 0.0
    h = _K32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return 0.0
    try:
        ok = _PSAPI.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
        return round(pmc.WorkingSetSize / (1024 * 1024), 1) if ok else 0.0
    finally:
        _K32.CloseHandle(h)


def _chromium_tree_memory_mb() -> tuple[float, int]:
    """Sum WorkingSetSize of all descendant Chromium / node driver processes of current Python PID."""
    my_pid = os.getpid()
    snap = _K32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return 0.0, 0
    procs: list[tuple[int, int, str]] = []
    try:
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = _K32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            procs.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID), pe.szExeFile.lower()))
            ok = _K32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _K32.CloseHandle(snap)

    # Walk descendants of my_pid
    children: dict[int, list[int]] = {}
    names: dict[int, str] = {}
    for pid, ppid, name in procs:
        children.setdefault(ppid, []).append(pid)
        names[pid] = name

    stack = list(children.get(my_pid, []))
    seen: set[int] = set()
    browser_mb = 0.0
    browser_cnt = 0
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        nm = names.get(cur, "")
        if "chrom" in nm or "headless" in nm:
            browser_mb += _pid_rss_mb(cur)
            browser_cnt += 1
        stack.extend(children.get(cur, []))
    return round(browser_mb, 1), browser_cnt


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _p95(values: list[int]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return float(s[idx])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=15)
    ap.add_argument("--minutes", type=float, default=0.0)
    ap.add_argument("--sleep-s", type=float, default=10.0)
    ap.add_argument("--out", type=str, default="eval/soak_30m_live_results.json")
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t_overall_start = time.monotonic()
    cpu0 = time.process_time()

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
    rss_start = _pid_rss_mb()
    sys_start = _sys_ram()
    peak_sys_used_pct = sys_start["used_pct"]
    peak_sys_used_gb = sys_start["used_gb"]
    min_sys_avail_gb = sys_start["avail_gb"]
    peak_browser_mb = 0.0
    peak_python_mb = rss_start
    started_utc = datetime.now(UTC).isoformat()

    t_setup_start = time.monotonic()
    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post("/api/v1/projects", headers=hdr, json={"name": "Soak", "key": "SOAK", "scope_acknowledged": True}).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False, "authorization_note": "30-min soak"},
            ).json()["data"]["id"]
            sess = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "idle_timeout_seconds": max(900, int(args.minutes * 60) + 300),
                    "start_url": f"{base}/ui-showcase?mode=flawed",
                },
            ).json()["data"]
            sid = sess["id"]
            setup_and_launch_ms = int((time.monotonic() - t_setup_start) * 1000)
            t_cycles_start = time.monotonic()
            deadline = (t_cycles_start + args.minutes * 60.0) if args.minutes > 0 else None

            idx = 0
            while True:
                idx += 1
                mode = "flawed" if idx % 2 else "clean"
                t0 = time.monotonic()
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/navigate", headers=hdr, json={"url": f"{base}/ui-showcase?mode={mode}"})
                nav_ms = int((time.monotonic() - t0) * 1000)
                t1 = time.monotonic()
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture-current", headers=hdr)
                cap_ms = int((time.monotonic() - t1) * 1000)
                t2 = time.monotonic()
                client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/scan-current", headers=hdr)
                scan_ms = int((time.monotonic() - t2) * 1000)
                cycle_ms = nav_ms + cap_ms + scan_ms

                py_mb = _pid_rss_mb()
                br_mb, br_cnt = _chromium_tree_memory_mb()
                sr = _sys_ram()
                peak_python_mb = max(peak_python_mb, py_mb)
                peak_browser_mb = max(peak_browser_mb, br_mb)
                peak_sys_used_pct = max(peak_sys_used_pct, sr["used_pct"])
                peak_sys_used_gb = max(peak_sys_used_gb, sr["used_gb"])
                min_sys_avail_gb = min(min_sys_avail_gb, sr["avail_gb"])

                samples.append(
                    {
                        "cycle": idx,
                        "elapsed_s": round(time.monotonic() - t_cycles_start, 1),
                        "nav_ms": nav_ms,
                        "capture_ms": cap_ms,
                        "scan_ms": scan_ms,
                        "cycle_ms": cycle_ms,
                        "python_rss_mb": py_mb,
                        "browser_rss_mb": br_mb,
                        "browser_procs": br_cnt,
                        "sys_used_gb": sr["used_gb"],
                        "sys_avail_gb": sr["avail_gb"],
                        "sys_used_pct": sr["used_pct"],
                    }
                )

                # Flush incremental snapshot every cycle
                if idx == 1 or idx % 5 == 0:
                    out_path.write_text(
                        json.dumps(
                            {
                                "status": "running",
                                "started_at_utc": started_utc,
                                "cycles_completed": idx,
                                "elapsed_minutes": round((time.monotonic() - t_cycles_start) / 60.0, 2),
                                "peak_python_rss_mb": peak_python_mb,
                                "peak_browser_rss_mb": peak_browser_mb,
                                "peak_sys_used_pct": peak_sys_used_pct,
                                "samples_tail": samples[-5:],
                            },
                            indent=2,
                        ),
                        encoding="utf-8",
                    )

                if deadline is not None:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(max(0.0, min(args.sleep_s, deadline - time.monotonic())))
                elif idx >= args.cycles:
                    break

            cycles_wall_ms = int((time.monotonic() - t_cycles_start) * 1000)
            py_before_close = _pid_rss_mb()
            br_before_close, br_cnt_before = _chromium_tree_memory_mb()
            sys_before_close = _sys_ram()

            t_stop = time.monotonic()
            client.post(f"/api/v1/projects/{pid}/browser/sessions/{sid}/stop", headers=hdr)
            time.sleep(2.0)
            stop_and_settle_ms = int((time.monotonic() - t_stop) * 1000)

            py_after_close = _pid_rss_mb()
            br_after_close, br_cnt_after = _chromium_tree_memory_mb()
            sys_after_close = _sys_ram()
    finally:
        get_engine().dispose()
        srv.should_exit = True
        th.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)

    total_wall_s = round(time.monotonic() - t_overall_start, 2)
    cpu_s = round(time.process_time() - cpu0, 2)
    cycle_times = [s["cycle_ms"] for s in samples]
    scan_times = [s["scan_ms"] for s in samples]
    first_py = samples[0]["python_rss_mb"] if samples else rss_start
    last_py = samples[-1]["python_rss_mb"] if samples else rss_start
    first_br = samples[0]["browser_rss_mb"] if samples else 0.0
    last_br = samples[-1]["browser_rss_mb"] if samples else 0.0

    report = {
        "status": "completed",
        "started_at_utc": started_utc,
        "completed_at_utc": datetime.now(UTC).isoformat(),
        "ai_provider": "disabled",
        "target_minutes": args.minutes,
        "sleep_interval_s": args.sleep_s,
        "cycles_completed": len(samples),
        "timing_breakdown": {
            "setup_and_browser_launch_ms": setup_and_launch_ms,
            "cycles_wall_ms_incl_sleeps": cycles_wall_ms,
            "sum_active_cycle_ms": sum(cycle_times),
            "stop_and_settle_ms": stop_and_settle_ms,
            "total_wall_seconds": total_wall_s,
            "python_cpu_seconds": cpu_s,
            "avg_cycle_ms": round(sum(cycle_times) / max(1, len(cycle_times)), 1),
            "p95_cycle_ms": _p95(cycle_times),
            "avg_scan_ms": round(sum(scan_times) / max(1, len(scan_times)), 1),
            "p95_scan_ms": _p95(scan_times),
        },
        "memory_mb": {
            "python_start_mb": rss_start,
            "python_first_cycle_mb": first_py,
            "python_last_cycle_mb": last_py,
            "python_peak_mb": peak_python_mb,
            "python_growth_total_mb": round(last_py - first_py, 1),
            "python_growth_per_cycle_mb": round((last_py - first_py) / max(1, len(samples) - 1), 3),
            "browser_first_cycle_mb": first_br,
            "browser_last_cycle_mb": last_br,
            "browser_peak_mb": peak_browser_mb,
            "browser_growth_total_mb": round(last_br - first_br, 1),
            "browser_before_close_mb": br_before_close,
            "browser_procs_before_close": br_cnt_before,
            "browser_after_close_mb": br_after_close,
            "browser_procs_after_close": br_cnt_after,
            "python_before_close_mb": py_before_close,
            "python_after_close_mb": py_after_close,
        },
        "system_ram": {
            "start": sys_start,
            "peak_used_gb": peak_sys_used_gb,
            "peak_used_pct": peak_sys_used_pct,
            "min_avail_gb": min_sys_avail_gb,
            "before_close": sys_before_close,
            "after_close": sys_after_close,
        },
        "samples": samples,
    }
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "samples"}, indent=2))


if __name__ == "__main__":
    main()
