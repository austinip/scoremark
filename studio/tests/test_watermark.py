import io
import tempfile
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import fitz
import numpy as np
from django.test import SimpleTestCase, override_settings
from PIL import Image, ImageEnhance, ImageFilter

from studio.services.investigate import investigate_file
from studio.services.watermark import PDFProcessingError, create_watermarked_pdf

from .utils import make_score_pdf


@override_settings(
    WATERMARK_HMAC_KEYS={1: "test-watermark-key-which-is-deliberately-long-123456789"},
    WATERMARK_ACTIVE_KEY_VERSION=1,
    EDGE_MARK_GRAY=0.68,
)
class WatermarkTests(SimpleTestCase):
    def _copy(self):
        return SimpleNamespace(
            id=uuid.uuid4(), forensic_id=5_481_239_887_123, buyer_name="Alex Musician", order_id="ORDER-1042", purchase_date=date(2026, 8, 14), licensed_copies=3, mark_style="compact", mark_placement="auto", mark_size="small", format_version=1
        )

    def test_preserves_pages_and_identifies_intact_pdf(self):
        with tempfile.TemporaryDirectory() as temp:
            source, output = Path(temp) / "source.pdf", Path(temp) / "output.pdf"
            make_score_pdf(source, pages=2)
            buyer_copy = self._copy()
            result = create_watermarked_pdf(source, output, buyer_copy)
            self.assertEqual(result.page_count, 2)
            self.assertGreaterEqual(result.forensic_tiles, result.page_count)
            decoded = investigate_file(output)
            self.assertEqual(decoded.state, "identified")
            self.assertEqual(decoded.copy_id, buyer_copy.forensic_id)
            with fitz.open(source) as before, fitz.open(output) as after:
                self.assertEqual(before.page_count, after.page_count)
                self.assertEqual(before[0].rect, after[0].rect)
                self.assertIn("3 copies", after[0].get_text())
                before_pix = before[0].get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csGRAY, alpha=False)
                after_pix = after[0].get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csGRAY, alpha=False)
                before_gray = np.frombuffer(before_pix.samples, dtype=np.uint8).reshape(before_pix.height, before_pix.width)
                after_gray = np.frombuffer(after_pix.samples, dtype=np.uint8).reshape(after_pix.height, after_pix.width)
                # The entire score body is byte-for-byte unchanged after rendering.
                self.assertTrue(np.array_equal(before_gray[90:-90], after_gray[90:-90]))

    def test_recovers_from_rendered_screenshot(self):
        with tempfile.TemporaryDirectory() as temp:
            source, output = (Path(temp) / name for name in ("source.pdf", "output.pdf"))
            make_score_pdf(source, pages=1)
            buyer_copy = self._copy()
            create_watermarked_pdf(source, output, buyer_copy)
            with fitz.open(output) as document:
                pix = document[0].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), colorspace=fitz.csRGB, alpha=False)
                image = Image.open(io.BytesIO(pix.tobytes("png")))
                width, height = image.size
                variants = {
                    "jpeg": image,
                    "rotated": image.rotate(1.5, expand=True, fillcolor="white"),
                    "print_like": ImageEnhance.Contrast(
                        image.convert("L").filter(ImageFilter.GaussianBlur(.55))
                    ).enhance(.88),
                }
                for name, variant in variants.items():
                    screenshot = Path(temp) / f"{name}.jpg"
                    variant.convert("RGB").save(screenshot, quality=78, optimize=True)
                    with self.subTest(transform=name):
                        decoded = investigate_file(screenshot)
                        self.assertEqual(decoded.state, "identified", decoded.evidence)
                        self.assertEqual(decoded.copy_id, buyer_copy.forensic_id)

                cropped = image.crop((int(width * .08), int(height * .08), int(width * .92), int(height * .92)))
                cropped_path = Path(temp) / "margin-cropped.jpg"
                cropped.save(cropped_path, quality=82, optimize=True)
                self.assertEqual(investigate_file(cropped_path).state, "inconclusive")

                downscaled = image.resize((int(width * .55), int(height * .55)), Image.Resampling.LANCZOS)
                downscaled_path = Path(temp) / "heavily-downscaled.jpg"
                downscaled.save(downscaled_path, quality=78, optimize=True)
                self.assertEqual(investigate_file(downscaled_path).state, "inconclusive")

    def test_unrelated_image_is_inconclusive(self):
        with tempfile.TemporaryDirectory() as temp:
            screenshot = Path(temp) / "unrelated.png"
            Image.new("L", (1000, 1400), color=255).save(screenshot)
            decoded = investigate_file(screenshot)
            self.assertEqual(decoded.state, "inconclusive")

    def test_dense_edge_is_rejected_instead_of_covering_music(self):
        with tempfile.TemporaryDirectory() as temp:
            source, output = Path(temp) / "dense.pdf", Path(temp) / "output.pdf"
            document = fitz.open()
            page = document.new_page(width=612, height=792)
            page.draw_rect(page.rect, color=None, fill=(0, 0, 0))
            document.save(source)
            document.close()
            with self.assertRaisesRegex(PDFProcessingError, "no clear margin"):
                create_watermarked_pdf(source, output, self._copy())

    def test_configurable_styles_sizes_and_vertical_placements(self):
        combinations = [
            ("compact", "left", "tiny"),
            ("compact", "right", "regular"),
            ("qr", "top", "tiny"),
            ("qr", "left", "small"),
        ]
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.pdf"
            make_score_pdf(source, pages=1)
            for index, (style, placement, size) in enumerate(combinations):
                buyer_copy = self._copy()
                buyer_copy.mark_style = style
                buyer_copy.mark_placement = placement
                buyer_copy.mark_size = size
                with self.subTest(style=style, placement=placement, size=size):
                    result = create_watermarked_pdf(source, Path(temp) / f"output-{index}.pdf", buyer_copy)
                    self.assertEqual(result.page_count, 1)
