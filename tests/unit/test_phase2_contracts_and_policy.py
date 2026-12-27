"""Unit tests for Phase 2 runner contracts, policy adapter, and Playwright script export."""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.domain.enums import PolicyDeniedError, ValidationError
from app.domain.time_utils import utc_now
from app.runners.contracts import ActionPlan, export_playwright_python
from app.runners.policy_adapter import (
    compute_plan_hash,
    extract_origin,
    is_url_in_scope,
    sanitize_route,
    validate_browser_environment,
    verify_workflow_approval,
)
from pydantic import ValidationError as PydanticValidationError


@pytest.mark.unit
def test_action_plan_validation_rejects_unsafe_paths_and_actions() -> None:
    # Valid plan
    plan = ActionPlan.model_validate(
        {
            "schema_version": 1,
            "adapter": "web",
            "name": "View order details",
            "steps": [
                {"action": "navigate", "path": "/orders"},
                {"action": "click", "locator": {"by": "role", "role": "link", "value": "Sample order"}},
                {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Order details"}},
            ],
        }
    )
    assert plan.has_mutating_steps() is False

    # External URL rejected
    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {
                "name": "Bad nav",
                "steps": [{"action": "navigate", "path": "https://evil.example.com/steal"}],
            }
        )

    # Arbitrary JS / unknown action rejected
    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {"name": "Bad action", "steps": [{"action": "eval_js", "value": "alert(1)"}]}
        )

    # Role locator missing role rejected
    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {"name": "Bad loc", "steps": [{"action": "click", "locator": {"by": "role", "value": "Go"}}]}
        )

    # Export is labeled review-only/UNVERIFIED
    exported = export_playwright_python(plan)
    assert "REVIEW-ONLY" in exported
    assert "UNVERIFIED" in exported
    assert 'page.get_by_role("link"' in exported


@pytest.mark.unit
def test_policy_adapter_scope_and_approval_checks() -> None:
    assert extract_origin("http://127.0.0.1:9001/orders?token=secret") == "http://127.0.0.1:9001"
    assert sanitize_route("http://127.0.0.1:9001/orders?token=secret#frag") == "http://127.0.0.1:9001/orders"

    assert is_url_in_scope("http://127.0.0.1:9001/orders/sample", allowed_origins=["http://127.0.0.1:9001"])
    assert not is_url_in_scope("https://evil.example.com/orders", allowed_origins=["http://127.0.0.1:9001"])
    assert not is_url_in_scope(
        "http://127.0.0.1:9001/admin",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=["/orders"],
    )

    with pytest.raises(PolicyDeniedError):
        validate_browser_environment("production", "https://prod.example.com")
    with pytest.raises(PolicyDeniedError):
        validate_browser_environment("local", "")
    with pytest.raises(PolicyDeniedError):
        validate_browser_environment("local", "http://127.0.0.1:9001", allowed_paths=["../escape"])

    plan = ActionPlan.model_validate(
        {"name": "Mut", "steps": [{"action": "fill", "locator": {"by": "label", "value": "Email"}, "value": "a@b.c"}]}
    )
    h1 = compute_plan_hash(plan, scope_origin="http://127.0.0.1:9001", env_id="env1")

    # Consumed approval blocked
    with pytest.raises(PolicyDeniedError, match="consumed"):
        verify_workflow_approval(
            expected_plan_hash=h1,
            approval_plan_hash=h1,
            approval_expires_at=utc_now() + timedelta(minutes=10),
            approval_consumed_at=utc_now(),
            plan_requires_mutations=False,
            approval_allows_mutations=False,
            env_allows_mutations=False,
        )

    # Expired approval blocked
    with pytest.raises(PolicyDeniedError, match="expired"):
        verify_workflow_approval(
            expected_plan_hash=h1,
            approval_plan_hash=h1,
            approval_expires_at=utc_now() - timedelta(seconds=1),
            approval_consumed_at=None,
            plan_requires_mutations=False,
            approval_allows_mutations=False,
            env_allows_mutations=False,
        )

    # Hash mismatch blocked
    with pytest.raises(PolicyDeniedError, match="changed"):
        verify_workflow_approval(
            expected_plan_hash=h1,
            approval_plan_hash="deadbeef",
            approval_expires_at=utc_now() + timedelta(minutes=10),
            approval_consumed_at=None,
            plan_requires_mutations=False,
            approval_allows_mutations=False,
            env_allows_mutations=False,
        )

    # Unapproved mutation blocked
    with pytest.raises(ValidationError):
        verify_workflow_approval(
            expected_plan_hash=h1,
            approval_plan_hash=h1,
            approval_expires_at=utc_now() + timedelta(minutes=10),
            approval_consumed_at=None,
            plan_requires_mutations=True,
            approval_allows_mutations=False,
            env_allows_mutations=True,
        )
