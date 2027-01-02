"""Safe static OpenAPI 3.x / Swagger 2.0 JSON importer (v1.1.0).

Zero code/script execution, zero external $ref fetches, zero live credential import.
Generates body templates from schema examples/defaults without inventing validation limits.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.runners.postman_import import (
    _ALLOWED_METHODS,
    _SENSITIVE_HEADERS,
    MAX_COLLECTION_BYTES,
    MAX_IMPORTED_REQUESTS,
    ImportedApiDraft,
)

_PATH_PARAM_RE = re.compile(r"\{([A-Za-z0-9_.-]+)\}")
_MAX_SCHEMA_DEPTH = 5


@dataclass(frozen=True)
class OpenApiImportResult:
    collection_name: str
    spec_version: str
    requests: list[ImportedApiDraft]
    warnings: list[str]
    variables_found: list[str]


def _resolve_local_ref(
    root: dict[str, Any],
    ref: str,
    warnings: list[str],
    ctx: str,
) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        warnings.append(f"[{ctx}] External/unsupported $ref '{ref}' skipped (not fetched).")
        return None
    cur: Any = root
    for part in ref[2:].split("/"):
        unesc = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(cur, dict) or unesc not in cur:
            warnings.append(f"[{ctx}] Unresolved local $ref '{ref}'.")
            return None
        cur = cur[unesc]
    return cur if isinstance(cur, dict) else None


def _build_body_template(
    root: dict[str, Any],
    schema: Any,
    warnings: list[str],
    ctx: str,
    *,
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
) -> Any | None:
    """Build a minimal JSON template from schema examples/defaults without inventing bounds."""
    if not isinstance(schema, dict) or depth > _MAX_SCHEMA_DEPTH:
        return None

    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in seen_refs:
            return None
        resolved = _resolve_local_ref(root, ref, warnings, ctx)
        if resolved is None:
            return None
        return _build_body_template(
            root, resolved, warnings, ctx, depth=depth + 1, seen_refs=seen_refs | {ref}
        )

    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]

    for combiner in ("allOf", "oneOf", "anyOf"):
        items = schema.get(combiner)
        if isinstance(items, list) and items:
            return _build_body_template(
                root, items[0], warnings, ctx, depth=depth + 1, seen_refs=seen_refs
            )

    stype = schema.get("type")
    props = schema.get("properties")
    if stype == "object" or isinstance(props, dict):
        if not isinstance(props, dict):
            return {}
        out: dict[str, Any] = {}
        for key, prop_schema in props.items():
            out[str(key)] = _build_body_template(
                root, prop_schema, warnings, ctx, depth=depth + 1, seen_refs=seen_refs
            )
        return out
    if stype == "array":
        item_schema = schema.get("items")
        elem = _build_body_template(
            root, item_schema, warnings, ctx, depth=depth + 1, seen_refs=seen_refs
        )
        return [elem] if elem is not None else []
    if stype == "string":
        fmt = str(schema.get("format") or "")
        if fmt == "email":
            return "user@example.com"
        if fmt == "date":
            return "2026-01-01"
        if fmt == "date-time":
            return "2026-01-01T00:00:00Z"
        return ""
    if stype == "integer":
        return 0
    if stype == "number":
        return 0.0
    if stype == "boolean":
        return False
    return None


def _normalize_openapi_path(raw_path: str, warnings: list[str]) -> str | None:
    cleaned = raw_path.strip()
    if not cleaned:
        warnings.append("Skipped empty OpenAPI path key.")
        return None
    if "://" in cleaned or cleaned.startswith("//") or ".." in cleaned or "\\" in cleaned:
        warnings.append(f"Skipped unsafe OpenAPI path '{cleaned}' (traversal or absolute URL).")
        return None
    norm = cleaned if cleaned.startswith("/") else f"/{cleaned}"
    return norm[:1000]


def _extract_security_refs(
    root: dict[str, Any],
    op: dict[str, Any],
    is_swagger2: bool,
    warnings: list[str],
    ctx: str,
) -> tuple[list[str], list[str]]:
    """Map OpenAPI security schemes to runtime-only secret_ref names & placeholders."""
    sec_reqs = op.get("security")
    if sec_reqs is None:
        sec_reqs = root.get("security")
    if not isinstance(sec_reqs, list) or not sec_reqs:
        return [], []

    if is_swagger2:
        schemes = root.get("securityDefinitions")
    else:
        comps = root.get("components")
        schemes = comps.get("securitySchemes") if isinstance(comps, dict) else None
    if not isinstance(schemes, dict):
        return [], []

    secret_refs: set[str] = set()
    placeholders: set[str] = set()
    for req_obj in sec_reqs:
        if not isinstance(req_obj, dict):
            continue
        for scheme_name in req_obj:
            sch = schemes.get(scheme_name)
            if not isinstance(sch, dict):
                warnings.append(f"[{ctx}] Unknown security scheme '{scheme_name}' skipped.")
                continue
            stype = str(sch.get("type") or "").lower()
            if stype == "http" and str(sch.get("scheme") or "").lower() == "bearer":
                secret_refs.add("auth_bearer")
                placeholders.add("bearer_token")
            elif stype == "apikey":
                secret_refs.add("auth_api_key")
                placeholders.add("api_key")
            elif stype == "basic" or (
                stype == "http" and str(sch.get("scheme") or "").lower() == "basic"
            ):
                secret_refs.add("auth_basic")
                placeholders.add("basic_auth")
            elif stype in {"oauth2", "openidconnect"}:
                secret_refs.add("auth_bearer")
                placeholders.add("bearer_token")
                warnings.append(
                    f"[{ctx}] Security scheme '{scheme_name}' ({stype}) mapped to runtime-only secret_ref 'auth_bearer'."
                )
            else:
                warnings.append(
                    f"[{ctx}] Unsupported security scheme '{scheme_name}' ({stype}) skipped."
                )
    return sorted(secret_refs), sorted(placeholders)


def _flag_scripts(obj: Any, warnings: list[str], ctx: str) -> None:
    if not isinstance(obj, dict):
        return
    for key in ("x-script", "x-pre-request", "x-tests", "event"):
        if obj.get(key):
            warnings.append(f"[{ctx}] Skipped unsupported script extension '{key}' (not executed).")


def parse_openapi_spec(raw_bytes: bytes) -> OpenApiImportResult:
    """Statically parse an OpenAPI 3.x or Swagger 2.0 JSON document without executing anything."""
    if len(raw_bytes) > MAX_COLLECTION_BYTES:
        raise ValueError(
            f"Spec file exceeds {MAX_COLLECTION_BYTES // (1024 * 1024)} MB safety limit."
        )
    try:
        root = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Spec file is not valid UTF-8 JSON.") from exc

    if not isinstance(root, dict):
        raise ValueError("Unsupported format: expected an OpenAPI 3.x or Swagger 2.0 JSON object.")

    oa_ver = str(root.get("openapi") or "").strip()
    sw_ver = str(root.get("swagger") or "").strip()
    if oa_ver.startswith("3."):
        is_swagger2 = False
        spec_version = f"openapi_{oa_ver}"
    elif sw_ver.startswith("2."):
        is_swagger2 = True
        spec_version = f"swagger_{sw_ver}"
    else:
        raise ValueError(
            "Unsupported format: expected 'openapi': '3.x' or 'swagger': '2.0' JSON document."
        )

    paths_obj = root.get("paths")
    if not isinstance(paths_obj, dict):
        raise ValueError("Invalid OpenAPI/Swagger document: missing 'paths' object.")

    raw_info = root.get("info")
    info_obj: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    col_name = str(info_obj.get("title") or "Imported OpenAPI Spec").strip()[:255]
    warnings: list[str] = []
    all_vars: set[str] = set()
    _flag_scripts(root, warnings, "root")

    drafts: list[ImportedApiDraft] = []
    for raw_path, path_item in paths_obj.items():
        if len(drafts) >= MAX_IMPORTED_REQUESTS:
            warnings.append(
                f"Reached import cap of {MAX_IMPORTED_REQUESTS} requests; remaining skipped."
            )
            break
        if not isinstance(path_item, dict):
            continue
        norm_path = _normalize_openapi_path(str(raw_path), warnings)
        if norm_path is None:
            continue

        # Convert path placeholders {id} to {{id}} template vars matching API Lab conventions
        tpl_path = _PATH_PARAM_RE.sub(r"{{\1}}", norm_path)
        path_vars = _PATH_PARAM_RE.findall(norm_path)
        common_params = (
            path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []
        )

        for raw_method, op in path_item.items():
            if len(drafts) >= MAX_IMPORTED_REQUESTS:
                warnings.append(
                    f"Reached import cap of {MAX_IMPORTED_REQUESTS} requests; remaining skipped."
                )
                break
            method = str(raw_method).upper().strip()
            if method not in _ALLOWED_METHODS or not isinstance(op, dict):
                continue

            summary = str(
                op.get("summary") or op.get("operationId") or f"{method} {norm_path}"
            ).strip()
            ctx = f"{method} {norm_path}"
            _flag_scripts(op, warnings, ctx)

            unresolved: set[str] = set(path_vars)
            query: dict[str, str] = {}
            headers: dict[str, str] = {}
            secret_refs, sec_placeholders = _extract_security_refs(
                root, op, is_swagger2, warnings, ctx
            )
            unresolved.update(sec_placeholders)

            raw_op_params = op.get("parameters")
            op_params: list[Any] = raw_op_params if isinstance(raw_op_params, list) else []
            raw_common: list[Any] = common_params if isinstance(common_params, list) else []
            body_obj: Any | None = None
            for p_raw in [*raw_common, *op_params]:
                if not isinstance(p_raw, dict):
                    continue
                if "$ref" in p_raw and isinstance(p_raw["$ref"], str):
                    resolved_p = _resolve_local_ref(root, p_raw["$ref"], warnings, ctx)
                    if resolved_p is None:
                        continue
                    p_obj = resolved_p
                else:
                    p_obj = p_raw

                pin = str(p_obj.get("in") or "").lower()
                pname = str(p_obj.get("name") or "").strip()
                if pin == "query" and pname:
                    raw_ps = p_obj.get("schema")
                    p_schema: dict[str, Any] = raw_ps if isinstance(raw_ps, dict) else p_obj
                    default_val = p_schema.get("example", p_schema.get("default", ""))
                    query[pname] = str(default_val if default_val is not None else "")
                elif pin == "header" and pname:
                    if pname.lower() in _SENSITIVE_HEADERS:
                        ref_name = f"header_{pname.lower().replace('-', '_')}"
                        if ref_name not in secret_refs:
                            secret_refs.append(ref_name)
                        warnings.append(
                            f"[{ctx}] Sensitive header '{pname}' mapped to runtime-only secret_ref '{ref_name}'."
                        )
                    else:
                        raw_ps = p_obj.get("schema")
                        p_schema = raw_ps if isinstance(raw_ps, dict) else p_obj
                        headers[pname] = str(p_schema.get("example", p_schema.get("default", "")))
                elif pin == "body" and is_swagger2 and body_obj is None:
                    body_obj = _build_body_template(root, p_obj.get("schema"), warnings, ctx)

            if not is_swagger2:
                rb = op.get("requestBody")
                if isinstance(rb, dict):
                    if "$ref" in rb and isinstance(rb["$ref"], str):
                        rb = _resolve_local_ref(root, rb["$ref"], warnings, ctx) or {}
                    raw_content = rb.get("content")
                    content: dict[str, Any] = raw_content if isinstance(raw_content, dict) else {}
                    json_ct = content.get("application/json")
                    if isinstance(json_ct, dict):
                        if "example" in json_ct:
                            body_obj = json_ct["example"]
                        elif isinstance(json_ct.get("examples"), dict) and json_ct["examples"]:
                            first_ex = next(iter(json_ct["examples"].values()))
                            if isinstance(first_ex, dict) and "value" in first_ex:
                                body_obj = first_ex["value"]
                        elif isinstance(json_ct.get("schema"), dict):
                            body_obj = _build_body_template(root, json_ct["schema"], warnings, ctx)
                    elif content:
                        ct_list = ", ".join(sorted(str(k) for k in content.keys()))
                        warnings.append(
                            f"[{ctx}] Non-JSON requestBody media type(s) ({ct_list}) skipped."
                        )

            all_vars.update(unresolved)
            drafts.append(
                ImportedApiDraft(
                    name=summary[:255],
                    method=method,
                    path=tpl_path[:1000],
                    query=query,
                    headers=headers,
                    body=body_obj,
                    secret_refs=sorted(set(secret_refs)),
                    unresolved_vars=sorted(unresolved),
                    allow_mutations=method in {"POST", "PUT", "PATCH", "DELETE"},
                )
            )

    return OpenApiImportResult(
        collection_name=col_name,
        spec_version=spec_version,
        requests=drafts,
        warnings=warnings,
        variables_found=sorted(all_vars),
    )
