import tempfile
from pathlib import Path

import fitz
from django.core.files import File
from django.core.files.base import ContentFile
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from studio.models import BuyerCopy, Investigation, ProcessingJob

from .investigate import investigate_file, sha256_file
from .watermark import PDFProcessingError, create_watermarked_pdf


def _copy_upload_to_path(field_file, destination):
    field_file.open("rb")
    try:
        with open(destination, "wb") as output:
            for chunk in iter(lambda: field_file.read(1024 * 1024), b""):
                output.write(chunk)
    finally:
        field_file.close()


def process_job(job_id):
    job = ProcessingJob.objects.select_related("copy").get(pk=job_id)
    job.status = ProcessingJob.Status.PROCESSING
    job.error = ""
    job.save(update_fields=["status", "error"])
    try:
        if job.kind == ProcessingJob.Kind.GENERATE:
            _process_generate(job)
        else:
            _process_investigation(job)
    except Exception as exc:
        job.status = ProcessingJob.Status.FAILED
        job.error = str(exc)[:2000]
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error", "completed_at"])
        if job.kind == ProcessingJob.Kind.INVESTIGATE and not hasattr(job, "investigation"):
            Investigation.objects.create(
                job=job,
                uploaded_sha256="",
                state=Investigation.State.PROCESSING_FAILED,
                evidence={"reason": str(exc)[:500]},
            )
        raise


def _process_generate(job):
    if not job.copy:
        raise PDFProcessingError("Generation job has no buyer copy record.")
    with tempfile.TemporaryDirectory(prefix="pdf-watermark-") as temp_dir:
        input_path = Path(temp_dir) / "source.pdf"
        output_path = Path(temp_dir) / "personalized.pdf"
        _copy_upload_to_path(job.input_file, input_path)
        result = create_watermarked_pdf(input_path, output_path, job.copy)
        with fitz.open(output_path) as document:
            page = document[0]
            scale = settings.PREVIEW_DPI / 72
            preview_bytes = page.get_pixmap(
                matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False
            ).tobytes("png")
        with transaction.atomic():
            buyer_copy = BuyerCopy.objects.select_for_update().get(pk=job.copy_id)
            buyer_copy.input_sha256 = result.input_sha256
            buyer_copy.output_sha256 = result.output_sha256
            buyer_copy.page_count = result.page_count
            buyer_copy.save(update_fields=["input_sha256", "output_sha256", "page_count"])
            with open(output_path, "rb") as stream:
                job.output_file.save("personalized.pdf", File(stream), save=False)
            job.preview_file.save("preview.png", ContentFile(preview_bytes), save=False)
            job.status = ProcessingJob.Status.COMPLETE
            job.completed_at = timezone.now()
            job.save(update_fields=["output_file", "preview_file", "status", "completed_at"])


def _process_investigation(job):
    suffix = Path(job.original_filename).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="pdf-investigate-") as temp_dir:
        input_path = Path(temp_dir) / f"upload{suffix}"
        _copy_upload_to_path(job.input_file, input_path)
        upload_hash = sha256_file(input_path)
        result = investigate_file(input_path)
    matched = None
    state = result.state
    evidence = result.evidence
    if state == "identified":
        matched = BuyerCopy.objects.filter(forensic_id=result.copy_id).first()
        if not matched:
            state = Investigation.State.INCONCLUSIVE
            evidence = {**evidence, "reason": "The token is authentic but its copy record is unavailable."}
    Investigation.objects.create(
        job=job,
        uploaded_sha256=upload_hash,
        state=state,
        matched_copy=matched,
        confidence=result.confidence if matched else 0,
        pages_examined=result.pages_examined,
        pages_decoded=result.pages_decoded,
        evidence=evidence,
    )
    # Investigation uploads never need a download window.
    job.input_file.delete(save=False)
    job.status = ProcessingJob.Status.COMPLETE
    job.completed_at = timezone.now()
    job.save(update_fields=["input_file", "status", "completed_at"])
