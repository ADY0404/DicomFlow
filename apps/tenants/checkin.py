"""Digital Check-In QR Pass & Caretaker Verification."""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.accounts.rbac import staff_required
from apps.hostels.features import feature_required
from apps.tenants.models import IssuedAsset, Tenancy

CHECKIN_QR_SALT = "hf-resident-checkin-qr-v1"


def make_checkin_token(tenancy_id) -> str:
    return signing.Signer(salt=CHECKIN_QR_SALT).sign(str(tenancy_id))


def build_checkin_verify_url(request, tenancy: Tenancy) -> str:
    token = make_checkin_token(tenancy.pk)
    return request.build_absolute_uri(reverse("tenants:checkin_verify", kwargs={"token": token}))


@login_required
@staff_required
@feature_required("enable_checkin_qr")
def checkin_verify_view(request, token: str):
    """Caretaker/staff QR scan verification screen for check-in clearance and key handover."""
    try:
        tenancy_id = signing.Signer(salt=CHECKIN_QR_SALT).unsign(token)
    except signing.BadSignature:
        return render(request, "tenants/checkin_verify.html", {"invalid_qr": True}, status=400)

    tenancy = get_object_or_404(
        Tenancy.objects.with_financials().select_related("room", "room__hostel", "checked_in_by"),
        pk=tenancy_id,
    )
    rent_paid = tenancy.amount_paid
    rent_due = tenancy.amount_due
    balance = max(Decimal("0.00"), tenancy.balance)
    deposit_balance = max(Decimal("0.00"), tenancy.deposit_balance)
    cleared_for_keys = tenancy.is_confirmed and (rent_paid > 0 or rent_due == 0)

    if request.method == "POST":
        action = (request.POST.get("action") or "checkin").strip()
        if action == "checkin":
            tenancy.checked_in_at = timezone.now()
            tenancy.checked_in_by = request.user
            tenancy.save(update_fields=["checked_in_at", "checked_in_by"])
            key_label = (request.POST.get("key_label") or "").strip()[:120]
            if key_label:
                IssuedAsset.objects.create(
                    tenancy=tenancy,
                    asset_type=IssuedAsset.AssetType.ROOM_KEY,
                    label=key_label,
                    quantity=1,
                    issued_by=request.user,
                    notes="Issued at QR check-in",
                )
            messages.success(request, f"{tenancy.full_name} marked as Checked In.")
        elif action == "undo_checkin":
            tenancy.checked_in_at = None
            tenancy.checked_in_by = None
            tenancy.save(update_fields=["checked_in_at", "checked_in_by"])
            messages.info(request, f"Check-in status cleared for {tenancy.full_name}.")
        return redirect("tenants:checkin_verify", token=token)

    issued_assets = IssuedAsset.objects.filter(tenancy=tenancy)
    return render(
        request,
        "tenants/checkin_verify.html",
        {
            "tenancy": tenancy,
            "token": token,
            "balance": balance,
            "deposit_balance": deposit_balance,
            "cleared_for_keys": cleared_for_keys,
            "issued_assets": issued_assets,
        },
    )
