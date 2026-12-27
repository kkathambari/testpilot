"""Optional live Ollama integration test (run with `pytest -m ollama`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app.ai.orchestrator import invoke_structured_with_retry
from app.ai.prompts import GENERATE_CASES_SYSTEM_PROMPT, MENTOR_SYSTEM_PROMPT
from app.ai.provider import OllamaProvider
from app.ai.schemas import MentorAnswerOutput
from app.ai.schemas import TestCaseGenerationOutput as CaseGenOutput
from app.config import Settings
from app.db.models import Project
from app.db.session import get_engine, get_session_factory, init_db
from app.policy.redaction import wrap_untrusted_content


@pytest.mark.ollama
def test_live_ollama_health_and_structured_generation(tmp_path: Path) -> None:
    data_dir = tmp_path / "ollama_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="ollama",
        ollama_url="http://127.0.0.1:11434",
        ollama_model="qwen3:4b-instruct-2507-q4_K_M",
        ai_timeout_seconds=180,
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    provider = OllamaProvider(settings)
    health = provider.health()
    assert health.reachable is True, health.message
    assert health.model_installed is True, health.message
    assert health.model_digest != ""

    try:
        with get_session_factory()() as session:
            proj = Project(name="Live Ollama Smoke", key="LIVE1")
            session.add(proj)
            session.commit()
            session.refresh(proj)

            # 1) Structured Mentor Answer
            mentor_out, mentor_resp = invoke_structured_with_retry(
                session,
                provider,
                project_id=proj.id,
                job_id=None,
                task="mentor_answer",
                system_prompt=MENTOR_SYSTEM_PROMPT,
                user_prompt=(
                    "ALLOWED_REFERENCE_IDS: REQ-001\n"
                    f"TESTER_QUESTION:\n{wrap_untrusted_content('q', 'What should I test first for REQ-001?')}\n"
                    f"PROJECT_CONTEXT:\n{wrap_untrusted_content('ctx', 'REQ-001: Login requires valid email and 8-64 char password.')}"
                ),
                schema_cls=MentorAnswerOutput,
                source_refs=["REQ-001"],
            )
            session.commit()
            assert mentor_out.answer.strip()
            assert mentor_resp.duration_ms > 0

            # 2) Structured Test Case Generation (3 cases)
            gen_out, gen_resp = invoke_structured_with_retry(
                session,
                provider,
                project_id=proj.id,
                job_id=None,
                task="generate_cases",
                system_prompt=GENERATE_CASES_SYSTEM_PROMPT,
                user_prompt=(
                    "MAX_CASES=3\n"
                    "REQUESTED_TYPES: positive, negative, boundary\n"
                    "AVAILABLE_REQUIREMENT_IDS: REQ-001\n"
                    "EXTRA_INSTRUCTIONS: Use placeholders for credentials.\n\n"
                    "REQUIREMENT REQ-001 (rev 1) — User Login\n"
                    + wrap_untrusted_content(
                        "req:REQ-001",
                        "Users sign in with valid email and password (8-64 chars, 1 letter, 1 digit). "
                        "Account lockout duration is unspecified.",
                    )
                ),
                schema_cls=CaseGenOutput,
                source_refs=["REQ-001"],
            )
            session.commit()
            assert 1 <= len(gen_out.cases) <= 10
            assert gen_resp.duration_ms > 0
            for case in gen_out.cases:
                assert len(case.steps) >= 1
                assert case.expected_summary.strip()
    finally:
        get_engine().dispose()
