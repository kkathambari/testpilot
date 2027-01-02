"""Deterministic typed API assertion engine & contract input variants (SRS v2.0 P4-05, P4-06).

Zero eval(), zero dynamic code execution, zero remote schema resolution.
Empty assertion lists yield 'observed' — never a fabricated 'pass'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

AssertionOperator = Literal[
    "status_eq",
    "header_exists",
    "header_eq",
    "json_valid",
    "json_exists",
    "json_type",
    "json_eq",
    "json_count_eq",
    "json_count_gte",
    "duration_lt_ms",
]

VALID_OPERATORS: frozenset[str] = frozenset(
    {
        "status_eq",
        "header_exists",
        "header_eq",
        "json_valid",
        "json_exists",
        "json_type",
        "json_eq",
        "json_count_eq",
        "json_count_gte",
        "duration_lt_ms",
    }
)

_TOKEN_RE = re.compile(r"([A-Za-z0-9_-]+)|\[(\d+)\]")
_MISSING = object()


def resolve_json_path(data: Any, path: str) -> Any:
    """Resolve a safe dot/bracket JSON path subset (e.g. 'id', 'data.items[0].name')."""
    if not path or not path.strip():
        return data
    current: Any = data
    cleaned = path.strip().lstrip("$.")
    if not cleaned:
        return current
    pos = 0
    for m in _TOKEN_RE.finditer(cleaned):
        key, idx_str = m.group(1), m.group(2)
        if key is not None:
            if not isinstance(current, dict) or key not in current:
                return _MISSING
            current = current[key]
        elif idx_str is not None:
            idx = int(idx_str)
            if not isinstance(current, list) or idx >= len(current):
                return _MISSING
            current = current[idx]
        pos = m.end()
    if pos == 0:
        return _MISSING
    return current


def _json_type_name(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, (int, float)):
        return "number"
    if isinstance(val, str):
        return "string"
    if isinstance(val, list):
        return "array"
    if isinstance(val, dict):
        return "object"
    return type(val).__name__


@dataclass(frozen=True)
class AssertionResult:
    operator: str
    path: str
    expected: Any
    actual: Any
    passed: bool
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "operator": self.operator,
            "path": self.path,
            "expected": self.expected,
            "actual": self.actual,
            "passed": self.passed,
            "message": self.message,
        }


def evaluate_assertions(
    assertions: list[dict[str, Any]],
    *,
    status_code: int | None,
    headers: dict[str, str],
    json_body: Any | None,
    json_parse_ok: bool,
    elapsed_ms: int,
) -> tuple[list[dict[str, Any]], str]:
    """Evaluate typed assertions against an observed API response.

    Returns (assertion_results, outcome) where outcome is 'observed' | 'pass' | 'fail'.
    """
    if not assertions:
        return [], "observed"

    lower_headers = {k.lower(): v for k, v in headers.items()}
    results: list[AssertionResult] = []

    for spec in assertions:
        op = str(spec.get("operator") or "").strip()
        path = str(spec.get("path") or "").strip()
        expected = spec.get("expected")

        if op not in VALID_OPERATORS:
            results.append(
                AssertionResult(op, path, expected, None, False, f"Unsupported operator '{op}'.")
            )
            continue

        if op == "status_eq":
            ok = status_code == expected
            results.append(
                AssertionResult(
                    op,
                    path,
                    expected,
                    status_code,
                    ok,
                    "Status matched." if ok else f"Expected status {expected}, got {status_code}.",
                )
            )
        elif op == "header_exists":
            target = (path or str(expected or "")).lower()
            present = target in lower_headers
            results.append(
                AssertionResult(
                    op,
                    target,
                    True,
                    present,
                    present,
                    f"Header '{target}' present." if present else f"Header '{target}' missing.",
                )
            )
        elif op == "header_eq":
            target = path.lower()
            actual = lower_headers.get(target)
            ok = actual is not None and str(actual) == str(expected)
            results.append(
                AssertionResult(
                    op,
                    target,
                    expected,
                    actual,
                    ok,
                    f"Header '{target}' matched."
                    if ok
                    else f"Expected '{expected}', got '{actual}'.",
                )
            )
        elif op == "json_valid":
            ok = bool(json_parse_ok)
            results.append(
                AssertionResult(
                    op,
                    path,
                    True,
                    ok,
                    ok,
                    "Valid JSON body." if ok else "Response body is not valid JSON.",
                )
            )
        elif op == "duration_lt_ms":
            if expected is None:
                results.append(
                    AssertionResult(
                        op, path, expected, elapsed_ms, False, "Missing duration threshold."
                    )
                )
                continue
            try:
                threshold = float(expected)
            except (TypeError, ValueError):
                results.append(
                    AssertionResult(
                        op, path, expected, elapsed_ms, False, "Invalid duration threshold."
                    )
                )
                continue
            ok = float(elapsed_ms) < threshold
            results.append(
                AssertionResult(
                    op,
                    path,
                    threshold,
                    elapsed_ms,
                    ok,
                    (
                        f"Measured latency {elapsed_ms} ms < {threshold} ms."
                        if ok
                        else f"Measured latency {elapsed_ms} ms >= {threshold} ms (measurement, not auto-defect)."
                    ),
                )
            )
        else:
            # JSON path assertions
            if not json_parse_ok:
                results.append(
                    AssertionResult(
                        op,
                        path,
                        expected,
                        "<invalid_json>",
                        False,
                        "Response body is not valid JSON.",
                    )
                )
                continue
            val = resolve_json_path(json_body, path)
            if op == "json_exists":
                ok = val is not _MISSING
                results.append(
                    AssertionResult(
                        op,
                        path,
                        "exists",
                        "<present>" if ok else "<missing>",
                        ok,
                        f"Path '{path}' exists." if ok else f"Path '{path}' missing.",
                    )
                )
            elif op == "json_type":
                if val is _MISSING:
                    results.append(
                        AssertionResult(
                            op, path, expected, "<missing>", False, f"Path '{path}' missing."
                        )
                    )
                else:
                    actual_type = _json_type_name(val)
                    ok = actual_type == str(expected)
                    results.append(
                        AssertionResult(
                            op,
                            path,
                            expected,
                            actual_type,
                            ok,
                            f"Type matched ({actual_type})."
                            if ok
                            else f"Expected type '{expected}', got '{actual_type}'.",
                        )
                    )
            elif op == "json_eq":
                if val is _MISSING:
                    results.append(
                        AssertionResult(
                            op, path, expected, "<missing>", False, f"Path '{path}' missing."
                        )
                    )
                else:
                    # Guard Python's True == 1 quirk
                    ok = (type(val) is bool) == (type(expected) is bool) and val == expected
                    results.append(
                        AssertionResult(
                            op,
                            path,
                            expected,
                            val,
                            ok,
                            "Value matched." if ok else f"Expected {expected!r}, got {val!r}.",
                        )
                    )
            elif op in {"json_count_eq", "json_count_gte"}:
                if val is _MISSING or not isinstance(val, (list, dict, str)):
                    actual_desc = "<missing>" if val is _MISSING else f"<{_json_type_name(val)}>"
                    results.append(
                        AssertionResult(
                            op,
                            path,
                            expected,
                            actual_desc,
                            False,
                            f"Path '{path}' is not countable ({actual_desc}).",
                        )
                    )
                else:
                    count = len(val)
                    exp_int = int(expected) if expected is not None else 0
                    ok = (count == exp_int) if op == "json_count_eq" else (count >= exp_int)
                    results.append(
                        AssertionResult(
                            op,
                            path,
                            exp_int,
                            count,
                            ok,
                            f"Count {count} satisfied {op} {exp_int}."
                            if ok
                            else f"Count {count} failed {op} {exp_int}.",
                        )
                    )

    outcome = "pass" if all(r.passed for r in results) else "fail"
    return [r.to_dict() for r in results], outcome


def generate_api_input_variants(
    base_body: dict[str, Any],
    field_contracts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build finite benign API JSON body variants strictly from explicit contract rules (P4-06).

    Never invents unstated limits or sends aggressive/exploit payloads.
    Each contract item supports: name, type ('string'|'integer'|'number'|'boolean'),
    required (bool), min (int|None), max (int|None), min_length (int|None), max_length (int|None).
    """
    variants: list[dict[str, Any]] = [
        {
            "variant_id": "valid_baseline",
            "label": "Valid baseline payload",
            "category": "valid",
            "body": dict(base_body),
            "expected_status_hint": "2xx",
        }
    ]

    for fc in field_contracts:
        name = str(fc.get("name") or "").strip()
        if not name:
            continue
        ftype = str(fc.get("type") or "string").lower()
        required = bool(fc.get("required", False))

        if required:
            omitted = dict(base_body)
            omitted.pop(name, None)
            variants.append(
                {
                    "variant_id": f"{name}_omitted",
                    "label": f"Omit required field '{name}'",
                    "category": "omitted",
                    "body": omitted,
                    "expected_status_hint": "4xx",
                }
            )

        if ftype in {"integer", "number"}:
            wrong = dict(base_body)
            wrong[name] = "not-a-number"
            variants.append(
                {
                    "variant_id": f"{name}_wrong_type",
                    "label": f"Wrong type (string) for '{name}'",
                    "category": "wrong_type",
                    "body": wrong,
                    "expected_status_hint": "4xx",
                }
            )
            min_v = fc.get("min")
            max_v = fc.get("max")
            if min_v is not None:
                below = dict(base_body)
                below[name] = min_v - 1
                variants.append(
                    {
                        "variant_id": f"{name}_below_min",
                        "label": f"Below min ({min_v - 1}) for '{name}'",
                        "category": "boundary",
                        "body": below,
                        "expected_status_hint": "4xx",
                    }
                )
            if max_v is not None:
                above = dict(base_body)
                above[name] = max_v + 1
                variants.append(
                    {
                        "variant_id": f"{name}_above_max",
                        "label": f"Above max ({max_v + 1}) for '{name}'",
                        "category": "boundary",
                        "body": above,
                        "expected_status_hint": "4xx",
                    }
                )
        elif ftype == "string":
            blank = dict(base_body)
            blank[name] = ""
            variants.append(
                {
                    "variant_id": f"{name}_blank",
                    "label": f"Blank string for '{name}'",
                    "category": "blank",
                    "body": blank,
                    "expected_status_hint": "4xx" if required else "review",
                }
            )
            min_len = fc.get("min_length")
            max_len = fc.get("max_length")
            if isinstance(min_len, int) and min_len > 0:
                short_b = dict(base_body)
                short_b[name] = "a" * (min_len - 1)
                variants.append(
                    {
                        "variant_id": f"{name}_below_min_len",
                        "label": f"Below min_length ({min_len - 1}) for '{name}'",
                        "category": "boundary",
                        "body": short_b,
                        "expected_status_hint": "4xx",
                    }
                )
            if isinstance(max_len, int) and max_len > 0:
                long_b = dict(base_body)
                long_b[name] = "a" * (max_len + 1)
                variants.append(
                    {
                        "variant_id": f"{name}_above_max_len",
                        "label": f"Above max_length ({max_len + 1}) for '{name}'",
                        "category": "boundary",
                        "body": long_b,
                        "expected_status_hint": "4xx",
                    }
                )
            uni = dict(base_body)
            uni[name] = "வணக்கம் & Co."
            variants.append(
                {
                    "variant_id": f"{name}_unicode",
                    "label": f"Benign Tamil Unicode & symbol for '{name}'",
                    "category": "unicode",
                    "body": uni,
                    "expected_status_hint": "review",
                }
            )

    return variants
