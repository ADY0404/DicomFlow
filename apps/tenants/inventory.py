from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from apps.notifications.models import ActivityLog, SystemEvent, log_activity, publish_event
from apps.tenants.models import RoomInventoryItem, Tenancy

DEFAULT_INVENTORY_ITEMS = [
    ("Room Keys", 1),
    ("Mattress", 1),
    ("Bed Frame", 1),
    ("Study Desk", 1),
    ("Study Chair", 1),
    ("Wardrobe / Locker", 1),
    ("Ceiling Fan / AC", 1),
    ("Lights & Sockets", 1),
]


@login_required
def room_inventory_view(request, pk):
    tenancy = get_object_or_404(
        Tenancy.objects.select_related("room", "room__hostel", "user"),
        pk=pk,
    )
    user = request.user
    is_owner_tenant = getattr(user, "is_tenant", False) and (
        tenancy.user_id == user.pk or (tenancy.email and tenancy.email.lower() == user.email.lower())
    )
    is_staff_viewer = not getattr(user, "is_tenant", False)

    if not (is_owner_tenant or is_staff_viewer):
        return HttpResponseForbidden("You do not have access to this room inventory.")

    if request.method == "POST":
        if not (is_staff_viewer and user.can_manage_tenants):
            return HttpResponseForbidden("You do not have permission to edit room inventory.")
        action = request.POST.get("action", "").strip()

        if action == "seed_defaults":
            existing_names = set(
                tenancy.inventory_items.values_list("item_name", flat=True)
            )
            created = 0
            for name, qty in DEFAULT_INVENTORY_ITEMS:
                if name not in existing_names:
                    RoomInventoryItem.objects.create(
                        tenancy=tenancy,
                        item_name=name,
                        quantity=qty,
                        checkin_condition=RoomInventoryItem.Condition.GOOD,
                        recorded_by=user,
                    )
                    created += 1
            if created:
                messages.success(request, f"Added {created} standard room inventory item(s).")
                publish_event(
                    "INVENTORY",
                    f"Move-in checklist updated for {tenancy.full_name}",
                    audience=SystemEvent.Audience.TENANT,
                    hostel=tenancy.room.hostel,
                    target_user=tenancy.user,
                    actor=user,
                    url=f"/tenants/{tenancy.pk}/inventory/",
                )
            else:
                messages.info(request, "All standard items are already on this checklist.")
            return redirect("tenants:inventory", pk=tenancy.pk)

        if action == "add_item":
            item_name = request.POST.get("item_name", "").strip()
            try:
                quantity = max(1, int(request.POST.get("quantity", "1") or "1"))
            except ValueError:
                quantity = 1
            checkin_condition = request.POST.get("checkin_condition", RoomInventoryItem.Condition.GOOD)
            checkin_notes = request.POST.get("checkin_notes", "").strip()
            checkin_photo = request.FILES.get("checkin_photo")
            if not item_name:
                messages.error(request, "Item name is required.")
            else:
                RoomInventoryItem.objects.create(
                    tenancy=tenancy,
                    item_name=item_name[:80],
                    quantity=quantity,
                    checkin_condition=checkin_condition,
                    checkin_notes=checkin_notes[:255],
                    checkin_photo=checkin_photo,
                    recorded_by=user,
                )
                log_activity(
                    user,
                    f"Added inventory item '{item_name}' for {tenancy.full_name}",
                    category=ActivityLog.Category.TENANT,
                )
                publish_event(
                    "INVENTORY",
                    f"Inventory updated ({item_name}) for {tenancy.full_name}",
                    audience=SystemEvent.Audience.TENANT,
                    hostel=tenancy.room.hostel,
                    target_user=tenancy.user,
                    actor=user,
                    url=f"/tenants/{tenancy.pk}/inventory/",
                )
                messages.success(request, f"Added '{item_name}' to room inventory.")
            return redirect("tenants:inventory", pk=tenancy.pk)

        if action == "update_item":
            item_id = request.POST.get("item_id")
            item = get_object_or_404(RoomInventoryItem, pk=item_id, tenancy=tenancy)
            item.checkin_condition = request.POST.get("checkin_condition", item.checkin_condition)
            item.checkin_notes = request.POST.get("checkin_notes", "").strip()[:255]
            item.checkout_condition = request.POST.get("checkout_condition", "").strip()
            item.checkout_notes = request.POST.get("checkout_notes", "").strip()[:255]
            if request.FILES.get("checkin_photo"):
                item.checkin_photo = request.FILES["checkin_photo"]
            if request.FILES.get("checkout_photo"):
                item.checkout_photo = request.FILES["checkout_photo"]
            item.save()
            messages.success(request, f"Updated '{item.item_name}'.")
            return redirect("tenants:inventory", pk=tenancy.pk)

        if action == "delete_item":
            item_id = request.POST.get("item_id")
            item = get_object_or_404(RoomInventoryItem, pk=item_id, tenancy=tenancy)
            name = item.item_name
            item.delete()
            messages.success(request, f"Removed '{name}' from checklist.")
            return redirect("tenants:inventory", pk=tenancy.pk)

    items = tenancy.inventory_items.select_related("recorded_by").all()
    return render(
        request,
        "tenants/inventory.html",
        {
            "tenancy": tenancy,
            "items": items,
            "conditions": RoomInventoryItem.Condition.choices,
            "is_owner_tenant": is_owner_tenant,
            "is_staff_viewer": is_staff_viewer,
            "base_template": "base.html" if is_owner_tenant else "app_base.html",
        },
    )
