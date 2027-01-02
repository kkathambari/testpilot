"""Browser/workflow policy enforcement reusing app.policy.scope (SRS v2.0 Section 2.6 & P2-07)."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from app.domain.enums import PolicyDeniedError, ValidationError
from app.domain.time_utils import ensure_utc, utc_now
from app.policy.scope import canonical_json_sha256, validate_environment_policy
from app.policy.ssrf import parse_ip_literal, validate_url_safety
from app.runners.contracts import ActionPlan


def extract_origin(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PolicyDeniedError("Target URL must use http or https scheme with a valid host.")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _origin_allows_local_or_private(norm_origins: set[str], host: str) -> tuple[bool, bool]:
    """Allow loopback/private ONLY if the operator explicitly allowlisted that exact origin host."""
    allow_loopback = False
    allow_private = False
    target_ip = parse_ip_literal(host)
    for orig in norm_origins:
        op = urlparse(orig)
        oh = (op.hostname or "").strip().lower().strip("[]")
        if not oh:
            continue
        if oh == host:
            if oh == "localhost" or oh.endswith(".localhost"):
                allow_loopback = True
            else:
                oip = parse_ip_literal(oh)
                if oip is not None:
                    if oip.is_loopback:
                        allow_loopback = True
                    elif oip.is_private:
                        allow_private = True
        elif target_ip is not None and target_ip.is_loopback and oh == "localhost":
            allow_loopback = False  # Require exact hostname match
    return allow_loopback, allow_private


def is_url_in_scope(
    url: str,
    *,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    resolve_dns: bool = False,
) -> bool:
    """Verify URL passes SSRF safety, normalized origin, and optional path prefix allowlist."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().strip("[]")
    norm_origins = {o.rstrip("/").lower() for o in allowed_origins if o.strip()}
    allow_loopback, allow_private = _origin_allows_local_or_private(norm_origins, host)

    safety = validate_url_safety(
        url,
        allow_loopback=allow_loopback,
        allow_private=allow_private,
        resolve_dns=resolve_dns,
        check_traversal=True,
    )
    if not safety.safe:
        return False
    if safety.normalized_origin not in norm_origins:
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
    host = (parsed.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    return f"{parsed.scheme.lower()}://{host}{port}{parsed.path or '/'}"


def validate_browser_environment(
    kind: str, base_url: str, allowed_paths: list[str] | None = None
) -> str:
    """Ensure environment is authorized non-production http(s), SSRF-safe, and return origin."""
    validate_environment_policy(kind, base_url, allow_production=False)
    if not base_url.strip():
        raise PolicyDeniedError("Environment base_url is required for browser sessions.")
    norm_kind = (kind or "").strip().lower()
    allow_local = norm_kind == "local"
    allow_priv = norm_kind in {"local", "dev", "qa", "staging"}
    safety = validate_url_safety(
        base_url,
        allow_loopback=allow_local,
        allow_private=allow_priv,
        resolve_dns=False,
        check_traversal=True,
    )
    if not safety.safe:
        raise PolicyDeniedError(
            f"Environment base_url rejected by URL safety policy: {safety.reason}",
            code=safety.code or "invalid_url",
        )
    if allowed_paths:
        for p in allowed_paths:
            if not p.startswith("/") or ".." in p or "\\" in p:
                raise PolicyDeniedError(f"Invalid allowed path prefix: {p}")
    return safety.normalized_origin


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
