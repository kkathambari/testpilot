"""Browser/workflow policy enforcement reusing app.policy.scope (SRS v2.0 Section 2.6 & P2-07)."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from app.domain.enums import PolicyDeniedError, ValidationError
from app.domain.time_utils import ensure_utc, utc_now
from app.policy.scope import canonical_json_sha256, validate_environment_policy
from app.runners.contracts import ActionPlan


def extract_origin(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PolicyDeniedError("Target URL must use http or https scheme with a valid host.")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def is_url_in_scope(url: str, *, allowed_origins: list[str], allowed_paths: list[str] | None = None) -> bool:
    """Verify normalized origin and optional path prefix against approved scope."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False
    origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    norm_origins = {o.rstrip("/").lower() for o in allowed_origins if o.strip()}
    if origin not in norm_origins:
        return False
    if allowed_paths:
        path = parsed.path or "/"
        norm_prefixes = [p.strip() for p in allowed_paths if p.strip()]
        if norm_prefixes and not any(path.startswith(prefix) for prefix in norm_prefixes):
            return False
    return True


def sanitize_route(url: str) -> str:
    """Strip query secrets/fragments and keep origin + path for safe observation storage."""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path or '/'}"


def validate_browser_environment(kind: str, base_url: str, allowed_paths: list[str] | None = None) -> str:
    """Ensure environment is authorized non-production http(s) and return normalized origin."""
    validate_environment_policy(kind, base_url, allow_production=False)
    if not base_url.strip():
        raise PolicyDeniedError("Environment base_url is required for browser sessions.")
    origin = extract_origin(base_url)
    if allowed_paths:
        for p in allowed_paths:
            if not p.startswith("/") or ".." in p:
                raise PolicyDeniedError(f"Invalid allowed path prefix: {p}")
    return origin


def compute_plan_hash(plan: ActionPlan, *, scope_origin: str, env_id: str) -> str:
    """Bind approval to canonical plan steps, target origin, environment, and mutation permission."""
    return canonical_json_sha256(
        {
            "env_id": env_id,
            "scope_origin": scope_origin.rstrip("/").lower(),
            "allow_mutations": plan.allow_mutations,
            "plan": plan.model_dump(mode="json"),
        }
    )


def verify_workflow_approval(
    *,
    expected_plan_hash: str,
    approval_plan_hash: str,
    approval_expires_at: datetime,
    approval_consumed_at: datetime | None,
    plan_requires_mutations: bool,
    approval_allows_mutations: bool,
    env_allows_mutations: bool,
) -> None:
    """Fail-closed validation of single-use, unexpired, hash-bound workflow approval."""
    if approval_consumed_at is not None:
        raise PolicyDeniedError(
            "Workflow approval has already been consumed. Create a fresh approval to rerun.",
            code="approval_consumed",
        )
    expires_utc = ensure_utc(approval_expires_at)
    if expires_utc is None or utc_now() > expires_utc:
        raise PolicyDeniedError(
            "Workflow approval has expired. Preview and approve the plan again.",
            code="approval_expired",
        )
    if approval_plan_hash != expected_plan_hash:
        raise PolicyDeniedError(
            "Plan or target scope changed since approval. Re-approve before running.",
            code="approval_hash_mismatch",
        )
    if plan_requires_mutations and not (approval_allows_mutations and env_allows_mutations):
        raise ValidationError(
            "This workflow includes mutating actions (fill/select/check). "
            "Enable mutations on both the environment and approval to execute.",
            code="mutations_not_approved",
        )
