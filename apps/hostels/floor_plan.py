"""Interactive Bed-Slot Visual Floor Plan & Instant Bed/Room Transfers."""

from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import Room
from apps.tenants.models import Tenancy


def _bed_code(index: int) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return f"Bed {letters[index]}" if index < len(letters) else f"Bed {index + 1}"


@login_required
@feature_required("enable_floor_plan")
def floor_plan_view(request):
    """Visual bed-by-bed room occupancy matrix with gender matching and instant bed/room transfers."""
    hostels = request.user.accessible_hostels()
    selected_hostel_id = request.GET.get("hostel", "")
    gender_filter = (request.GET.get("gender") or "").upper()

    rooms_qs = Room.objects.filter(is_active=True, hostel__in=hostels).select_related("hostel")
    if selected_hostel_id:
        rooms_qs = rooms_qs.filter(hostel_id=selected_hostel_id)

    rooms = list(rooms_qs)
    active_tenancies = list(
        Tenancy.objects.with_financials()
        .filter(status=Tenancy.Status.ACTIVE, room__in=rooms)
        .select_related("room", "room__hostel")
        .order_by("bed_label", "full_name")
    )
    by_room: dict = defaultdict(list)
    for t in active_tenancies:
        by_room[t.room_id].append(t)

    grouped: dict = defaultdict(lambda: defaultdict(list))
    for room in rooms:
        occupants = by_room.get(room.id, [])
        genders = {t.gender for t in occupants if t.gender in ("MALE", "FEMALE")}
        if gender_filter in ("MALE", "FEMALE") and genders and gender_filter not in genders:
            continue
        room_gender = (
            "Mixed" if len(genders) > 1 else (next(iter(genders)).title() if genders else "Open")
        )
        slots = []
        used_ids = set()
        for idx in range(max(room.capacity, len(occupants))):
            code = _bed_code(idx)
            matched = next((o for o in occupants if o.bed_label == code and o.pk not in used_ids), None)
            if not matched:
                matched = next((o for o in occupants if o.pk not in used_ids and not o.bed_label), None)
            if not matched:
                matched = next((o for o in occupants if o.pk not in used_ids), None)
            if matched:
                used_ids.add(matched.pk)
            slots.append({"bed": code, "tenancy": matched})

        floor_label = room.get_floor_display() if room.floor else "Single Level"
        grouped[room.hostel][floor_label].append(
            {
                "room": room,
                "slots": slots,
                "room_gender": room_gender,
                "occupied": len(occupants),
                "vacancies": max(0, room.capacity - len(occupants)),
            }
        )

    hostel_groups = [
        {"hostel": h, "floors": list(floors.items())}
        for h, floors in grouped.items()
    ]
    all_rooms = Room.objects.filter(is_active=True, hostel__in=hostels).select_related("hostel")

    return render(
        request,
        "hostels/floor_plan.html",
        {
            "hostels": hostels,
            "selected_hostel_id": selected_hostel_id,
            "gender_filter": gender_filter,
            "hostel_groups": hostel_groups,
            "active_tenancies": active_tenancies,
            "all_rooms": all_rooms,
        },
    )


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_floor_plan")
@require_POST
def floor_plan_transfer_view(request):
    """Instant bed assignment or room transfer directly from the visual floor plan."""
    tenancy_id = request.POST.get("tenancy_id")
    target_room_id = request.POST.get("target_room_id")
    bed_label = (request.POST.get("bed_label") or "").strip()[:16]
    adjust_rent = request.POST.get("adjust_rent") == "on"

    tenancy = get_object_or_404(Tenancy.objects.select_related("room", "room__hostel"), pk=tenancy_id)
    target_room = get_object_or_404(
        Room.objects.select_related("hostel"),
        pk=target_room_id,
        hostel__in=request.user.accessible_hostels(),
    )

    with transaction.atomic():
        old_room = tenancy.room
        tenancy.room = target_room
        tenancy.bed_label = bed_label
        if adjust_rent and old_room.pk != target_room.pk and not tenancy.is_custom_rent:
            tenancy.amount_due = target_room.rent_per_person
        tenancy.save(update_fields=["room", "bed_label", "amount_due"])

    messages.success(
        request,
        f"Moved {tenancy.full_name} to {target_room.hostel.name} Room {target_room.room_number}"
        + (f" ({bed_label})" if bed_label else "")
        + ".",
    )
    return redirect(request.POST.get("next") or "hostels:floor_plan")
