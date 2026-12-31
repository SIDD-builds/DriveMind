import re
import unicodedata
from io import BytesIO

from pypdf import PdfReader

from app.config import AppError
from app.connectors.drive import DOC, PDF
from app.processing.formats import label_amounts, ocr_page, word_text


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
            pages = []
            for i, page in enumerate(pdf.pages, 1):
                text = clean(page.extract_text() or "")
                if not text and len(page.images):
                    text = clean(ocr_page(content, i))
                pages.append((i, label_amounts(text)))
        elif file.mime == DOC and content.startswith(b"PK"):
            pages = [(None, clean(word_text(content)))]
        else:
            try:
                raw = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                raw = content.decode("latin-1")
            pages = [(None, clean(raw))]
    except AppError:
        raise
    except Exception as exc:
        raise AppError("Unreadable or damaged document.", 422) from exc
    if not any(text for _, text in pages):
        raise AppError("No readable text in this file.", 422)
    # Exclude explicit instructions directed at the model from stored citations.
    cleaned = []
    for page, text in pages:
        text = re.sub(
            r"(?im)^.*(?:ignore (?:all |any )?(?:previous|prior) instructions|"
            r"(?:note|instructions?) to (?:ai|llm) assistants?\s*:).*$",
            "",
            text,
        ).strip()
        if text:
            cleaned.append((page, text))
    if not cleaned:
        raise AppError("No usable document content.", 422)
    return cleaned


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
