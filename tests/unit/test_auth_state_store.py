"""Unit tests for strictly in-memory Playwright AuthStateStore (v1.1.0)."""

from __future__ import annotations

import pytest
from app.domain.enums import PolicyDeniedError
from app.runners.auth_state_store import AuthStateStore


@pytest.mark.unit
def test_auth_state_store_save_isolate_deepcopy_and_clear() -> None:
    store = AuthStateStore(default_ttl_seconds=300)
    raw = {
        "cookies": [
            {"name": "sid", "value": "SUPER_SECRET_COOKIE", "domain": "127.0.0.1", "path": "/"}
        ],
        "origins": [
            {
                "origin": "http://127.0.0.1:9001",
                "localStorage": [{"name": "tok", "value": "SUPER_SECRET_LS"}],
            }
        ],
    }

    meta = store.save("p1", "e1", raw, env_kind="staging")
    assert meta["has_saved_state"] is True
    assert meta["cookie_count"] == 1
    assert meta["origin_count"] == 1
    assert meta["saved_at"] is not None
    assert meta["expires_at"] is not None
    # Metadata MUST NEVER leak cookie or localStorage values!
    assert "SUPER_SECRET_COOKIE" not in str(meta)
    assert "SUPER_SECRET_LS" not in str(meta)

    # Mutating original dict or returned copy cannot corrupt store
    raw["cookies"][0]["value"] = "CORRUPTED"
    fetched = store.get("p1", "e1", env_kind="staging")
    assert fetched is not None
    assert fetched["cookies"][0]["value"] == "SUPER_SECRET_COOKIE"
    fetched["cookies"][0]["value"] = "MUTATED"
    assert store.get("p1", "e1")["cookies"][0]["value"] == "SUPER_SECRET_COOKIE"  # type: ignore[index]

    # Strict (project_id, environment_id) isolation
    assert store.get("p2", "e1") is None
    assert store.get("p1", "e2") is None
    assert store.get_metadata("p2", "e1")["has_saved_state"] is False

    # Clear single entry
    assert store.clear("p1", "e1") is True
    assert store.clear("p1", "e1") is False
    assert store.get("p1", "e1") is None

    # clear_all wipes everything
    store.save("p1", "e1", raw, env_kind="local")
    store.save("p2", "e2", raw, env_kind="qa")
    assert store.clear_all() == 2
    assert store.get("p1", "e1") is None
    assert store.get("p2", "e2") is None


@pytest.mark.unit
def test_auth_state_store_refuses_production_and_unknown() -> None:
    store = AuthStateStore()
    for bad_kind in ("production", "unknown", ""):
        with pytest.raises(PolicyDeniedError):
            store.save("p1", "e1", {"cookies": [], "origins": []}, env_kind=bad_kind)
        with pytest.raises(PolicyDeniedError):
            store.get("p1", "e1", env_kind=bad_kind)


@pytest.mark.unit
def test_auth_state_store_ttl_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runners import auth_state_store as mod

    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    store = AuthStateStore(default_ttl_seconds=60)
    store.save(
        "p1", "e1", {"cookies": [{"name": "a", "value": "b"}], "origins": []}, env_kind="staging"
    )
    assert store.get_metadata("p1", "e1")["has_saved_state"] is True

    # Advance past TTL -> auto-evicted
    now[0] = 1061.0
    assert store.get("p1", "e1") is None
    assert store.get_metadata("p1", "e1")["has_saved_state"] is False
