"""Regression tests for P1 reliability defects (D-04, D-05, D-06)."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.policy.memory import get_memory_snapshot

ROOT = Path(__file__).resolve().parent.parent.parent


def _load_soak_module():
    path = ROOT / "scripts" / "run_stability_soak.py"
    spec = importlib.util.spec_from_file_location("run_stability_soak", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "win32", reason="Windows ctypes singleton regression test")
def test_d04_memory_snapshot_does_not_mutate_ctypes_windll_singletons() -> None:
    """D-04: app.policy.memory must never overwrite argtypes on global ctypes.windll objects."""
    psapi_before = ctypes.windll.psapi.GetProcessMemoryInfo.argtypes
    k32_first_before = ctypes.windll.kernel32.Process32FirstW.argtypes
    k32_next_before = ctypes.windll.kernel32.Process32NextW.argtypes

    snap = get_memory_snapshot()
    assert snap.total_gb > 0

    assert ctypes.windll.psapi.GetProcessMemoryInfo.argtypes == psapi_before
    assert ctypes.windll.kernel32.Process32FirstW.argtypes == k32_first_before
    assert ctypes.windll.kernel32.Process32NextW.argtypes == k32_next_before


@pytest.mark.unit
def test_d05_soak_response_validator_classifies_429_as_safety_event_and_errors() -> None:
    """D-05: 429 must raise SoakSafetySuspendedError (never completed); other non-200 must fail."""
    soak = _load_soak_module()

    ok_resp = SimpleNamespace(status_code=200, json=lambda: {"data": {"ok": True}}, text="")
    assert soak.check_soak_response("navigate", ok_resp, cycle=1) == {"data": {"ok": True}}

    r429_susp = SimpleNamespace(
        status_code=429,
        json=lambda: {
            "error": {
                "code": "memory_suspended",
                "message": "Host RAM at 92% (>= 90% suspend threshold).",
            }
        },
        text="",
    )
    with pytest.raises(soak.SoakSafetySuspendedError) as exc_info:
        soak.check_soak_response("scan_current", r429_susp, cycle=2)
    assert exc_info.value.code == "memory_suspended"
    assert exc_info.value.operation == "scan_current"
    assert exc_info.value.cycle == 2

    r429_shut = SimpleNamespace(
        status_code=429,
        json=lambda: {"error": {"code": "memory_shutdown", "message": "RAM >= 92%"}},
        text="",
    )
    with pytest.raises(soak.SoakSafetySuspendedError) as exc_shut:
        soak.check_soak_response("capture_current", r429_shut, cycle=3)
    assert exc_shut.value.code == "memory_shutdown"

    r500 = SimpleNamespace(status_code=500, json=lambda: {}, text="internal error")
    with pytest.raises(RuntimeError, match="status=500"):
        soak.check_soak_response("navigate", r500, cycle=4)


@pytest.mark.unit
def test_d06_soak_script_runs_from_repo_root_without_pythonpath() -> None:
    """D-06: scripts/run_stability_soak.py must bootstrap sys.path without manual PYTHONPATH."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "scripts/run_stability_soak.py", "--help"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "--cycles" in proc.stdout
    assert "--profile" in proc.stdout
