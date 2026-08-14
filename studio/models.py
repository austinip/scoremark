import uuid
import secrets

from django.conf import settings
from django.db import models
from django.core.validators import MaxValueValidator, MinValueValidator


def job_input_path(instance, filename):
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"jobs/{instance.id}/input.{suffix}"


def job_output_path(instance, filename):
    return f"jobs/{instance.id}/personalized.pdf"


def job_preview_path(instance, filename):
    return f"jobs/{instance.id}/preview.png"


def new_forensic_id():
    return secrets.randbits(63)


def new_order_id(purchase_date):
    """Create a readable, non-sequential sales reference."""
    prefix = purchase_date.strftime("SC-%Y%m%d")
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for _ in range(20):
        suffix = "".join(secrets.choice(alphabet) for _ in range(6))
        candidate = f"{prefix}-{suffix}"
        if not BuyerCopy.objects.filter(order_id=candidate).exists():
            return candidate
    raise RuntimeError("Could not allocate a unique order ID. Try again.")


class BuyerCopy(models.Model):
    class MarkStyle(models.TextChoices):
        COMPACT = "compact", "Compact barcode"
        QR = "qr", "Square QR"

    class MarkPlacement(models.TextChoices):
        AUTO = "auto", "Automatic safe margin"
        TOP = "top", "Top margin (horizontal)"
        BOTTOM = "bottom", "Bottom margin (horizontal)"
        LEFT = "left", "Left margin (vertical)"
        RIGHT = "right", "Right margin (vertical)"

    class MarkSize(models.TextChoices):
        TINY = "tiny", "Tiny"
        SMALL = "small", "Small"
        REGULAR = "regular", "Regular"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    forensic_id = models.PositiveBigIntegerField(default=new_forensic_id, unique=True, editable=False)
    buyer_name = models.CharField(max_length=160)
    order_id = models.CharField(max_length=100, unique=True, editable=False)
    purchase_date = models.DateField()
    licensed_copies = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(999)],
    )
    mark_style = models.CharField(max_length=12, choices=MarkStyle.choices, default=MarkStyle.COMPACT)
    mark_placement = models.CharField(max_length=12, choices=MarkPlacement.choices, default=MarkPlacement.AUTO)
    mark_size = models.CharField(max_length=12, choices=MarkSize.choices, default=MarkSize.SMALL)
    input_sha256 = models.CharField(max_length=64, blank=True)
    output_sha256 = models.CharField(max_length=64, blank=True)
    page_count = models.PositiveIntegerField(default=0)
    format_version = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    finalized_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.buyer_name} - {self.order_id}"


class ProcessingJob(models.Model):
    class Kind(models.TextChoices):
        GENERATE = "generate", "Generate"
        INVESTIGATE = "investigate", "Investigate"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    copy = models.ForeignKey(BuyerCopy, on_delete=models.CASCADE, null=True, blank=True, related_name="jobs")
    input_file = models.FileField(upload_to=job_input_path)
    output_file = models.FileField(upload_to=job_output_path, blank=True)
    preview_file = models.FileField(upload_to=job_preview_path, blank=True)
    original_filename = models.CharField(max_length=255, blank=True)
    error = models.TextField(blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.id}"


class Investigation(models.Model):
    class State(models.TextChoices):
        IDENTIFIED = "identified", "Identified"
        INCONCLUSIVE = "inconclusive", "Inconclusive"
        INVALID_FILE = "invalid_file", "Invalid file"
        PROCESSING_FAILED = "processing_failed", "Processing failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.OneToOneField(ProcessingJob, on_delete=models.CASCADE, related_name="investigation")
    uploaded_sha256 = models.CharField(max_length=64)
    state = models.CharField(max_length=24, choices=State.choices)
    matched_copy = models.ForeignKey(BuyerCopy, on_delete=models.SET_NULL, null=True, blank=True, related_name="investigations")
    confidence = models.FloatField(default=0)
    pages_examined = models.PositiveIntegerField(default=0)
    pages_decoded = models.PositiveIntegerField(default=0)
    evidence = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_state_display()} {self.id}"


class AdminSecurity(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="watermark_security")
    totp_secret = models.CharField(max_length=64)
    confirmed = models.BooleanField(default=False)
    last_counter = models.BigIntegerField(default=-1)
    created_at = models.DateTimeField(auto_now_add=True)


class RecoveryCode(models.Model):
    security = models.ForeignKey(AdminSecurity, on_delete=models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=128)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
