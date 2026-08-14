import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

import fitz
import numpy as np
import qrcode
from django.conf import settings
from PIL import Image
from reportlab.graphics.barcode.code128 import Code128

from .tokens import issue_token, verify_token


class PDFProcessingError(ValueError):
    pass


@dataclass(frozen=True)
class WatermarkResult:
    input_sha256: str
    output_sha256: str
    page_count: int
    visible_pages: int
    forensic_tiles: int
    token: str


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _render_gray(page, dpi=72):
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def _ink_score(page, source, rect):
    sx, sy = source.shape[1] / page.rect.width, source.shape[0] / page.rect.height
    crop = source[
        max(0, int(rect.y0 * sy)):min(source.shape[0], int(np.ceil(rect.y1 * sy))),
        max(0, int(rect.x0 * sx)):min(source.shape[1], int(np.ceil(rect.x1 * sx))),
    ]
    if not crop.size:
        return 1.0
    return float(np.mean(crop < 238) + 3 * np.mean(crop < 110))


SIZE_PROFILES = {
    "tiny": {"bar_height": 6.0, "bar_widths": (0.48, 0.44, 0.40, 0.36), "qr": 24.0},
    "small": {"bar_height": 6.5, "bar_widths": (0.55, 0.50, 0.45, 0.40), "qr": 28.0},
    "regular": {"bar_height": 9.0, "bar_widths": (0.70, 0.62, 0.55, 0.48), "qr": 38.0},
}


def _make_barcode(token, max_width, size):
    # A compact Code 128 edge mark is visually a thin printer's rule rather
    # than a square code. It remains vector-sharp in the output PDF.
    payload = token.removeprefix("SM3-")
    profile = SIZE_PROFILES[size]
    for bar_width in profile["bar_widths"]:
        barcode = Code128(
            payload,
            barWidth=bar_width,
            barHeight=profile["bar_height"],
            quiet=True,
            lquiet=6.0,
            rquiet=6.0,
        )
        barcode._calculate()
        if barcode.width <= max_width:
            return barcode
    raise PDFProcessingError("This page is too narrow to carry the print-safe edge mark.")


def _placement_candidates(page, mark_width, mark_height, placement):
    width, height = page.rect.width, page.rect.height
    candidates = {
        "top": [
            ("horizontal", fitz.Rect(16, 7, 16 + mark_width, 7 + mark_height)),
            ("horizontal", fitz.Rect(width - 16 - mark_width, 7, width - 16, 7 + mark_height)),
        ],
        "bottom": [
            ("horizontal", fitz.Rect(16, height - 25 - mark_height, 16 + mark_width, height - 25)),
            ("horizontal", fitz.Rect(width - 16 - mark_width, height - 25 - mark_height, width - 16, height - 25)),
        ],
        "left": [
            ("vertical", fitz.Rect(7, height * .14, 7 + mark_height, height * .14 + mark_width)),
            ("vertical", fitz.Rect(7, height * .62, 7 + mark_height, height * .62 + mark_width)),
        ],
        "right": [
            ("vertical", fitz.Rect(width - 7 - mark_height, height * .14, width - 7, height * .14 + mark_width)),
            ("vertical", fitz.Rect(width - 7 - mark_height, height * .62, width - 7, height * .62 + mark_width)),
        ],
    }
    if placement == "auto":
        return [item for group in candidates.values() for item in group]
    return candidates[placement]


def _safe_machine_mark(page, source, token, style, placement, size):
    if size not in SIZE_PROFILES:
        raise PDFProcessingError("Unknown mark size.")
    if style == "compact":
        barcode = _make_barcode(token, max(page.rect.width, page.rect.height) * 0.45, size)
        mark_width, mark_height = barcode.width, barcode.barHeight
        payload = barcode
    elif style == "qr":
        mark_width = mark_height = SIZE_PROFILES[size]["qr"]
        payload = _qr_png(token)
    else:
        raise PDFProcessingError("Unknown mark style.")

    candidates = _placement_candidates(page, mark_width, mark_height, placement)
    scored = [(_ink_score(page, source, rect + (-3, -3, 3, 3)), orientation, rect) for orientation, rect in candidates]
    score, orientation, rect = min(scored, key=lambda item: item[0])
    if score > 0.025:
        raise PDFProcessingError(
            "A page has no clear margin at the selected mark placement. "
            "Choose Automatic or another edge, reduce the size, or export with a larger blank margin."
        )
    return {"style": style, "orientation": orientation, "rect": rect, "payload": payload}


def _draw_barcode(page, barcode, rect, orientation):
    barcode._calculate()
    cursor = (rect.x0 if orientation == "horizontal" else rect.y0) + barcode.lquiet
    gray = settings.EDGE_MARK_GRAY
    for symbol in barcode.decomposed:
        width = (ord(symbol.lower()) - ord("a") + 1) * barcode.barWidth
        if symbol.isupper():
            if orientation == "horizontal":
                bar_rect = fitz.Rect(cursor, rect.y0, cursor + width, rect.y1)
            else:
                bar_rect = fitz.Rect(rect.x0, cursor, rect.x1, cursor + width)
            page.draw_rect(
                bar_rect,
                color=None,
                fill=(gray, gray, gray),
                overlay=True,
            )
        cursor += width


def _qr_png(token):
    # SM3's numeric body fits a smaller QR symbol than the human-readable
    # prefixed token. The investigator restores the prefix after decoding.
    payload = token.removeprefix("SM3-")
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=6, border=3)
    qr.add_data(payload)
    qr.make(fit=True)
    mask = np.array(qr.make_image(fill_color="black", back_color="white").convert("L")) < 128
    rgba = np.zeros((*mask.shape, 4), dtype=np.uint8)
    shade = round(settings.EDGE_MARK_GRAY * 255)
    rgba[..., :3] = shade
    rgba[..., 3] = np.where(mask, 255, 0).astype(np.uint8)
    stream = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(stream, format="PNG", optimize=True)
    return stream.getvalue()


def _draw_machine_mark(page, mark):
    if mark["style"] == "compact":
        _draw_barcode(page, mark["payload"], mark["rect"], mark["orientation"])
    else:
        page.insert_image(mark["rect"], stream=mark["payload"], overlay=True, keep_proportion=True)


def _safe_visible_rect(page, source, excluded=None):
    width, height = page.rect.width, page.rect.height
    candidates = [
        fitz.Rect(28, height - 18, width - 28, height - 6),
        fitz.Rect(28, 6, width - 28, 18),
    ]
    scored = []
    for rect in candidates:
        if excluded and rect.intersects(excluded + (-3, -3, 3, 3)):
            continue
        scored.append((_ink_score(page, source, rect), rect))
    if not scored:
        return None
    score, rect = min(scored, key=lambda item: item[0])
    return rect if score <= 0.018 else None


def _clean_visible_value(value):
    return " ".join(str(value).replace("|", " ").split())


def _write_metadata(document, token):
    metadata = document.metadata or {}
    existing = metadata.get("keywords", "").strip()
    marker = f"PHW:{token}"
    metadata["keywords"] = f"{existing}; {marker}".strip("; ")
    metadata["producer"] = "Music-Safe Watermark Studio"
    document.set_metadata(metadata)


def create_watermarked_pdf(input_path, output_path, buyer_copy):
    input_path, output_path = Path(input_path), Path(output_path)
    input_hash = sha256_file(input_path)
    try:
        document = fitz.open(input_path)
    except Exception as exc:
        raise PDFProcessingError("The PDF is corrupt or unsupported.") from exc
    try:
        if document.needs_pass or document.is_encrypted:
            raise PDFProcessingError("Password-protected PDFs are not supported. Export an unlocked final PDF.")
        if document.page_count == 0:
            raise PDFProcessingError("The PDF has no pages.")
        if document.page_count > settings.MAX_PDF_PAGES:
            raise PDFProcessingError(f"The PDF exceeds the {settings.MAX_PDF_PAGES}-page limit.")
        signature_flags = document.get_sigflags()
        if signature_flags and signature_flags > 0:
            raise PDFProcessingError("Digitally signed PDFs cannot be modified safely. Export an unsigned final PDF.")

        token = issue_token(buyer_copy.forensic_id)
        label = "Licensed to {} | Order {} | {} | {} cop{}".format(
            _clean_visible_value(buyer_copy.buyer_name),
            _clean_visible_value(buyer_copy.order_id),
            buyer_copy.purchase_date.isoformat(),
            buyer_copy.licensed_copies,
            "y" if buyer_copy.licensed_copies == 1 else "ies",
        )
        visible_pages = 0
        mark_total = 0
        for page in document:
            source = _render_gray(page, dpi=72)
            mark = _safe_machine_mark(
                page,
                source,
                token,
                buyer_copy.mark_style,
                buyer_copy.mark_placement,
                buyer_copy.mark_size,
            )
            _draw_machine_mark(page, mark)
            mark_total += 1

            visible_rect = _safe_visible_rect(page, source, excluded=mark["rect"])
            if visible_rect:
                spare = page.insert_textbox(
                    visible_rect,
                    label,
                    fontname="helv",
                    fontsize=6.2,
                    color=(0.43, 0.43, 0.43),
                    align=fitz.TEXT_ALIGN_CENTER,
                    overlay=True,
                )
                if spare >= 0:
                    visible_pages += 1

        _write_metadata(document, token)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        document.save(output_path, garbage=4, deflate=True, clean=True)
    finally:
        document.close()

    qa = validate_output(input_path, output_path, token)
    return WatermarkResult(
        input_sha256=input_hash,
        output_sha256=sha256_file(output_path),
        page_count=qa["page_count"],
        visible_pages=visible_pages,
        forensic_tiles=mark_total,
        token=token,
    )


def validate_output(input_path, output_path, expected_token):
    from .investigate import decode_image_array

    source = fitz.open(input_path)
    output = fitz.open(output_path)
    try:
        if output.page_count != source.page_count:
            raise PDFProcessingError("Output QA failed: page count changed.")
        marker = f"PHW:{expected_token}"
        if marker not in (output.metadata or {}).get("keywords", ""):
            raise PDFProcessingError("Output QA failed: signed metadata marker is missing.")
        verify_token(expected_token)
        sample_indexes = sorted({0, source.page_count // 2, source.page_count - 1})
        worst_dark_change = 0.0
        for index in sample_indexes:
            source_page, output_page = source[index], output[index]
            if any(abs(a - b) > 0.01 for a, b in zip(source_page.rect, output_page.rect)):
                raise PDFProcessingError("Output QA failed: page dimensions changed.")
            before = _render_gray(source_page, dpi=200).astype(np.int16)
            after = _render_gray(output_page, dpi=200).astype(np.int16)
            if before.shape != after.shape:
                raise PDFProcessingError("Output QA failed: rendered page dimensions changed.")
            notation = before < 100
            dark_change = float(np.mean(np.abs(after[notation] - before[notation]))) if np.any(notation) else 0.0
            worst_dark_change = max(worst_dark_change, dark_change)
            decoded = decode_image_array(after.astype(np.uint8))
            if expected_token not in {token for token, _ in decoded}:
                raise PDFProcessingError(f"Output QA failed: page {index + 1} edge mark was not recoverable.")
        if worst_dark_change > 0.25:
            raise PDFProcessingError("Output QA failed: notation pixels changed beyond the safety threshold.")
        return {"page_count": output.page_count, "worst_dark_change": worst_dark_change}
    finally:
        source.close()
        output.close()
