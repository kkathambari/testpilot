"""Unit tests for configurable host & process memory safeguards (mocked telemetry)."""

from __future__ import annotations

import pytest
from app.config import Settings
from app.domain.enums import TooManyJobsError
from app.policy.memory import enforce_memory_safeguard, evaluate_memory_status, get_memory_snapshot
from pydantic_settings import SettingsConfigDict


class _IsolatedSettings(Settings):
    """Settings subclass isolated from ambient CI/host environment variables and .env."""

    model_config = SettingsConfigDict(env_prefix="__TESTPILOT_ISOLATED__", env_file=None)


def test_default_ai_provider_is_disabled_and_thresholds_configured(tmp_path) -> None:
    cfg = _IsolatedSettings(data_dir=tmp_path / "cfg")
    assert cfg.ai_provider == "disabled"
    assert cfg.memory_safeguards_enabled is True
    assert cfg.memory_warn_pct == 85
    assert cfg.memory_suspend_pct == 90
    assert cfg.memory_shutdown_pct == 95


def test_evaluate_memory_status_thresholds() -> None:
    assert evaluate_memory_status(70)[0] == "ok"
    assert evaluate_memory_status(85)[0] == "warning"
    assert evaluate_memory_status(89)[0] == "warning"
    assert evaluate_memory_status(90)[0] == "suspend"
    assert evaluate_memory_status(94)[0] == "suspend"
    assert evaluate_memory_status(95)[0] == "shutdown"
    assert evaluate_memory_status(99)[0] == "shutdown"


def test_enforce_memory_safeguard_with_mocked_telemetry() -> None:
    shutdown_called = False

    def _on_shutdown() -> None:
        nonlocal shutdown_called
        shutdown_called = True

    # Healthy <85%
    ok_snap = enforce_memory_safeguard(
        telemetry_override={
            "used_pct": 62,
            "total_gb": 8.0,
            "used_gb": 4.96,
            "avail_gb": 3.04,
            "python_rss_mb": 95.0,
            "chromium_rss_mb": 140.0,
            "chromium_procs": 4,
        },
        on_shutdown=_on_shutdown,
    )
    assert ok_snap.status == "ok"
    assert shutdown_called is False
    assert ok_snap.to_dict()["chromium_procs"] == 4

    # Warning 86% -> allowed with warning message
    warn_snap = enforce_memory_safeguard(
        telemetry_override={"used_pct": 86, "total_gb": 8.0, "used_gb": 6.88, "avail_gb": 1.12},
        on_shutdown=_on_shutdown,
    )
    assert warn_snap.status == "warning"
    assert "warning" in warn_snap.message.lower()
    assert shutdown_called is False

    # Suspend 92% -> raises TooManyJobsError(429, code='memory_suspended'), no shutdown yet
    with pytest.raises(TooManyJobsError) as exc_susp:
        enforce_memory_safeguard(
            telemetry_override={"used_pct": 92, "total_gb": 8.0, "used_gb": 7.36, "avail_gb": 0.64},
            on_shutdown=_on_shutdown,
        )
    assert exc_susp.value.status_code == 429
    assert exc_susp.value.code == "memory_suspended"
    assert shutdown_called is False

    # Shutdown 96% -> invokes graceful on_shutdown AND raises memory_shutdown
    with pytest.raises(TooManyJobsError) as exc_sd:
        enforce_memory_safeguard(
            telemetry_override={"used_pct": 96, "total_gb": 8.0, "used_gb": 7.68, "avail_gb": 0.32},
            on_shutdown=_on_shutdown,
        )
    assert exc_sd.value.status_code == 429
    assert exc_sd.value.code == "memory_shutdown"
    assert shutdown_called is True


def test_custom_thresholds_and_disabled_safeguard() -> None:
    snap = get_memory_snapshot(
        warn_pct=70,
        suspend_pct=75,
        shutdown_pct=80,
        telemetry_override={"used_pct": 76, "total_gb": 8.0, "used_gb": 6.08, "avail_gb": 1.92},
    )
    assert snap.status == "suspend"

    # When enforce_emergency_cleanup=True (production default), shutdown cleanup STILL runs!
    cleaned = False

    def _cleanup() -> None:
        nonlocal cleaned
        cleaned = True

    with pytest.raises(TooManyJobsError) as exc_emg:
        enforce_memory_safeguard(
            enabled=False,
            enforce_emergency_cleanup=True,
            telemetry_override={"used_pct": 98, "total_gb": 8.0, "used_gb": 7.84, "avail_gb": 0.16},
            on_shutdown=_cleanup,
        )
    assert exc_emg.value.code == "memory_shutdown"
    assert cleaned is True

    # Only explicit unit-test bypass (both flags False) skips emergency cleanup.
    bypass = enforce_memory_safeguard(
        enabled=False,
        enforce_emergency_cleanup=False,
        telemetry_override={"used_pct": 98, "total_gb": 8.0, "used_gb": 7.84, "avail_gb": 0.16},
    )
    assert bypass.status == "shutdown"


def test_memory_profiles_and_hard_emergency_cleanup_rail(tmp_path) -> None:
    from pydantic import ValidationError

    std = Settings(_env_file=None, data_dir=tmp_path / "p1")
    assert std.memory_profile == "standard"
    assert std.effective_memory_thresholds() == (85, 90, 95)

    low = Settings(_env_file=None, data_dir=tmp_path / "p2", memory_profile="low_memory")
    assert low.effective_memory_thresholds() == (75, 85, 92)
    assert low.effective_memory_profile_spec()["ai_case_batch"] == 1

    ultra = Settings(_env_file=None, data_dir=tmp_path / "p3", memory_profile="ultra_low")
    assert ultra.effective_memory_thresholds() == (70, 80, 88)
    assert ultra.effective_memory_profile_spec()["idle_timeout_seconds"] == 60

    custom = Settings(
        _env_file=None,
        data_dir=tmp_path / "p4",
        memory_profile="custom",
        memory_warn_pct=72,
        memory_suspend_pct=82,
        memory_shutdown_pct=91,
    )
    assert custom.effective_memory_thresholds() == (72, 82, 91)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, data_dir=tmp_path / "p5", emergency_cleanup_enabled=False)
