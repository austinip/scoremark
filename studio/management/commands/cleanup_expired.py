from django.core.management.base import BaseCommand
from django.utils import timezone

from studio.models import ProcessingJob


class Command(BaseCommand):
    help = "Delete expired source/output files while preserving hashes and audit records."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        jobs = ProcessingJob.objects.filter(expires_at__lte=timezone.now()).exclude(
            input_file="", output_file="", preview_file=""
        )
        count = 0
        for job in jobs.iterator():
            if options["dry_run"]:
                self.stdout.write(f"Would clean {job.id}")
                count += 1
                continue
            if job.input_file:
                job.input_file.delete(save=False)
                job.input_file = ""
            if job.output_file:
                job.output_file.delete(save=False)
                job.output_file = ""
            if job.preview_file:
                job.preview_file.delete(save=False)
                job.preview_file = ""
            job.save(update_fields=["input_file", "output_file", "preview_file"])
            count += 1
        self.stdout.write(self.style.SUCCESS(f"Cleaned {count} expired job(s)."))
