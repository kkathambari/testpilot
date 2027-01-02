"""Unit tests for SRS v2.0 Phase 4 API Lab assertions, Postman import & runner guards."""

from __future__ import annotations

import json

import pytest
from app.inspections.api_assertions import (
    evaluate_assertions,
    generate_api_input_variants,
    resolve_json_path,
)
from app.runners.api import execute_api_request
from app.runners.postman_import import parse_postman_collection


def test_resolve_json_path_nested_and_missing() -> None:
    payload = {"id": "ORD-1", "data": {"items": [{"name": "Widget", "qty": 2}]}}
    assert resolve_json_path(payload, "id") == "ORD-1"
    assert resolve_json_path(payload, "data.items[0].name") == "Widget"
    assert resolve_json_path(payload, "$.data.items[0].qty") == 2


def test_evaluate_assertions_empty_returns_observed_never_pass() -> None:
    res, outcome = evaluate_assertions(
        [],
        status_code=200,
        headers={},
        json_body={"ok": True},
        json_parse_ok=True,
        elapsed_ms=25,
    )
    assert res == []
    assert outcome == "observed"


def test_evaluate_assertions_typed_operators_and_bool_int_distinction() -> None:
    assertions = [
        {"operator": "status_eq", "expected": 200},
        {"operator": "header_exists", "path": "content-type"},
        {"operator": "header_eq", "path": "content-type", "expected": "application/json"},
        {"operator": "json_valid"},
        {"operator": "json_exists", "path": "id"},
        {"operator": "json_type", "path": "total", "expected": "number"},
        {"operator": "json_type", "path": "active", "expected": "boolean"},
        {"operator": "json_eq", "path": "active", "expected": 1},  # MUST FAIL: bool != int
        {"operator": "json_count_eq", "path": "items", "expected": 2},
        {"operator": "json_count_gte", "path": "items", "expected": 2},
        {"operator": "duration_lt_ms", "expected": 100},
    ]
    res, outcome = evaluate_assertions(
        assertions,
        status_code=200,
        headers={"Content-Type": "application/json"},
        json_body={"id": "ORD-1", "total": 49.5, "active": True, "items": ["a", "b"]},
        json_parse_ok=True,
        elapsed_ms=42,
    )
    assert outcome == "fail"
    by_op = [(r["operator"], r["passed"]) for r in res]
    assert ("status_eq", True) in by_op
    assert ("json_type", True) in by_op
    assert ("json_eq", False) in by_op
    assert ("duration_lt_ms", True) in by_op


def test_evaluate_assertions_invalid_json_and_unsupported_op() -> None:
    res, outcome = evaluate_assertions(
        [
            {"operator": "json_valid"},
            {"operator": "json_exists", "path": "id"},
            {"operator": "eval_js", "expected": "true"},
        ],
        status_code=200,
        headers={},
        json_body=None,
        json_parse_ok=False,
        elapsed_ms=10,
    )
    assert outcome == "fail"
    assert all(not r["passed"] for r in res)


def test_generate_api_input_variants_respects_contracts_without_inventing_bounds() -> None:
    variants = generate_api_input_variants(
        {"customer_name": "Acme", "quantity": 5},
        [
            {"name": "customer_name", "type": "string", "required": True, "max_length": 20},
            {"name": "quantity", "type": "integer", "required": True, "min": 1},
        ],
    )
    ids = {v["variant_id"] for v in variants}
    assert "valid_baseline" in ids
    assert "customer_name_omitted" in ids
    assert "customer_name_blank" in ids
    assert "customer_name_above_max_len" in ids
    assert "customer_name_unicode" in ids
    assert "quantity_below_min" in ids
    assert "quantity_wrong_type" in ids
    assert "quantity_above_max" not in ids  # no max specified -> never invented!


def test_postman_import_static_maps_requests_and_flags_scripts_and_auth() -> None:
    sample = {
        "info": {"name": "Sample Shop Collection"},
        "variable": [{"key": "baseUrl", "value": "http://127.0.0.1:9001"}],
        "item": [
            {
                "name": "Orders",
                "item": [
                    {
                        "name": "Get Sample Order",
                        "event": [{"listen": "test", "script": {"exec": ["pm.test('ok')"]}}],
                        "request": {
                            "method": "GET",
                            "url": {
                                "raw": "{{baseUrl}}/api/orders/sample?expand={{mode}}",
                                "query": [{"key": "expand", "value": "{{mode}}"}],
                            },
                            "header": [
                                {
                                    "key": "Authorization",
                                    "value": "Bearer super-secret-do-not-import",
                                }
                            ],
                            "auth": {"type": "bearer"},
                        },
                    },
                    {
                        "name": "Create Order",
                        "request": {
                            "method": "POST",
                            "url": "https://external.example.com/api/orders/create",
                            "body": {
                                "mode": "raw",
                                "raw": '{"customer_name": "Demo", "quantity": 2}',
                            },
                        },
                    },
                ],
            }
        ],
    }
    res = parse_postman_collection(json.dumps(sample).encode("utf-8"))
    assert res.collection_name == "Sample Shop Collection"
    assert len(res.requests) == 2

    first = res.requests[0]
    assert first.method == "GET"
    assert first.path == "/api/orders/sample"
    assert "Authorization" not in first.headers
    assert "header_authorization" in first.secret_refs
    assert "baseUrl" in first.unresolved_vars

    second = res.requests[1]
    assert second.method == "POST"
    assert second.path == "/api/orders/create"
    assert second.allow_mutations is True
    assert second.body == {"customer_name": "Demo", "quantity": 2}

    joined_warnings = " ".join(res.warnings)
    assert "super-secret-do-not-import" not in joined_warnings
    assert "script" in joined_warnings.lower()
    assert "NOT imported" in joined_warnings
    assert "stripped" in joined_warnings.lower()


def test_postman_import_rejects_invalid_json() -> None:
    with pytest.raises(ValueError, match="UTF-8 JSON"):
        parse_postman_collection(b"{bad-json")
    with pytest.raises(ValueError, match="Unsupported format"):
        parse_postman_collection(b'{"hello": "world"}')


def test_api_runner_blocks_mutation_missing_secret_and_traversal_before_network() -> None:
    mut_blocked = execute_api_request(
        base_origin="http://127.0.0.1:9001",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=None,
        method="POST",
        path="/api/orders/create",
        allow_mutations=False,
    )
    assert mut_blocked.outcome == "blocked"
    assert mut_blocked.error_category == "mutation_denied"

    sec_blocked = execute_api_request(
        base_origin="http://127.0.0.1:9001",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=None,
        method="GET",
        path="/api/auth-echo",
        secret_refs=["auth_bearer"],
        secrets={},
    )
    assert sec_blocked.outcome == "blocked"
    assert sec_blocked.error_category == "missing_secret"

    trav_blocked = execute_api_request(
        base_origin="http://127.0.0.1:9001",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=None,
        method="GET",
        path="/api/../secret",
    )
    assert trav_blocked.outcome == "blocked"
    assert trav_blocked.error_category == "invalid_request"

    abs_blocked = execute_api_request(
        base_origin="http://127.0.0.1:9001",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=None,
        method="GET",
        path="https://example.invalid/steal",
    )
    assert abs_blocked.outcome == "blocked"
    assert abs_blocked.error_category == "invalid_request"
