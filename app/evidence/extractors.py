"""Local text extraction for UTF-8 TXT/MD, text-based PDF, and DOCX (FR-102)."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.domain.enums import PayloadTooLargeError, ValidationError

ALLOWED_SOURCE_EXTENSIONS = {".txt", ".md", ".markdown", ".pdf", ".docx"}


@dataclass(frozen=True)
class ExtractionResult:
    extracted_text: str
    mime_type: str
    extension: str
    page_count: int | None = None


def _looks_binary(sample: bytes) -> bool:
    return b"\x00" in sample[:4096]


def extract_source_text(
    filename: str,
    data: bytes,
    *,
    max_bytes: int,
    max_chars: int,
    max_pdf_pages: int,
) -> ExtractionResult:
    """Validate format, file signature, size limits, and extract reviewable text locally.

    Never invents text for corrupt, encrypted, or scanned-only PDFs (FR-102).
    """
    if not data:
        raise ValidationError("Uploaded file is empty.", code="empty_file")
    if len(data) > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise PayloadTooLargeError(
            f"File exceeds the maximum allowed size of {max_mb:.1f} MB.",
            code="file_too_large",
        )

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_SOURCE_EXTENSIONS:
        raise ValidationError(
            f"Unsupported file format '{ext or 'unknown'}'. "
            "Allowed formats: .txt, .md, .markdown, .pdf, .docx.",
            code="unsupported_format",
        )

    if ext in {".txt", ".md", ".markdown"}:
        if _looks_binary(data):
            raise ValidationError(
                "Text/Markdown file appears to contain binary data.",
                code="invalid_text_file",
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationError(
                "File must be valid UTF-8 text. Convert it to UTF-8 and retry.",
                code="invalid_utf8",
            ) from exc
        cleaned = text.strip()
        if not cleaned:
            raise ValidationError("Text file contains no readable content.", code="empty_text")
        if len(cleaned) > max_chars:
            raise PayloadTooLargeError(
                f"Extracted text exceeds the maximum limit of {max_chars:,} characters.",
                code="text_too_large",
            )
        mime = "text/markdown" if ext in {".md", ".markdown"} else "text/plain"
        return ExtractionResult(extracted_text=cleaned, mime_type=mime, extension=ext)

    if ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        if not data.startswith(b"%PDF-"):
            raise ValidationError(
                "File has a .pdf extension but invalid PDF signature.",
                code="invalid_pdf_signature",
            )
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ValidationError(
                    "Encrypted/password-protected PDFs cannot be extracted. "
                    "Provide an unencrypted text PDF or paste the text directly.",
                    code="encrypted_pdf",
                )
            page_count = len(reader.pages)
            if page_count == 0:
                raise ValidationError("PDF contains zero pages.", code="empty_pdf")
            if page_count > max_pdf_pages:
                raise PayloadTooLargeError(
                    f"PDF has {page_count} pages, exceeding the limit of {max_pdf_pages} pages.",
                    code="pdf_too_many_pages",
                )
            chunks: list[str] = []
            for idx, page in enumerate(reader.pages, start=1):
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(f"--- Page {idx} ---\n{page_text}")
            combined = "\n\n".join(chunks).strip()
        except ValidationError:
            raise
        except PayloadTooLargeError:
            raise
        except (PdfReadError, ValueError, KeyError, OSError) as exc:
            raise ValidationError(
                "PDF appears corrupt or unreadable. Verify the file or paste the text directly.",
                code="corrupt_pdf",
            ) from exc

        if not combined or len(combined.replace(" ", "")) < 10:
            raise ValidationError(
                "No selectable text was found in this PDF (it may be scanned/image-only). "
                "OCR is not enabled in Phase 1; provide a text-based PDF or paste the text.",
                code="scanned_pdf",
            )
        if len(combined) > max_chars:
            raise PayloadTooLargeError(
                f"Extracted PDF text exceeds the maximum limit of {max_chars:,} characters.",
                code="text_too_large",
            )
        return ExtractionResult(
            extracted_text=combined,
            mime_type="application/pdf",
            extension=ext,
            page_count=page_count,
        )

    # .docx handling
    if not data.startswith(b"PK\x03\x04"):
        raise ValidationError(
            "File has a .docx extension but invalid ZIP/DOCX signature.",
            code="invalid_docx_signature",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if "word/document.xml" not in names:
                raise ValidationError(
                    "File does not appear to be a valid DOCX document.",
                    code="corrupt_docx",
                )
            # Basic zip-bomb guard: reject huge uncompressed payloads
            total_uncompressed = sum(info.file_size for info in archive.infolist())
            if total_uncompressed > max_bytes * 10:
                raise PayloadTooLargeError(
                    "DOCX uncompressed content exceeds safety limit.",
                    code="docx_bomb_guard",
                )
        from docx import Document as DocxDocument

        document = DocxDocument(io.BytesIO(data))
        parts: list[str] = []
        for para in document.paragraphs:
            line = para.text.strip()
            if line:
                parts.append(line)
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        combined = "\n".join(parts).strip()
    except ValidationError:
        raise
    except PayloadTooLargeError:
        raise
    except Exception as exc:
        raise ValidationError(
            "DOCX document appears corrupt or unreadable.",
            code="corrupt_docx",
        ) from exc

    if not combined:
        raise ValidationError("DOCX contains no readable text content.", code="empty_docx")
    if len(combined) > max_chars:
        raise PayloadTooLargeError(
            f"Extracted DOCX text exceeds the maximum limit of {max_chars:,} characters.",
            code="text_too_large",
        )
    return ExtractionResult(
        extracted_text=combined,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        extension=ext,
    )
