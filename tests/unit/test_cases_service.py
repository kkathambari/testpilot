"""Targeted unit/integration tests boosting app/services/cases.py coverage above 85%."""

from __future__ import annotations

import pytest
from app.config import Settings
from app.db.models import Project
from app.db.session import get_session_factory
from app.domain.enums import (
    CaseLifecycle,
    ConflictError,
    NotFoundError,
    ReviewStatus,
    ValidationError,
)
from app.services.cases import (
    approve_case,
    create_case,
    discard_case_draft,
    find_duplicate_candidates,
    get_case_revisions,
    list_cases,
    revise_case,
)
from app.services.projects import create_module
from app.services.sources_reqs import create_requirement


@pytest.mark.unit
def test_cases_service_validation_revisions_duplicates_and_filters(
    temp_settings: Settings,
) -> None:
    del temp_settings
    with get_session_factory()() as session:
        proj = Project(name="Cases Cov", key="CCOV")
        other = Project(name="Other Proj", key="OTHR")
        session.add_all([proj, other])
        session.commit()
        session.refresh(proj)
        session.refresh(other)

        mod = create_module(session, proj.id, name="Auth")
        _req, req_rev = create_requirement(
            session, proj.id, title="Login", content="Email and password login."
        )
        _other_req, other_req_rev = create_requirement(
            session, other.id, title="Other", content="Isolated requirement."
        )

        # Empty title & bad steps
        with pytest.raises(ValidationError):
            create_case(session, proj.id, title="ab", steps=[{"action": "a", "expected": "e"}])
        with pytest.raises(ValidationError):
            create_case(session, proj.id, title="Valid title", steps=[])
        with pytest.raises(ValidationError):
            create_case(
                session, proj.id, title="Valid title", steps=[{"action": " ", "expected": "e"}]
            )

        # Cross-project requirement link rejected
        with pytest.raises(NotFoundError):
            create_case(
                session,
                proj.id,
                title="Cross link attempt",
                steps=[{"action": "Open", "expected": "Shown"}],
                requirement_revision_ids=[other_req_rev.id],
            )

        # Empty duplicate lookup returns []
        assert find_duplicate_candidates(session, proj.id, "   ") == []

        # Create draft case with repeated req_rev_id (deduped) + module + tags
        tc, rev1, dups = create_case(
            session,
            proj.id,
            title="Valid login with email",
            case_type="positive",
            priority="P1",
            preconditions=["User exists", ""],
            steps=[
                {"action": "Enter email", "data_ref": "  <email>  ", "expected": "Field populated"}
            ],
            module_id=mod.id,
            tags=["smoke", "auth", " "],
            requirement_revision_ids=[req_rev.id, req_rev.id],
            as_draft=True,
        )
        assert dups == []
        assert tc.tags_json == ["smoke", "auth"]
        assert rev1.steps_json[0]["data_ref"] == "<email>"

        # Revise draft: conflict, module/tags update, copy existing links when None
        with pytest.raises(ConflictError):
            revise_case(session, proj.id, tc.id, expected_version=99, title="Stale")
        tc_r2, rev2 = revise_case(
            session,
            proj.id,
            tc.id,
            expected_version=tc.version,
            title="Valid login with email updated",
            module_id=mod.id,
            tags=["smoke", "login"],
        )
        assert rev2.revision_no == 2
        assert tc_r2.lifecycle == CaseLifecycle.DRAFT.value

        # Approve: version conflict
        with pytest.raises(ConflictError):
            approve_case(session, proj.id, tc_r2.id, expected_version=999)

        # Create near-duplicate case -> approve blocked without confirm_duplicate
        tc_dup, _, dup_hits = create_case(
            session,
            proj.id,
            title="Valid login with email updated!",
            steps=[{"action": "Login", "expected": "Dashboard"}],
            as_draft=True,
        )
        assert len(dup_hits) >= 1
        with pytest.raises(ConflictError):
            approve_case(session, proj.id, tc_dup.id, expected_version=tc_dup.version)

        # Approve first, discard second draft-only -> archives it
        approve_case(
            session, proj.id, tc_r2.id, expected_version=tc_r2.version, confirm_duplicate=True
        )
        with pytest.raises(ConflictError):
            discard_case_draft(session, proj.id, tc_dup.id, expected_version=99)
        archived_dup = discard_case_draft(
            session, proj.id, tc_dup.id, expected_version=tc_dup.version
        )
        assert archived_dup.lifecycle == CaseLifecycle.ARCHIVED.value
        assert archived_dup.archived_at is not None

        # Approving a discarded draft is blocked
        with pytest.raises(ValidationError):
            approve_case(
                session,
                proj.id,
                tc_dup.id,
                expected_version=archived_dup.version,
                confirm_duplicate=True,
            )

        # list_cases with all filter combinations
        items, total = list_cases(
            session,
            proj.id,
            module_id=mod.id,
            case_type="positive",
            priority="P1",
            lifecycle=CaseLifecycle.APPROVED.value,
            search="login",
            limit=10,
            offset=0,
        )
        assert total == 1
        assert items[0]["display_id"] == tc.display_id
        assert items[0]["requirement_ids"] == ["REQ-001"]
        assert len(get_case_revisions(session, proj.id, tc.id)) == 2
        assert rev2.review_status == ReviewStatus.APPROVED.value
