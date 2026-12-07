from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from apps.notifications.mailer import send_branded_email as send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.hostels.models import Room
from apps.notifications.models import ScheduledJobRun, send_tracked_email
from apps.notifications.sms import send_sms
from apps.tenants.models import Tenancy

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Monday 8:00 AM (Africa/Accra) automated maintenance: "
        "1) Email debtor reminders, 2) Auto-archive paid tenancies >30 days past end_date, "
        "3) Email weekly summary digest to Owners."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run even if this ISO week has already been recorded.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Simulate without sending emails, archiving records, or logging a run.",
        )

    def handle(self, *args, **options):
        today = timezone.localdate()
        iso_year, iso_week, _ = today.isocalendar()
        period_key = f"{iso_year}-W{iso_week:02d}"
        job_name = "weekly_maintenance"
        dry_run = options["dry_run"]
        force = options["force"]

        if not force and not dry_run:
            if ScheduledJobRun.objects.filter(
                job_name=job_name,
                run_period_key=period_key,
                status=ScheduledJobRun.Status.SUCCESS,
            ).exists():
                self.stdout.write(
                    self.style.WARNING(f"Already ran for {period_key}. Use --force to re-run.")
                )
                return

        active_tenancies = list(
            Tenancy.objects.active()
            .select_related("room", "room__hostel")
            .with_financials()
        )

        debtors = [t for t in active_tenancies if t.balance > 0]
        overdue = [t for t in debtors if t.end_date and t.end_date < today]
        expiring_cutoff = today + timedelta(days=14)
        expiring = [t for t in active_tenancies if t.end_date and today <= t.end_date <= expiring_cutoff]

        # 1. Email + SMS personalized reminders to debtors
        reminders_sent = 0
        sms_sent = 0
        for t in debtors:
            if t.email:
                if not dry_run:
                    send_tracked_email(
                        subject=f"Rent Balance Reminder - {t.room.hostel.name} (Room {t.room.room_number})",
                        message=(
                            f"Hello {t.full_name},\n\n"
                            f"This is your weekly rent reminder for {t.room.hostel.name} "
                            f"(Room {t.room.room_number}).\n"
                            f"Outstanding Balance: GH₵ {t.balance:,.2f}\n"
                            f"Lease End Date: {t.end_date}\n\n"
                            f"Please contact hostel management to settle your balance. Thank you."
                        ),
                        recipient_list=[t.email],
                    )
                reminders_sent += 1

            if not dry_run and t.phone_e164:
                sms_ok = send_sms(
                    t.phone_e164,
                    f"HostelFlow: Hello {t.full_name}, your rent balance for "
                    f"{t.room.hostel.name} Rm {t.room.room_number} is GH₵ {t.balance:,.2f}.",
                )
                if sms_ok:
                    sms_sent += 1

        # 1b. Pre-due-date reminders for upcoming instalment due dates (next 7 days)
        from apps.payments.models import PaymentPlanInstallment

        upcoming_cutoff = today + timedelta(days=7)
        upcoming_installments = (
            PaymentPlanInstallment.objects.filter(
                status__in=[PaymentPlanInstallment.Status.PENDING, PaymentPlanInstallment.Status.PARTIAL],
                due_date__gte=today,
                due_date__lte=upcoming_cutoff,
                tenancy__status=Tenancy.Status.ACTIVE,
            )
            .select_related("tenancy", "tenancy__room", "tenancy__room__hostel")
        )
        for inst in upcoming_installments:
            if inst.tenancy.email and not dry_run:
                send_tracked_email(
                    subject=f"Upcoming Instalment Reminder ({inst.label}) - {inst.tenancy.room.hostel.name}",
                    message=(
                        f"Hello {inst.tenancy.full_name},\n\n"
                        f"Friendly reminder that your payment plan instalment '{inst.label}' "
                        f"of GHc {inst.balance:,.2f} is due on {inst.due_date}.\n\n"
                        f"Thank you."
                    ),
                    recipient_list=[inst.tenancy.email],
                )
                reminders_sent += 1

        # 2. Auto-archive Completed tenancies > 30 days past end_date (only when rent, deposit & damages are all settled)
        archive_cutoff = today - timedelta(days=30)
        to_archive = [
            t for t in active_tenancies
            if t.balance <= 0
            and t.deposit_balance <= 0
            and t.damage_balance_total <= 0
            and t.end_date
            and t.end_date < archive_cutoff
        ]
        if not dry_run and to_archive:
            now = timezone.now()
            Tenancy.objects.filter(pk__in=[t.pk for t in to_archive]).update(
                status=Tenancy.Status.ARCHIVED,
                archived_at=now,
            )

        # 3. Check over-capacity rooms
        over_capacity_rooms = [
            r for r in Room.objects.filter(is_active=True).select_related("hostel").with_occupancy()
            if r.vacancies < 0
        ]

        # 4. Email weekly summary digest to Owners
        owner_emails = list(
            User.objects.filter(role__in=[User.Role.ADMIN, User.Role.OWNER], is_active=True).values_list("email", flat=True)
        )
        owner_emails_sent = 0
        if owner_emails and not dry_run:
            lines = [
                f"HostelFlow Weekly Digest ({period_key} — {today})",
                "",
                f"• Active Debtors: {len(debtors)}",
                f"• Overdue Tenancies: {len(overdue)}",
                f"• Expiring within 14 days: {len(expiring)}",
                f"• Over-Capacity Rooms: {len(over_capacity_rooms)}",
                f"• Newly Auto-Archived (Paid & >30d expired): {len(to_archive)}",
                f"• Debtor Reminder Emails Sent: {reminders_sent}",
            ]
            if overdue:
                lines.append("\nOverdue Tenants:")
                for t in overdue[:20]:
                    lines.append(
                        f"  - {t.full_name} ({t.room.hostel.name} Rm {t.room.room_number}): "
                        f"GH₵ {t.balance:,.2f} (ended {t.end_date})"
                    )
            if over_capacity_rooms:
                lines.append("\nOver-Capacity Rooms:")
                for r in over_capacity_rooms:
                    lines.append(
                        f"  - {r.hostel.name} Rm {r.room_number}: {r.active_occupants}/{r.capacity}"
                    )

            send_mail(
                subject=f"HostelFlow Weekly Summary ({period_key})",
                message="\n".join(lines),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=owner_emails,
                fail_silently=True,
            )
            owner_emails_sent = len(owner_emails)

        summary = {
            "debtors": len(debtors),
            "overdue": len(overdue),
            "expiring_14d": len(expiring),
            "over_capacity_rooms": len(over_capacity_rooms),
            "archived_count": len(to_archive),
            "reminders_sent": reminders_sent,
            "sms_sent": sms_sent,
            "owner_emails_sent": owner_emails_sent,
        }

        if not dry_run:
            ScheduledJobRun.objects.update_or_create(
                job_name=job_name,
                run_period_key=period_key,
                defaults={"status": ScheduledJobRun.Status.SUCCESS, "summary": summary},
            )

        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(f"{prefix}Weekly maintenance ({period_key}) complete: {summary}")
        )
