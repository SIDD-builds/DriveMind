"""Recover table headers and image-only pages before splitting passages."""

import re
from functools import lru_cache
from io import BytesIO
from zipfile import ZipFile

from app.config import AppError


def word_text(content):
    from docx import Document
    from docx.table import Table

    with ZipFile(BytesIO(content)) as archive:
        if sum(f.file_size for f in archive.infolist()) > 80 * 1024**2:
            raise AppError("Google Docs export is too large.", 422)
    lines = []
    for block in Document(BytesIO(content)).iter_inner_content():
        if not isinstance(block, Table):
            lines.append(block.text)
            continue
        rows = [[cell.text.strip() for cell in row.cells] for row in block.rows]
        if rows:
            lines.append(" | ".join(rows[0]))
            for row in rows[1:]:
                lines.append(" | ".join(f"{k}: {v}" for k, v in zip(rows[0], row, strict=False)))
    return "\n".join(lines)


def label_amounts(text):
    """Keep currency columns attached to their row keys on dense PDF pages."""
    labels = []
    lines = []
    for line in text.splitlines():
        if re.search(r"\([A-Z]{3}\)", line):
            # Column names with their units, separated by the closing parenthesis.
            parts = re.findall(r"([^()]+?)\s*\(([A-Z]{3})\)", line)
            if len(parts) > 1:
                labels = [(parts[0][0].split()[-1], parts[0][1]), *parts[1:]]
        cells = line.rsplit(maxsplit=len(labels)) if labels else []
        if (
            len(cells) > 1
            and len(cells) == len(labels) + 1
            and all(re.fullmatch(r"[\d,]+(?:\.\d+)?", v) for v in cells[1:])
        ):
            line = " | ".join(
                [cells[0]]
                + [
                    f"{col.strip()}: {unit} {v}"
                    for (col, unit), v in zip(labels, cells[1:], strict=True)
                ]
            )
        lines.append(line)
    return "\n".join(lines)


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def ocr_page(content, number):
    try:
        import pypdfium2 as pdfium

        with pdfium.PdfDocument(content) as doc:
            page = doc[number - 1]
            scale = min(3.0, 2400 / max(page.get_size()))
            image = page.render(scale=scale).to_pil()
            result, _ = engine()(image)
            return "\n".join(item[1] for item in result or [])
    except Exception as exc:
        raise AppError("Could not OCR scanned PDF. Check OCR dependencies.", 422) from exc
