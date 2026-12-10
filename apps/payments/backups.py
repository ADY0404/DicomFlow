"""Scheduled Automated Backups & Full Ledger/Roster Export Snapshots (Owner-only)."""

import csv
import io
import json
import zipfile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.rbac import owner_required
from apps.hostels.features import feature_required
from apps.hostels.models import Hostel, Room, SiteConfiguration
from apps.notifications.mailer import send_branded_email
from apps.payments.models import DepositTransaction, Expense, Payment
from apps.tenants.models import BackupSnapshot, Tenancy


def build_backup_zip() -> tuple[bytes, dict]:
    """Build a complete ZIP snapshot (CSV ledgers + JSON metadata) of the hostel system."""
    buf = io.BytesIO()
    hostels_qs = Hostel.objects.all()
    rooms_qs = Room.objects.select_related("hostel").all()
    tenancies_qs = Tenancy.objects.with_financials().select_related("room", "room__hostel").all()
    payments_qs = Payment.objects.select_related("tenancy", "tenancy__room", "tenancy__room__hostel", "received_by").all()
    expenses_qs = Expense.objects.select_related("hostel", "recorded_by").all()
    deposits_qs = DepositTransaction.objects.select_related("tenancy", "recorded_by").all()

    summary = {
        "generated_at": timezone.now().isoformat(),
        "hostels": hostels_qs.count(),
        "rooms": rooms_qs.count(),
        "tenancies": tenancies_qs.count(),
        "payments": payments_qs.count(),
        "expenses": expenses_qs.count(),
        "deposits": deposits_qs.count(),
    }

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("summary.json", json.dumps(summary, indent=2))

        def _write_csv(filename: str, headers: list[str], rows_iter):
            s = io.StringIO()
            w = csv.writer(s)
            w.writerow(headers)
            for row in rows_iter:
                w.writerow(row)
            zf.writestr(filename, s.getvalue())

        _write_csv(
            "tenancies.csv",
            ["ID", "Full Name", "Hostel", "Room", "Bed", "Academic Year", "Phone", "Email", "Status", "Rent Due", "Paid", "Balance", "Deposit Held"],
            (
                [
                    str(t.pk), t.full_name, t.room.hostel.name, t.room.room_number, t.bed_label,
                    t.academic_year, t.phone_e164, t.email, t.status,
                    f"{t.amount_due:.2f}", f"{t.amount_paid:.2f}", f"{t.balance:.2f}", f"{t.deposit_held:.2f}",
                ]
                for t in tenancies_qs
            ),
        )
        _write_csv(
            "payments.csv",
            ["Receipt No", "Date", "Tenant", "Hostel", "Room", "Method", "Amount", "Voided", "Reference", "Received By"],
            (
                [
                    p.receipt_number, str(p.payment_date), p.tenancy.full_name, p.tenancy.room.hostel.name,
                    p.tenancy.room.room_number, p.method, f"{p.amount:.2f}", str(p.is_voided),
                    p.reference_no, getattr(p.received_by, "full_name", ""),
                ]
                for p in payments_qs
            ),
        )
        _write_csv(
            "expenses.csv",
            ["Date", "Hostel", "Category", "Vendor", "Description", "Method", "Amount", "Reference"],
            (
                [
                    str(e.expense_date), e.hostel.name, e.category, e.vendor_name,
                    e.description, e.payment_method, f"{e.amount:.2f}", e.reference_no,
                ]
                for e in expenses_qs
            ),
        )
        _write_csv(
            "deposits.csv",
            ["Date", "Tenant", "Type", "Method", "Amount", "Notes"],
            (
                [
                    str(d.tx_date), d.tenancy.full_name, d.tx_type, d.method, f"{d.amount:.2f}", d.notes,
                ]
                for d in deposits_qs
            ),
        )

    return buf.getvalue(), summary


@login_required
@owner_required
@feature_required("enable_automated_backups")
def backups_view(request):
    """On-demand ZIP backup download, email snapshot to owners, and backup history."""
    if request.method == "POST":
        action = (request.POST.get("action") or "download").strip()
        zip_bytes, summary = build_backup_zip()
        stamp = timezone.now().strftime("%Y%m%d-%H%M")
        filename = f"hostelflow-backup-{stamp}.zip"

        if action == "email":
            owner_emails = list(
                User.objects.filter(role__in=[User.Role.OWNER, User.Role.ADMIN], is_active=True)
                .exclude(email="")
                .values_list("email", flat=True)
            )
            if not owner_emails:
                messages.error(request, "No active owner email address found.")
                return redirect("payments:backups")
            brand = SiteConfiguration.get_solo().site_name or "HostelFlow"
            send_branded_email(
                subject=f"{brand} Full Backup Snapshot ({stamp})",
                message=(
                    f"Attached is your full {brand} data backup snapshot.\n\n"
                    f"Hostels: {summary['hostels']}\n"
                    f"Rooms: {summary['rooms']}\n"
                    f"Tenancies: {summary['tenancies']}\n"
                    f"Payments: {summary['payments']}\n"
                    f"Expenses: {summary['expenses']}\n"
                    f"Deposit Transactions: {summary['deposits']}\n"
                ),
                recipient_list=owner_emails,
                attachments=[(filename, zip_bytes, "application/zip")],
                fail_silently=True,
            )
            BackupSnapshot.objects.create(
                created_by=request.user,
                trigger="EMAIL",
                emailed_to=", ".join(owner_emails)[:255],
                summary=summary,
            )
            messages.success(request, f"Full ZIP backup snapshot emailed to {', '.join(owner_emails)}.")
            return redirect("payments:backups")

        BackupSnapshot.objects.create(
            created_by=request.user,
            trigger="DOWNLOAD",
            summary=summary,
        )
        resp = HttpResponse(zip_bytes, content_type="application/zip")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp

    snapshots = BackupSnapshot.objects.select_related("created_by")[:30]
    return render(request, "payments/backups.html", {"snapshots": snapshots})
