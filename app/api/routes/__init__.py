"""FastAPI core router package combining domain sub-routers (preserving /api/v1 contract)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.auth import require_token
from app.api.routes import ai_jobs, projects, qa, system

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])
router.include_router(system.router)
router.include_router(projects.router)
router.include_router(qa.router)
router.include_router(ai_jobs.router)

__all__ = ["router"]
