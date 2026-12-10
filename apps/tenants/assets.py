"""Bulk Key, Padlock, Wi-Fi Voucher, and Asset Tracking per Resident."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.tenants.models import IssuedAsset, Tenancy


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_asset_tracking")
def asset_tracking_view(request):
    """Track room keys, padlocks, Wi-Fi vouchers, and assets issued to residents."""
    hostels = request.user.accessible_hostels()
    status_filter = request.GET.get("status", "out")
    selected_hostel_id = request.GET.get("hostel", "")

    if request.method == "POST":
        tenancy_ids = request.POST.getlist("tenancies")
        single_tid = request.POST.get("tenancy")
        if single_tid and single_tid not in tenancy_ids:
            tenancy_ids.append(single_tid)
        asset_type = request.POST.get("asset_type") or IssuedAsset.AssetType.ROOM_KEY
        label = (request.POST.get("label") or "").strip()[:120]
        notes = (request.POST.get("notes") or "").strip()[:240]
        try:
            qty = max(1, int(request.POST.get("quantity", "1")))
        except ValueError:
            qty = 1

        if not tenancy_ids or not label:
            messages.error(request, "Select at least one resident and enter an asset label/code.")
            return redirect("tenants:assets")

        targets = Tenancy.objects.filter(
            pk__in=tenancy_ids,
            room__hostel__in=hostels,
            status=Tenancy.Status.ACTIVE,
        ).select_related("room")
        created = 0
        for t in targets:
            IssuedAsset.objects.create(
                tenancy=t,
                asset_type=asset_type,
                label=label,
                quantity=qty,
                issued_by=request.user,
                notes=notes,
            )
            created += 1
        messages.success(request, f"Issued {created} asset record(s) successfully.")
        return redirect("tenants:assets")

    qs = IssuedAsset.objects.filter(tenancy__room__hostel__in=hostels).select_related(
        "tenancy", "tenancy__room", "tenancy__room__hostel", "issued_by", "returned_by"
    )
    if selected_hostel_id:
        qs = qs.filter(tenancy__room__hostel_id=selected_hostel_id)
    if status_filter == "out":
        qs = qs.filter(returned_at__isnull=True)
    elif status_filter == "returned":
        qs = qs.filter(returned_at__isnull=False)

    active_tenancies = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE, room__hostel__in=hostels
    ).select_related("room", "room__hostel").order_by("room__hostel__name", "room__room_number", "full_name")

    return render(
        request,
        "tenants/assets.html",
        {
            "assets": qs[:250],
            "hostels": hostels,
            "selected_hostel_id": selected_hostel_id,
            "status_filter": status_filter,
            "active_tenancies": active_tenancies,
            "asset_types": IssuedAsset.AssetType.choices,
            "return_conditions": IssuedAsset.ReturnCondition.choices,
            "out_count": IssuedAsset.objects.filter(
                tenancy__room__hostel__in=hostels, returned_at__isnull=True
            ).count(),
        },
    )


@login_required
@capability_required("can_manage_tenants")
@feature_required("enable_asset_tracking")
@require_POST
def return_asset_view(request, pk):
    """Mark an issued key/asset as returned (Good, Damaged, or Lost)."""
    asset = get_object_or_404(
        IssuedAsset.objects.select_related("tenancy"),
        pk=pk,
        tenancy__room__hostel__in=request.user.accessible_hostels(),
    )
    condition = (request.POST.get("return_condition") or IssuedAsset.ReturnCondition.GOOD).upper()
    if condition not in dict(IssuedAsset.ReturnCondition.choices):
        condition = IssuedAsset.ReturnCondition.GOOD
    asset.returned_at = timezone.now()
    asset.returned_by = request.user
    asset.return_condition = condition
    asset.save(update_fields=["returned_at", "returned_by", "return_condition"])
    messages.success(request, f"Marked '{asset.label}' for {asset.tenancy.full_name} as {asset.get_return_condition_display()}.")
    return redirect(request.POST.get("next") or "tenants:assets")
