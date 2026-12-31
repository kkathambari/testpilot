"""SRS v2.0 Phase 4, Phase 6 & pilot comparison ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.time_utils import new_id, utc_now

# ---- Phase 4 (SRS v2.0): API Testing Laboratory ----


class ApiCollection(Base):
    __tablename__ = "api_collections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_format: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    imported_warnings_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ApiRequest(Base):
    __tablename__ = "api_requests"
    __table_args__ = (UniqueConstraint("project_id", "display_id", name="uq_api_req_proj_display"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    collection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("api_collections.id", ondelete="SET NULL"), nullable=True
    )
    display_id: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ApiRequestRevision(Base):
    __tablename__ = "api_request_revisions"
    __table_args__ = (UniqueConstraint("request_id", "revision_no", name="uq_api_req_rev_num"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    request_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("api_requests.id", ondelete="CASCADE"), nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    query_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    headers_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    body_json: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    secret_refs_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    assertions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    allow_mutations: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    canonical_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_observation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("observations.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class ApiApproval(Base):
    __tablename__ = "api_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    request_revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("api_request_revisions.id", ondelete="CASCADE"), nullable=False
    )
    environment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("environments.id", ondelete="RESTRICT"), nullable=False
    )
    build_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("builds.id", ondelete="SET NULL"), nullable=True
    )
    plan_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_origin: Mapped[str] = mapped_column(String(500), nullable=False)
    allow_mutations: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    secret_ref_names_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    approver_label: Mapped[str] = mapped_column(String(100), default="tester", nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiRun(Base):
    __tablename__ = "api_runs"
    __table_args__ = (Index("ix_api_runs_proj_state", "project_id", "state"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    collection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("api_collections.id", ondelete="SET NULL"), nullable=True
    )
    environment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("environments.id", ondelete="RESTRICT"), nullable=False
    )
    build_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("builds.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), default="observed", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiRunResult(Base):
    __tablename__ = "api_run_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("api_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    request_revision_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("api_request_revisions.id", ondelete="RESTRICT"), nullable=False
    )
    approval_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("api_approvals.id", ondelete="SET NULL"), nullable=True
    )
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    resolved_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    content_length: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sanitized_headers_json: Mapped[dict[str, str]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    sanitized_body_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    assertion_results_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    outcome: Mapped[str] = mapped_column(String(32), default="observed", nullable=False)
    error_category: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


# ---- Phase 6 (SRS v2.0): Supervised Intelligent Testing Agent ----


class AgentTask(Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "display_id", name="uq_agent_tasks_proj_display"),
        Index("ix_agent_tasks_proj_state", "project_id", "state"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    display_id: Mapped[str] = mapped_column(String(32), nullable=False)
    environment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("environments.id", ondelete="SET NULL"), nullable=True
    )
    build_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("builds.id", ondelete="SET NULL"), nullable=True
    )
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    intent_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="Draft", nullable=False)
    plan_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    plan_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_plan_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unresolved_questions_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    execution_log_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AgentAuditEvent(Base):
    __tablename__ = "agent_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ok", nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


# ---- Pilot Comparison Tracking ----


class PilotComparisonEntry(Base):
    __tablename__ = "pilot_comparison_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module_name: Mapped[str] = mapped_column(String(200), nullable=False)
    manual_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    assisted_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confirmed_defects: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    false_positives: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    defects_missed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
