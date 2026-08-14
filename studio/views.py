import csv
import hashlib
from datetime import timedelta
from pathlib import Path

import fitz
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .forms import EnrollTOTPForm, GenerateForm, InvestigateForm, PreviewSettingsForm, SecureLoginForm
from .models import AdminSecurity, BuyerCopy, Investigation, ProcessingJob, new_order_id
from .security import (
    consume_recovery_code,
    generate_recovery_codes,
    new_totp_secret,
    otp_required,
    provisioning_uri,
    verify_totp,
)
from .services.jobs import process_job
from .tasks import process_job_task


def _dispatch(job):
    if settings.PROCESS_JOBS_EAGERLY:
        try:
            process_job(job.id)
        except Exception:
            pass
    else:
        process_job_task.delay(str(job.id))


def _throttle_key(username, request):
    ip = request.META.get("REMOTE_ADDR", "unknown")
    value = f"{username.lower()}:{ip}".encode()
    return "login-fail:" + hashlib.sha256(value).hexdigest()


@require_http_methods(["GET", "POST"])
def secure_login(request):
    if request.user.is_authenticated and request.session.get("otp_verified"):
        return redirect("studio:dashboard")
    form = SecureLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        key = _throttle_key(form.cleaned_data["username"], request)
        failures = cache.get(key, 0)
        if failures >= 5:
            form.add_error(None, "Too many sign-in attempts. Try again in 15 minutes.")
        else:
            user = authenticate(
                request,
                username=form.cleaned_data["username"],
                password=form.cleaned_data["password"],
            )
            if not user or not user.is_staff:
                cache.set(key, failures + 1, 900)
                form.add_error(None, "The sign-in details are not valid.")
            else:
                security = AdminSecurity.objects.filter(user=user, confirmed=True).first()
                if not security:
                    request.session["totp_preauth_user"] = user.pk
                    request.session.set_expiry(600)
                    return redirect("studio:enroll_totp")
                code = form.cleaned_data["code"].strip()
                valid = verify_totp(security, code) or consume_recovery_code(security, code)
                if not valid:
                    cache.set(key, failures + 1, 900)
                    form.add_error("code", "The authenticator or recovery code is not valid.")
                else:
                    cache.delete(key)
                    login(request, user)
                    request.session["otp_verified"] = True
                    request.session.set_expiry(settings.SESSION_COOKIE_AGE)
                    return redirect(request.GET.get("next") or "studio:dashboard")
    return render(request, "registration/login.html", {"form": form})


@require_http_methods(["GET", "POST"])
def enroll_totp(request):
    user_id = request.session.get("totp_preauth_user")
    if not user_id:
        return redirect("studio:login")
    from django.contrib.auth import get_user_model

    user = get_object_or_404(get_user_model(), pk=user_id, is_staff=True)
    security, _ = AdminSecurity.objects.get_or_create(user=user, defaults={"totp_secret": new_totp_secret()})
    if security.confirmed:
        return redirect("studio:login")
    form = EnrollTOTPForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if verify_totp(security, form.cleaned_data["code"]):
            security.confirmed = True
            security.save(update_fields=["confirmed"])
            codes = generate_recovery_codes(security)
            login(request, user)
            request.session.pop("totp_preauth_user", None)
            request.session["otp_verified"] = True
            request.session.set_expiry(settings.SESSION_COOKIE_AGE)
            return render(request, "registration/recovery_codes.html", {"codes": codes})
        form.add_error("code", "That code did not verify. Check the device clock and try again.")
    return render(request, "registration/enroll_totp.html", {
        "form": form,
        "secret": security.totp_secret,
        "provisioning_uri": provisioning_uri(user, security.totp_secret),
    })


@require_POST
def secure_logout(request):
    logout(request)
    return redirect("studio:login")


@otp_required
def dashboard(request):
    sold = BuyerCopy.objects.filter(finalized_at__isnull=False)
    context = {
        "order_count": sold.count(),
        "licensed_copy_count": sold.aggregate(total=Sum("licensed_copies"))["total"] or 0,
        "identified_count": Investigation.objects.filter(state=Investigation.State.IDENTIFIED).count(),
        "recent_copies": sold[:6],
        "recent_investigations": Investigation.objects.select_related("matched_copy")[:6],
    }
    return render(request, "studio/dashboard.html", context)


@otp_required
@require_http_methods(["GET", "POST"])
def generate(request):
    form = GenerateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                purchase_date = form.cleaned_data["purchase_date"]
                buyer_copy = BuyerCopy.objects.create(
                    buyer_name=form.cleaned_data["buyer_name"],
                    order_id=new_order_id(purchase_date),
                    purchase_date=purchase_date,
                    licensed_copies=form.cleaned_data["licensed_copies"],
                    mark_style=form.cleaned_data["mark_style"],
                    mark_placement=form.cleaned_data["mark_placement"],
                    mark_size=form.cleaned_data["mark_size"],
                )
                upload = form.cleaned_data["pdf"]
                job = ProcessingJob.objects.create(
                    kind=ProcessingJob.Kind.GENERATE,
                    copy=buyer_copy,
                    input_file=upload,
                    original_filename=Path(upload.name).name,
                    expires_at=timezone.now() + timedelta(seconds=settings.FILE_RETENTION_SECONDS),
                )
        except IntegrityError:
            form.add_error(None, "A unique order ID could not be generated. Please submit again.")
        else:
            _dispatch(job)
            return redirect("studio:preview", job_id=job.id)
    return render(request, "studio/generate.html", {"form": form})


@otp_required
@require_http_methods(["GET", "POST"])
def investigate(request):
    form = InvestigateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        job = ProcessingJob.objects.create(
            kind=ProcessingJob.Kind.INVESTIGATE,
            input_file=upload,
            original_filename=Path(upload.name).name,
            expires_at=timezone.now() + timedelta(seconds=settings.FILE_RETENTION_SECONDS),
        )
        _dispatch(job)
        return redirect("studio:job_detail", job_id=job.id)
    return render(request, "studio/investigate.html", {"form": form})


@otp_required
def job_detail(request, job_id):
    job = get_object_or_404(ProcessingJob.objects.select_related("copy"), pk=job_id)
    if job.kind == ProcessingJob.Kind.GENERATE and job.status == ProcessingJob.Status.COMPLETE and not job.approved_at:
        return redirect("studio:preview", job_id=job.id)
    investigation_record = Investigation.objects.select_related("matched_copy").filter(job=job).first()
    return render(request, "studio/job_detail.html", {"job": job, "investigation": investigation_record})


@otp_required
def download(request, job_id):
    job = get_object_or_404(ProcessingJob, pk=job_id, kind=ProcessingJob.Kind.GENERATE)
    if job.status != ProcessingJob.Status.COMPLETE or not job.output_file or not job.approved_at:
        raise Http404("The personalized PDF is not available.")
    if job.expires_at <= timezone.now():
        raise Http404("The download has expired.")
    filename = f"{job.copy.order_id}-personalized.pdf" if job.copy else "personalized.pdf"
    response = FileResponse(job.output_file.open("rb"), content_type="application/pdf", as_attachment=True, filename=filename)
    response["Cache-Control"] = "private, no-store"
    return response


@otp_required
@require_http_methods(["GET", "POST"])
def preview(request, job_id):
    job = get_object_or_404(
        ProcessingJob.objects.select_related("copy"), pk=job_id, kind=ProcessingJob.Kind.GENERATE
    )
    if job.approved_at:
        return redirect("studio:job_detail", job_id=job.id)
    form = PreviewSettingsForm(request.POST or None, instance=job.copy)
    if request.method == "POST" and form.is_valid():
        form.save()
        if job.output_file:
            job.output_file.delete(save=False)
        if job.preview_file:
            job.preview_file.delete(save=False)
        job.output_file = ""
        job.preview_file = ""
        job.status = ProcessingJob.Status.QUEUED
        job.error = ""
        job.completed_at = None
        job.save(update_fields=["output_file", "preview_file", "status", "error", "completed_at"])
        _dispatch(job)
        return redirect("studio:preview", job_id=job.id)
    try:
        preview_page = int(request.GET.get("page", 1))
    except (TypeError, ValueError):
        preview_page = 1
    page_count = max(job.copy.page_count, 1)
    preview_page = min(max(preview_page, 1), page_count)
    return render(request, "studio/preview.html", {
        "job": job,
        "form": form,
        "preview_page": preview_page,
        "page_count": page_count,
    })


@otp_required
def preview_image(request, job_id):
    job = get_object_or_404(ProcessingJob, pk=job_id, kind=ProcessingJob.Kind.GENERATE)
    if job.status != ProcessingJob.Status.COMPLETE or not job.preview_file:
        raise Http404("Preview is not available.")
    try:
        page_number = int(request.GET.get("page", 1))
    except (TypeError, ValueError):
        raise Http404("Preview page is not valid.")
    if page_number < 1 or not job.copy or page_number > job.copy.page_count:
        raise Http404("Preview page is not valid.")
    if page_number == 1:
        response = FileResponse(job.preview_file.open("rb"), content_type="image/png")
    else:
        job.output_file.open("rb")
        try:
            pdf_bytes = job.output_file.read()
        finally:
            job.output_file.close()
        with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
            page = document[page_number - 1]
            scale = settings.PREVIEW_DPI / 72
            png = page.get_pixmap(
                matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False
            ).tobytes("png")
        response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "private, no-store"
    return response


@otp_required
@require_POST
def approve_preview(request, job_id):
    with transaction.atomic():
        job = get_object_or_404(
            ProcessingJob.objects.select_for_update().select_related("copy"),
            pk=job_id,
            kind=ProcessingJob.Kind.GENERATE,
        )
        if job.status != ProcessingJob.Status.COMPLETE or not job.output_file:
            messages.error(request, "The preview is not ready for export.")
            return redirect("studio:preview", job_id=job.id)
        now = timezone.now()
        job.approved_at = now
        job.save(update_fields=["approved_at"])
        job.copy.finalized_at = now
        job.copy.save(update_fields=["finalized_at"])
    messages.success(request, "Sale finalized. The protected PDF is ready to download.")
    return redirect("studio:job_detail", job_id=job.id)


def _delete_copy_and_files(buyer_copy):
    for job in buyer_copy.jobs.all():
        for field_name in ("input_file", "output_file", "preview_file"):
            field = getattr(job, field_name)
            if field:
                field.delete(save=False)
    buyer_copy.delete()


@otp_required
def sold_copies(request):
    query = request.GET.get("q", "").strip()
    records = BuyerCopy.objects.filter(finalized_at__isnull=False)
    if query:
        records = records.filter(
            Q(buyer_name__icontains=query) | Q(order_id__icontains=query)
        )
    page = Paginator(records, 50).get_page(request.GET.get("page"))
    return render(request, "studio/sold_copies.html", {"page": page, "query": query})


class _CSVBuffer:
    def write(self, value):
        return value


def _csv_safe(value):
    """Prevent spreadsheet software from treating user text as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@otp_required
@require_http_methods(["GET"])
def export_sold_copies(request):
    fields = (
        "export_schema_version",
        "forensic_lookup_id",
        "buyer_name",
        "order_id",
        "purchase_date",
        "licensed_copies",
        "mark_style",
        "mark_placement",
        "mark_size",
        "format_version",
        "page_count",
        "input_sha256",
        "output_sha256",
        "created_at",
        "finalized_at",
    )
    records = BuyerCopy.objects.filter(finalized_at__isnull=False).order_by("created_at")
    writer = csv.writer(_CSVBuffer(), lineterminator="\r\n")

    def rows():
        # BOM makes buyer names display correctly when the file is opened
        # directly in Excel, while remaining valid UTF-8 everywhere else.
        yield "\ufeff" + writer.writerow(fields)
        for copy in records.iterator(chunk_size=500):
            yield writer.writerow((
                1,
                f"FID-{copy.forensic_id}",
                _csv_safe(copy.buyer_name),
                copy.order_id,
                copy.purchase_date.isoformat(),
                copy.licensed_copies,
                copy.mark_style,
                copy.mark_placement,
                copy.mark_size,
                copy.format_version,
                copy.page_count,
                copy.input_sha256,
                copy.output_sha256,
                copy.created_at.isoformat(),
                copy.finalized_at.isoformat(),
            ))

    response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
    filename = f"scoremark-sold-copies-{timezone.localdate().isoformat()}.csv"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@otp_required
@require_http_methods(["GET", "POST"])
def delete_copy(request, copy_id):
    buyer_copy = get_object_or_404(BuyerCopy, pk=copy_id)
    if request.method == "POST":
        order_id = buyer_copy.order_id
        _delete_copy_and_files(buyer_copy)
        messages.success(request, f"Deleted {order_id}. This cannot be undone.")
        return redirect("studio:sold_copies")
    return render(request, "studio/copy_confirm_delete.html", {"copy": buyer_copy})
