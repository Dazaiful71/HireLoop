"""Turn an uploaded resume file (PDF, image or plain text) into raw text."""

import io

from pypdf import PdfReader

PDF_TYPES = {"application/pdf"}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
TEXT_TYPES = {"text/plain"}


class ExtractionError(Exception):
    pass


def _clean(text: str) -> str:
    # Excel/Word exports often start with a UTF-8 byte-order mark and use CRLF line endings.
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def _from_pdf(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:  # pypdf raises many different error types on broken files
        raise ExtractionError(f"Could not read PDF: {exc}") from exc


def _ocr(image) -> str:
    try:
        import pytesseract
    except ImportError as exc:
        raise ExtractionError("OCR is not installed on this server") from exc
    try:
        return pytesseract.image_to_string(image)
    except pytesseract.TesseractNotFoundError as exc:
        raise ExtractionError("Tesseract OCR binary not found; run the Docker image or install tesseract") from exc
    except Exception as exc:
        raise ExtractionError(f"Could not OCR image: {exc}") from exc


def _from_image(data: bytes) -> str:
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
    except ImportError as exc:
        raise ExtractionError("OCR is not installed on this server") from exc
    except Exception as exc:
        raise ExtractionError(f"Could not open image: {exc}") from exc
    return _ocr(image)


MAX_OCR_PAGES = 4  # resumes are 1-2 pages; this caps the cost of OCR on a long scanned document


def _ocr_pdf(data: bytes) -> str:
    """Scanned PDFs hold pictures of pages, not text. Render each page to an image and OCR it."""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ExtractionError("PDF rendering is not installed on this server") from exc
    try:
        pdf = pdfium.PdfDocument(data)
        pages = []
        for index in range(min(len(pdf), MAX_OCR_PAGES)):
            # scale=2 is about 144 DPI: sharp enough for Tesseract, small enough to stay fast.
            image = pdf[index].render(scale=2).to_pil()
            pages.append(_ocr(image))
        return "\n".join(pages)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"Could not read scanned PDF: {exc}") from exc


def file_kind(content_type: str, filename: str = "") -> str:
    """"pdf", "image" or "text"; raises ExtractionError for anything else. Cheap, so uploads can be
    checked before they are queued for (slow) extraction in the background."""
    content_type = (content_type or "").lower()
    name = filename.lower()
    if content_type in PDF_TYPES or name.endswith(".pdf"):
        return "pdf"
    if content_type in IMAGE_TYPES or name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return "image"
    if content_type in TEXT_TYPES or name.endswith(".txt"):
        return "text"
    raise ExtractionError("Unsupported file type. Upload a PDF, PNG/JPG image or .txt file.")


def extract_text(data: bytes, content_type: str, filename: str = "") -> str:
    kind = file_kind(content_type, filename)

    if kind == "pdf":
        text = _from_pdf(data)
        if not text.strip():
            # No text layer: a scanned resume. Read the page images with OCR instead of refusing it.
            text = _ocr_pdf(data)
            if not text.strip():
                raise ExtractionError("No readable text found in this PDF, even with OCR. Is the scan blank or blurry?")
    elif kind == "image":
        text = _from_image(data)
    else:
        text = data.decode("utf-8", errors="replace")

    text = _clean(text)
    if not text:
        raise ExtractionError("No readable text found in the file")
    return text
