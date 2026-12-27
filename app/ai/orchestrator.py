"""Structured AI orchestration: redaction, prompt delimiters, one bounded repair retry, and audit."""

from __future__ import annotations

import hashlib
import json
from typing import TypeVar

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from app.ai.prompts import PROMPT_VERSION
from app.ai.provider import AIProvider, ProviderResponse
from app.db.models import AIInteraction
from app.domain.enums import ValidationError
from app.policy.redaction import redact_text

SchemaT = TypeVar("SchemaT", bound=BaseModel)


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def invoke_structured_with_retry(
    session: Session,
    provider: AIProvider,
    *,
    project_id: str,
    job_id: str | None,
    task: str,
    system_prompt: str,
    user_prompt: str,
    schema_cls: type[SchemaT],
    source_refs: list[str],
    model_override: str | None = None,
    schema_version: str = "v1",
) -> tuple[SchemaT, ProviderResponse]:
    """Call provider, validate strict Pydantic schema, permit one bounded repair retry.

    Records metadata only in ai_interactions (never stores raw secret-bearing prompts).
    """
    json_schema = schema_cls.model_json_schema()
    input_hash = hashlib.sha256(user_prompt.encode("utf-8")).hexdigest()
    last_error = ""
    last_resp: ProviderResponse | None = None

    for attempt in range(2):
        prompt = user_prompt
        if attempt == 1:
            prompt = (
                f"{user_prompt}\n\n"
                "REPAIR INSTRUCTION: Your previous response did not satisfy the required JSON schema.\n"
                f"Sanitized validation error: {redact_text(last_error)[:500]}\n"
                "Return ONLY valid JSON matching the schema."
            )

        resp = provider.generate_structured(
            task=task,
            system_prompt=system_prompt,
            user_prompt=prompt,
            json_schema=json_schema,
            model_override=model_override,
        )
        last_resp = resp
        try:
            cleaned = _strip_code_fence(resp.raw_content)
            parsed = json.loads(cleaned)
            validated = schema_cls.model_validate(parsed)
        except (json.JSONDecodeError, PydanticValidationError) as exc:
            last_error = str(exc)
            if attempt == 1:
                session.add(
                    AIInteraction(
                        project_id=project_id,
                        job_id=job_id,
                        task=task,
                        model_tag=resp.model_tag,
                        model_digest=resp.model_digest,
                        prompt_version=PROMPT_VERSION,
                        schema_version=schema_version,
                        source_refs_json=source_refs,
                        input_hash=input_hash,
                        output_ref="",
                        validation_status="invalid_after_retry",
                        duration_ms=resp.duration_ms,
                    )
                )
                session.commit()
                raise ValidationError(
                    "AI output did not match the required schema after one repair attempt. "
                    "Retry the job or continue manually.",
                    code="ai_schema_invalid",
                ) from exc
            continue

        session.add(
            AIInteraction(
                project_id=project_id,
                job_id=job_id,
                task=task,
                model_tag=resp.model_tag,
                model_digest=resp.model_digest,
                prompt_version=PROMPT_VERSION,
                schema_version=schema_version,
                source_refs_json=source_refs,
                input_hash=input_hash,
                output_ref=f"job:{job_id}" if job_id else "sync",
                validation_status="ok" if attempt == 0 else "repaired",
                duration_ms=resp.duration_ms,
            )
        )
        session.flush()
        return validated, resp

    # Unreachable due to raise on attempt == 1, kept for type safety.
    assert last_resp is not None
    raise ValidationError("AI generation failed validation.", code="ai_schema_invalid")
