from decimal import Decimal

from django.http import JsonResponse

from apps.accounts.rbac import capability_required, staff_required
from apps.hostels.models import Room
from apps.payments.models import Payment
from apps.tenants.models import Tenancy


@staff_required
def api_hostels_view(request):
    hostels = request.user.accessible_hostels().order_by("name")
    data = [
        {
            "id": str(h.id),
            "name": h.name,
            "slug": h.slug,
            "has_multiple_floors": h.has_multiple_floors,
            "enable_deposits": h.enable_deposits,
        }
        for h in hostels
    ]
    return JsonResponse({"hostels": data})


@staff_required
def api_tenants_view(request):
    allowed = request.user.accessible_hostels()
    qs = (
        Tenancy.objects.active()
        .filter(room__hostel__in=allowed)
        .select_related("room", "room__hostel")
        .with_financials()[:100]
    )
    show_finance = request.user.is_owner or request.user.can_manage_finance
    rows = []
    for t in qs:
        item = {
            "id": str(t.id),
            "full_name": t.full_name,
            "hostel": t.room.hostel.name,
            "room": t.room.room_number,
            "status": t.status,
            "is_confirmed": t.is_confirmed,
            "end_date": str(t.end_date) if t.end_date else None,
        }
        if show_finance:
            item["amount_due"] = float(t.amount_due)
            item["amount_paid"] = float(t.amount_paid)
            item["balance"] = float(t.balance)
        rows.append(item)
    return JsonResponse({"tenants": rows})


@capability_required("can_manage_finance")
def api_payments_view(request):
    allowed = request.user.accessible_hostels()
    qs = (
        Payment.objects.filter(tenancy__room__hostel__in=allowed)
        .select_related("tenancy", "tenancy__room", "tenancy__room__hostel")[:100]
    )
    rows = [
        {
            "id": str(p.id),
            "receipt_number": p.receipt_number,
            "date": str(p.payment_date),
            "tenant": p.tenancy.full_name,
            "hostel": p.tenancy.room.hostel.name,
            "amount": float(p.amount),
            "method": p.method,
            "is_voided": p.is_voided,
        }
        for p in qs
    ]
    return JsonResponse({"payments": rows})


@staff_required
def api_summary_view(request):
    allowed = request.user.accessible_hostels()
    rooms = list(Room.objects.filter(is_active=True, hostel__in=allowed).with_occupancy())
    capacity = sum(r.capacity for r in rooms)
    occupied = sum(r.active_occupants for r in rooms)
    payload = {
        "hostels_count": allowed.count(),
        "rooms_count": len(rooms),
        "occupied": occupied,
        "capacity": capacity,
        "vacancies": max(0, capacity - occupied),
    }
    if request.user.is_owner or request.user.can_manage_finance:
        tenancies = list(Tenancy.objects.active().filter(room__hostel__in=allowed).with_financials())
        payload["total_expected"] = float(sum((t.amount_due for t in tenancies), Decimal("0.00")))
        payload["total_paid"] = float(sum((t.amount_paid for t in tenancies), Decimal("0.00")))
    return JsonResponse(payload)
