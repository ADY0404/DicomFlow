"""Resident Engagement & Growth: Pulse Polls & Online Bed Reservations with Hold Deposit."""

from datetime import timedelta
from decimal import Decimal
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import Hostel, Room
from apps.notifications.mailer import send_branded_email
from apps.tenants.models import (
    BedReservation,
    PollResponse,
    ResidentPoll,
    Tenancy,
    normalize_ghana_phone,
)


@login_required
@capability_required("can_manage_comms", "can_manage_tenants")
@feature_required("enable_resident_polls")
def resident_polls_view(request):
    """Create and view 1-click resident pulse polls and hostel health ratings."""
    hostels = request.user.accessible_hostels()

    if request.method == "POST":
        question = (request.POST.get("question") or "").strip()[:220]
        hostel_id = request.POST.get("hostel") or ""
        hostel = hostels.filter(pk=hostel_id).first() if hostel_id else None
        if not question:
            messages.error(request, "Enter a poll question.")
            return redirect("tenants:polls")
        ResidentPoll.objects.create(
            hostel=hostel,
            question=question,
            created_by=request.user,
        )
        messages.success(request, "Pulse poll published to the Tenant Portal.")
        return redirect("tenants:polls")

    polls = (
        ResidentPoll.objects.filter(hostel__in=hostels) | ResidentPoll.objects.filter(hostel__isnull=True)
    ).annotate(
        response_count=Count("responses"),
        avg_rating=Avg("responses__rating"),
    ).select_related("hostel")

    return render(
        request,
        "tenants/polls.html",
        {
            "polls": polls[:50],
            "hostels": hostels,
        },
    )


@login_required
@feature_required("enable_resident_polls")
@require_POST
def submit_poll_response_view(request, pk):
    """Resident submits a 1-to-5 star satisfaction rating from the Tenant Portal."""
    tenancy = Tenancy.objects.filter(user=request.user, status=Tenancy.Status.ACTIVE).first()
    if not tenancy:
        messages.error(request, "Active tenancy required to vote.")
        return redirect("tenants:portal")

    poll = get_object_or_404(ResidentPoll, pk=pk, is_active=True)
    try:
        rating = max(1, min(5, int(request.POST.get("rating", "5"))))
    except ValueError:
        rating = 5
    comment = (request.POST.get("comment") or "").strip()[:240]

    PollResponse.objects.update_or_create(
        poll=poll,
        tenancy=tenancy,
        defaults={"rating": rating, "comment": comment},
    )
    messages.success(request, "Thank you! Your feedback has been recorded.")
    return redirect("tenants:portal")


@feature_required("enable_bed_reservations", fallback_url="home")
def public_reserve_bed_view(request):
    """Public online bed reservation form with 48-hour hold deposit."""
    rooms = (
        Room.objects.filter(is_active=True, hostel__is_active=True)
        .select_related("hostel")
        .with_occupancy()
        .order_by("hostel__name", "floor", "room_number")
    )
    open_rooms = [r for r in rooms if r.vacancies > 0]

    if request.method == "POST":
        room_id = request.POST.get("room")
        full_name = (request.POST.get("full_name") or "").strip()[:150]
        phone_raw = (request.POST.get("phone") or "").strip()
        email = (request.POST.get("email") or "").strip().lower()
        bed_label = (request.POST.get("bed_label") or "").strip()[:16]

        if not room_id or not full_name or not phone_raw:
            messages.error(request, "Select an open room and enter your full name and phone number.")
            return redirect("tenants:reserve_bed")

        room = get_object_or_404(Room.objects.select_related("hostel"), pk=room_id, is_active=True)
        try:
            phone_e164 = normalize_ghana_phone(phone_raw)
        except Exception:
            messages.error(request, "Enter a valid Ghana phone number.")
            return redirect("tenants:reserve_bed")

        hold_fee = max(Decimal("50.00"), room.hostel.default_deposit or Decimal("100.00"))
        ref = f"HOLD-{secrets.token_hex(4).upper()}"
        expires_at = timezone.now() + timedelta(hours=48)
        res = BedReservation.objects.create(
            hostel=room.hostel,
            room=room,
            bed_label=bed_label,
            full_name=full_name,
            phone_e164=phone_e164,
            email=email,
            hold_fee=hold_fee,
            reference=ref,
            expires_at=expires_at,
        )
        if email:
            send_branded_email(
                subject=f"Bed Reservation Held ({ref}) - {room.hostel.name}",
                message=(
                    f"Hello {full_name},\n\n"
                    f"Your bed hold request for {room.hostel.name} Room {room.room_number} has been logged.\n\n"
                    f"Hold Reference: {ref}\n"
                    f"Hold Fee: GH₵ {hold_fee:,.2f}\n"
                    f"Expires At: {expires_at:%d %b %Y, %H:%M}\n\n"
                    f"Complete your registration and hold fee payment before expiry to lock your bed."
                ),
                recipient_list=[email],
                fail_silently=True,
            )
        return render(request, "tenants/reserve_bed.html", {"reservation": res, "open_rooms": open_rooms})

    return render(request, "tenants/reserve_bed.html", {"open_rooms": open_rooms})


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_bed_reservations")
def staff_reservations_view(request):
    """Staff queue to view, confirm hold payment, or expire online bed reservations."""
    hostels = request.user.accessible_hostels()
    now = timezone.now()
    # Auto-expire overdue pending reservations
    BedReservation.objects.filter(
        hostel__in=hostels, status=BedReservation.Status.PENDING, expires_at__lt=now
    ).update(status=BedReservation.Status.EXPIRED)

    if request.method == "POST":
        pk = request.POST.get("reservation_id")
        new_status = (request.POST.get("status") or "").upper()
        res = get_object_or_404(BedReservation, pk=pk, hostel__in=hostels)
        if new_status in dict(BedReservation.Status.choices):
            res.status = new_status
            res.save(update_fields=["status"])
            messages.success(request, f"Updated reservation {res.reference} to {res.get_status_display()}.")
        return redirect("tenants:reservations")

    reservations = BedReservation.objects.filter(hostel__in=hostels).select_related("hostel", "room")[:150]
    return render(request, "tenants/reservations_list.html", {"reservations": reservations})
