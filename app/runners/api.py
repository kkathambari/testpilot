"""Safe bounded HTTPX API runner with streaming byte cap, SSRF & secret guards (Phase 1.2/1.4/1.6)."""

from __future__ import annotations

import json
import re
import time
import zlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urljoin

import httpx

from app.inspections.api_assertions import evaluate_assertions
from app.policy.redaction import redact_headers, redact_text, redact_url_query
from app.policy.ssrf import has_path_traversal
from app.runners.policy_adapter import extract_origin, is_url_in_scope

READ_ONLY_METHODS = frozenset({"GET", "HEAD"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
ALL_ALLOWED_METHODS = READ_ONLY_METHODS | MUTATING_METHODS
MAX_RESPONSE_BYTES = 256 * 1024  # 256 KB streaming read cap
MAX_REQUEST_BODY_BYTES = 1024 * 1024  # 1 MB request body cap
MAX_HEADER_COUNT = 50
MAX_EXCERPT_CHARS = 2000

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
    outcome: str  # "pass" | "fail" | "blocked" | "error" | "observed"
    error_category: str
    error_message: str


def _validate_relative_path(path: str) -> str:
    p = path.strip()
    if not p.startswith("/") or p.startswith("//"):
        raise ValueError("API request path must be a relative path starting with a single '/'.")
    if "\r" in p or "\n" in p or "://" in p or "\\" in p or has_path_traversal(p):
        raise ValueError(
            "API request path contains disallowed traversal, scheme, or control characters."
        )
    return p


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
    max_response_bytes: int = MAX_RESPONSE_BYTES,
) -> ApiExecutionResult:
    """Execute one approved bounded HTTP request with streaming size cap & zero auto-retry."""
    norm_method = method.upper().strip()
    if norm_method not in ALL_ALLOWED_METHODS:
        return ApiExecutionResult(
            norm_method,
            path,
            None,
            0,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "method_denied",
            f"HTTP method '{norm_method}' is not allowlisted.",
        )
    if norm_method in MUTATING_METHODS and not allow_mutations:
        return ApiExecutionResult(
            norm_method,
            path,
            None,
            0,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "mutation_denied",
            f"Mutating method '{norm_method}' requires explicit mutation approval.",
        )

    sec_map = dict(secrets or {})
    secret_values = [v for v in sec_map.values() if v]
    for ref in secret_refs or []:
        if not sec_map.get(ref):
            return ApiExecutionResult(
                norm_method,
                path,
                None,
                0,
                "",
                0,
                {},
                "",
                [],
                "blocked",
                "missing_secret",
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
            norm_method,
            redact_url_query(path),
            None,
            0,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "invalid_request",
            redact_text(str(exc), secret_values=secret_values),
        )

    if len(resolved_headers) > MAX_HEADER_COUNT:
        return ApiExecutionResult(
            norm_method,
            rel_path,
            None,
            0,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "resource_limit",
            f"Request header count exceeds cap of {MAX_HEADER_COUNT}.",
        )

    encoded_body: bytes | None = None
    if body_json is not None and norm_method in MUTATING_METHODS:
        encoded_body = json.dumps(body_json).encode("utf-8")
        if len(encoded_body) > MAX_REQUEST_BODY_BYTES:
            return ApiExecutionResult(
                norm_method,
                rel_path,
                None,
                0,
                "",
                0,
                {},
                "",
                [],
                "blocked",
                "payload_too_large",
                f"Request body exceeds {MAX_REQUEST_BODY_BYTES} byte safety cap.",
            )
        resolved_headers.setdefault("Content-Type", "application/json")

    # Inject Bearer or Basic auth from approved secret_refs ONLY at execution time
    for ref in secret_refs or []:
        low_ref = ref.lower()
        if (
            low_ref in {"auth_bearer", "bearer_token", "header_authorization"}
            and "Authorization" not in resolved_headers
        ):
            tok = sec_map[ref]
            resolved_headers["Authorization"] = (
                tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
            )
        elif low_ref in {"auth_basic", "basic_auth"} and "Authorization" not in resolved_headers:
            tok = sec_map[ref]
            resolved_headers["Authorization"] = (
                tok if tok.lower().startswith("basic ") else f"Basic {tok}"
            )

    full_url = f"{base_origin.rstrip('/')}{rel_path}"
    if resolved_query:
        full_url = f"{full_url}?{urlencode(resolved_query)}"

    resolved_headers.setdefault("Accept-Encoding", "identity")
    # Confirm final URL origin/path/SSRF safety BEFORE opening socket
    try:
        origin_match = extract_origin(full_url) == extract_origin(base_origin)
    except Exception:
        origin_match = False
    if not origin_match or not is_url_in_scope(
        full_url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
    ):
        return ApiExecutionResult(
            norm_method,
            rel_path,
            None,
            0,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "out_of_scope_url",
            "Resolved URL is outside the approved environment scope or failed URL safety checks.",
        )

    byte_cap = max(1024, int(max_response_bytes))
    raw_cap = byte_cap  # Reject oversized raw compressed streams too (decompression-bomb guard)
    t0 = time.monotonic()
    resp_status = 0
    resp_headers: httpx.Headers = httpx.Headers()
    chunks: list[bytes] = []
    bytes_read = 0
    raw_bytes_read = 0
    truncated = False
    declared_len: int | None = None
    decompression_error = ""

    try:
        with httpx.Client(
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(timeout_s),
        ) as client:
            with client.stream(
                norm_method,
                full_url,
                headers=resolved_headers,
                content=encoded_body,
            ) as resp:
                resp_status = int(resp.status_code)
                resp_headers = resp.headers
                cl_hdr = resp.headers.get("content-length")
                if cl_hdr and cl_hdr.isdigit():
                    declared_len = int(cl_hdr)

                # Check redirects immediately before reading body
                if 300 <= resp_status < 400 and "location" in resp_headers:
                    elapsed_ms = int((time.monotonic() - t0) * 1000)
                    loc = resp_headers["location"]
                    target = urljoin(full_url, loc)
                    if not is_url_in_scope(
                        target, allowed_origins=allowed_origins, allowed_paths=allowed_paths
                    ):
                        return ApiExecutionResult(
                            norm_method,
                            rel_path,
                            resp_status,
                            elapsed_ms,
                            str(resp_headers.get("content-type") or "")[:120],
                            declared_len or 0,
                            redact_headers(resp_headers, secret_values=secret_values),
                            "",
                            [],
                            "blocked",
                            "out_of_scope_redirect",
                            f"Blocked redirect ({resp_status}) to out-of-scope destination.",
                        )

                # Stream raw bytes with bounded decompression (defends against gzip/deflate bombs!)
                enc = str(resp_headers.get("content-encoding") or "").strip().lower()
                decomp: zlib._Decompress | None = None
                if enc == "gzip":
                    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                elif enc == "deflate":
                    decomp = zlib.decompressobj(zlib.MAX_WBITS)
                elif enc and enc not in {"identity", "none"}:
                    decompression_error = (
                        f"Unsupported content-encoding '{enc}' rejected for safety."
                    )

                if not decompression_error:
                    for raw_chunk in resp.iter_raw():
                        if not raw_chunk:
                            continue
                        raw_bytes_read += len(raw_chunk)
                        if raw_bytes_read > raw_cap:
                            truncated = True
                            break
                        if decomp is not None:
                            remaining = byte_cap - bytes_read
                            try:
                                out_chunk = decomp.decompress(raw_chunk, remaining + 1)
                            except zlib.error:
                                decompression_error = (
                                    "Corrupt or invalid compressed response stream."
                                )
                                break
                            if len(out_chunk) > remaining or decomp.unconsumed_tail:
                                chunks.append(out_chunk[:remaining])
                                bytes_read += min(len(out_chunk), remaining)
                                truncated = True
                                break
                            chunks.append(out_chunk)
                            bytes_read += len(out_chunk)
                        else:
                            remaining = byte_cap - bytes_read
                            if len(raw_chunk) > remaining:
                                chunks.append(raw_chunk[:remaining])
                                bytes_read += remaining
                                truncated = True
                                break
                            chunks.append(raw_chunk)
                            bytes_read += len(raw_chunk)
    except httpx.TimeoutException:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return ApiExecutionResult(
            norm_method,
            rel_path,
            None,
            elapsed_ms,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "timeout",
            f"Request timed out after {timeout_s}s.",
        )
    except httpx.HTTPError as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return ApiExecutionResult(
            norm_method,
            rel_path,
            None,
            elapsed_ms,
            "",
            0,
            {},
            "",
            [],
            "blocked",
            "network_error",
            redact_text(f"Network error: {type(exc).__name__}", secret_values=secret_values),
        )

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    raw_bytes = b"".join(chunks)
    san_headers = redact_headers(resp_headers, secret_values=secret_values)
    reported_len = (
        declared_len if (truncated and declared_len and declared_len > bytes_read) else bytes_read
    )

    if decompression_error:
        return ApiExecutionResult(
            method=norm_method,
            resolved_path=rel_path,
            status_code=resp_status,
            elapsed_ms=elapsed_ms,
            content_type=str(resp_headers.get("content-type") or "")[:120],
            content_length=reported_len,
            sanitized_headers=san_headers,
            sanitized_body_excerpt="",
            assertion_results=[],
            outcome="blocked",
            error_category="decompression_guard",
            error_message=decompression_error,
        )

    if truncated and (not assertions):
        return ApiExecutionResult(
            method=norm_method,
            resolved_path=rel_path,
            status_code=resp_status,
            elapsed_ms=elapsed_ms,
            content_type=str(resp_headers.get("content-type") or "")[:120],
            content_length=reported_len,
            sanitized_headers=san_headers,
            sanitized_body_excerpt=redact_text(
                raw_bytes.decode("utf-8", errors="replace")[:MAX_EXCERPT_CHARS],
                secret_values=secret_values,
            )
            + "...[truncated_stream_limit]",
            assertion_results=[],
            outcome="blocked",
            error_category="response_too_large",
            error_message=f"Response stream aborted after {byte_cap} byte limit.",
        )

    text_body = raw_bytes.decode("utf-8", errors="replace")
    redacted_body = redact_text(text_body, secret_values=secret_values)
    excerpt = redacted_body[:MAX_EXCERPT_CHARS] + (
        "...[truncated_stream_limit]"
        if truncated
        else ("...[truncated]" if len(redacted_body) > MAX_EXCERPT_CHARS else "")
    )

    parsed_json: Any = None
    json_ok = False
    if text_body.strip() and not truncated:
        try:
            parsed_json = json.loads(text_body)
            json_ok = True
        except json.JSONDecodeError:
            json_ok = False

    assertion_results, outcome = evaluate_assertions(
        list(assertions or []),
        status_code=resp_status,
        headers=dict(resp_headers.items()),
        json_body=parsed_json,
        json_parse_ok=json_ok,
        elapsed_ms=elapsed_ms,
    )

    return ApiExecutionResult(
        method=norm_method,
        resolved_path=rel_path,
        status_code=resp_status,
        elapsed_ms=elapsed_ms,
        content_type=str(resp_headers.get("content-type") or "")[:120],
        content_length=reported_len,
        sanitized_headers=san_headers,
        sanitized_body_excerpt=excerpt,
        assertion_results=assertion_results,
        outcome=outcome,
        error_category="" if outcome != "fail" else "assertion",
        error_message="",
    )
