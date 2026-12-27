"""Safe bounded HTTPX API runner with strict scope, redirect & secret guards (SRS v2.0 P4-01..P4-04)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urljoin

import httpx

from app.inspections.api_assertions import evaluate_assertions
from app.runners.policy_adapter import extract_origin, is_url_in_scope

READ_ONLY_METHODS = frozenset({"GET", "HEAD"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
ALL_ALLOWED_METHODS = READ_ONLY_METHODS | MUTATING_METHODS
MAX_RESPONSE_BYTES = 256 * 1024  # 256 KB body read cap
MAX_EXCERPT_CHARS = 2000

_SENSITIVE_HEADER_KEYS = frozenset(
    {"authorization", "cookie", "set-cookie", "x-api-key", "proxy-authorization", "x-auth-token"}
)
_VAR_RE = re.compile(r"\{\{([A-Za-z0-9_.-]+)\}\}")


@dataclass(frozen=True)
class ApiExecutionResult:
    method: str
    resolved_path: str
    status_code: int | None
    elapsed_ms: int
    content_type: str
    content_length: int
    sanitized_headers: dict[str, str]
    sanitized_body_excerpt: str
    assertion_results: list[dict[str, Any]]
    outcome: str  # "pass" | "fail" | "blocked" | "observed"
    error_category: str
    error_message: str


def _validate_relative_path(path: str) -> str:
    p = path.strip()
    if not p.startswith("/") or p.startswith("//"):
        raise ValueError("API request path must be a relative path starting with a single '/'.")
    if "\r" in p or "\n" in p or "://" in p or ".." in p:
        raise ValueError("API request path contains disallowed traversal, scheme, or control characters.")
    return p


def _redact_text(text: str, secret_values: list[str]) -> str:
    out = text
    for val in secret_values:
        if val and len(val) >= 4:
            out = out.replace(val, "[REDACTED_SECRET]")
    return out


def _sanitize_headers(headers: httpx.Headers, secret_values: list[str]) -> dict[str, str]:
    clean: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in _SENSITIVE_HEADER_KEYS:
            clean[k] = "[REDACTED]"
        else:
            clean[k] = _redact_text(str(v)[:200], secret_values)
    return clean


def _resolve_template(text: str, variables: dict[str, str]) -> str:
    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise ValueError(f"Unresolved variable placeholder '{{{{{name}}}}}'.")
        return str(variables[name])

    return _VAR_RE.sub(_sub, text)


def execute_api_request(
    *,
    base_origin: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None,
    method: str,
    path: str,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body_json: Any | None = None,
    secret_refs: list[str] | None = None,
    assertions: list[dict[str, Any]] | None = None,
    variables: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
    allow_mutations: bool = False,
    timeout_s: float = 15.0,
) -> ApiExecutionResult:
    """Execute one approved bounded HTTP request with zero auto-retry or unsafe redirect."""
    norm_method = method.upper().strip()
    if norm_method not in ALL_ALLOWED_METHODS:
        return ApiExecutionResult(
            norm_method, path, None, 0, "", 0, {}, "", [], "blocked", "method_denied",
            f"HTTP method '{norm_method}' is not allowlisted.",
        )
    if norm_method in MUTATING_METHODS and not allow_mutations:
        return ApiExecutionResult(
            norm_method, path, None, 0, "", 0, {}, "", [], "blocked", "mutation_denied",
            f"Mutating method '{norm_method}' requires explicit mutation approval.",
        )

    sec_map = dict(secrets or {})
    secret_values = [v for v in sec_map.values() if v]
    for ref in secret_refs or []:
        if not sec_map.get(ref):
            return ApiExecutionResult(
                norm_method, path, None, 0, "", 0, {}, "", [], "blocked", "missing_secret",
                f"Required secret reference '{ref}' was not supplied. Request blocked before network call.",
            )

    vars_map = dict(variables or {})
    try:
        rel_path = _validate_relative_path(_resolve_template(path, vars_map))
        resolved_query = {
            str(k): _resolve_template(str(v), vars_map) for k, v in (query or {}).items()
        }
        resolved_headers = {
            str(k): _resolve_template(str(v), vars_map) for k, v in (headers or {}).items()
        }
    except ValueError as exc:
        return ApiExecutionResult(
            norm_method, path, None, 0, "", 0, {}, "", [], "blocked", "invalid_request", str(exc)
        )

    # Inject Bearer or Basic auth from approved secret_refs ONLY at execution time
    for ref in secret_refs or []:
        low_ref = ref.lower()
        if low_ref in {"auth_bearer", "bearer_token", "header_authorization"} and "Authorization" not in resolved_headers:
            tok = sec_map[ref]
            resolved_headers["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
        elif low_ref in {"auth_basic", "basic_auth"} and "Authorization" not in resolved_headers:
            tok = sec_map[ref]
            resolved_headers["Authorization"] = tok if tok.lower().startswith("basic ") else f"Basic {tok}"

    full_url = f"{base_origin.rstrip('/')}{rel_path}"
    if resolved_query:
        full_url = f"{full_url}?{urlencode(resolved_query)}"

    # Confirm final URL origin/path matches allowlist BEFORE opening socket
    if extract_origin(full_url) != extract_origin(base_origin) or not is_url_in_scope(
        full_url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
    ):
        return ApiExecutionResult(
            norm_method, rel_path, None, 0, "", 0, {}, "", [], "blocked", "out_of_scope_url",
            "Resolved URL is outside the approved environment scope.",
        )

    t0 = time.monotonic()
    try:
        with httpx.Client(
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(timeout_s),
        ) as client:
            resp = client.request(
                norm_method,
                full_url,
                headers=resolved_headers,
                json=body_json if (body_json is not None and norm_method in MUTATING_METHODS) else None,
            )
    except httpx.TimeoutException:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return ApiExecutionResult(
            norm_method, rel_path, None, elapsed_ms, "", 0, {}, "", [], "blocked", "timeout",
            f"Request timed out after {timeout_s}s.",
        )
    except httpx.HTTPError as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return ApiExecutionResult(
            norm_method, rel_path, None, elapsed_ms, "", 0, {}, "", [], "blocked", "network_error",
            _redact_text(f"Network error: {type(exc).__name__}", secret_values),
        )

    elapsed_ms = int((time.monotonic() - t0) * 1000)

    # Check redirects explicitly — NEVER follow out-of-scope redirect!
    if 300 <= resp.status_code < 400 and "location" in resp.headers:
        loc = resp.headers["location"]
        target = urljoin(full_url, loc)
        if not is_url_in_scope(target, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
            return ApiExecutionResult(
                norm_method,
                rel_path,
                resp.status_code,
                elapsed_ms,
                resp.headers.get("content-type", ""),
                len(resp.content),
                _sanitize_headers(resp.headers, secret_values),
                "",
                [],
                "blocked",
                "out_of_scope_redirect",
                f"Blocked redirect ({resp.status_code}) to out-of-scope destination.",
            )

    raw_bytes = resp.content[:MAX_RESPONSE_BYTES]
    truncated = len(resp.content) > MAX_RESPONSE_BYTES
    text_body = raw_bytes.decode("utf-8", errors="replace")
    redacted_body = _redact_text(text_body, secret_values)
    excerpt = redacted_body[:MAX_EXCERPT_CHARS] + ("...[truncated]" if (truncated or len(redacted_body) > MAX_EXCERPT_CHARS) else "")

    parsed_json: Any = None
    json_ok = False
    if text_body.strip():
        try:
            parsed_json = json.loads(text_body)
            json_ok = True
        except json.JSONDecodeError:
            json_ok = False

    san_headers = _sanitize_headers(resp.headers, secret_values)
    assertion_results, outcome = evaluate_assertions(
        list(assertions or []),
        status_code=resp.status_code,
        headers=dict(resp.headers.items()),
        json_body=parsed_json,
        json_parse_ok=json_ok,
        elapsed_ms=elapsed_ms,
    )

    return ApiExecutionResult(
        method=norm_method,
        resolved_path=rel_path,
        status_code=resp.status_code,
        elapsed_ms=elapsed_ms,
        content_type=str(resp.headers.get("content-type") or "")[:120],
        content_length=len(resp.content),
        sanitized_headers=san_headers,
        sanitized_body_excerpt=excerpt,
        assertion_results=assertion_results,
        outcome=outcome,
        error_category="" if outcome != "fail" else "assertion",
        error_message="",
    )
