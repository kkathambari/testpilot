"""Health and settings endpoints."""

from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.provider import build_provider
from app.api.routes.common import _envelope, _get_effective_model
from app.api.schemas import (
    SettingsUpdate,
)
from app.config import Settings, get_settings
from app.db.models import (
    AppSetting,
    Job,
)
from app.db.session import check_db_integrity, get_db, get_migration_revision
from app.domain.enums import (
    ValidationError,
)

router = APIRouter()

# ---- Health & Settings ----


@router.get("/health")
def health_detail(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    model_name = _get_effective_model(session, settings)
    provider = build_provider(settings)
    ai_health = provider.health(model_override=model_name)
    disk = shutil.disk_usage(settings.resolved_data_dir)
    from app.policy.memory import get_memory_snapshot

    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()
    mem_snap = get_memory_snapshot(
        warn_pct=warn_pct,
        suspend_pct=susp_pct,
        shutdown_pct=shut_pct,
        enforced=settings.memory_safeguards_enabled,
    )
    last_job = session.execute(
        select(Job).where(Job.heartbeat_at.is_not(None)).order_by(Job.heartbeat_at.desc()).limit(1)
    ).scalar_one_or_none()
    return _envelope(
        {
            "api_status": "ok",
            "db_integrity_ok": check_db_integrity(session),
            "db_migration": get_migration_revision(session) or "untracked",
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "memory": {
                **mem_snap.to_dict(),
                "profile": settings.effective_memory_profile_spec(),
            },
            "screenshot_mask_sensitive": settings.screenshot_mask_sensitive,
            "ollama": {
                "provider": ai_health.provider,
                "reachable": ai_health.reachable,
                "model": ai_health.model,
                "model_installed": ai_health.model_installed,
                "model_digest": ai_health.model_digest,
                "installed_models": ai_health.installed_models,
                "message": ai_health.message,
            },
            "worker": {
                "last_heartbeat_at": (
                    last_job.heartbeat_at.isoformat()
                    if last_job and last_job.heartbeat_at
                    else None
                ),
                "inline_mode": settings.inline_jobs,
            },
            "capabilities": settings.capabilities(),
        },
        request,
    )


@router.get("/settings")
def get_preferences(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    batch_row = session.get(AppSetting, "ai_case_batch")
    tz_row = session.get(AppSetting, "app_timezone")
    return _envelope(
        {
            "ollama_url": settings.ollama_url,
            "ollama_model": _get_effective_model(session, settings),
            "ai_provider": settings.ai_provider,
            "ai_context_tokens": settings.ai_context_tokens,
            "ai_timeout_seconds": settings.ai_timeout_seconds,
            "ai_case_batch": (
                int(batch_row.typed_value_json.get("value", settings.ai_case_batch))
                if batch_row
                else settings.ai_case_batch
            ),
            "app_timezone": (
                str(tz_row.typed_value_json.get("value", settings.app_timezone))
                if tz_row
                else settings.app_timezone
            ),
            "memory_profile": settings.effective_memory_profile_spec(),
            "screenshot_mask_sensitive": settings.screenshot_mask_sensitive,
            "screenshot_mask_selectors": settings.effective_screenshot_mask_selectors(),
            "capabilities": settings.capabilities(),
        },
        request,
    )


@router.patch("/settings")
def update_preferences(
    body: SettingsUpdate,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.ollama_model is not None:
        val = body.ollama_model.strip()
        if not val:
            raise ValidationError("Model name cannot be empty.")
        row = session.get(AppSetting, "ollama_model") or AppSetting(key="ollama_model")
        row.typed_value_json = {"value": val}
        session.add(row)
    if body.ai_case_batch is not None:
        row = session.get(AppSetting, "ai_case_batch") or AppSetting(key="ai_case_batch")
        row.typed_value_json = {"value": body.ai_case_batch}
        session.add(row)
    if body.app_timezone is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(body.app_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValidationError(f"Unknown timezone '{body.app_timezone}'.") from exc
        row = session.get(AppSetting, "app_timezone") or AppSetting(key="app_timezone")
        row.typed_value_json = {"value": body.app_timezone}
        session.add(row)
    session.commit()
    return get_preferences(request, session, settings)
