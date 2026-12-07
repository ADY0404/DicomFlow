import csv
from io import BytesIO

import openpyxl
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.utils import timezone

from apps.hostels.models import Room
from apps.payments.models import Expense, Payment
from apps.tenants.models import Tenancy


def _build_rows(kind: str, allowed_hostels):
    if kind in ("tenants", "debtors"):
        headers = [
            "Hostel",
            "Floor",
            "Room No.",
            "Full Name",
            "Phone",
            "Email",
            "Guardian Contact",
            "ID Type",
            "ID Number",
            "Start Date",
            "End Date",
            "Amount Due (GHS)",
            "Amount Paid (GHS)",
            "Balance (GHS)",
            "Deposit Held (GHS)",
            "Status",
        ]
        qs = Tenancy.objects.active().filter(room__hostel__in=allowed_hostels).select_related("room", "room__hostel").with_financials()
        if kind == "debtors":
            qs = qs.filter(balance__gt=0)
        rows = []
        for t in qs:
            rows.append([
                t.room.hostel.name,
                t.room.get_floor_display() if t.room.floor else "",
                t.room.room_number,
                t.full_name,
                t.phone_e164,
                t.email,
                t.guardian_contact,
                t.get_id_type_display(),
                t.id_number,
                str(t.start_date),
                str(t.end_date),
                float(t.amount_due),
                float(t.amount_paid),
                float(t.balance),
                float(t.deposit_held),
                t.get_payment_status(t.amount_paid),
            ])
        return headers, rows

    if kind == "payments":
        headers = [
            "Receipt No.",
            "Date",
            "Hostel",
            "Room No.",
            "Tenant Name",
            "Amount (GHS)",
            "Method",
            "Reference",
            "Received By",
            "Voided",
        ]
        qs = Payment.objects.filter(tenancy__room__hostel__in=allowed_hostels).select_related(
            "tenancy", "tenancy__room", "tenancy__room__hostel", "received_by"
        )
        rows = []
        for p in qs:
            rows.append([
                p.receipt_number,
                str(p.payment_date),
                p.tenancy.room.hostel.name,
                p.tenancy.room.room_number,
                p.tenancy.full_name,
                float(p.amount),
                p.get_method_display(),
                p.reference_no,
                p.received_by.full_name,
                "Yes" if p.is_voided else "No",
            ])
        return headers, rows

    if kind == "expenses":
        headers = [
            "Date",
            "Hostel",
            "Category",
            "Vendor",
            "Vendor Phone",
            "Description",
            "Payment Method",
            "Reference No.",
            "Amount (GHS)",
            "Recorded By",
        ]
        qs = Expense.objects.filter(hostel__in=allowed_hostels).select_related("hostel", "recorded_by")
        rows = []
        for e in qs:
            rows.append([
                str(e.expense_date),
                e.hostel.name,
                e.get_category_display(),
                e.vendor_name,
                e.vendor_phone,
                e.description,
                e.get_payment_method_display(),
                e.reference_no,
                float(e.amount),
                e.recorded_by.full_name,
            ])
        return headers, rows

    if kind == "occupancy":
        headers = [
            "Hostel",
            "Floor",
            "Room No.",
            "Capacity",
            "Occupied",
            "Vacancies",
            "Rent Per Person (GHS)",
            "Status",
        ]
        qs = Room.objects.filter(is_active=True, hostel__in=allowed_hostels).select_related("hostel").with_occupancy()
        rows = []
        for r in qs:
            rows.append([
                r.hostel.name,
                r.get_floor_display() if r.floor else "Single Level",
                r.room_number,
                r.capacity,
                r.active_occupants,
                r.vacancies,
                float(r.rent_per_person),
                "Full" if r.vacancies <= 0 else "Available",
            ])
        return headers, rows

    raise Http404("Unknown export type.")


@login_required
def export_report_view(request, kind: str, fmt: str):
    if not request.user.can_manage_finance:
        return HttpResponseForbidden("You do not have permission to export financial reports.")

    if fmt not in ("csv", "xlsx"):
        raise Http404("Unsupported export format.")

    headers, rows = _build_rows(kind, request.user.accessible_hostels())
    stamp = timezone.localdate().strftime("%Y%m%d")
    filename = f"hostelflow_{kind}_{stamp}.{fmt}"

    if fmt == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        writer = csv.writer(response)
        writer.writerow(headers)
        writer.writerows(rows)
        return response

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = kind.capitalize()
    ws.append(headers)
    for row in rows:
        ws.append(row)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
