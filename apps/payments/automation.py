"""Finance Automation: Late-Fee Rules, MoMo/Bank CSV Auto-Reconciliation, Vendor Statements, and Landlord Payouts."""

import csv
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import io

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.rbac import capability_required, owner_required
from apps.hostels.features import feature_required
from apps.hostels.models import Hostel
from apps.payments.models import (
    Expense,
    FinanceAuditLog,
    LateFeeCharge,
    Payment,
    PaymentMethod,
)
from apps.tenants.models import Tenancy, normalize_ghana_phone


@login_required
@capability_required("can_manage_finance")
@feature_required("enable_late_fees")
def late_fees_view(request):
    """Configure per-hostel late-fee grace periods and apply automated late fees to overdue debtors."""
    hostels = list(request.user.accessible_hostels())
    today = timezone.localdate()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "save_policy":
            hostel = get_object_or_404(Hostel, pk=request.POST.get("hostel_id"), pk__in=[h.pk for h in hostels])
            hostel.late_fee_type = request.POST.get("late_fee_type") or "NONE"
            try:
                hostel.late_fee_grace_days = max(0, int(request.POST.get("late_fee_grace_days", "14")))
                hostel.late_fee_amount = max(Decimal("0.00"), Decimal(request.POST.get("late_fee_amount", "0") or "0"))
            except (ValueError, InvalidOperation):
                messages.error(request, "Provide valid grace days and late fee amount.")
                return redirect("payments:late_fees")
            hostel.save(update_fields=["late_fee_type", "late_fee_grace_days", "late_fee_amount"])
            messages.success(request, f"Updated late-fee policy for {hostel.name}.")
            return redirect("payments:late_fees")

        if action == "apply_fees":
            applied = 0
            with transaction.atomic():
                for h in hostels:
                    if h.late_fee_type == "NONE" or h.late_fee_amount <= 0:
                        continue
                    cutoff = today - timedelta(days=h.late_fee_grace_days)
                    debtors = Tenancy.objects.with_financials().filter(
                        room__hostel=h,
                        status=Tenancy.Status.ACTIVE,
                        start_date__lte=cutoff,
                    )
                    for t in debtors:
                        if t.balance <= 0:
                            continue
                        if LateFeeCharge.objects.filter(tenancy=t, applied_at__date__gte=today - timedelta(days=25)).exists():
                            continue
                        if h.late_fee_type == "PERCENT":
                            fee = (t.balance * h.late_fee_amount / Decimal("100")).quantize(Decimal("0.01"))
                        else:
                            fee = h.late_fee_amount.quantize(Decimal("0.01"))
                        if fee <= 0:
                            continue
                        t.amount_due = (t.amount_due + fee).quantize(Decimal("0.01"))
                        t.save(update_fields=["amount_due"])
                        LateFeeCharge.objects.create(
                            tenancy=t,
                            amount=fee,
                            reason=f"Auto late fee ({h.get_late_fee_type_display()}, >{h.late_fee_grace_days}d grace)",
                            applied_by=request.user,
                        )
                        FinanceAuditLog.objects.create(
                            action=FinanceAuditLog.Action.PAYMENT_RECORDED,
                            actor=request.user,
                            hostel=h,
                            tenancy=t,
                            amount=fee,
                            reference="LATE-FEE",
                            details=f"Applied late fee GH₵ {fee:,.2f} to {t.full_name}.",
                        )
                        applied += 1
            messages.success(request, f"Applied late fees to {applied} overdue debtor(s).")
            return redirect("payments:late_fees")

    recent_charges = LateFeeCharge.objects.filter(tenancy__room__hostel__in=hostels).select_related(
        "tenancy", "tenancy__room", "tenancy__room__hostel", "applied_by"
    )[:50]
    return render(
        request,
        "payments/late_fees.html",
        {
            "hostels": hostels,
            "recent_charges": recent_charges,
        },
    )


@login_required
@capability_required("can_manage_finance")
@feature_required("enable_statement_reconcile")
def statement_reconcile_view(request):
    """Upload raw MoMo/Bank CSV statement, auto-match incoming transfers to debtors, and post in one click."""
    hostels = request.user.accessible_hostels()
    matched_rows = []
    unmatched_rows = []

    active_tenancies = list(
        Tenancy.objects.with_financials()
        .filter(status=Tenancy.Status.ACTIVE, room__hostel__in=hostels)
        .select_related("room", "room__hostel")
    )
    by_phone = {t.phone_e164: t for t in active_tenancies if t.phone_e164}

    if request.method == "POST":
        action = (request.POST.get("action") or "parse").strip()

        if action == "post_matched":
            posted = 0
            count = int(request.POST.get("row_count", "0") or "0")
            with transaction.atomic():
                for i in range(count):
                    if request.POST.get(f"include_{i}") != "on":
                        continue
                    tid = request.POST.get(f"tenancy_{i}")
                    amt_raw = request.POST.get(f"amount_{i}", "0")
                    ref = (request.POST.get(f"ref_{i}") or "").strip()[:80]
                    try:
                        amt = Decimal(amt_raw).quantize(Decimal("0.01"))
                    except (InvalidOperation, TypeError):
                        continue
                    if amt <= 0 or not tid:
                        continue
                    tenancy = Tenancy.objects.filter(pk=tid, room__hostel__in=hostels).first()
                    if not tenancy:
                        continue
                    Payment.objects.create(
                        tenancy=tenancy,
                        amount=amt,
                        method=PaymentMethod.MOMO,
                        reference_no=ref or "CSV-RECON",
                        payment_date=timezone.localdate(),
                        received_by=request.user,
                    )
                    posted += 1
            messages.success(request, f"Reconciled and posted {posted} payment(s) to the ledger.")
            return redirect("payments:reconcile")

        csv_file = request.FILES.get("statement_csv")
        if not csv_file:
            messages.error(request, "Upload a .csv MoMo or bank statement file.")
            return redirect("payments:reconcile")

        raw_text = csv_file.read().decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(raw_text))
        for row in reader:
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            phone_val = norm.get("phone") or norm.get("msisdn") or norm.get("sender") or norm.get("mobile") or ""
            amt_val = norm.get("amount") or norm.get("credit") or norm.get("paid") or "0"
            ref_val = norm.get("reference") or norm.get("ref") or norm.get("transaction id") or norm.get("txn") or ""
            name_val = norm.get("name") or norm.get("payer") or norm.get("description") or ""
            try:
                amt = Decimal(amt_val.replace(",", "").replace("GHS", "").replace("GH₵", "").strip())
            except (InvalidOperation, ValueError):
                continue
            if amt <= 0:
                continue

            matched = None
            if phone_val:
                try:
                    matched = by_phone.get(normalize_ghana_phone(phone_val))
                except Exception:
                    matched = None
            if not matched and name_val:
                low = name_val.lower()
                matched = next((t for t in active_tenancies if t.full_name.lower() in low or low in t.full_name.lower()), None)

            if matched:
                matched_rows.append({"tenancy": matched, "amount": amt, "ref": ref_val, "raw_payer": phone_val or name_val})
            else:
                unmatched_rows.append({"amount": amt, "ref": ref_val, "raw_payer": phone_val or name_val})

    return render(
        request,
        "payments/reconcile.html",
        {
            "matched_rows": matched_rows,
            "unmatched_rows": unmatched_rows,
        },
    )


@login_required
@capability_required("can_manage_finance")
@feature_required("enable_expense_invoices")
def vendor_statements_view(request):
    """Per-vendor expense totals and uploaded invoice receipts."""
    hostels = request.user.accessible_hostels()
    vendors = (
        Expense.objects.filter(hostel__in=hostels)
        .exclude(vendor_name="")
        .values("vendor_name", "vendor_phone")
        .annotate(total_spend=Sum("amount"), tx_count=Count("id"))
        .order_by("-total_spend")
    )
    invoiced_expenses = Expense.objects.filter(hostel__in=hostels).exclude(receipt_file="").select_related("hostel")[:50]
    return render(
        request,
        "payments/vendors.html",
        {
            "vendors": vendors,
            "invoiced_expenses": invoiced_expenses,
        },
    )


@login_required
@owner_required
@feature_required("enable_landlord_payouts")
def landlord_payouts_view(request):
    """Monthly Landlord / Property-Owner Payout Statements with management commission calculation."""
    hostels = list(request.user.accessible_hostels())
    today = timezone.localdate()
    month_str = (request.GET.get("month") or today.strftime("%Y-%m")).strip()
    try:
        year_num, month_num = [int(p) for p in month_str.split("-")]
    except Exception:
        year_num, month_num = today.year, today.month
        month_str = f"{year_num:04d}-{month_num:02d}"

    if request.method == "POST":
        h = get_object_or_404(Hostel, pk=request.POST.get("hostel_id"), pk__in=[x.pk for x in hostels])
        h.landlord_name = (request.POST.get("landlord_name") or "").strip()[:140]
        h.landlord_email = (request.POST.get("landlord_email") or "").strip()[:254]
        try:
            h.management_commission_pct = max(
                Decimal("0.00"), min(Decimal("100.00"), Decimal(request.POST.get("management_commission_pct", "10") or "10"))
            )
        except InvalidOperation:
            h.management_commission_pct = Decimal("10.00")
        h.save(update_fields=["landlord_name", "landlord_email", "management_commission_pct"])
        messages.success(request, f"Updated landlord payout settings for {h.name}.")
        return redirect(f"{request.path}?month={month_str}")

    rows = []
    for h in hostels:
        gross = (
            Payment.objects.filter(
                tenancy__room__hostel=h,
                is_voided=False,
                payment_date__year=year_num,
                payment_date__month=month_num,
            ).aggregate(s=Sum("amount"))["s"]
            or Decimal("0.00")
        )
        expenses = (
            Expense.objects.filter(
                hostel=h,
                expense_date__year=year_num,
                expense_date__month=month_num,
            ).aggregate(s=Sum("amount"))["s"]
            or Decimal("0.00")
        )
        commission = (gross * h.management_commission_pct / Decimal("100")).quantize(Decimal("0.01"))
        net_payout = gross - expenses - commission
        rows.append(
            {
                "hostel": h,
                "gross": gross,
                "expenses": expenses,
                "commission_pct": h.management_commission_pct,
                "commission": commission,
                "net_payout": net_payout,
            }
        )

    return render(
        request,
        "payments/landlord_payouts.html",
        {
            "rows": rows,
            "month_str": month_str,
        },
    )
