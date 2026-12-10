"""Move-Out Deposit Settlement & Signed Clearance Certificate workflow."""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import SiteConfiguration
from apps.notifications.mailer import send_branded_email
from apps.notifications.pdf_gen import generate_clearance_pdf
from apps.payments.models import DepositTransaction, FinanceAuditLog, PaymentMethod
from apps.tenants.models import IssuedAsset, Tenancy


def compute_settlement_summary(tenancy: Tenancy) -> dict:
    deposit_held = max(Decimal("0.00"), tenancy.deposit_held)
    unpaid_rent = max(Decimal("0.00"), tenancy.balance)
    damage_owed = max(Decimal("0.00"), tenancy.damage_balance_total)
    total_deductions = unpaid_rent + damage_owed
    net_delta = deposit_held - total_deductions
    net_refund_due = max(Decimal("0.00"), net_delta)
    net_balance_owed = max(Decimal("0.00"), -net_delta)
    unreturned_assets = IssuedAsset.objects.filter(tenancy=tenancy, returned_at__isnull=True).count()
    is_clear = net_balance_owed == 0 and unreturned_assets == 0
    return {
        "deposit_held": deposit_held,
        "unpaid_rent": unpaid_rent,
        "damage_owed": damage_owed,
        "total_deductions": total_deductions,
        "net_refund_due": net_refund_due,
        "net_balance_owed": net_balance_owed,
        "unreturned_assets": unreturned_assets,
        "is_clear": is_clear,
        "status_label": "Cleared for Move-Out" if is_clear else "Pending Settlement / Returns",
    }


@login_required
@capability_required("can_manage_finance", "can_manage_tenants")
@feature_required("enable_deposit_settlement")
def move_out_settlement_view(request, pk):
    """One-click move-out settlement sheet netting Deposit Held - Damages - Unpaid Rent."""
    tenancy = get_object_or_404(
        Tenancy.objects.with_financials().select_related("room", "room__hostel"),
        pk=pk,
    )
    summary = compute_settlement_summary(tenancy)
    unreturned = IssuedAsset.objects.filter(tenancy=tenancy, returned_at__isnull=True)

    if request.GET.get("format") == "pdf":
        brand = SiteConfiguration.get_solo().site_name or "HostelFlow"
        pdf_bytes = generate_clearance_pdf(tenancy, summary, brand_name=brand)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="Clearance-{tenancy.room.room_number}.pdf"'
        return resp

    if request.method == "POST":
        action = (request.POST.get("action") or "finalize").strip()
        method = (request.POST.get("refund_method") or PaymentMethod.MOMO).upper()
        if method not in (PaymentMethod.MOMO, PaymentMethod.CASH, PaymentMethod.BANK):
            method = PaymentMethod.MOMO
        archive_after = request.POST.get("archive_tenancy") == "on"

        with transaction.atomic():
            if summary["deposit_held"] > 0:
                applied_to_charges = min(summary["deposit_held"], summary["total_deductions"])
                if applied_to_charges > 0:
                    DepositTransaction.objects.create(
                        tenancy=tenancy,
                        tx_type=DepositTransaction.TxType.DEDUCTED,
                        amount=applied_to_charges,
                        method=method,
                        recorded_by=request.user,
                        notes="Move-out settlement deduction against unpaid rent/damages",
                    )
                if summary["net_refund_due"] > 0:
                    DepositTransaction.objects.create(
                        tenancy=tenancy,
                        tx_type=DepositTransaction.TxType.REFUNDED,
                        amount=summary["net_refund_due"],
                        method=method,
                        recorded_by=request.user,
                        notes="Final move-out deposit refund",
                    )
            if archive_after and tenancy.status == Tenancy.Status.ACTIVE:
                tenancy.status = Tenancy.Status.ARCHIVED
                tenancy.archived_at = timezone.now()
                tenancy.save(update_fields=["status", "archived_at"])

            FinanceAuditLog.objects.create(
                action=FinanceAuditLog.Action.DEPOSIT_SETTLED,
                actor=request.user,
                hostel=tenancy.room.hostel,
                tenancy=tenancy,
                amount=summary["net_refund_due"],
                reference=f"CLEAR-{tenancy.room.room_number}",
                details=(
                    f"Move-out settlement finalized. Held: GH₵ {summary['deposit_held']:,.2f}, "
                    f"Deductions: GH₵ {summary['total_deductions']:,.2f}, "
                    f"Net Refund: GH₵ {summary['net_refund_due']:,.2f}."
                ),
            )

        if tenancy.email:
            cfg = SiteConfiguration.get_solo()
            attachments = None
            if cfg.enable_pdf_attachments:
                pdf_bytes = generate_clearance_pdf(tenancy, summary, brand_name=cfg.site_name or "HostelFlow")
                attachments = [(f"Clearance-{tenancy.room.room_number}.pdf", pdf_bytes, "application/pdf")]
            send_branded_email(
                subject=f"Move-Out Clearance & Deposit Settlement - {tenancy.room.hostel.name}",
                message=(
                    f"Hello {tenancy.full_name},\n\n"
                    f"Your move-out deposit settlement for {tenancy.room.hostel.name} (Room {tenancy.room.room_number}) has been processed.\n\n"
                    f"Deposit Held: GH₵ {summary['deposit_held']:,.2f}\n"
                    f"Total Deductions: GH₵ {summary['total_deductions']:,.2f}\n"
                    f"Net Refund Due: GH₵ {summary['net_refund_due']:,.2f}\n"
                    f"Status: {summary['status_label']}\n"
                ),
                recipient_list=[tenancy.email],
                attachments=attachments,
                fail_silently=True,
            )

        messages.success(
            request,
            f"Move-out settlement finalized for {tenancy.full_name}. Clearance certificate is ready to print or download.",
        )
        return redirect("tenants:settlement", pk=tenancy.pk)

    return render(
        request,
        "tenants/settlement.html",
        {
            "tenancy": tenancy,
            "summary": summary,
            "unreturned_assets": unreturned,
            "methods": PaymentMethod.choices,
        },
    )
