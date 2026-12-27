"""Unit tests for local document extraction & validation (FR-102)."""

from __future__ import annotations

import io

import pytest
from app.domain.enums import PayloadTooLargeError, ValidationError
from app.evidence.extractors import extract_source_text
from docx import Document as DocxDocument


@pytest.mark.unit
def test_extract_utf8_markdown() -> None:
    res = extract_source_text(
        "req.md",
        b"# Login\nUsers sign in with email and password.",
        max_bytes=1024 * 1024,
        max_chars=10_000,
        max_pdf_pages=20,
    )
    assert res.mime_type == "text/markdown"
    assert "Users sign in" in res.extracted_text


@pytest.mark.unit
def test_extract_docx_with_table() -> None:
    doc = DocxDocument()
    doc.add_paragraph("Checkout Requirement")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Rule"
    table.cell(0, 1).text = "Discount capped at 20%"
    buf = io.BytesIO()
    doc.save(buf)

    res = extract_source_text(
        "checkout.docx",
        buf.getvalue(),
        max_bytes=1024 * 1024,
        max_chars=10_000,
        max_pdf_pages=20,
    )
    assert "Checkout Requirement" in res.extracted_text
    assert "Discount capped at 20%" in res.extracted_text


@pytest.mark.unit
def test_reject_unsupported_corrupt_and_oversized() -> None:
    with pytest.raises(ValidationError) as exc1:
        extract_source_text(
            "archive.zip", b"PK\x03\x04", max_bytes=1000, max_chars=1000, max_pdf_pages=5
        )
    assert exc1.value.code == "unsupported_format"

    with pytest.raises(ValidationError) as exc2:
        extract_source_text(
            "fake.pdf", b"not a pdf", max_bytes=1000, max_chars=1000, max_pdf_pages=5
        )
    assert exc2.value.code == "invalid_pdf_signature"

    with pytest.raises(ValidationError) as exc3:
        extract_source_text(
            "corrupt.pdf", b"%PDF-1.4\ngarbage", max_bytes=1000, max_chars=1000, max_pdf_pages=5
        )
    assert exc3.value.code == "corrupt_pdf"

    with pytest.raises(ValidationError) as exc4:
        extract_source_text(
            "bad.txt", b"\xff\xfe\x00\x00binary", max_bytes=1000, max_chars=1000, max_pdf_pages=5
        )
    assert exc4.value.code in {"invalid_text_file", "invalid_utf8"}

    with pytest.raises(PayloadTooLargeError):
        extract_source_text("big.txt", b"a" * 200, max_bytes=100, max_chars=1000, max_pdf_pages=5)


@pytest.mark.unit
def test_reject_scanned_blank_pdf() -> None:
    # Minimal valid 1-page PDF with zero text content
    blank_pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF"
    )
    with pytest.raises(ValidationError) as exc:
        extract_source_text(
            "scan.pdf", blank_pdf, max_bytes=100_000, max_chars=10_000, max_pdf_pages=10
        )
    assert exc.value.code == "scanned_pdf"
