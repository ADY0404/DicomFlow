"""Front-Desk Security & Operations: Visitor Log, Parcel Desk, and Incident / Rule-Violation Log."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required, staff_required
from apps.hostels.features import feature_required
from apps.notifications.mailer import send_branded_email
from apps.notifications.sms import send_sms
from apps.tenants.models import IncidentLog, ParcelDelivery, Tenancy, VisitorLog


@login_required
@staff_required
@feature_required("enable_visitor_log")
def visitor_log_view(request):
    """Gate visitor check-in / check-out log with live Currently Inside view."""
    hostels = request.user.accessible_hostels()
    status_filter = request.GET.get("status", "inside")
    selected_hostel_id = request.GET.get("hostel", "")

    if request.method == "POST":
        tenancy_id = request.POST.get("tenancy")
        visitor_name = (request.POST.get("visitor_name") or "").strip()[:140]
        visitor_phone = (request.POST.get("visitor_phone") or "").strip()[:30]
        id_number = (request.POST.get("id_number") or "").strip()[:60]
        purpose = (request.POST.get("purpose") or "").strip()[:180]

        if not tenancy_id or not visitor_name:
            messages.error(request, "Select a resident and enter the visitor's name.")
            return redirect("tenants:visitors")

        tenancy = get_object_or_404(
            Tenancy.objects.select_related("room", "room__hostel"),
            pk=tenancy_id,
            room__hostel__in=hostels,
        )
        VisitorLog.objects.create(
            hostel=tenancy.room.hostel,
            tenancy=tenancy,
            visitor_name=visitor_name,
            visitor_phone=visitor_phone,
            id_number=id_number,
            purpose=purpose,
            logged_by=request.user,
        )
        messages.success(request, f"Checked in visitor {visitor_name} for {tenancy.full_name}.")
        return redirect("tenants:visitors")

    qs = VisitorLog.objects.filter(hostel__in=hostels).select_related(
        "hostel", "tenancy", "tenancy__room", "logged_by"
    )
    if selected_hostel_id:
        qs = qs.filter(hostel_id=selected_hostel_id)
    if status_filter == "inside":
        qs = qs.filter(checked_out_at__isnull=True)
    elif status_filter == "out":
        qs = qs.filter(checked_out_at__isnull=False)

    active_tenancies = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE, room__hostel__in=hostels
    ).select_related("room", "room__hostel").order_by("room__hostel__name", "room__room_number", "full_name")

    return render(
        request,
        "tenants/visitors.html",
        {
            "visitors": qs[:200],
            "hostels": hostels,
            "selected_hostel_id": selected_hostel_id,
            "status_filter": status_filter,
            "active_tenancies": active_tenancies,
            "inside_count": VisitorLog.objects.filter(hostel__in=hostels, checked_out_at__isnull=True).count(),
        },
    )


@login_required
@staff_required
@feature_required("enable_visitor_log")
@require_POST
def visitor_checkout_view(request, pk):
    """Mark a visitor as checked out at the gate."""
    log = get_object_or_404(VisitorLog, pk=pk, hostel__in=request.user.accessible_hostels())
    log.checked_out_at = timezone.now()
    log.save(update_fields=["checked_out_at"])
    messages.success(request, f"Checked out visitor {log.visitor_name}.")
    return redirect("tenants:visitors")


@login_required
@staff_required
@feature_required("enable_parcel_desk")
def parcel_desk_view(request):
    """Log deliveries/packages received at the gate and notify residents automatically."""
    hostels = request.user.accessible_hostels()
    status_filter = request.GET.get("status", "WAITING")

    if request.method == "POST":
        tenancy_id = request.POST.get("tenancy")
        description = (request.POST.get("description") or "").strip()[:200]
        courier_name = (request.POST.get("courier_name") or "").strip()[:120]
        tracking_ref = (request.POST.get("tracking_ref") or "").strip()[:80]
        if not tenancy_id or not description:
            messages.error(request, "Select a resident and enter a package description.")
            return redirect("tenants:parcels")

        tenancy = get_object_or_404(
            Tenancy.objects.select_related("room", "room__hostel"),
            pk=tenancy_id,
            room__hostel__in=hostels,
        )
        ParcelDelivery.objects.create(
            hostel=tenancy.room.hostel,
            tenancy=tenancy,
            courier_name=courier_name,
            tracking_ref=tracking_ref,
            description=description,
            received_by=request.user,
        )
        if tenancy.email:
            send_branded_email(
                subject=f"Parcel Arrived at Front Desk - {tenancy.room.hostel.name}",
                message=(
                    f"Hello {tenancy.full_name},\n\n"
                    f"A parcel has arrived for you at the {tenancy.room.hostel.name} front desk.\n\n"
                    f"Package: {description}\n"
                    f"Courier: {courier_name or 'Front Desk Drop-Off'}\n"
                    f"Reference: {tracking_ref or '-'}\n\n"
                    f"Please come to the gate/front desk with your ID to collect it."
                ),
                recipient_list=[tenancy.email],
                fail_silently=True,
            )
        if tenancy.phone_e164:
            send_sms(
                tenancy.phone_e164,
                f"Parcel arrived at {tenancy.room.hostel.name} front desk: {description}. Please pick up with your ID.",
            )
        messages.success(request, f"Logged parcel for {tenancy.full_name} and sent arrival notification.")
        return redirect("tenants:parcels")

    qs = ParcelDelivery.objects.filter(hostel__in=hostels).select_related(
        "hostel", "tenancy", "tenancy__room", "received_by"
    )
    if status_filter in dict(ParcelDelivery.Status.choices):
        qs = qs.filter(status=status_filter)

    active_tenancies = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE, room__hostel__in=hostels
    ).select_related("room", "room__hostel").order_by("room__hostel__name", "room__room_number", "full_name")

    return render(
        request,
        "tenants/parcels.html",
        {
            "parcels": qs[:200],
            "status_filter": status_filter,
            "active_tenancies": active_tenancies,
            "waiting_count": ParcelDelivery.objects.filter(
                hostel__in=hostels, status=ParcelDelivery.Status.WAITING
            ).count(),
        },
    )


@login_required
@staff_required
@feature_required("enable_parcel_desk")
@require_POST
def parcel_pickup_view(request, pk):
    """Confirm resident pickup of a parcel."""
    parcel = get_object_or_404(ParcelDelivery, pk=pk, hostel__in=request.user.accessible_hostels())
    parcel.status = ParcelDelivery.Status.PICKED_UP
    parcel.picked_up_at = timezone.now()
    parcel.picked_up_by_name = (request.POST.get("picked_up_by_name") or parcel.tenancy.full_name).strip()[:140]
    parcel.save(update_fields=["status", "picked_up_at", "picked_up_by_name"])
    messages.success(request, f"Confirmed parcel pickup for {parcel.tenancy.full_name}.")
    return redirect("tenants:parcels")


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_incident_log")
def incident_log_view(request):
    """Record and review resident rule violations, curfew breaches, and conduct warnings."""
    hostels = request.user.accessible_hostels()
    severity_filter = request.GET.get("severity", "")

    if request.method == "POST":
        tenancy_id = request.POST.get("tenancy")
        category = request.POST.get("category") or IncidentLog.Category.CONDUCT
        severity = request.POST.get("severity") or IncidentLog.Severity.LOW
        summary = (request.POST.get("summary") or "").strip()
        action_taken = (request.POST.get("action_taken") or "").strip()[:240]
        blocks_renewal = request.POST.get("blocks_renewal") == "on"

        if not tenancy_id or not summary:
            messages.error(request, "Select a resident and describe the incident.")
            return redirect("tenants:incidents")

        tenancy = get_object_or_404(Tenancy, pk=tenancy_id, room__hostel__in=hostels)
        IncidentLog.objects.create(
            tenancy=tenancy,
            category=category,
            severity=severity,
            summary=summary,
            action_taken=action_taken,
            blocks_renewal=blocks_renewal,
            reported_by=request.user,
        )
        messages.success(request, f"Incident logged for {tenancy.full_name}.")
        return redirect("tenants:incidents")

    qs = IncidentLog.objects.filter(tenancy__room__hostel__in=hostels).select_related(
        "tenancy", "tenancy__room", "tenancy__room__hostel", "reported_by"
    )
    if severity_filter in dict(IncidentLog.Severity.choices):
        qs = qs.filter(severity=severity_filter)

    active_tenancies = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE, room__hostel__in=hostels
    ).select_related("room", "room__hostel").order_by("room__hostel__name", "room__room_number", "full_name")

    return render(
        request,
        "tenants/incidents.html",
        {
            "incidents": qs[:200],
            "severity_filter": severity_filter,
            "categories": IncidentLog.Category.choices,
            "severities": IncidentLog.Severity.choices,
            "active_tenancies": active_tenancies,
        },
    )
