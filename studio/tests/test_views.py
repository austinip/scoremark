import csv
import io
import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from studio.models import BuyerCopy, ProcessingJob

from .utils import make_score_pdf


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="scoremark-tests-"),
    WATERMARK_HMAC_KEYS={1: "test-watermark-key-which-is-deliberately-long-123456789"},
    PROCESS_JOBS_EAGERLY=True,
    EDGE_MARK_GRAY=0.68,
)
class WorkflowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="a-very-long-password", is_staff=True)
        self.client.force_login(self.user)
        session = self.client.session
        session["otp_verified"] = True
        session.save()

    def test_dashboard_requires_otp(self):
        other = self.client_class()
        other.force_login(self.user)
        response = other.get(reverse("studio:dashboard"))
        self.assertRedirects(response, reverse("studio:login"))

    def test_generate_workflow_creates_download(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "score.pdf"
            make_score_pdf(source, pages=2)
            upload = SimpleUploadedFile("score.pdf", source.read_bytes(), content_type="application/pdf")
            response = self.client.post(reverse("studio:generate"), {
                "pdf": upload,
                "buyer_name": "Jordan Player",
                "purchase_date": date(2026, 8, 14),
                "licensed_copies": 4,
                "mark_style": "compact",
                "mark_placement": "auto",
                "mark_size": "small",
            })
        self.assertEqual(response.status_code, 302)
        buyer_copy = BuyerCopy.objects.get(buyer_name="Jordan Player")
        self.assertRegex(buyer_copy.order_id, r"^SC-20260814-[A-Z2-9]{6}$")
        self.assertEqual(buyer_copy.licensed_copies, 4)
        job = ProcessingJob.objects.get(copy=buyer_copy)
        self.assertEqual(job.status, ProcessingJob.Status.COMPLETE, job.error)
        self.assertTrue(job.output_file)
        self.assertTrue(job.preview_file)
        self.assertIsNone(buyer_copy.finalized_at)
        self.assertEqual(self.client.get(reverse("studio:download", args=[job.id])).status_code, 404)
        preview = self.client.get(reverse("studio:preview", args=[job.id]))
        self.assertContains(preview, "Check before exporting")
        approval = self.client.post(reverse("studio:approve_preview", args=[job.id]))
        self.assertEqual(approval.status_code, 302)
        buyer_copy.refresh_from_db()
        job.refresh_from_db()
        self.assertIsNotNone(buyer_copy.finalized_at)
        self.assertIsNotNone(job.approved_at)
        download = self.client.get(reverse("studio:download", args=[job.id]))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")

    def test_sold_registry_search_and_delete(self):
        BuyerCopy.objects.create(
            buyer_name="Unapproved Draft",
            order_id="SC-20260814-DRF234",
            purchase_date=date(2026, 8, 14),
        )
        record = BuyerCopy.objects.create(
            buyer_name="Taylor Violin",
            order_id="SC-20260814-ABC234",
            purchase_date=date(2026, 8, 14),
            licensed_copies=2,
            finalized_at=timezone.now(),
        )
        response = self.client.get(reverse("studio:sold_copies"), {"q": "ABC234"})
        self.assertContains(response, "Taylor Violin")
        all_records = self.client.get(reverse("studio:sold_copies"))
        self.assertContains(all_records, "Taylor Violin")
        self.assertNotContains(all_records, "Unapproved Draft")
        confirmation = self.client.get(reverse("studio:delete_copy", args=[record.id]))
        self.assertContains(confirmation, "Delete sold entry?")
        formula_record = BuyerCopy.objects.create(
            buyer_name="=2+2",
            order_id="SC-20260814-FRM234",
            purchase_date=date(2026, 8, 14),
            finalized_at=timezone.now(),
        )
        exported = self.client.get(reverse("studio:export_sold_copies"))
        self.assertEqual(exported.status_code, 200)
        self.assertIn("attachment", exported["Content-Disposition"])
        csv_text = b"".join(exported.streaming_content).decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        self.assertEqual(len(rows), 2)
        by_order = {row["order_id"]: row for row in rows}
        self.assertEqual(by_order[record.order_id]["buyer_name"], "Taylor Violin")
        self.assertEqual(by_order[record.order_id]["licensed_copies"], "2")
        self.assertEqual(by_order[record.order_id]["forensic_lookup_id"], f"FID-{record.forensic_id}")
        self.assertEqual(by_order[formula_record.order_id]["buyer_name"], "'=2+2")
        deleted = self.client.post(reverse("studio:delete_copy", args=[record.id]))
        self.assertRedirects(deleted, reverse("studio:sold_copies"))
        self.assertFalse(BuyerCopy.objects.filter(pk=record.id).exists())

    def test_preview_settings_can_be_regenerated_before_approval(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "score.pdf"
            make_score_pdf(source, pages=2)
            upload = SimpleUploadedFile("score.pdf", source.read_bytes(), content_type="application/pdf")
            self.client.post(reverse("studio:generate"), {
                "pdf": upload,
                "buyer_name": "Casey Composer",
                "purchase_date": date(2026, 8, 14),
                "licensed_copies": 1,
                "mark_style": "compact",
                "mark_placement": "auto",
                "mark_size": "small",
            })
        record = BuyerCopy.objects.get(buyer_name="Casey Composer")
        job = ProcessingJob.objects.get(copy=record)
        response = self.client.post(reverse("studio:preview", args=[job.id]), {
            "mark_style": "qr",
            "mark_placement": "right",
            "mark_size": "tiny",
        })
        self.assertRedirects(response, reverse("studio:preview", args=[job.id]))
        record.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual((record.mark_style, record.mark_placement, record.mark_size), ("qr", "right", "tiny"))
        self.assertEqual(job.status, ProcessingJob.Status.COMPLETE, job.error)
        self.assertTrue(job.preview_file)
        self.assertIsNone(record.finalized_at)
        preview_page = self.client.get(reverse("studio:preview", args=[job.id]), {"page": 2})
        self.assertContains(preview_page, "Page 2 of 2")
        self.assertContains(preview_page, "studio/preview.js")
        self.assertContains(preview_page, "?page=1#score-preview")
        second_image = self.client.get(reverse("studio:preview_image", args=[job.id]), {"page": 2})
        self.assertEqual(second_image.status_code, 200)
        self.assertEqual(second_image["Content-Type"], "image/png")
        invalid_image = self.client.get(reverse("studio:preview_image", args=[job.id]), {"page": 3})
        self.assertEqual(invalid_image.status_code, 404)
