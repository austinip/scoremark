from celery import shared_task
from django.core.management import call_command

from .services.jobs import process_job


@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def process_job_task(job_id):
    process_job(job_id)


@shared_task
def cleanup_expired_files():
    call_command("cleanup_expired")
