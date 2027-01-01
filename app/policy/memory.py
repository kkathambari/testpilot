"""Configurable host & process memory safeguards for 8 GB Windows laptops.

Thresholds (configurable via .env / Settings):
- warn_pct (default 85): attach warning message, allow operation
- suspend_pct (default 90): suspend new browser scans/sessions (HTTP 429)
- shutdown_pct (default 95): gracefully close active Chromium session and reject scan (HTTP 429)
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

MemoryStatus = Literal["ok", "warning", "suspend", "shutdown"]

_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010


@dataclass(frozen=True)
class MemorySnapshot:
    total_gb: float
    used_gb: float
    avail_gb: float
    used_pct: int
    python_rss_mb: float
    chromium_rss_mb: float
    chromium_procs: int
    status: MemoryStatus
    warn_pct: int
    suspend_pct: int
    shutdown_pct: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_gb": self.total_gb,
            "used_gb": self.used_gb,
            "avail_gb": self.avail_gb,
            "used_pct": self.used_pct,
            "python_rss_mb": self.python_rss_mb,
            "chromium_rss_mb": self.chromium_rss_mb,
            "chromium_procs": self.chromium_procs,
            "status": self.status,
            "thresholds": {
                "warn_pct": self.warn_pct,
                "suspend_pct": self.suspend_pct,
                "shutdown_pct": self.shutdown_pct,
            },
            "message": self.message,
        }


def evaluate_memory_status(
    used_pct: int,
    *,
    warn_pct: int = 85,
    suspend_pct: int = 90,
    shutdown_pct: int = 95,
    enforced: bool = True,
) -> tuple[MemoryStatus, str]:
    if used_pct >= shutdown_pct:
        if enforced:
            return (
                "shutdown",
                f"Host RAM at {used_pct}% (>= {shutdown_pct}% shutdown threshold). "
                "Active browser session closed gracefully to protect system stability.",
            )
        return (
            "shutdown",
            f"Host RAM at {used_pct}% (>= {shutdown_pct}% shutdown threshold). "
            "Monitoring-only mode: safeguards are disabled; active browser sessions were NOT automatically closed.",
        )
    if used_pct >= suspend_pct:
        if enforced:
            return (
                "suspend",
                f"Host RAM at {used_pct}% (>= {suspend_pct}% suspend threshold). "
                "New scans suspended until memory drops below threshold.",
            )
        return (
            "suspend",
            f"Host RAM at {used_pct}% (>= {suspend_pct}% suspend threshold). "
            "Monitoring-only mode: safeguards are disabled; new scans are NOT automatically suspended.",
        )
    if used_pct >= warn_pct:
        return (
            "warning",
            f"Host RAM at {used_pct}% (>= {warn_pct}% warning threshold). "
            "Consider closing unused apps or stopping idle browser sessions.",
        )
    return "ok", f"Host RAM healthy ({used_pct}%)."


def _read_linux_telemetry() -> dict[str, Any]:
    """Read host RAM (/proc/meminfo) and Python RSS (/proc/self/status) on Linux/Docker."""
    meminfo: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    meminfo[parts[0].rstrip(":")] = int(parts[1])
    except OSError:
        return {
            "total_gb": 0.0,
            "used_gb": 0.0,
            "avail_gb": 0.0,
            "used_pct": 0,
            "python_rss_mb": 0.0,
            "chromium_rss_mb": 0.0,
            "chromium_procs": 0,
        }
    total_kb = meminfo.get("MemTotal", 0)
    avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
    used_kb = max(0, total_kb - avail_kb)
    used_pct = int(round((used_kb / total_kb) * 100)) if total_kb > 0 else 0
    py_mb = 0.0
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    py_mb = round(kb / 1024.0, 1)
                    break
    except (OSError, ValueError, IndexError):
        py_mb = 0.0
    return {
        "total_gb": round(total_kb / (1024**2), 2),
        "used_gb": round(used_kb / (1024**2), 2),
        "avail_gb": round(avail_kb / (1024**2), 2),
        "used_pct": used_pct,
        "python_rss_mb": py_mb,
        "chromium_rss_mb": 0.0,
        "chromium_procs": 0,
    }


def _read_windows_telemetry() -> dict[str, Any]:
    if sys.platform.startswith("linux"):
        return _read_linux_telemetry()
    if sys.platform != "win32":
        return {
            "total_gb": 0.0,
            "used_gb": 0.0,
            "avail_gb": 0.0,
            "used_pct": 0,
            "python_rss_mb": 0.0,
            "chromium_rss_mb": 0.0,
            "chromium_procs": 0,
        }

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

    class _PE32(ctypes.Structure):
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

    # Use private WinDLL instances + c_void_p so we NEVER mutate the global
    # ctypes.windll.kernel32 / ctypes.windll.psapi singletons shared with callers.
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
    k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    psapi.GetProcessMemoryInfo.restype = wt.BOOL

    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    total_gb = round(m.ullTotalPhys / 1024**3, 2)
    avail_gb = round(m.ullAvailPhys / 1024**3, 2)
    used_gb = round((m.ullTotalPhys - m.ullAvailPhys) / 1024**3, 2)

    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    ok_py = psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    py_mb = round(pmc.WorkingSetSize / (1024 * 1024), 1) if ok_py else 0.0

    ch_mb = 0.0
    ch_cnt = 0
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snap and snap != ctypes.c_void_p(-1).value:
        procs: list[tuple[int, int, str]] = []
        try:
            pe = _PE32()
            pe.dwSize = ctypes.sizeof(pe)
            has = k32.Process32FirstW(snap, ctypes.byref(pe))
            while has:
                procs.append(
                    (int(pe.th32ProcessID), int(pe.th32ParentProcessID), pe.szExeFile.lower())
                )
                has = k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            k32.CloseHandle(snap)
        children: dict[int, list[int]] = {}
        names: dict[int, str] = {}
        for pid, ppid, nm in procs:
            children.setdefault(ppid, []).append(pid)
            names[pid] = nm
        stack = list(children.get(os.getpid(), []))
        seen: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if "chrom" in names.get(cur, "") or "headless" in names.get(cur, ""):
                h = k32.OpenProcess(
                    _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, cur
                )
                if h:
                    try:
                        c_pmc = _PMC()
                        c_pmc.cb = ctypes.sizeof(c_pmc)
                        if psapi.GetProcessMemoryInfo(h, ctypes.byref(c_pmc), c_pmc.cb):
                            ch_mb += c_pmc.WorkingSetSize / (1024 * 1024)
                            ch_cnt += 1
                    finally:
                        k32.CloseHandle(h)
            stack.extend(children.get(cur, []))

    return {
        "total_gb": total_gb,
        "used_gb": used_gb,
        "avail_gb": avail_gb,
        "used_pct": int(m.dwMemoryLoad),
        "python_rss_mb": py_mb,
        "chromium_rss_mb": round(ch_mb, 1),
        "chromium_procs": ch_cnt,
    }


def get_memory_snapshot(
    *,
    warn_pct: int = 85,
    suspend_pct: int = 90,
    shutdown_pct: int = 95,
    enforced: bool = True,
    telemetry_override: dict[str, Any] | None = None,
) -> MemorySnapshot:
    raw = dict(telemetry_override) if telemetry_override is not None else _read_windows_telemetry()
    used_pct = int(raw.get("used_pct", 0))
    status, message = evaluate_memory_status(
        used_pct,
        warn_pct=warn_pct,
        suspend_pct=suspend_pct,
        shutdown_pct=shutdown_pct,
        enforced=enforced,
    )
    return MemorySnapshot(
        total_gb=float(raw.get("total_gb", 0.0)),
        used_gb=float(raw.get("used_gb", 0.0)),
        avail_gb=float(raw.get("avail_gb", 0.0)),
        used_pct=used_pct,
        python_rss_mb=float(raw.get("python_rss_mb", 0.0)),
        chromium_rss_mb=float(raw.get("chromium_rss_mb", 0.0)),
        chromium_procs=int(raw.get("chromium_procs", 0)),
        status=status,
        warn_pct=warn_pct,
        suspend_pct=suspend_pct,
        shutdown_pct=shutdown_pct,
        message=message,
    )


def enforce_memory_safeguard(
    *,
    enabled: bool = True,
    warn_pct: int = 85,
    suspend_pct: int = 90,
    shutdown_pct: int = 95,
    enforce_emergency_cleanup: bool = True,
    telemetry_override: dict[str, Any] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> MemorySnapshot:
    """Enforce configured RAM thresholds; returns snapshot or raises TooManyJobsError (429).

    Emergency cleanup at ``>= shutdown_pct`` runs unconditionally when
    ``enforce_emergency_cleanup=True`` (the production default), even if non-emergency
    warning/suspend safeguards are disabled.
    """
    from app.domain.enums import TooManyJobsError

    snap = get_memory_snapshot(
        warn_pct=warn_pct,
        suspend_pct=suspend_pct,
        shutdown_pct=shutdown_pct,
        enforced=enabled or enforce_emergency_cleanup,
        telemetry_override=telemetry_override,
    )
    if snap.status == "shutdown" and (enabled or enforce_emergency_cleanup):
        if on_shutdown is not None:
            on_shutdown()
        raise TooManyJobsError(snap.message, code="memory_shutdown")
    if not enabled:
        return snap
    if snap.status == "suspend":
        raise TooManyJobsError(snap.message, code="memory_suspended")
    return snap
