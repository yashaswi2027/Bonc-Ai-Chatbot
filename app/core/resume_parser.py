from __future__ import annotations

import io
from dataclasses import dataclass

from docx import Document
from pypdf import PdfReader

from app.config import get_settings

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_MAX_PAGES = 10


class ResumeParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedResume:
    filename: str
    file_type: str
    pages: int
    text: str


def parse_resume_bytes(filename: str, raw: bytes) -> ParsedResume:
    """In-memory PDF/DOCX resume text extraction with magic-byte, size, and page checks."""
    max_bytes = get_settings().max_resume_upload_mb * 1024 * 1024
    if not raw:
        raise ResumeParseError("empty_file", "Uploaded file is empty.")
    if len(raw) > max_bytes:
        raise ResumeParseError("file_too_large", f"PDF/DOCX only, max {get_settings().max_resume_upload_mb} MB.")

    lower = (filename or "").lower()
    if lower.endswith(".pdf"):
        if not raw.startswith(_PDF_MAGIC):
            raise ResumeParseError("invalid_mime", "Invalid PDF magic bytes. Please upload a real unlocked PDF.")
        try:
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                raise ResumeParseError("encrypted_pdf", "PDF/DOCX only, max 5 MB, unlocked.")
            if len(reader.pages) > _MAX_PAGES:
                raise ResumeParseError("too_many_pages", f"Resume exceeds {_MAX_PAGES} pages.")
            text = "\n".join((page.extract_text() or "").strip() for page in reader.pages).strip()
            pages = len(reader.pages)
        except ResumeParseError:
            raise
        except Exception:
            raise ResumeParseError("corrupt_pdf", "Could not read PDF file. Ensure it is unlocked and not corrupt.")
        if len(text) < 50:
            raise ResumeParseError(
                "scanned_pdf",
                "This looks like a scanned/image-only PDF (under 50 extracted characters). Please upload a text-based PDF or paste your resume text.",
            )
        return ParsedResume(filename=filename, file_type="pdf", pages=pages, text=text[:6000])

    if lower.endswith(".docx"):
        if not raw.startswith(_ZIP_MAGIC):
            raise ResumeParseError("invalid_mime", "Invalid DOCX file signature.")
        try:
            doc = Document(io.BytesIO(raw))
            parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            text = "\n".join(parts).strip()
        except Exception:
            raise ResumeParseError("corrupt_docx", "Could not read DOCX file.")
        if len(text) < 50:
            raise ResumeParseError("empty_docx", "Resume text is too short (under 50 characters).")
        return ParsedResume(filename=filename, file_type="docx", pages=1, text=text[:6000])

    raise ResumeParseError("unsupported_type", "PDF/DOCX only, max 5 MB, unlocked.")
