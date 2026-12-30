import re
import unicodedata
from io import BytesIO

from pypdf import PdfReader

from app.config import AppError
from app.connectors.drive import PDF


def clean(raw):
    raw = (
        unicodedata.normalize("NFC", raw)
        .replace("\x00", "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    raw = re.sub(r"[^\S\n]+", " ", raw)
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def extract(file, content):
    try:
        if file.mime == PDF:
            pdf = PdfReader(BytesIO(content))
            if pdf.is_encrypted:
                raise AppError("Password-protected PDF.", 422)
            pages = [(i, clean(page.extract_text() or "")) for i, page in enumerate(pdf.pages, 1)]
        else:
            pages = [(None, clean(content.decode("utf-8-sig")))]
    except AppError:
        raise
    except Exception as exc:
        raise AppError("Unreadable PDF or invalid UTF-8 text.", 422) from exc
    if not any(text for _, text in pages):
        raise AppError("No readable text. Scanned PDFs require OCR.", 422)
    return pages


def chunks(pages, size=1400, overlap=200):
    """Prefer paragraphs, then sentences and words. Keep citations page-local."""
    if not 0 <= overlap < size // 2:
        raise ValueError("Overlap must be smaller than half the window")
    boundaries = ("\n\n", "\n", ". ", "? ", "! ", " ")
    for page, text in pages:
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):
                for sep in boundaries:
                    cut = text.rfind(sep, start + size // 2, end)
                    if cut >= 0:
                        end = cut + len(sep)
                        break
            part = text[start:end].strip()
            if part:
                yield page, part
            if end == len(text):
                break
            start = end - overlap
            if overlap and not text[start - 1].isspace():
                pos = text.find(" ", start, end)
                if pos != -1:
                    start = pos + 1
