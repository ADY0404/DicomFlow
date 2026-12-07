from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.tenants.models import Tenancy


class Command(BaseCommand):
    help = "Redact ID numbers on archived tenancies older than retention period (Data Protection Act compliance)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=365, help="Retention window in days after archiving (default 365).")
        parser.add_argument("--dry-run", action="store_true", help="Report count without modifying records.")

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=options["days"])
        qs = Tenancy.objects.filter(
            status=Tenancy.Status.ARCHIVED,
            archived_at__isnull=False,
            archived_at__lt=cutoff,
        ).exclude(id_number="REDACTED")
        count = qs.count()
        if not options["dry_run"] and count:
            qs.update(id_number="REDACTED")
        prefix = "[DRY RUN] " if options["dry_run"] else ""
        self.stdout.write(self.style.SUCCESS(f"{prefix}Redacted ID numbers on {count} archived tenancy record(s)."))
