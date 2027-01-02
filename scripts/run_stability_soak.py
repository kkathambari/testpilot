"""Enhanced 30-minute persistent-browser stability soak runner (AI_PROVIDER=disabled).

Measures exact phase-separated timings (reconciling setup/launch, per-cycle nav/capture/scan,
and teardown), Python process RSS, Chromium child-process memory, peak host RAM usage,
memory growth slope, and post-close reclamation. Writes results incrementally every cycle.

Exit codes:
  0 — soak completed all requested cycles/duration with HTTP 200 on every operation.
  1 — unexpected HTTP/runtime failure.
  2 — safety event: host RAM safeguard suspended or shut down the browser (HTTP 429).
      Safety suspensions are NEVER reported as status="completed".
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Bootstrap repo root so `python scripts/run_stability_soak.py` works without PYTHONPATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.session import get_engine, init_db  # noqa: E402
from app.main import create_app  # noqa: E402
from demo.sample_qa_site.app import create_fixture_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010


class SoakSafetySuspendedError(RuntimeError):
    """Raised when a memory safeguard returns HTTP 429 during soak execution."""

    def __init__(self, *, operation: str, cycle: int, code: str, message: str) -> None:
        self.operation = operation
        self.cycle = cycle
        self.code = code
        self.message = message
        super().__init__(f"Safety event during {operation} (cycle {cycle}): [{code}] {message}")


def check_soak_response(
    operation: str,
    resp: Any,
    *,
    cycle: int,
    expected_statuses: tuple[int, ...] = (200,),
) -> dict[str, Any]:
    """Validate that a soak HTTP operation returned an expected status; classify 429 as a safety event."""
    if resp.status_code in expected_statuses:
        try:
            payload = resp.json()
            return payload if isinstance(payload, dict) else {"raw": payload}
        except Exception:
            return {}
    if resp.status_code == 429:
        code = "memory_safety_429"
        msg = str(getattr(resp, "text", ""))[:300]
        try:
            err = resp.json().get("error", {})
            if isinstance(err, dict):
                code = str(err.get("code") or code)
                msg = str(err.get("message") or msg)
        except (ValueError, TypeError, AttributeError):
            code = "memory_safety_429"
        raise SoakSafetySuspendedError(operation=operation, cycle=cycle, code=code, message=msg)
    body = str(getattr(resp, "text", ""))[:300]
    raise RuntimeError(
        f"Soak HTTP failure during {operation} (cycle {cycle}): status={resp.status_code} body={body}"
    )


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


# Use isolated WinDLL handles + c_void_p so we NEVER collide with app.policy.memory
# or mutate global ctypes.windll.kernel32 / ctypes.windll.psapi singletons.
if sys.platform == "win32":
    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _K32.GetCurrentProcess.restype = wt.HANDLE
    _K32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _K32.OpenProcess.restype = wt.HANDLE
    _K32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _K32.CloseHandle.argtypes = [wt.HANDLE]
    _K32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
    _K32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    _K32.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    _PSAPI = ctypes.WinDLL("psapi", use_last_error=True)
    _PSAPI.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    _PSAPI.GetProcessMemoryInfo.restype = wt.BOOL
else:  # pragma: no cover
    _K32 = None
    _PSAPI = None


def _sys_ram() -> dict[str, Any]:
    if _K32 is None:  # pragma: no cover
        from app.policy.memory import get_memory_snapshot

        snap = get_memory_snapshot()
        return {
            "total_gb": snap.total_gb,
            "used_gb": snap.used_gb,
            "avail_gb": snap.avail_gb,
            "used_pct": snap.used_pct,
        }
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
    if _K32 is None or _PSAPI is None:  # pragma: no cover
        from app.policy.memory import get_memory_snapshot

        return get_memory_snapshot().python_rss_mb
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
    """Sum WorkingSetSize of all descendant Chromium / headless processes of current Python PID."""
    if _K32 is None:  # pragma: no cover
        from app.policy.memory import get_memory_snapshot

        snap = get_memory_snapshot()
        return snap.chromium_rss_mb, snap.chromium_procs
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=15)
    ap.add_argument("--minutes", type=float, default=0.0)
    ap.add_argument("--sleep-s", type=float, default=10.0)
    ap.add_argument("--out", type=str, default="eval/soak_30m_live_results.json")
    ap.add_argument(
        "--profile",
        type=str,
        default=None,
        choices=["standard", "low_memory", "ultra_low", "custom"],
        help="Optional memory profile override (defaults to active Settings / .env without relaxing thresholds).",
    )
    ap.add_argument("--warn-pct", type=int, default=None)
    ap.add_argument("--suspend-pct", type=int, default=None)
    ap.add_argument("--shutdown-pct", type=int, default=None)
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    t_overall_start = time.monotonic()
    cpu0 = time.process_time()

    port = _free_port()
    srv = uvicorn.Server(
        uvicorn.Config(
            create_fixture_app("clean"), host="127.0.0.1", port=port, log_level="warning"
        )
    )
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
    settings_kwargs: dict[str, Any] = {
        "data_dir": tmp,
        "db_url": f"sqlite:///{db.as_posix()}",
        "ai_provider": "disabled",
        "enable_browser": True,
        "enable_ui_checks": True,
        "app_token": "soak-ephemeral-token-12345",  # noqa: S106
    }
    if args.profile is not None:
        settings_kwargs["memory_profile"] = args.profile
    if args.warn_pct is not None:
        settings_kwargs["memory_warn_pct"] = args.warn_pct
    if args.suspend_pct is not None:
        settings_kwargs["memory_suspend_pct"] = args.suspend_pct
    if args.shutdown_pct is not None:
        settings_kwargs["memory_shutdown_pct"] = args.shutdown_pct
    settings = Settings(**settings_kwargs)

    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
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
    final_status = "completed"
    safety_event: dict[str, Any] | None = None
    failure_detail: str | None = None
    cycles_wall_ms = 0
    setup_and_launch_ms = 0
    stop_and_settle_ms = 0
    py_before_close = rss_start
    br_before_close = 0.0
    br_cnt_before = 0
    sys_before_close = sys_start
    py_after_close = rss_start
    br_after_close = 0.0
    br_cnt_after = 0
    sys_after_close = sys_start
    exit_code = 0

    t_setup_start = time.monotonic()
    try:
        with TestClient(create_app(settings)) as client:
            pid = check_soak_response(
                "create_project",
                client.post(
                    "/api/v1/projects",
                    headers=hdr,
                    json={"name": "Soak", "key": "SOAK", "scope_acknowledged": True},
                ),
                cycle=0,
                expected_statuses=(200, 201),
            )["data"]["id"]
            env_id = check_soak_response(
                "create_environment",
                client.post(
                    f"/api/v1/projects/{pid}/environments",
                    headers=hdr,
                    json={
                        "name": "Local",
                        "kind": "local",
                        "base_url": base,
                        "allow_mutations": False,
                        "authorization_note": "stability soak",
                    },
                ),
                cycle=0,
                expected_statuses=(200, 201),
            )["data"]["id"]

            sid = ""
            try:
                sess = check_soak_response(
                    "launch_session",
                    client.post(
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
                    ),
                    cycle=0,
                    expected_statuses=(200, 201),
                )["data"]
                sid = sess["id"]
                setup_and_launch_ms = int((time.monotonic() - t_setup_start) * 1000)
                t_cycles_start = time.monotonic()
                deadline = (t_cycles_start + args.minutes * 60.0) if args.minutes > 0 else None

                idx = 0
                while True:
                    idx += 1
                    mode = "flawed" if idx % 2 else "clean"
                    t0 = time.monotonic()
                    check_soak_response(
                        "navigate",
                        client.post(
                            f"/api/v1/projects/{pid}/browser/sessions/{sid}/navigate",
                            headers=hdr,
                            json={"url": f"{base}/ui-showcase?mode={mode}"},
                        ),
                        cycle=idx,
                    )
                    nav_ms = int((time.monotonic() - t0) * 1000)
                    t1 = time.monotonic()
                    check_soak_response(
                        "capture_current",
                        client.post(
                            f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture-current",
                            headers=hdr,
                        ),
                        cycle=idx,
                    )
                    cap_ms = int((time.monotonic() - t1) * 1000)
                    t2 = time.monotonic()
                    check_soak_response(
                        "scan_current",
                        client.post(
                            f"/api/v1/projects/{pid}/browser/sessions/{sid}/scan-current",
                            headers=hdr,
                        ),
                        cycle=idx,
                    )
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

                    if idx == 1 or idx % 5 == 0:
                        out_path.write_text(
                            json.dumps(
                                {
                                    "status": "running",
                                    "started_at_utc": started_utc,
                                    "memory_profile": settings.effective_memory_profile_spec(),
                                    "cycles_completed": idx,
                                    "elapsed_minutes": round(
                                        (time.monotonic() - t_cycles_start) / 60.0, 2
                                    ),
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
            except SoakSafetySuspendedError as exc:
                final_status = "safety_suspended"
                exit_code = 2
                safety_event = {
                    "operation": exc.operation,
                    "cycle": exc.cycle,
                    "code": exc.code,
                    "message": exc.message,
                }
                print(f"SAFETY_EVENT: {exc}", file=sys.stderr, flush=True)
            except Exception as exc:
                final_status = "failed"
                exit_code = 1
                failure_detail = str(exc)
                print(f"SOAK_FAILED: {exc}", file=sys.stderr, flush=True)
            finally:
                py_before_close = _pid_rss_mb()
                br_before_close, br_cnt_before = _chromium_tree_memory_mb()
                sys_before_close = _sys_ram()
                t_stop = time.monotonic()
                if sid:
                    try:
                        client.post(
                            f"/api/v1/projects/{pid}/browser/sessions/{sid}/stop",
                            headers=hdr,
                        )
                    except Exception as stop_exc:
                        print(
                            f"WARN: session stop failed during teardown: {stop_exc}",
                            file=sys.stderr,
                            flush=True,
                        )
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

    report: dict[str, Any] = {
        "status": final_status,
        "started_at_utc": started_utc,
        "completed_at_utc": datetime.now(UTC).isoformat(),
        "ai_provider": "disabled",
        "memory_profile": settings.effective_memory_profile_spec(),
        "target_minutes": args.minutes,
        "sleep_interval_s": args.sleep_s,
        "cycles_completed": len(samples),
        "safety_event": safety_event,
        "failure_detail": failure_detail,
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
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
