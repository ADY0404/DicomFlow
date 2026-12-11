"""Tenant Room-Swap Requests & Management Approval Queue (with automatic rent-difference adjustment)."""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import Room
from apps.notifications.mailer import send_branded_email
from apps.tenants.models import RoomSwapRequest, Tenancy


@login_required
@feature_required("enable_room_swaps")
@require_POST
def request_room_swap_view(request):
    """Confirmed tenant submits a room-swap request from the Tenant Portal."""
    tenancy = (
        Tenancy.objects.filter(user=request.user, status=Tenancy.Status.ACTIVE, is_confirmed=True)
        .select_related("room", "room__hostel")
        .first()
    )
    if not tenancy:
        messages.error(request, "Only confirmed active residents can request a room swap.")
        return redirect("tenants:portal")

    target_room_id = request.POST.get("target_room")
    reason = (request.POST.get("reason") or "").strip()[:500]
    target_room = get_object_or_404(Room, pk=target_room_id, hostel=tenancy.room.hostel, is_active=True)

    if target_room.pk == tenancy.room_id:
        messages.error(request, "You are already assigned to that room.")
        return redirect("tenants:portal")

    if RoomSwapRequest.objects.filter(tenancy=tenancy, status=RoomSwapRequest.Status.PENDING).exists():
        messages.warning(request, "You already have a pending room-swap request under review.")
        return redirect("tenants:portal")

    diff = (target_room.rent_per_person - tenancy.room.rent_per_person).quantize(Decimal("0.01"))
    RoomSwapRequest.objects.create(
        tenancy=tenancy,
        from_room=tenancy.room,
        target_room=target_room,
        reason=reason,
        rent_difference=diff,
    )
    messages.success(
        request,
        f"Room-swap request to Room {target_room.room_number} submitted for management approval.",
    )
    from django.urls import reverse
    return redirect(f"{reverse('tenants:portal')}?tab=swap")


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_room_swaps")
def room_swaps_queue_view(request):
    """Management queue to approve or reject resident room-swap requests."""
    hostels = request.user.accessible_hostels()
    status_filter = request.GET.get("status", "ALL")
    qs = RoomSwapRequest.objects.filter(from_room__hostel__in=hostels).select_related(
        "tenancy", "from_room", "from_room__hostel", "target_room", "target_room__hostel", "reviewed_by"
    )
    if status_filter in dict(RoomSwapRequest.Status.choices):
        qs = qs.filter(status=status_filter)

    return render(
        request,
        "tenants/swaps.html",
        {
            "swaps": qs[:200],
            "status_filter": status_filter,
            "statuses": RoomSwapRequest.Status.choices,
        },
    )


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_room_swaps")
@require_POST
def review_room_swap_view(request, pk):
    """Approve (transfer + adjust rent difference) or Reject a resident room-swap request."""
    swap = get_object_or_404(
        RoomSwapRequest.objects.select_related("tenancy", "from_room", "from_room__hostel", "target_room"),
        pk=pk,
        from_room__hostel__in=request.user.accessible_hostels(),
    )
    if swap.status != RoomSwapRequest.Status.PENDING:
        messages.info(request, "This room-swap request has already been processed.")
        return redirect("tenants:swaps")

    decision = (request.POST.get("decision") or "").lower()
    note = (request.POST.get("review_note") or "").strip()[:240]

    with transaction.atomic():
        if decision == "approve":
            tenancy = swap.tenancy
            tenancy.room = swap.target_room
            tenancy.bed_label = ""
            if not tenancy.is_custom_rent:
                tenancy.amount_due = max(Decimal("0.00"), tenancy.amount_due + swap.rent_difference)
            tenancy.save(update_fields=["room", "bed_label", "amount_due"])
            swap.status = RoomSwapRequest.Status.APPROVED
            swap.reviewed_by = request.user
            swap.reviewed_at = timezone.now()
            swap.review_note = note
            swap.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
            messages.success(
                request,
                f"Approved swap for {tenancy.full_name} to Room {swap.target_room.room_number} "
                f"(rent adjustment: GH₵ {swap.rent_difference:+,.2f}).",
            )
            if tenancy.email:
                send_branded_email(
                    subject=f"Room Swap Approved - Room {swap.target_room.room_number}",
                    message=(
                        f"Hello {tenancy.full_name},\n\n"
                        f"Your room-swap request has been approved.\n\n"
                        f"Previous Room: {swap.from_room.room_number}\n"
                        f"New Room: {swap.target_room.room_number}\n"
                        f"Rent Adjustment: GH₵ {swap.rent_difference:+,.2f}\n"
                        f"Updated Total Rent: GH₵ {tenancy.amount_due:,.2f}\n"
                    ),
                    recipient_list=[tenancy.email],
                    fail_silently=True,
                )
        else:
            swap.status = RoomSwapRequest.Status.REJECTED
            swap.reviewed_by = request.user
            swap.reviewed_at = timezone.now()
            swap.review_note = note
            swap.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
            messages.info(request, f"Rejected room-swap request for {swap.tenancy.full_name}.")

    return redirect("tenants:swaps")
