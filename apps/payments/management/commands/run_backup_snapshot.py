from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import User
from apps.hostels.models import SiteConfiguration
from apps.notifications.mailer import send_branded_email
from apps.payments.backups import build_backup_zip
from apps.tenants.models import BackupSnapshot


class Command(BaseCommand):
    help = "Generate a full ZIP backup snapshot and email it to active owners (when enable_automated_backups is enabled)."

    def handle(self, *args, **options):
        cfg = SiteConfiguration.get_solo()
        if not cfg.enable_automated_backups:
            self.stdout.write("Automated backups toggle is OFF in SiteConfiguration. Skipping.")
            return

        zip_bytes, summary = build_backup_zip()
        stamp = timezone.now().strftime("%Y%m%d-%H%M")
        filename = f"hostelflow-backup-{stamp}.zip"
        owner_emails = list(
            User.objects.filter(role__in=[User.Role.OWNER, User.Role.ADMIN], is_active=True)
            .exclude(email="")
            .values_list("email", flat=True)
        )
        if owner_emails:
            brand = cfg.site_name or "HostelFlow"
            send_branded_email(
                subject=f"{brand} Scheduled Weekly Backup ({stamp})",
                message=(
                    f"Attached is your scheduled {brand} backup snapshot.\n\n"
                    f"Tenancies: {summary['tenancies']} | Payments: {summary['payments']} | Expenses: {summary['expenses']}"
                ),
                recipient_list=owner_emails,
                attachments=[(filename, zip_bytes, "application/zip")],
                fail_silently=True,
            )
        BackupSnapshot.objects.create(
            trigger="SCHEDULED",
            emailed_to=", ".join(owner_emails)[:255],
            summary=summary,
        )
        self.stdout.write(self.style.SUCCESS(f"Backup snapshot complete ({summary['tenancies']} tenancies, {summary['payments']} payments)."))
