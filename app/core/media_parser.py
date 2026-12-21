from __future__ import annotations

import base64
from dataclasses import dataclass

from app.config import get_settings
from app.core.guardrails import redact_pii_with_count
from app.core.resume_parser import ResumeParseError, parse_resume_bytes

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass(frozen=True)
class ParsedMedia:
    filename: str
    media_kind: str        # "document" | "image"
    mime_type: str
    text: str = ""
    image_b64: str = ""
    pii_redacted_count: int = 0


def parse_uploaded_media(filename: str, raw: bytes) -> ParsedMedia:
    """In-memory parser for PDF, DOCX, TXT, MD, PNG, JPG, WEBP with strict PII scrubbing."""
    max_bytes = get_settings().max_resume_upload_mb * 1024 * 1024
    if not raw:
        raise ResumeParseError("empty_file", "Uploaded file is empty.")
    if len(raw) > max_bytes:
        raise ResumeParseError("file_too_large", f"Max file size is {get_settings().max_resume_upload_mb} MB.")

    lower = (filename or "").lower()
    if lower.endswith((".pdf", ".docx")):
        doc = parse_resume_bytes(filename, raw)
        cleaned, pii_count = redact_pii_with_count(doc.text)
        mime = "application/pdf" if lower.endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return ParsedMedia(filename=filename, media_kind="document", mime_type=mime, text=cleaned, pii_redacted_count=pii_count)

    if lower.endswith((".txt", ".md")):
        try:
            text = raw.decode("utf-8", errors="replace").strip()[:6000]
        except Exception as exc:
            raise ResumeParseError("invalid_text", "Could not decode text file.") from exc
        cleaned, pii_count = redact_pii_with_count(text)
        return ParsedMedia(filename=filename, media_kind="document", mime_type="text/plain", text=cleaned, pii_redacted_count=pii_count)

    if lower.endswith(".png"):
        if not raw.startswith(_PNG_MAGIC):
            raise ResumeParseError("invalid_mime", "Invalid PNG signature.")
        return ParsedMedia(filename=filename, media_kind="image", mime_type="image/png", image_b64=base64.b64encode(raw).decode("ascii"))

    if lower.endswith((".jpg", ".jpeg")):
        if not raw.startswith(_JPEG_MAGIC):
            raise ResumeParseError("invalid_mime", "Invalid JPEG signature.")
        return ParsedMedia(filename=filename, media_kind="image", mime_type="image/jpeg", image_b64=base64.b64encode(raw).decode("ascii"))

    if lower.endswith(".webp"):
        if not (raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"):
            raise ResumeParseError("invalid_mime", "Invalid WEBP signature.")
        return ParsedMedia(filename=filename, media_kind="image", mime_type="image/webp", image_b64=base64.b64encode(raw).decode("ascii"))

    raise ResumeParseError("unsupported_type", "Supported files: PDF, DOCX, TXT, MD, PNG, JPG, WEBP (max 5 MB).")
