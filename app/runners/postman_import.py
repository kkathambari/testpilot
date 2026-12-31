"""Safe static Postman v2.1 collection importer (SRS v2.0 P4-02, AT4-01).

Zero network calls, zero script execution, zero live credential import.
Unsupported scripts, dynamic expressions, auth blocks & external URLs are explicitly listed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

MAX_COLLECTION_BYTES = 2 * 1024 * 1024  # 2 MB safety cap
MAX_IMPORTED_REQUESTS = 100
_ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
_VAR_RE = re.compile(r"\{\{([A-Za-z0-9_.-]+)\}\}")
_SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "x-api-key", "proxy-authorization"})


@dataclass(frozen=True)
class ImportedApiDraft:
    name: str
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    body: Any | None
    secret_refs: list[str]
    unresolved_vars: list[str]
    allow_mutations: bool


@dataclass(frozen=True)
class PostmanImportResult:
    collection_name: str
    requests: list[ImportedApiDraft]
    warnings: list[str]
    variables_found: list[str]


def _extract_relative_path(
    url_obj: Any, warnings: list[str], req_name: str
) -> tuple[str, dict[str, str], list[str]]:
    raw_url = ""
    query: dict[str, str] = {}
    unresolved: list[str] = []

    if isinstance(url_obj, str):
        raw_url = url_obj.strip()
    elif isinstance(url_obj, dict):
        raw_url = str(url_obj.get("raw") or "").strip()
        for q in url_obj.get("query") or []:
            if isinstance(q, dict) and not q.get("disabled") and q.get("key"):
                query[str(q["key"])] = str(q.get("value") or "")
        if not raw_url and url_obj.get("path"):
            parts = url_obj["path"]
            if isinstance(parts, list):
                raw_url = "/" + "/".join(str(p).lstrip("/") for p in parts)

    if not raw_url:
        warnings.append(f"[{req_name}] Missing URL; defaulted to '/'.")
        return "/", query, unresolved

    for var in _VAR_RE.findall(raw_url):
        unresolved.append(var)

    # Strip leading {{baseUrl}} placeholder or absolute scheme+host (never keep external host!)
    if raw_url.startswith("{{") and "}}" in raw_url:
        close_idx = raw_url.index("}}")
        after = raw_url[close_idx + 2 :]
        path_part = after.split("?", 1)[0]
    elif "://" in raw_url:
        parsed = urlparse(raw_url)
        warnings.append(
            f"[{req_name}] Absolute origin '{parsed.scheme}://{parsed.netloc}' stripped; bind to approved environment."
        )
        path_part = parsed.path or "/"
    else:
        path_part = raw_url.split("?", 1)[0]

    path_part = path_part if path_part.startswith("/") else f"/{path_part}"
    return path_part, query, sorted(set(unresolved))


def _walk_items(
    items: list[Any],
    *,
    prefix: str,
    drafts: list[ImportedApiDraft],
    warnings: list[str],
    all_vars: set[str],
) -> None:
    for entry in items:
        if len(drafts) >= MAX_IMPORTED_REQUESTS:
            warnings.append(
                f"Reached import cap of {MAX_IMPORTED_REQUESTS} requests; remaining skipped."
            )
            return
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "Unnamed Request").strip()
        full_name = f"{prefix}{name}"

        # Flag folder or request scripts (NEVER executed!)
        events = entry.get("event") or []
        if events:
            script_kinds = sorted(
                {str(e.get("listen") or "script") for e in events if isinstance(e, dict)}
            )
            warnings.append(
                f"[{full_name}] Skipped unsupported Postman script(s): {', '.join(script_kinds)} (not executed)."
            )

        # Recurse into folders
        if "item" in entry and isinstance(entry["item"], list):
            _walk_items(
                entry["item"],
                prefix=f"{full_name} / ",
                drafts=drafts,
                warnings=warnings,
                all_vars=all_vars,
            )
            continue

        req = entry.get("request")
        if not isinstance(req, dict):
            continue

        method = str(req.get("method") or "GET").upper().strip()
        if method not in _ALLOWED_METHODS:
            warnings.append(f"[{full_name}] Unsupported HTTP method '{method}' skipped.")
            continue

        path, query, unresolved = _extract_relative_path(req.get("url"), warnings, full_name)
        all_vars.update(unresolved)

        secret_refs: list[str] = []
        headers: dict[str, str] = {}
        for hdr in req.get("header") or []:
            if not isinstance(hdr, dict) or hdr.get("disabled"):
                continue
            hk = str(hdr.get("key") or "").strip()
            hv = str(hdr.get("value") or "").strip()
            if not hk:
                continue
            for var in _VAR_RE.findall(hv):
                all_vars.add(var)
                unresolved.append(var)
            if hk.lower() in _SENSITIVE_HEADERS:
                # Never import raw credentials; convert to named secret ref placeholder!
                ref_name = f"header_{hk.lower().replace('-', '_')}"
                secret_refs.append(ref_name)
                warnings.append(
                    f"[{full_name}] Sensitive header '{hk}' value NOT imported; mapped to secret_ref '{ref_name}'."
                )
            else:
                headers[hk] = hv

        auth_block = req.get("auth")
        if isinstance(auth_block, dict) and auth_block.get("type"):
            atype = str(auth_block.get("type"))
            warnings.append(
                f"[{full_name}] Auth block type '{atype}' NOT imported; configure secret_ref manually."
            )
            if atype.lower() in {"bearer", "basic"}:
                secret_refs.append(f"auth_{atype.lower()}")

        body_obj: Any | None = None
        body_block = req.get("body")
        if isinstance(body_block, dict):
            mode = str(body_block.get("mode") or "")
            if mode == "raw":
                raw_text = str(body_block.get("raw") or "").strip()
                if raw_text:
                    for var in _VAR_RE.findall(raw_text):
                        all_vars.add(var)
                        unresolved.append(var)
                    try:
                        body_obj = json.loads(raw_text)
                    except json.JSONDecodeError:
                        warnings.append(
                            f"[{full_name}] Non-JSON raw body NOT imported; enter body manually."
                        )
            elif mode:
                warnings.append(
                    f"[{full_name}] Body mode '{mode}' not imported (only raw JSON supported)."
                )

        drafts.append(
            ImportedApiDraft(
                name=full_name[:255],
                method=method,
                path=path[:1000],
                query=query,
                headers=headers,
                body=body_obj,
                secret_refs=sorted(set(secret_refs)),
                unresolved_vars=sorted(set(unresolved)),
                allow_mutations=method in {"POST", "PUT", "PATCH", "DELETE"},
            )
        )


def parse_postman_collection(raw_bytes: bytes) -> PostmanImportResult:
    """Statically parse a Postman v2.1 JSON collection without executing anything."""
    if len(raw_bytes) > MAX_COLLECTION_BYTES:
        raise ValueError(
            f"Collection file exceeds {MAX_COLLECTION_BYTES // (1024 * 1024)} MB safety limit."
        )
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Collection file is not valid UTF-8 JSON.") from exc

    if not isinstance(data, dict) or not isinstance(data.get("item"), list):
        raise ValueError(
            "Unsupported format: expected a Postman v2.1 JSON object with an 'item' array."
        )

    raw_info = data.get("info")
    info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    col_name = str(info.get("name") or "Imported Postman Collection").strip()[:255]
    warnings: list[str] = []
    all_vars: set[str] = set()

    if data.get("event"):
        warnings.append("Collection-level pre-request/test scripts were skipped (not executed).")
    col_auth = data.get("auth")
    if isinstance(col_auth, dict) and col_auth.get("type"):
        warnings.append(
            f"Collection-level auth '{col_auth['type']}' was NOT imported; configure secret refs per request."
        )
    for var in data.get("variable") or []:
        if isinstance(var, dict) and var.get("key"):
            all_vars.add(str(var["key"]))

    drafts: list[ImportedApiDraft] = []
    _walk_items(data["item"], prefix="", drafts=drafts, warnings=warnings, all_vars=all_vars)

    return PostmanImportResult(
        collection_name=col_name,
        requests=drafts,
        warnings=warnings,
        variables_found=sorted(all_vars),
    )
