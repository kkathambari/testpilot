"""SRS v2.0 Phase 1 stabilization tests (P1-03, P1-05, P1-06, P1-08, cross-module bleed)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.ai.boundaries import compute_numeric_boundaries, format_boundaries_for_prompt
from app.ai.consistency import check_case_consistency
from app.ai.prompts import GENERATE_CASES_SYSTEM_PROMPT, PROMPT_VERSION
from app.ai.provider import ProviderHealth, ProviderResponse
from app.config import Settings
from app.db.models import Job, Project
from app.db.session import get_session_factory
from app.domain.enums import JobKind
from app.services.ai_tasks import run_generate_cases_task
from app.services.sources_reqs import create_requirement


@pytest.mark.unit
def test_p1_03_generate_prompt_is_domain_neutral() -> None:
    """No business-specific Login/64-char/email/lockout anchors may exist in global prompt."""
    low = GENERATE_CASES_SYSTEM_PROMPT.lower()
    assert PROMPT_VERSION == "v3.1"
    for forbidden in ("login", "64", "7-char", "email", "lockout", "req-001", "logged in", "promo"):
        assert forbidden not in low, f"Found domain-specific anchor '{forbidden}' in global prompt!"


@pytest.mark.unit
def test_p1_05_programmatic_boundaries_no_invented_limits() -> None:
    max_only = compute_numeric_boundaries(field_name="keyword_len", max_value=100, unit="chars")
    assert [b.value for b in max_only] == [99, 100, 101]
    assert max_only[-1].expected_side == "invalid"

    both = compute_numeric_boundaries(field_name="pw_len", min_value=8, max_value=64)
    assert [b.value for b in both] == [7, 8, 9, 63, 64, 65]

    none_given = compute_numeric_boundaries(field_name="notes", min_value=None, max_value=None)
    assert none_given == []
    assert format_boundaries_for_prompt(field_name="notes") == ""


@pytest.mark.unit
def test_consistency_flags_cross_module_bleed() -> None:
    checkout_req = "Authenticated users apply a promo code capped at 20% discount."
    bleed_case = {
        "title": "Invalid promo code",
        "steps": [
            {
                "action": "Enter invalid promo code",
                "expected": "Generic error shown; user not logged in",
            }
        ],
        "expected_summary": "Generic error without revealing the email.",
    }
    rep = check_case_consistency(
        bleed_case, requirement_id="REQ-005", requirement_text=checkout_req
    )
    assert rep.status == "NEEDS_REQUIREMENT_CLARIFICATION"
    codes = {i.code for i in rep.issues}
    assert "cross_module_bleed_login" in codes
    assert "cross_module_bleed_privacy" in codes


class _OneCaseProvider:
    """Simulates a model returning only 1 case when 2 were requested (P1-06)."""

    name = "one-case-mock"

    def health(self, *, model_override: str | None = None) -> ProviderHealth:
        del model_override
        return ProviderHealth(reachable=True, provider=self.name, model="one", model_installed=True)

    def capabilities(self) -> dict[str, bool]:
        return {"structured_output": True, "chat": True, "vision": False, "local_only": True}

    def generate_structured(self, **_kwargs: Any) -> ProviderResponse:
        payload = {
            "cases": [
                {
                    "title": "Single returned case",
                    "requirement_refs": ["REQ-001"],
                    "requirement_revision": 1,
                    "is_exploratory": False,
                    "test_objective": "Verify confirmed rule",
                    "test_technique": "positive_path",
                    "type": "positive",
                    "priority": "P1",
                    "preconditions": ["Ready"],
                    "input_data": ["<valid_input>"],
                    "steps": [{"action": "Submit", "data_ref": None, "expected": "Accepted"}],
                    "expected_summary": "Confirmed rule succeeds.",
                    "confirmed_facts": ["Rule exists"],
                    "assumptions": [],
                    "unanswered_questions": [],
                }
            ],
            "coverage_notes": ["Only 1 returned"],
        }
        return ProviderResponse(
            raw_content=json.dumps(payload), model_tag="one", model_digest="", duration_ms=1
        )

    def chat(self, **kwargs: Any) -> ProviderResponse:
        return self.generate_structured(**kwargs)


@pytest.mark.integration
def test_p1_06_incomplete_batch_reported_explicitly(temp_settings: Settings) -> None:
    del temp_settings
    with get_session_factory()() as session:
        proj = Project(name="Batch Test", key="BTST")
        session.add(proj)
        session.commit()
        session.refresh(proj)
        _req, req_rev = create_requirement(
            session, proj.id, title="Rule", content="Confirmed rule."
        )
        job = Job(project_id=proj.id, kind=JobKind.GENERATE_CASES.value, input_ref_json={})
        session.add(job)
        session.commit()
        session.refresh(job)

        out = run_generate_cases_task(
            session,
            _OneCaseProvider(),
            project_id=proj.id,
            job_id=job.id,
            payload={"requirement_revision_ids": [req_rev.id], "max_cases": 2},
        )
        assert out["requested_count"] == 2
        assert out["returned_count"] == 1
        assert out["failed_count"] == 1
        assert out["batch_status"] == "incomplete"
        assert out["experimental"] is True
        assert out["prompt_version"] == "v3.1"
        assert any("Incomplete batch" in w for w in out["validation_warnings"])


@pytest.mark.unit
def test_p1_08_capabilities_expose_experimental_status(tmp_path) -> None:
    from pydantic_settings import SettingsConfigDict

    class _IsolatedSettings(Settings):
        """Isolate default capability assertions from ambient CI/host env vars."""

        model_config = SettingsConfigDict(env_prefix="__TESTPILOT_ISOLATED__", env_file=None)

    cfg = _IsolatedSettings(data_dir=tmp_path / "d")
    caps = cfg.capabilities()
    assert caps["srs_version"] == "2.0"
    assert caps["ai_generation_status"] == "experimental"
    assert caps["nfr_07_ai_quality_gate"] == "unmet_experimental"
    assert caps["prompt_version"] == "v3.1"
    assert caps["ai_case_batch"] == 2
    assert caps["phase_2_browser"] is False
    assert caps["phase_3_ui_checks"] is False
    assert caps["phase_4_api_lab"] is False
    assert caps["phase_5_reporting"] is False
    assert caps["phase_6_agent"] is False
