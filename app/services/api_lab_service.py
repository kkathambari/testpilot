"""Phase 4 domain services: API collections, Postman import, approvals, runs, comparison & export.

Works completely offline without Ollama (AI_PROVIDER=disabled).
Every external request requires explicit hash-bound single-use approval and approved non-prod scope.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urljoin

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    ApiApproval,
    ApiCollection,
    ApiRequest,
    ApiRequestRevision,
    ApiRun,
    ApiRunResult,
    Build,
    Environment,
    Finding,
    Observation,
)
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import ConflictError, PolicyDeniedError, ValidationError
from app.domain.time_utils import utc_now
from app.inspections.api_assertions import VALID_OPERATORS, generate_api_input_variants
from app.policy.redaction import redact_for_export
from app.runners.api import ALL_ALLOWED_METHODS, MUTATING_METHODS, execute_api_request
from app.runners.openapi_import import parse_openapi_spec
from app.runners.policy_adapter import (
    extract_origin,
    is_url_in_scope,
    validate_browser_environment,
)
from app.runners.postman_import import (
    MAX_COLLECTION_BYTES,
    ImportedApiDraft,
    parse_postman_collection,
)

_HTTP_EVENT_RE = re.compile(r"(GET|HEAD|POST|PUT|PATCH|DELETE)\s+(\S+)", re.IGNORECASE)


def _safe_csv_cell(val: Any) -> str:
    return redact_for_export(val)


def compute_api_plan_hash(
    rev: ApiRequestRevision,
    *,
    env_id: str,
    scope_origin: str,
    allow_mutations: bool,
) -> str:
    canonical = {
        "env_id": env_id,
        "scope_origin": scope_origin,
        "method": rev.method,
        "path": rev.path,
        "query": rev.query_json,
        "headers": rev.headers_json,
        "body": rev.body_json,
        "secret_refs": sorted(rev.secret_refs_json or []),
        "assertions": rev.assertions_json,
        "allow_mutations": bool(allow_mutations),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_assertions_schema(assertions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean: list[dict[str, Any]] = []
    for item in assertions:
        if not isinstance(item, dict):
            raise ValidationError("Each assertion must be an object.")
        op = str(item.get("operator") or "").strip()
        if op not in VALID_OPERATORS:
            raise ValidationError(f"Unsupported assertion operator '{op}'.")
        clean.append(
            {
                "operator": op,
                "path": str(item.get("path") or "").strip(),
                "expected": item.get("expected"),
            }
        )
    return clean


def _validate_request_spec(
    *,
    method: str,
    path: str,
    assertions: list[dict[str, Any]],
) -> tuple[str, str, list[dict[str, Any]]]:
    norm_method = method.upper().strip()
    if norm_method not in ALL_ALLOWED_METHODS:
        raise ValidationError(f"Unsupported HTTP method '{method}'.")
    norm_path = path.strip()
    if (
        not norm_path.startswith("/")
        or norm_path.startswith("//")
        or "://" in norm_path
        or ".." in norm_path
    ):
        raise ValidationError("API request path must be a relative path starting with '/'.")
    return norm_method, norm_path, _validate_assertions_schema(assertions)


def _create_finding(
    session: Session,
    project_id: str,
    *,
    observation_id: str | None,
    build_id: str | None,
    rule_id: str,
    category: str,
    title: str,
    actual: str,
    expected: str | None,
    expected_source: str | None,
    suspected_severity: str = "Medium",
    confidence_label: str = "asserted",
) -> Finding:
    fp = hashlib.sha256(f"{rule_id}|{title}|{actual[:120]}".encode()).hexdigest()[:20]
    display_id = next_display_id(session, project_id, "finding", "FND")
    fnd = Finding(
        project_id=project_id,
        display_id=display_id,
        observation_id=observation_id,
        build_id=build_id,
        rule_id=rule_id[:64],
        category=category[:48],
        title=title[:255],
        actual=actual,
        expected=expected,
        expected_source=expected_source,
        status="NEW",
        suspected_severity=suspected_severity,
        confidence_label=confidence_label,
        fingerprint=fp,
    )
    session.add(fnd)
    session.flush()
    return fnd


def create_collection(
    session: Session,
    project_id: str,
    *,
    name: str,
    notes: str = "",
) -> ApiCollection:
    get_project_or_404(session, project_id)
    col = ApiCollection(
        project_id=project_id,
        name=name.strip() or "API Collection",
        source_format="manual",
        notes=notes.strip(),
        imported_warnings_json=[],
    )
    session.add(col)
    session.commit()
    session.refresh(col)
    return col


def list_collections(session: Session, project_id: str) -> list[ApiCollection]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(ApiCollection)
            .where(ApiCollection.project_id == project_id)
            .order_by(ApiCollection.created_at.desc())
        )
        .scalars()
        .all()
    )


def _normalize_sync_key(method: str, path: str) -> tuple[str, str]:
    norm_path = path.strip()
    if len(norm_path) > 1:
        norm_path = norm_path.rstrip("/")
    return method.upper().strip(), norm_path or "/"


def _sync_drafts_into_collection(
    session: Session,
    project_id: str,
    *,
    col: ApiCollection,
    drafts: list[ImportedApiDraft],
    warnings: list[str],
    variables_found: list[str],
    source_format: str,
    mode: str,
) -> dict[str, Any]:
    """Insert new requests or idempotently update existing ones while preserving user assertions & headers."""
    existing_by_key: dict[tuple[str, str], tuple[ApiRequest, ApiRequestRevision]] = {}
    if mode == "sync":
        rows = list(
            session.execute(
                select(ApiRequest).where(
                    ApiRequest.project_id == project_id,
                    ApiRequest.collection_id == col.id,
                    ApiRequest.archived_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for existing_req in rows:
            if not existing_req.current_revision_id:
                continue
            existing_rev = session.get(ApiRequestRevision, existing_req.current_revision_id)
            if existing_rev is not None:
                key = _normalize_sync_key(existing_rev.method, existing_rev.path)
                existing_by_key[key] = (existing_req, existing_rev)

    added = 0
    updated = 0
    unchanged = 0
    requests_out: list[dict[str, Any]] = []

    for draft in drafts:
        key = _normalize_sync_key(draft.method, draft.path)
        if mode == "sync" and key in existing_by_key:
            req, old_rev = existing_by_key[key]
            # Preserve tester's custom headers (existing keys always win over imported defaults)
            merged_headers = {**draft.headers, **(old_rev.headers_json or {})}
            merged_secrets = sorted(set(old_rev.secret_refs_json or []) | set(draft.secret_refs))
            preserved_assertions = list(old_rev.assertions_json or [])
            changed = (
                old_rev.query_json != draft.query
                or old_rev.headers_json != merged_headers
                or old_rev.body_json != draft.body
                or sorted(old_rev.secret_refs_json or []) != merged_secrets
                or bool(old_rev.allow_mutations) != bool(draft.allow_mutations)
                or req.name != draft.name
            )
            if not changed:
                unchanged += 1
                requests_out.append(
                    {
                        "id": req.id,
                        "display_id": req.display_id,
                        "name": req.name,
                        "method": old_rev.method,
                        "path": old_rev.path,
                        "sync_action": "unchanged",
                        "secret_refs": old_rev.secret_refs_json,
                        "unresolved_vars": draft.unresolved_vars,
                    }
                )
                continue

            canonical = {
                "method": draft.method,
                "path": draft.path,
                "query": draft.query,
                "headers": merged_headers,
                "body": draft.body,
                "secret_refs": merged_secrets,
                "assertions": preserved_assertions,
            }
            sha = hashlib.sha256(
                json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            new_rev = ApiRequestRevision(
                project_id=project_id,
                request_id=req.id,
                revision_no=old_rev.revision_no + 1,
                method=draft.method,
                path=draft.path,
                query_json=draft.query,
                headers_json=merged_headers,
                body_json=draft.body,
                secret_refs_json=merged_secrets,
                assertions_json=preserved_assertions,
                allow_mutations=bool(draft.allow_mutations),
                canonical_sha256=sha,
                source_observation_id=old_rev.source_observation_id,
            )
            session.add(new_rev)
            session.flush()
            req.name = draft.name
            req.version += 1
            req.current_revision_id = new_rev.id
            updated += 1
            requests_out.append(
                {
                    "id": req.id,
                    "display_id": req.display_id,
                    "name": req.name,
                    "method": new_rev.method,
                    "path": new_rev.path,
                    "sync_action": "updated",
                    "secret_refs": new_rev.secret_refs_json,
                    "unresolved_vars": draft.unresolved_vars,
                }
            )
        else:
            req, rev = _insert_request_and_rev(
                session,
                project_id,
                collection_id=col.id,
                name=draft.name,
                method=draft.method,
                path=draft.path,
                query=draft.query,
                headers=draft.headers,
                body_json=draft.body,
                secret_refs=draft.secret_refs,
                assertions=[],
                allow_mutations=draft.allow_mutations,
                source_observation_id=None,
            )
            added += 1
            requests_out.append(
                {
                    "id": req.id,
                    "display_id": req.display_id,
                    "name": req.name,
                    "method": rev.method,
                    "path": rev.path,
                    "sync_action": "added",
                    "secret_refs": rev.secret_refs_json,
                    "unresolved_vars": draft.unresolved_vars,
                }
            )

    col.imported_warnings_json = warnings
    record_audit_event(
        session,
        project_id=project_id,
        event_type="api_collection_synced" if mode == "sync" else "api_collection_imported",
        object_type="api_collection",
        object_id=col.id,
        details={
            "format": source_format,
            "mode": mode,
            "added": added,
            "updated": updated,
            "unchanged": unchanged,
            "warnings": len(warnings),
        },
    )
    session.commit()
    return {
        "collection_id": col.id,
        "collection_name": col.name,
        "source_format": source_format,
        "mode": mode,
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "requests_imported": requests_out,
        "warnings": warnings,
        "variables_found": variables_found,
        "executed_on_import": False,
    }


def _resolve_target_collection(
    session: Session,
    project_id: str,
    *,
    collection_id: str | None,
    default_name: str,
    source_format: str,
    mode: str,
) -> tuple[ApiCollection, str]:
    if collection_id:
        col = get_scoped_or_404(session, ApiCollection, project_id, collection_id, "API collection")
        return col, "sync"
    col = ApiCollection(
        project_id=project_id,
        name=default_name[:255],
        source_format=source_format,
        notes="Static import. Nothing executed on import.",
        imported_warnings_json=[],
    )
    session.add(col)
    session.flush()
    return col, mode


def import_postman_collection_static(
    session: Session,
    project_id: str,
    *,
    raw_bytes: bytes,
    collection_name_override: str = "",
    collection_id: str | None = None,
    mode: str = "create",
) -> dict[str, Any]:
    """Static Postman v2.1 import/sync into draft requests (zero network, zero scripts)."""
    get_project_or_404(session, project_id)
    try:
        parsed = parse_postman_collection(raw_bytes)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    col, eff_mode = _resolve_target_collection(
        session,
        project_id,
        collection_id=collection_id,
        default_name=(collection_name_override.strip() or parsed.collection_name),
        source_format="postman_v2.1",
        mode=mode,
    )
    return _sync_drafts_into_collection(
        session,
        project_id,
        col=col,
        drafts=parsed.requests,
        warnings=parsed.warnings,
        variables_found=parsed.variables_found,
        source_format="postman_v2.1",
        mode=eff_mode,
    )


def import_openapi_spec_static(
    session: Session,
    project_id: str,
    *,
    raw_bytes: bytes,
    collection_name_override: str = "",
    collection_id: str | None = None,
    mode: str = "create",
) -> dict[str, Any]:
    """Static OpenAPI 3.x / Swagger 2.0 import/sync into draft requests (zero network, zero scripts)."""
    get_project_or_404(session, project_id)
    try:
        parsed = parse_openapi_spec(raw_bytes)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    col, eff_mode = _resolve_target_collection(
        session,
        project_id,
        collection_id=collection_id,
        default_name=(collection_name_override.strip() or parsed.collection_name),
        source_format=parsed.spec_version,
        mode=mode,
    )
    return _sync_drafts_into_collection(
        session,
        project_id,
        col=col,
        drafts=parsed.requests,
        warnings=parsed.warnings,
        variables_found=parsed.variables_found,
        source_format=parsed.spec_version,
        mode=eff_mode,
    )


def fetch_openapi_spec_from_env(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    environment_id: str,
    spec_path_or_url: str,
    collection_name_override: str = "",
    collection_id: str | None = None,
    mode: str = "sync",
) -> dict[str, Any]:
    """Fetch OpenAPI/Swagger JSON from an authorized non-production environment safely."""
    get_project_or_404(session, project_id)
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    allowed_paths = list(env.allowed_paths_json) if env.allowed_paths_json else None

    target_raw = spec_path_or_url.strip()
    if ".." in target_raw or "\\" in target_raw:
        raise PolicyDeniedError(
            "Spec path cannot contain traversal sequences.", code="out_of_scope_url"
        )
    target_url = (
        target_raw
        if "://" in target_raw
        else urljoin(f"{origin.rstrip('/')}/", target_raw.lstrip("/"))
    )
    if not is_url_in_scope(
        target_url,
        allowed_origins=allowed_origins,
        allowed_paths=allowed_paths,
        resolve_dns=(env.kind.strip().lower() != "local"),
    ):
        raise PolicyDeniedError(
            "OpenAPI spec URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )

    timeout_s = min(15.0, float(settings.run_step_timeout_seconds))
    try:
        with httpx.Client(follow_redirects=False, timeout=timeout_s, trust_env=False) as client:
            with client.stream("GET", target_url, headers={"Accept-Encoding": "identity"}) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    raise PolicyDeniedError(
                        f"Blocked redirect (HTTP {resp.status_code}) while fetching OpenAPI spec.",
                        code="out_of_scope_redirect",
                    )
                if resp.status_code != 200:
                    raise ValidationError(f"Failed to fetch OpenAPI spec: HTTP {resp.status_code}.")
                enc = str(resp.headers.get("content-encoding") or "").strip().lower()
                if enc and enc not in {"identity", "none"}:
                    raise ValidationError(
                        f"Unsupported content-encoding '{enc}' rejected for safety."
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_raw():
                    total += len(chunk)
                    if total > MAX_COLLECTION_BYTES:
                        raise ValidationError(
                            f"Remote OpenAPI spec exceeds {MAX_COLLECTION_BYTES // (1024 * 1024)} MB safety limit."
                        )
                    chunks.append(chunk)
                raw_bytes = b"".join(chunks)
    except (PolicyDeniedError, ValidationError):
        raise
    except httpx.HTTPError as exc:
        raise ValidationError(
            f"Network error fetching OpenAPI spec: {type(exc).__name__}."
        ) from exc

    return import_openapi_spec_static(
        session,
        project_id,
        raw_bytes=raw_bytes,
        collection_name_override=collection_name_override,
        collection_id=collection_id,
        mode=mode,
    )


def _insert_request_and_rev(
    session: Session,
    project_id: str,
    *,
    collection_id: str | None,
    name: str,
    method: str,
    path: str,
    query: dict[str, str],
    headers: dict[str, str],
    body_json: Any | None,
    secret_refs: list[str],
    assertions: list[dict[str, Any]],
    allow_mutations: bool,
    source_observation_id: str | None,
) -> tuple[ApiRequest, ApiRequestRevision]:
    display_id = next_display_id(session, project_id, "api_request", "API")
    req = ApiRequest(
        project_id=project_id,
        collection_id=collection_id,
        display_id=display_id,
        name=name.strip() or f"{method} {path}",
        version=1,
    )
    session.add(req)
    session.flush()

    canonical = {
        "method": method,
        "path": path,
        "query": query,
        "headers": headers,
        "body": body_json,
        "secret_refs": sorted(set(secret_refs)),
        "assertions": assertions,
    }
    sha = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    rev = ApiRequestRevision(
        project_id=project_id,
        request_id=req.id,
        revision_no=1,
        method=method,
        path=path,
        query_json=query,
        headers_json=headers,
        body_json=body_json,
        secret_refs_json=sorted(set(secret_refs)),
        assertions_json=assertions,
        allow_mutations=bool(allow_mutations),
        canonical_sha256=sha,
        source_observation_id=source_observation_id,
    )
    session.add(rev)
    session.flush()
    req.current_revision_id = rev.id
    return req, rev


def create_api_request(
    session: Session,
    project_id: str,
    *,
    collection_id: str | None = None,
    name: str,
    method: str,
    path: str,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body_json: Any | None = None,
    secret_refs: list[str] | None = None,
    assertions: list[dict[str, Any]] | None = None,
    allow_mutations: bool = False,
) -> tuple[ApiRequest, ApiRequestRevision]:
    get_project_or_404(session, project_id)
    if collection_id is not None:
        get_scoped_or_404(session, ApiCollection, project_id, collection_id, "API collection")
    norm_method, norm_path, clean_asserts = _validate_request_spec(
        method=method, path=path, assertions=assertions or []
    )
    req, rev = _insert_request_and_rev(
        session,
        project_id,
        collection_id=collection_id,
        name=name,
        method=norm_method,
        path=norm_path,
        query=dict(query or {}),
        headers=dict(headers or {}),
        body_json=body_json,
        secret_refs=list(secret_refs or []),
        assertions=clean_asserts,
        allow_mutations=allow_mutations,
        source_observation_id=None,
    )
    session.commit()
    session.refresh(req)
    session.refresh(rev)
    return req, rev


def revise_api_request(
    session: Session,
    project_id: str,
    request_id: str,
    *,
    expected_version: int,
    name: str | None = None,
    method: str,
    path: str,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body_json: Any | None = None,
    secret_refs: list[str] | None = None,
    assertions: list[dict[str, Any]] | None = None,
    allow_mutations: bool = False,
) -> tuple[ApiRequest, ApiRequestRevision]:
    req = get_scoped_or_404(session, ApiRequest, project_id, request_id, "API request")
    if req.version != expected_version:
        raise ConflictError(
            f"API request version conflict (expected {expected_version}, current {req.version})."
        )
    norm_method, norm_path, clean_asserts = _validate_request_spec(
        method=method, path=path, assertions=assertions or []
    )
    if name is not None:
        req.name = name.strip() or req.name
    max_rev = session.execute(
        select(func.max(ApiRequestRevision.revision_no)).where(
            ApiRequestRevision.request_id == req.id
        )
    ).scalar_one_or_none()
    next_rev_no = int(max_rev or 0) + 1
    clean_query = dict(query or {})
    clean_headers = dict(headers or {})
    clean_secrets = sorted(set(secret_refs or []))
    canonical = {
        "method": norm_method,
        "path": norm_path,
        "query": clean_query,
        "headers": clean_headers,
        "body": body_json,
        "secret_refs": clean_secrets,
        "assertions": clean_asserts,
    }
    sha = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    rev = ApiRequestRevision(
        project_id=project_id,
        request_id=req.id,
        revision_no=next_rev_no,
        method=norm_method,
        path=norm_path,
        query_json=clean_query,
        headers_json=clean_headers,
        body_json=body_json,
        secret_refs_json=clean_secrets,
        assertions_json=clean_asserts,
        allow_mutations=bool(allow_mutations),
        canonical_sha256=sha,
    )
    session.add(rev)
    session.flush()
    req.current_revision_id = rev.id
    req.version += 1
    req.updated_at = utc_now()
    session.commit()
    session.refresh(req)
    session.refresh(rev)
    return req, rev


def list_api_requests(session: Session, project_id: str) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    reqs = list(
        session.execute(
            select(ApiRequest)
            .where(ApiRequest.project_id == project_id, ApiRequest.archived_at.is_(None))
            .order_by(ApiRequest.updated_at.desc())
        )
        .scalars()
        .all()
    )
    out: list[dict[str, Any]] = []
    for req in reqs:
        rev = (
            session.get(ApiRequestRevision, req.current_revision_id)
            if req.current_revision_id
            else None
        )
        out.append(
            {
                "id": req.id,
                "collection_id": req.collection_id,
                "display_id": req.display_id,
                "name": req.name,
                "version": req.version,
                "revision_id": rev.id if rev else None,
                "revision_no": rev.revision_no if rev else None,
                "method": rev.method if rev else "",
                "path": rev.path if rev else "",
                "query": rev.query_json if rev else {},
                "headers": rev.headers_json if rev else {},
                "body": rev.body_json if rev else None,
                "secret_refs": rev.secret_refs_json if rev else [],
                "assertions": rev.assertions_json if rev else [],
                "allow_mutations": rev.allow_mutations if rev else False,
                "source_observation_id": rev.source_observation_id if rev else None,
            }
        )
    return out


def approve_api_request(
    session: Session,
    settings: Settings,
    project_id: str,
    request_id: str,
    *,
    environment_id: str,
    build_id: str | None = None,
    allow_mutations: bool = False,
    approver_label: str = "tester",
) -> ApiApproval:
    req = get_scoped_or_404(session, ApiRequest, project_id, request_id, "API request")
    rev = (
        session.get(ApiRequestRevision, req.current_revision_id)
        if req.current_revision_id
        else None
    )
    if rev is None:
        raise ValidationError("API request has no revision to approve.")
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    if build_id is not None:
        get_scoped_or_404(session, Build, project_id, build_id, "Build")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)

    is_mut = rev.method in MUTATING_METHODS
    if is_mut and not (allow_mutations and env.allow_mutations):
        raise PolicyDeniedError(
            f"Mutating method '{rev.method}' requires allow_mutations=true on both environment and approval.",
            code="mutation_not_permitted",
        )

    plan_hash = compute_api_plan_hash(
        rev, env_id=env.id, scope_origin=origin, allow_mutations=allow_mutations
    )
    approval = ApiApproval(
        project_id=project_id,
        request_revision_id=rev.id,
        environment_id=env.id,
        build_id=build_id,
        plan_hash=plan_hash,
        scope_origin=origin,
        allow_mutations=allow_mutations,
        secret_ref_names_json=list(rev.secret_refs_json or []),
        approver_label=approver_label,
        expires_at=utc_now() + timedelta(minutes=settings.approval_ttl_minutes),
    )
    session.add(approval)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="api_request_approved",
        object_type="api_request",
        object_id=req.id,
        details={
            "approval_id": approval.id,
            "method": rev.method,
            "path": rev.path,
            "origin": origin,
        },
    )
    session.commit()
    session.refresh(approval)
    return approval


def execute_approved_api_request(
    session: Session,
    settings: Settings,
    project_id: str,
    request_id: str,
    *,
    approval_id: str,
    variables: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    req = get_scoped_or_404(session, ApiRequest, project_id, request_id, "API request")
    approval = get_scoped_or_404(session, ApiApproval, project_id, approval_id, "API approval")
    rev = session.get(ApiRequestRevision, approval.request_revision_id)
    if rev is None or rev.request_id != req.id:
        raise PolicyDeniedError("Approval does not match this API request.")
    if approval.consumed_at is not None:
        raise PolicyDeniedError(
            "Single-use approval has already been consumed.", code="approval_consumed"
        )
    now = utc_now()
    exp = approval.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=now.tzinfo)
    if now > exp:
        raise PolicyDeniedError(
            "Approval has expired. Re-approve before sending.", code="approval_expired"
        )

    env = get_scoped_or_404(
        session, Environment, project_id, approval.environment_id, "Environment"
    )
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    expected_hash = compute_api_plan_hash(
        rev, env_id=env.id, scope_origin=origin, allow_mutations=approval.allow_mutations
    )
    if expected_hash != approval.plan_hash:
        raise PolicyDeniedError(
            "Request or environment changed after approval. Re-approve the updated revision.",
            code="approval_hash_mismatch",
        )
    if rev.method in MUTATING_METHODS and not (approval.allow_mutations and env.allow_mutations):
        raise PolicyDeniedError("Mutating request is not permitted.", code="mutation_not_permitted")

    # Atomically consume single-use approval BEFORE calling external target (race-safe!).
    consumed_res: CursorResult[Any] = session.execute(  # type: ignore[assignment]
        update(ApiApproval)
        .where(
            ApiApproval.id == approval.id,
            ApiApproval.project_id == project_id,
            ApiApproval.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now())
    )
    if consumed_res.rowcount != 1:
        session.rollback()
        raise PolicyDeniedError(
            "Single-use approval has already been consumed.", code="approval_consumed"
        )
    run = ApiRun(
        project_id=project_id,
        collection_id=req.collection_id,
        environment_id=env.id,
        build_id=approval.build_id,
        state="running",
        outcome="observed",
        summary="",
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    res = execute_api_request(
        base_origin=origin,
        allowed_origins=allowed_origins,
        allowed_paths=env.allowed_paths_json or None,
        method=rev.method,
        path=rev.path,
        query=rev.query_json,
        headers=rev.headers_json,
        body_json=rev.body_json,
        secret_refs=rev.secret_refs_json,
        assertions=rev.assertions_json,
        variables=variables,
        secrets=secrets,
        allow_mutations=bool(approval.allow_mutations and env.allow_mutations),
        timeout_s=float(settings.run_step_timeout_seconds),
    )

    row = ApiRunResult(
        project_id=project_id,
        run_id=run.id,
        request_revision_id=rev.id,
        approval_id=approval.id,
        method=res.method,
        resolved_path=res.resolved_path,
        status_code=res.status_code,
        elapsed_ms=res.elapsed_ms,
        content_type=res.content_type,
        content_length=res.content_length,
        sanitized_headers_json=res.sanitized_headers,
        sanitized_body_excerpt=res.sanitized_body_excerpt,
        assertion_results_json=res.assertion_results,
        outcome=res.outcome,
        error_category=res.error_category,
        error_message=res.error_message,
    )
    session.add(row)

    obs = Observation(
        project_id=project_id,
        build_id=approval.build_id,
        source="api",
        route=f"{res.method} {res.resolved_path}",
        check_key=req.display_id,
        observed_value_json={
            "status_code": res.status_code,
            "elapsed_ms": res.elapsed_ms,
            "outcome": res.outcome,
            "error_category": res.error_category,
            "assertions_count": len(res.assertion_results),
        },
        viewport="",
    )
    session.add(obs)
    session.flush()

    finding_id: str | None = None
    if res.outcome in {"fail", "blocked"}:
        failed_msgs = [a["message"] for a in res.assertion_results if not a["passed"]]
        summary_msg = res.error_message or "; ".join(failed_msgs)[:300]
        fnd = _create_finding(
            session,
            project_id,
            observation_id=obs.id,
            build_id=approval.build_id,
            rule_id="api.assertion_failed"
            if res.outcome == "fail"
            else f"api.{res.error_category}",
            category="assertion_failure" if res.outcome == "fail" else "runner_or_scope",
            title=f"{req.display_id} ({res.method} {res.resolved_path}): {res.outcome.upper()}",
            actual=summary_msg or f"Status {res.status_code}, {res.elapsed_ms}ms",
            expected="All configured API assertions pass" if res.outcome == "fail" else None,
            expected_source="approved_api_contract" if res.outcome == "fail" else None,
            suspected_severity="High" if res.outcome == "fail" else "Medium",
            confidence_label="asserted" if res.outcome == "fail" else "blocked",
        )
        finding_id = fnd.display_id

    run.state = "completed" if res.outcome != "blocked" else "blocked"
    run.outcome = res.outcome
    run.summary = (
        f"{res.method} {res.resolved_path} -> HTTP {res.status_code} ({res.elapsed_ms} ms) [{res.outcome.upper()}]"
        if res.status_code is not None
        else f"{res.method} {res.resolved_path} -> {res.error_category}: {res.error_message}"
    )
    run.completed_at = utc_now()
    session.commit()

    return {
        "run_id": run.id,
        "request_id": req.id,
        "display_id": req.display_id,
        "revision_no": rev.revision_no,
        "method": res.method,
        "resolved_path": res.resolved_path,
        "status_code": res.status_code,
        "elapsed_ms": res.elapsed_ms,
        "content_type": res.content_type,
        "content_length": res.content_length,
        "sanitized_headers": res.sanitized_headers,
        "sanitized_body_excerpt": res.sanitized_body_excerpt,
        "assertion_results": res.assertion_results,
        "outcome": res.outcome,
        "error_category": res.error_category,
        "error_message": res.error_message,
        "finding_display_id": finding_id,
    }


def create_api_draft_from_observation(
    session: Session,
    project_id: str,
    observation_id: str,
) -> dict[str, Any]:
    """Convert browser-observed network metadata into an UNAPPROVED draft API request (P4-09)."""
    obs = get_scoped_or_404(session, Observation, project_id, observation_id, "Observation")
    events = (obs.observed_value_json or {}).get("events") or []
    net_ev = next((e for e in events if e.get("kind") == "network_error"), None)
    if net_ev is None:
        raise ValidationError("No network_error event found in the selected observation.")

    msg = str(net_ev.get("message") or "")
    route_raw = str(net_ev.get("route") or "/")
    m = _HTTP_EVENT_RE.search(msg)
    method = m.group(1).upper() if m else "GET"
    if method not in ALL_ALLOWED_METHODS:
        method = "GET"

    # Keep relative path only; NEVER retain full origin, auth headers, or body!
    rel_path = route_raw
    if "://" in route_raw:
        from urllib.parse import urlparse

        rel_path = urlparse(route_raw).path or "/"
    rel_path = rel_path.split("?", 1)[0]
    if not rel_path.startswith("/"):
        rel_path = f"/{rel_path}"

    req, rev = _insert_request_and_rev(
        session,
        project_id,
        collection_id=None,
        name=f"Draft from {obs.id[:8]} ({method} {rel_path})",
        method=method,
        path=rel_path,
        query={},
        headers={},
        body_json=None,
        secret_refs=[],
        assertions=[],  # No fabricated assertions — operator reviews & adds!
        allow_mutations=False,
        source_observation_id=obs.id,
    )
    session.commit()
    return {
        "id": req.id,
        "display_id": req.display_id,
        "name": req.name,
        "method": rev.method,
        "path": rev.path,
        "source_observation_id": obs.id,
        "observed_status_code": net_ev.get("status_code"),
        "approved": False,
        "auto_replayed": False,
    }


def list_api_runs(session: Session, project_id: str) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    runs = list(
        session.execute(
            select(ApiRun)
            .where(ApiRun.project_id == project_id)
            .order_by(ApiRun.created_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    out: list[dict[str, Any]] = []
    for run in runs:
        results = list(
            session.execute(
                select(ApiRunResult)
                .where(ApiRunResult.run_id == run.id)
                .order_by(ApiRunResult.created_at.asc())
            )
            .scalars()
            .all()
        )
        out.append(
            {
                "id": run.id,
                "collection_id": run.collection_id,
                "environment_id": run.environment_id,
                "build_id": run.build_id,
                "state": run.state,
                "outcome": run.outcome,
                "summary": run.summary,
                "created_at": run.created_at.isoformat(),
                "results": [
                    {
                        "id": r.id,
                        "request_revision_id": r.request_revision_id,
                        "method": r.method,
                        "resolved_path": r.resolved_path,
                        "status_code": r.status_code,
                        "elapsed_ms": r.elapsed_ms,
                        "outcome": r.outcome,
                        "error_category": r.error_category,
                        "assertions": r.assertion_results_json,
                        "sanitized_headers": r.sanitized_headers_json,
                        "sanitized_body_excerpt": r.sanitized_body_excerpt,
                    }
                    for r in results
                ],
            }
        )
    return out


def compare_api_runs(
    session: Session,
    project_id: str,
    *,
    baseline_run_id: str,
    current_run_id: str,
) -> dict[str, Any]:
    """Compare two API run outcomes by method+path (P4-10)."""
    base_run = get_scoped_or_404(session, ApiRun, project_id, baseline_run_id, "Baseline API run")
    curr_run = get_scoped_or_404(session, ApiRun, project_id, current_run_id, "Current API run")

    base_res = {
        f"{r.method} {r.resolved_path}": r
        for r in session.execute(select(ApiRunResult).where(ApiRunResult.run_id == base_run.id))
        .scalars()
        .all()
    }
    curr_res = {
        f"{r.method} {r.resolved_path}": r
        for r in session.execute(select(ApiRunResult).where(ApiRunResult.run_id == curr_run.id))
        .scalars()
        .all()
    }

    diffs: list[dict[str, Any]] = []
    for key in sorted(set(base_res) | set(curr_res)):
        b = base_res.get(key)
        c = curr_res.get(key)
        b_out = b.outcome if b else "missing"
        c_out = c.outcome if c else "missing"
        diffs.append(
            {
                "endpoint": key,
                "baseline_outcome": b_out,
                "baseline_status": b.status_code if b else None,
                "current_outcome": c_out,
                "current_status": c.status_code if c else None,
                "changed": b_out != c_out
                or (b.status_code if b else None) != (c.status_code if c else None),
            }
        )
    return {
        "baseline_run_id": base_run.id,
        "current_run_id": curr_run.id,
        "diffs": diffs,
    }


def export_api_run_csv(session: Session, project_id: str, run_id: str) -> bytes:
    """Export redacted API run summary as UTF-8 BOM CSV with formula-injection protection."""
    run = get_scoped_or_404(session, ApiRun, project_id, run_id, "API run")
    results = list(
        session.execute(
            select(ApiRunResult)
            .where(ApiRunResult.run_id == run.id)
            .order_by(ApiRunResult.created_at.asc())
        )
        .scalars()
        .all()
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "run_id",
            "method",
            "path",
            "status_code",
            "elapsed_ms",
            "outcome",
            "error_category",
            "assertions_failed",
        ]
    )
    for r in results:
        failed = sum(1 for a in (r.assertion_results_json or []) if not a.get("passed"))
        writer.writerow(
            [
                _safe_csv_cell(run.id),
                _safe_csv_cell(r.method),
                _safe_csv_cell(r.resolved_path),
                _safe_csv_cell(r.status_code if r.status_code is not None else ""),
                _safe_csv_cell(r.elapsed_ms),
                _safe_csv_cell(r.outcome),
                _safe_csv_cell(r.error_category),
                _safe_csv_cell(failed),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def preview_api_variants(
    session: Session,
    project_id: str,
    *,
    base_body: dict[str, Any],
    field_contracts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    return generate_api_input_variants(base_body, field_contracts)
