"""Unit tests for AI providers, orchestrator fences, storage, extractors, config, and time_utils."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.ai.orchestrator import _strip_code_fence
from app.ai.provider import (
    DisabledProvider,
    MockProvider,
    OllamaProvider,
    _simplify_schema_for_ollama,
    build_provider,
)
from app.ai.schemas import MentorAnswerOutput
from app.config import Settings
from app.domain.enums import CapabilityUnavailableError, PayloadTooLargeError, ValidationError
from app.domain.time_utils import ensure_utc, format_local
from app.evidence.extractors import extract_source_text
from app.evidence.storage import (
    cleanup_orphan_temp_files,
    delete_file_safe,
    read_bytes_safe,
    write_bytes_atomic,
)
from docx import Document as DocxDocument
from pydantic import ValidationError as PydanticValidationError
from pypdf import PdfWriter


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any = None, *, bad_json: bool = False) -> None:
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = httpx.Request("GET", "http://127.0.0.1:11434")
            resp = httpx.Response(self.status_code, request=req)
            raise httpx.HTTPStatusError("error", request=req, response=resp)

    def json(self) -> Any:
        if self._bad_json:
            raise ValueError("invalid json")
        return self._payload


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def get(self, url: str) -> _FakeResponse:
        return self._handler("GET", url, None)

    def post(self, url: str, json: dict[str, Any] | None = None) -> _FakeResponse:
        return self._handler("POST", url, json)


@pytest.mark.unit
def test_ollama_provider_health_and_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "d",
        ai_provider="ollama",
        ollama_url="http://127.0.0.1:11434",
        ollama_model="qwen3:4b-instruct-2507-q4_K_M",
    )
    provider = OllamaProvider(settings)
    assert provider.capabilities()["local_only"] is True

    # Healthy with installed model
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(
            lambda m, u, b: _FakeResponse(
                200,
                {
                    "models": [
                        "non-dict-ignored",
                        {"name": "qwen3:4b-instruct-2507-q4_K_M", "digest": "abcdef1234567890"},
                    ]
                },
            )
        ),
    )
    h = provider.health()
    assert h.reachable is True
    assert h.model_installed is True
    assert h.model_digest == "abcdef1234567890"

    # Healthy but model missing
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(lambda m, u, b: _FakeResponse(200, {"models": []})),
    )
    h2 = provider.health()
    assert h2.reachable is True
    assert h2.model_installed is False

    # Connection error
    def _raise_conn(*_args: Any) -> _FakeResponse:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeClient(_raise_conn))
    h3 = provider.health()
    assert h3.reachable is False

    with pytest.raises(CapabilityUnavailableError):
        provider.generate_structured(
            task="mentor_answer", system_prompt="s", user_prompt="u", json_schema={}
        )

    # 404 model not installed
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(lambda m, u, b: _FakeResponse(404, {})),
    )
    with pytest.raises(CapabilityUnavailableError, match="not installed"):
        provider.chat(system_prompt="s", user_prompt="u", json_schema={})

    # Timeout
    def _raise_timeout(*_args: Any) -> _FakeResponse:
        raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeClient(_raise_timeout))
    with pytest.raises(CapabilityUnavailableError, match="timed out"):
        provider.generate_structured(
            task="analyze", system_prompt="s", user_prompt="u", json_schema={}
        )

    # Bad JSON HTTP body
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(lambda m, u, b: _FakeResponse(200, bad_json=True)),
    )
    with pytest.raises(ValidationError) as exc_bad:
        provider.generate_structured(
            task="analyze", system_prompt="s", user_prompt="u", json_schema={}
        )
    assert exc_bad.value.code == "ai_bad_response"

    # Empty message content
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(
            lambda m, u, b: _FakeResponse(200, {"message": {"content": "   "}})
        ),
    )
    with pytest.raises(ValidationError) as exc_empty:
        provider.generate_structured(
            task="analyze", system_prompt="s", user_prompt="u", json_schema={}
        )
    assert exc_empty.value.code == "ai_empty_response"

    # Valid response
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **_kw: _FakeClient(
            lambda m, u, b: _FakeResponse(
                200,
                {"model": "qwen3:4b-instruct-2507-q4_K_M", "message": {"content": '{"ok":true}'}},
            )
        ),
    )
    ok_resp = provider.generate_structured(
        task="analyze", system_prompt="s", user_prompt="u", json_schema={}
    )
    assert ok_resp.raw_content == '{"ok":true}'


@pytest.mark.unit
def test_mock_and_disabled_providers_and_factory(tmp_path: Path) -> None:
    mock_cfg = Settings(data_dir=tmp_path / "m", ai_provider="mock")
    dis_cfg = Settings(data_dir=tmp_path / "d", ai_provider="disabled")
    ol_cfg = Settings(data_dir=tmp_path / "o", ai_provider="ollama")

    assert isinstance(build_provider(mock_cfg), MockProvider)
    assert isinstance(build_provider(dis_cfg), DisabledProvider)
    assert isinstance(build_provider(ol_cfg), OllamaProvider)

    mp = MockProvider(mock_cfg)
    assert mp.capabilities()["local_only"] is True
    assert mp.health().reachable is True
    assert "answer" in mp.chat(system_prompt="s", user_prompt="REQ-001", json_schema={}).raw_content
    assert (
        "requirements"
        in mp.generate_structured(
            task="analyze", system_prompt="s", user_prompt="source_id=s1", json_schema={}
        ).raw_content
    )
    assert (
        "Unknown"
        in mp.generate_structured(
            task="draft_bug",
            system_prompt="s",
            user_prompt="ACTUAL_BEHAVIOR: (missing)\nBUILD: (missing)\nENVIRONMENT: (missing)",
            json_schema={},
        ).raw_content
    )

    dp = DisabledProvider()
    assert dp.capabilities()["structured_output"] is False
    assert dp.health().reachable is False
    with pytest.raises(CapabilityUnavailableError):
        dp.generate_structured(task="analyze")
    with pytest.raises(CapabilityUnavailableError):
        dp.chat()


@pytest.mark.unit
def test_strip_code_fence() -> None:
    assert _strip_code_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _strip_code_fence('{"a": 1}') == '{"a": 1}'


@pytest.mark.unit
def test_simplify_schema_for_ollama() -> None:
    from app.ai.schemas import BugDraftOutput
    from app.ai.schemas import TestCaseGenerationOutput as CaseGenSchema

    raw = MentorAnswerOutput.model_json_schema()
    simplified = _simplify_schema_for_ollama(raw)
    assert "maxLength" not in str(simplified)
    assert "minLength" not in str(simplified)
    assert "title" not in simplified
    assert simplified["type"] == "object"
    assert "answer" in simplified["properties"]
    assert "referenced_ids" in simplified["properties"]

    # Regression: real model field named "title" MUST be preserved inside properties!
    bug_s = _simplify_schema_for_ollama(BugDraftOutput.model_json_schema())
    assert "title" in bug_s["properties"]
    assert "title" not in bug_s["properties"]["title"]

    case_s = _simplify_schema_for_ollama(CaseGenSchema.model_json_schema())
    draft_def = case_s["$defs"]["GeneratedCaseDraft"]
    assert "title" in draft_def["properties"]
    assert "title" in draft_def["required"]
    assert "maxLength" not in str(case_s)


@pytest.mark.unit
def test_config_token_and_timezone_validation(tmp_path: Path) -> None:
    with pytest.raises(PydanticValidationError):
        Settings(data_dir=tmp_path / "t", app_timezone="Mars/Olympus_Mons")
    with pytest.raises(PydanticValidationError):
        Settings(data_dir=tmp_path / "t2", ollama_url="ftp://127.0.0.1:11434")

    cfg = Settings(data_dir=tmp_path / "tok", app_token="")
    t1 = cfg.get_or_create_token()
    t2 = cfg.get_or_create_token()
    assert t1 == t2
    assert len(t1) >= 16
    assert cfg.attachments_dir.exists()
    assert cfg.backups_dir.exists()
    assert cfg.capabilities()["phase_1_manual_qa"] is True


@pytest.mark.unit
def test_time_utils() -> None:
    assert ensure_utc(None) is None
    naive = datetime(2026, 12, 27, 6, 30, 0)
    aware = ensure_utc(naive)
    assert aware is not None
    assert aware.tzinfo == UTC
    assert format_local(None) == ""
    rendered = format_local(aware, "Asia/Kolkata")
    assert "2026-12-27 12:00:00" in rendered


@pytest.mark.unit
def test_storage_lifecycle_and_orphan_cleanup(tmp_path: Path) -> None:
    root = tmp_path / "store"
    assert cleanup_orphan_temp_files(root) == 0

    key, digest = write_bytes_atomic(root, "proj-1", ".txt", b"hello")
    assert len(digest) == 64
    assert read_bytes_safe(root, key) == b"hello"

    orphan = root / "proj-1" / "stale.tmp"
    orphan.write_bytes(b"partial")
    assert cleanup_orphan_temp_files(root) == 1
    assert not orphan.exists()

    delete_file_safe(root, key)
    with pytest.raises(FileNotFoundError):
        read_bytes_safe(root, key)


@pytest.mark.unit
def test_extractors_edge_cases() -> None:
    # Empty file & empty text
    with pytest.raises(ValidationError):
        extract_source_text("a.txt", b"", max_bytes=100, max_chars=100, max_pdf_pages=5)
    with pytest.raises(ValidationError):
        extract_source_text("a.txt", b"   \n  ", max_bytes=100, max_chars=100, max_pdf_pages=5)
    # Text too large
    with pytest.raises(PayloadTooLargeError):
        extract_source_text("a.txt", b"hello world", max_bytes=100, max_chars=5, max_pdf_pages=5)

    # PDF encrypted
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    with pytest.raises(ValidationError) as exc_enc:
        extract_source_text(
            "enc.pdf", enc_buf.getvalue(), max_bytes=100_000, max_chars=10_000, max_pdf_pages=5
        )
    assert exc_enc.value.code == "encrypted_pdf"

    # PDF too many pages
    writer2 = PdfWriter()
    for _ in range(3):
        writer2.add_blank_page(width=200, height=200)
    many_buf = io.BytesIO()
    writer2.write(many_buf)
    with pytest.raises(PayloadTooLargeError):
        extract_source_text(
            "many.pdf", many_buf.getvalue(), max_bytes=100_000, max_chars=10_000, max_pdf_pages=2
        )

    # DOCX invalid signature
    with pytest.raises(ValidationError) as exc_dsig:
        extract_source_text("bad.docx", b"notzip", max_bytes=1000, max_chars=1000, max_pdf_pages=5)
    assert exc_dsig.value.code == "invalid_docx_signature"

    # DOCX missing word/document.xml
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("hello.txt", "nope")
    with pytest.raises(ValidationError) as exc_dcor:
        extract_source_text(
            "bad2.docx", zbuf.getvalue(), max_bytes=10_000, max_chars=1000, max_pdf_pages=5
        )
    assert exc_dcor.value.code == "corrupt_docx"

    # DOCX empty content
    empty_doc = DocxDocument()
    ebuf = io.BytesIO()
    empty_doc.save(ebuf)
    with pytest.raises(ValidationError) as exc_demp:
        extract_source_text(
            "empty.docx", ebuf.getvalue(), max_bytes=100_000, max_chars=1000, max_pdf_pages=5
        )
    assert exc_demp.value.code == "empty_docx"
    # DOCX text too large
    big_doc = DocxDocument()
    big_doc.add_paragraph("x" * 200)
    bbuf = io.BytesIO()
    big_doc.save(bbuf)
    with pytest.raises(PayloadTooLargeError):
        extract_source_text(
            "big.docx", bbuf.getvalue(), max_bytes=100_000, max_chars=50, max_pdf_pages=5
        )
