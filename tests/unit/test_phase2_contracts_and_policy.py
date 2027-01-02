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
                {
                    "action": "click",
                    "locator": {"by": "role", "role": "link", "value": "Sample order"},
                },
                {
                    "action": "assert_visible",
                    "locator": {"by": "role", "role": "heading", "value": "Order details"},
                },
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
            {
                "name": "Bad loc",
                "steps": [{"action": "click", "locator": {"by": "role", "value": "Go"}}],
            }
        )

    # Export is labeled review-only/UNVERIFIED
    exported = export_playwright_python(plan)
    assert "REVIEW-ONLY" in exported
    assert "UNVERIFIED" in exported
    assert 'page.get_by_role("link"' in exported


@pytest.mark.unit
def test_policy_adapter_scope_and_approval_checks() -> None:
    assert extract_origin("http://127.0.0.1:9001/orders?token=secret") == "http://127.0.0.1:9001"
    assert (
        sanitize_route("http://127.0.0.1:9001/orders?token=secret#frag")
        == "http://127.0.0.1:9001/orders"
    )

    assert is_url_in_scope(
        "http://127.0.0.1:9001/orders/sample", allowed_origins=["http://127.0.0.1:9001"]
    )
    assert not is_url_in_scope(
        "https://evil.example.com/orders", allowed_origins=["http://127.0.0.1:9001"]
    )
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
        {
            "name": "Mut",
            "steps": [
                {"action": "fill", "locator": {"by": "label", "value": "Email"}, "value": "a@b.c"}
            ],
        }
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


@pytest.mark.unit
def test_contracts_validation_branches_and_full_export() -> None:
    from app.runners.contracts import to_canonical_plan_dict

    # Missing/invalid paths
    for bad in ("orders", "//evil.example.com/a", "http://evil/a"):
        with pytest.raises(PydanticValidationError):
            ActionPlan.model_validate(
                {"name": "BadPath", "steps": [{"action": "navigate", "path": bad}]}
            )

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate({"name": "NoPath", "steps": [{"action": "navigate"}]})

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate({"name": "NoUrlExp", "steps": [{"action": "assert_url"}]})

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate({"name": "NoLoc", "steps": [{"action": "click"}]})

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {
                "name": "NoFillVal",
                "steps": [{"action": "fill", "locator": {"by": "css", "value": "#a"}}],
            }
        )

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {
                "name": "NoExpText",
                "steps": [{"action": "assert_text", "locator": {"by": "css", "value": "#a"}}],
            }
        )

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {
                "name": "NoExpVal",
                "steps": [{"action": "assert_value", "locator": {"by": "css", "value": "#a"}}],
            }
        )

    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate(
            {
                "name": "NoExpCnt",
                "steps": [{"action": "assert_count", "locator": {"by": "css", "value": "li"}}],
            }
        )

    # Plan exercising every action & locator type for export_playwright_python()
    full_plan = ActionPlan.model_validate(
        {
            "name": "All actions",
            "allow_mutations": True,
            "steps": [
                {"action": "navigate", "path": "/form"},
                {"action": "click", "locator": {"by": "test_id", "value": "open-btn"}},
                {"action": "fill", "locator": {"by": "label", "value": "User"}, "value": "alice"},
                {
                    "action": "fill",
                    "locator": {"by": "css", "value": "#pw"},
                    "secret_ref": "DEMO_PW",
                },
                {"action": "select", "locator": {"by": "css", "value": "#role"}, "value": "qa"},
                {"action": "check", "locator": {"by": "css", "value": "#agree"}},
                {"action": "wait_for", "locator": {"by": "css", "value": "#done"}},
                {
                    "action": "assert_visible",
                    "locator": {"by": "role", "role": "heading", "value": "OK"},
                },
                {
                    "action": "assert_text",
                    "locator": {"by": "css", "value": "#msg"},
                    "expected": "Saved",
                },
                {"action": "assert_url", "expected": "/form"},
                {
                    "action": "assert_count",
                    "locator": {"by": "css", "value": "li"},
                    "expected_count": 2,
                },
                {
                    "action": "assert_value",
                    "locator": {"by": "css", "value": "#role"},
                    "expected": "qa",
                },
            ],
        }
    )
    assert full_plan.has_mutating_steps() is True
    canon = to_canonical_plan_dict(full_plan)
    assert canon["name"] == "All actions"
    code = export_playwright_python(full_plan, base_url_placeholder="http://127.0.0.1:9001")
    for snippet in (
        "page.get_by_test_id('open-btn').click()",
        "os.environ['DEMO_PW']",
        ".select_option('qa')",
        ".check()",
        '.wait_for(state="visible")',
        ".to_be_visible()",
        ".to_contain_text('Saved')",
        "assert '/form' in page.url",
        ".to_have_count(2)",
        ".to_have_value('qa')",
    ):
        assert snippet in code, f"Missing {snippet}"
