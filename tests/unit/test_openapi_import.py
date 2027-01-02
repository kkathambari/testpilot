"""Unit tests for static OpenAPI 3.x / Swagger 2.0 JSON importer (v1.1.0)."""

from __future__ import annotations

import json

import pytest
from app.runners.openapi_import import parse_openapi_spec
from app.runners.postman_import import MAX_COLLECTION_BYTES


@pytest.mark.unit
def test_parse_openapi_3_extracts_templates_security_and_warnings() -> None:
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Orders API"},
        "x-script": "console.log('never run')",
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer"},
                "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
            },
            "schemas": {
                "OrderCreate": {
                    "type": "object",
                    "properties": {
                        "item": {"type": "string", "example": "Widget"},
                        "qty": {"type": "integer", "default": 1},
                        "meta": {"$ref": "https://evil.example.com/schema.json"},
                    },
                }
            },
        },
        "paths": {
            "/api/orders/{orderId}": {
                "get": {
                    "summary": "Get Order",
                    "security": [{"BearerAuth": []}],
                    "parameters": [
                        {
                            "name": "includeItems",
                            "in": "query",
                            "schema": {"type": "boolean", "default": True},
                        },
                        {"name": "Authorization", "in": "header", "schema": {"type": "string"}},
                    ],
                }
            },
            "/api/orders": {
                "post": {
                    "summary": "Create Order",
                    "x-pre-request": "alert(1)",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/OrderCreate"}
                            }
                        }
                    },
                }
            },
            "/../admin/secret": {"get": {"summary": "Traversal"}},
            "https://evil.example.com/steal": {"get": {"summary": "External"}},
        },
    }
    res = parse_openapi_spec(json.dumps(spec).encode("utf-8"))
    assert res.collection_name == "Orders API"
    assert res.spec_version == "openapi_3.0.3"
    assert len(res.requests) == 2

    get_req = next(r for r in res.requests if r.method == "GET")
    assert get_req.path == "/api/orders/{{orderId}}"
    assert get_req.query == {"includeItems": "True"}
    assert "auth_bearer" in get_req.secret_refs
    assert "header_authorization" in get_req.secret_refs
    assert get_req.headers == {}  # sensitive header NOT stored

    post_req = next(r for r in res.requests if r.method == "POST")
    assert post_req.body == {"item": "Widget", "qty": 1, "meta": None}
    assert post_req.allow_mutations is True

    warn_txt = " ".join(res.warnings).lower()
    assert "external" in warn_txt
    assert "unsafe" in warn_txt
    assert "not executed" in warn_txt


@pytest.mark.unit
def test_parse_swagger_2_json() -> None:
    spec = {
        "swagger": "2.0",
        "info": {"title": "Legacy Users"},
        "securityDefinitions": {"KeyAuth": {"type": "apiKey", "in": "header", "name": "X-Key"}},
        "definitions": {
            "UserInput": {
                "type": "object",
                "properties": {"email": {"type": "string", "format": "email"}},
            }
        },
        "paths": {
            "/users": {
                "post": {
                    "operationId": "createUser",
                    "security": [{"KeyAuth": []}],
                    "parameters": [
                        {
                            "name": "body",
                            "in": "body",
                            "schema": {"$ref": "#/definitions/UserInput"},
                        }
                    ],
                }
            }
        },
    }
    res = parse_openapi_spec(json.dumps(spec).encode("utf-8"))
    assert res.spec_version == "swagger_2.0"
    assert len(res.requests) == 1
    assert res.requests[0].body == {"email": "user@example.com"}
    assert "auth_api_key" in res.requests[0].secret_refs


@pytest.mark.unit
def test_parse_openapi_rejects_invalid_and_oversized() -> None:
    with pytest.raises(ValueError, match="not valid UTF-8 JSON"):
        parse_openapi_spec(b"{bad json")
    with pytest.raises(ValueError, match="exceeds"):
        parse_openapi_spec(b" " * (MAX_COLLECTION_BYTES + 10))
    with pytest.raises(ValueError, match="Unsupported format"):
        parse_openapi_spec(json.dumps({"hello": "world"}).encode("utf-8"))
    with pytest.raises(ValueError, match="paths"):
        parse_openapi_spec(json.dumps({"openapi": "3.1.0", "info": {"title": "X"}}).encode("utf-8"))
