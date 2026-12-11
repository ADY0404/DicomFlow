from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.models import Hostel, Room
from apps.payments.models import Expense
from apps.tenants.models import (
    RecurringMaintenanceJob,
    Tenancy,
    WaitlistEntry,
    detect_ghana_momo_network,
    normalize_ghana_phone,
)


@capability_required("can_manage_tenants")
def waitlist_view(request):
    allowed_hostels = request.user.accessible_hostels().order_by("name")
    rooms = Room.objects.filter(is_active=True, hostel__in=allowed_hostels).select_related("hostel")

    if request.method == "POST":
        hostel = get_object_or_404(allowed_hostels, pk=request.POST.get("hostel"))
        room_id = request.POST.get("preferred_room", "").strip()
        pref_room = rooms.filter(pk=room_id, hostel=hostel).first() if room_id else None
        full_name = request.POST.get("full_name", "").strip()
        phone_raw = request.POST.get("phone", "").strip()
        email = request.POST.get("email", "").strip().lower()
        gender = request.POST.get("gender", "UNSPECIFIED")
        try:
            hold_fee = max(Decimal("0.00"), Decimal(request.POST.get("hold_fee", "0") or "0"))
        except Exception:
            hold_fee = Decimal("0.00")

        if not full_name or not phone_raw:
            messages.error(request, "Full name and phone number are required.")
            return redirect("tenants:waitlist")
        try:
            phone_e164 = normalize_ghana_phone(phone_raw)
        except Exception:
            messages.error(request, "Enter a valid Ghana phone number.")
            return redirect("tenants:waitlist")

        WaitlistEntry.objects.create(
            hostel=hostel,
            preferred_room=pref_room,
            full_name=full_name[:150],
            phone_e164=phone_e164,
            email=email,
            gender=gender if gender in ("UNSPECIFIED", "MALE", "FEMALE") else "UNSPECIFIED",
            hold_fee=hold_fee,
            notes=request.POST.get("notes", "").strip(),
        )
        messages.success(
            request,
            f"Added {full_name} ({detect_ghana_momo_network(phone_e164)}) to {hostel.name} waitlist.",
        )
        return redirect("tenants:waitlist")

    entries = WaitlistEntry.objects.filter(hostel__in=allowed_hostels).select_related("hostel", "preferred_room")[:100]
    return render(
        request,
        "tenants/waitlist.html",
        {
            "hostels": allowed_hostels,
            "rooms": rooms,
            "entries": entries,
        },
    )


@capability_required("can_manage_tenants")
def recurring_jobs_view(request):
    allowed_hostels = request.user.accessible_hostels().order_by("name")
    today = timezone.localdate()

    if request.method == "POST":
        hostel = get_object_or_404(allowed_hostels, pk=request.POST.get("hostel"))
        title = request.POST.get("title", "").strip()[:140]
        try:
            interval_days = max(1, int(request.POST.get("interval_days", "90") or "90"))
            next_due = date.fromisoformat(request.POST.get("next_due_date") or str(today + timedelta(days=interval_days)))
            est_cost = max(Decimal("0.00"), Decimal(request.POST.get("estimated_cost", "0") or "0"))
        except Exception:
            messages.error(request, "Provide valid interval, due date, and estimated cost.")
            return redirect("tenants:recurring_jobs")

        if not title:
            messages.error(request, "Job title is required.")
            return redirect("tenants:recurring_jobs")

        RecurringMaintenanceJob.objects.create(
            hostel=hostel,
            title=title,
            interval_days=interval_days,
            next_due_date=next_due,
            estimated_cost=est_cost,
            vendor_name=request.POST.get("vendor_name", "").strip()[:120],
            created_by=request.user,
        )
        messages.success(request, f"Scheduled recurring job '{title}' for {hostel.name}.")
        return redirect("tenants:recurring_jobs")

    jobs = RecurringMaintenanceJob.objects.filter(hostel__in=allowed_hostels, is_active=True).select_related("hostel")
    return render(
        request,
        "tenants/recurring_jobs.html",
        {
            "hostels": allowed_hostels,
            "jobs": jobs,
            "today": today,
        },
    )


@capability_required("can_manage_tenants")
@require_POST
def complete_recurring_job_view(request, pk):
    job = get_object_or_404(RecurringMaintenanceJob.objects.select_related("hostel"), pk=pk)
    if not request.user.can_access_hostel(job.hostel_id):
        return HttpResponseForbidden("You do not have access to this hostel.")

    today = timezone.localdate()
    job.last_completed_at = timezone.now()
    job.next_due_date = today + timedelta(days=job.interval_days)
    job.save(update_fields=["last_completed_at", "next_due_date"])

    if request.POST.get("log_expense") == "on" and job.estimated_cost > 0:
        Expense.objects.create(
            hostel=job.hostel,
            category=Expense.Category.MAINTENANCE,
            vendor_name=job.vendor_name,
            description=f"Recurring: {job.title}",
            amount=job.estimated_cost,
            recorded_by=request.user,
        )

    messages.success(request, f"Completed '{job.title}'. Next due date: {job.next_due_date}.")
    return redirect("tenants:recurring_jobs")


@login_required
def tenant_my_data_export_view(request):
    """Data Protection Act self-service export: PDF personal record (?format=pdf) or JSON record."""
    if not getattr(request.user, "is_tenant", False):
        return HttpResponseForbidden("This data export is for tenant portal accounts.")

    tenancies = list(
        Tenancy.objects.filter(user=request.user)
        .select_related("room", "room__hostel")
        .prefetch_related("payments", "maintenance_requests")
    )
    if (request.GET.get("format") or "").lower() == "pdf":
        from django.http import HttpResponse
        from apps.hostels.models import SiteConfiguration
        from apps.notifications.pdf_gen import generate_tenant_data_pdf

        brand = SiteConfiguration.get_solo().site_name or "HostelFlow"
        pdf_bytes = generate_tenant_data_pdf(request.user, tenancies, brand_name=brand)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="my_hostel_record.pdf"'
        return resp

    payload = {
        "exported_at": timezone.now().isoformat(),
        "account": {
            "full_name": request.user.full_name,
            "email": request.user.email,
            "phone_e164": request.user.phone_e164,
        },
        "tenancies": [
            {
                "hostel": t.room.hostel.name,
                "room": t.room.room_number,
                "status": t.status,
                "start_date": str(t.start_date) if t.start_date else None,
                "end_date": str(t.end_date) if t.end_date else None,
                "amount_due": str(t.amount_due),
                "consent_accepted": t.consent_accepted,
                "payments": [
                    {
                        "receipt_number": p.receipt_number,
                        "date": str(p.payment_date),
                        "amount": str(p.amount),
                        "method": p.method,
                        "is_voided": p.is_voided,
                    }
                    for p in t.payments.all()
                ],
                "maintenance_tickets": [
                    {"title": m.title, "status": m.status, "created_at": m.created_at.isoformat()}
                    for m in t.maintenance_requests.all()
                ],
            }
            for t in tenancies
        ],
    }
    resp = JsonResponse(payload, json_dumps_params={"indent": 2})
    resp["Content-Disposition"] = 'attachment; filename="hostelflow_my_data.json"'
    return resp
