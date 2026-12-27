"""Unit tests for AI structured retry/repair and failure handling (AT-02, Section 9.1)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.ai.orchestrator import invoke_structured_with_retry
from app.ai.provider import ProviderHealth, ProviderResponse
from app.ai.schemas import MentorAnswerOutput
from app.config import Settings
from app.db.models import AIInteraction, Project
from app.db.session import get_session_factory
from app.domain.enums import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session


class _SequenceProvider:
    name = "sequence-mock"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def health(self, *, model_override: str | None = None) -> ProviderHealth:
        del model_override
        return ProviderHealth(reachable=True, provider=self.name, model="seq", model_installed=True)

    def capabilities(self) -> dict[str, bool]:
        return {"structured_output": True, "chat": True, "vision": False, "local_only": True}

    def generate_structured(self, **_kwargs: Any) -> ProviderResponse:
        content = self._responses[self.calls]
        self.calls += 1
        return ProviderResponse(
            raw_content=content, model_tag="seq", model_digest="d1", duration_ms=1
        )

    def chat(self, **kwargs: Any) -> ProviderResponse:
        return self.generate_structured(**kwargs)


@pytest.mark.unit
def test_orchestrator_repairs_once_and_succeeds(temp_settings: Settings) -> None:
    del temp_settings
    valid = json.dumps(
        {
            "answer": "No evidence found in project.",
            "referenced_ids": [],
            "assumptions": ["Project empty."],
            "suggested_next_steps": [],
        }
    )
    provider = _SequenceProvider(["{not valid json", valid])
    with get_session_factory()() as session:
        assert isinstance(session, Session)
        proj = Project(name="Retry Proj", key="RETRY1")
        session.add(proj)
        session.commit()
        session.refresh(proj)

        out, _resp = invoke_structured_with_retry(
            session,
            provider,
            project_id=proj.id,
            job_id=None,
            task="mentor_answer",
            system_prompt="sys",
            user_prompt="usr",
            schema_cls=MentorAnswerOutput,
            source_refs=[],
        )
        session.commit()
        assert provider.calls == 2
        assert out.answer == "No evidence found in project."
        log = session.execute(
            select(AIInteraction).where(AIInteraction.project_id == proj.id)
        ).scalar_one()
        assert log.validation_status == "repaired"


@pytest.mark.unit
def test_orchestrator_fails_cleanly_after_second_invalid_output(temp_settings: Settings) -> None:
    del temp_settings
    provider = _SequenceProvider(["broken-1", "broken-2"])
    with get_session_factory()() as session:
        proj = Project(name="Fail Proj", key="FAIL1")
        session.add(proj)
        session.commit()
        session.refresh(proj)

        with pytest.raises(ValidationError) as exc:
            invoke_structured_with_retry(
                session,
                provider,
                project_id=proj.id,
                job_id=None,
                task="mentor_answer",
                system_prompt="sys",
                user_prompt="usr",
                schema_cls=MentorAnswerOutput,
                source_refs=[],
            )
        assert exc.value.code == "ai_schema_invalid"
        assert provider.calls == 2
        log = session.execute(
            select(AIInteraction).where(AIInteraction.project_id == proj.id)
        ).scalar_one()
        assert log.validation_status == "invalid_after_retry"
