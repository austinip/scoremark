import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import fitz
import numpy as np
import zxingcpp
from PIL import Image, ImageOps

from .tokens import InvalidToken, verify_token


TOKEN_PATTERN = re.compile(r"(?:SM3-\d{36}|SM[12]-[A-Za-z0-9_-]+|PHW1-[A-Z2-7]+|(?<!\d)\d{36}(?!\d))")


@dataclass
class DecodeResult:
    state: str
    copy_id: object = None
    confidence: float = 0.0
    pages_examined: int = 0
    pages_decoded: int = 0
    evidence: dict = field(default_factory=dict)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_valid_tokens(strings):
    found = []
    for text in strings:
        if not text:
            continue
        for candidate in TOKEN_PATTERN.findall(text):
            if candidate.isdigit():
                candidate = "SM3-" + candidate
            if candidate.startswith("PHW1-"):
                candidate = candidate.upper()
            try:
                verified = verify_token(candidate)
            except InvalidToken:
                continue
            found.append((candidate, verified.forensic_id))
    return found


def _decode_variant(detector, image):
    values = []
    try:
        ok, decoded, _, _ = detector.detectAndDecodeMulti(image)
        if ok:
            values.extend(value for value in decoded if value)
    except (cv2.error, ValueError):
        pass
    try:
        value, _, _ = detector.detectAndDecode(image)
        if value:
            values.append(value)
    except cv2.error:
        pass
    return values


def _decode_legacy_qr(gray):
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_RGB2GRAY)
    if max(gray.shape) > 2600:
        ratio = 2600 / max(gray.shape)
        gray = cv2.resize(gray, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)
    detector = cv2.QRCodeDetector()
    clahe = cv2.createCLAHE(clipLimit=7.0, tileGridSize=(12, 12))
    background = cv2.GaussianBlur(gray, (0, 0), 13)
    residual = cv2.addWeighted(gray, 2.8, background, -1.8, 128)
    variants = [gray, clahe.apply(gray), cv2.normalize(residual, None, 0, 255, cv2.NORM_MINMAX)]
    for threshold in range(244, 255):
        _, binary = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
        variants.append(binary)
    strings = []
    for variant in variants:
        strings.extend(_decode_variant(detector, variant))
        # Local windows help the QR detector find low-contrast repeated marks.
        height, width = variant.shape[:2]
        for y0, y1 in ((0, height // 2), (height // 2, height), (height // 4, 3 * height // 4)):
            for x0, x1 in ((0, width // 2), (width // 2, width), (width // 4, 3 * width // 4)):
                crop = variant[y0:y1, x0:x1]
                if min(crop.shape) >= 100:
                    strings.extend(_decode_variant(detector, crop))
    # The same tile is often found by several enhancement passes. Count a token
    # once per image/page so confidence reflects independent page evidence.
    unique = {}
    for token, copy_id in _extract_valid_tokens(strings):
        unique[token] = (token, copy_id)
    return list(unique.values())


def _decode_edge_barcode(gray):
    height, width = gray.shape[:2]
    regions = [(gray, False)]
    edge_height = max(80, int(height * 0.18))
    for band in (gray[:edge_height], gray[-edge_height:]):
        regions.extend(((band, True), (band[:, :width // 2], True), (band[:, width // 2:], True)))
    edge_width = max(80, int(width * 0.18))
    for band in (gray[:, :edge_width], gray[:, -edge_width:]):
        regions.extend(((band, True), (band[:height // 2], True), (band[height // 2:], True)))

    strings = []
    for region, is_edge in regions:
        variants = [region]
        if is_edge or min(region.shape[:2]) < 180:
            variants.append(cv2.resize(region, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
        normalized = cv2.normalize(region, None, 0, 255, cv2.NORM_MINMAX)
        variants.append(normalized)
        _, binary = cv2.threshold(normalized, 215, 255, cv2.THRESH_BINARY)
        variants.append(binary)
        for variant in variants:
            try:
                barcodes = zxingcpp.read_barcodes(
                    variant,
                    formats=zxingcpp.BarcodeFormat.Code128 | zxingcpp.BarcodeFormat.QRCode,
                    try_rotate=True,
                    try_downscale=True,
                )
            except (ValueError, RuntimeError):
                continue
            strings.extend(item.text for item in barcodes if item.text)
    return _extract_valid_tokens(strings)


def decode_image_array(gray):
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_RGB2GRAY)
    if max(gray.shape) > 3000:
        ratio = 3000 / max(gray.shape)
        gray = cv2.resize(gray, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)
    hits = _decode_edge_barcode(gray)
    if not hits:
        # Backward compatibility for copies produced by the former QR-tile format.
        hits = _decode_legacy_qr(gray)
    unique = {}
    for token, copy_id in hits:
        unique[token] = (token, copy_id)
    return list(unique.values())


def _page_gray(page, dpi=180):
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def _result_from_hits(hits, pages_examined, source):
    ids = Counter(int(forensic_id) for _, forensic_id in hits)
    if not ids:
        return DecodeResult(
            state="inconclusive",
            pages_examined=pages_examined,
            evidence={"source": source, "reason": "No authenticated forensic token was recovered."},
        )
    if len(ids) > 1:
        return DecodeResult(
            state="inconclusive",
            pages_examined=pages_examined,
            pages_decoded=len(hits),
            evidence={"source": source, "reason": "Conflicting authenticated copy IDs were recovered.", "candidate_count": len(ids)},
        )
    forensic_id = next(iter(ids))
    count = ids[forensic_id]
    confidence = 0.86 if count == 1 else 0.95 if count == 2 else 0.99
    return DecodeResult(
        state="identified",
        copy_id=forensic_id,
        confidence=confidence,
        pages_examined=pages_examined,
        pages_decoded=count,
        evidence={"source": source, "authenticated_pages": count},
    )


def investigate_file(path):
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        try:
            document = fitz.open(path)
        except Exception as exc:
            raise ValueError("The PDF is corrupt or unsupported.") from exc
        try:
            if document.needs_pass:
                raise ValueError("Password-protected PDFs cannot be investigated.")
            page_count = document.page_count
            metadata_hits = _extract_valid_tokens((document.metadata or {}).values())
            if metadata_hits:
                result = _result_from_hits(metadata_hits, page_count, "signed_pdf_metadata")
                result.confidence = 1.0 if result.state == "identified" else result.confidence
                return result
            hits = []
            for page in document:
                page_hits = decode_image_array(_page_gray(page))
                if page_hits:
                    hits.extend(page_hits[:1])
            return _result_from_hits(hits, page_count, "rendered_pdf_pages")
        finally:
            document.close()

    try:
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image).convert("L")
            gray = np.array(image)
    except Exception as exc:
        raise ValueError("The screenshot is corrupt or unsupported.") from exc
    return _result_from_hits(decode_image_array(gray), 1, "screenshot_pixels")
