from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.models import Room
from apps.payments.models import (
    ApprovalRequest,
    DailyCashUp,
    DepositTransaction,
    Expense,
    FinanceAuditLog,
    Payment,
    PaymentMethod,
    PaymentPlanInstallment,
    UtilityBill,
    record_finance_audit,
)
from apps.tenants.models import Tenancy

MAKER_CHECKER_EXPENSE_THRESHOLD = Decimal("500.00")


@capability_required("can_manage_finance")
def approvals_queue_view(request):
    allowed_hostels = request.user.accessible_hostels()
    qs = ApprovalRequest.objects.filter(
        hostel__in=allowed_hostels
    ).select_related("hostel", "tenancy", "payment", "requested_by", "reviewed_by")
    status_filter = request.GET.get("status", "PENDING")
    if status_filter in ApprovalRequest.Status.values:
        qs = qs.filter(status=status_filter)

    return render(
        request,
        "payments/approvals.html",
        {
            "requests": qs[:100],
            "status_filter": status_filter,
            "statuses": ApprovalRequest.Status.choices,
            "threshold": MAKER_CHECKER_EXPENSE_THRESHOLD,
        },
    )


@capability_required("can_manage_finance")
@require_POST
def create_approval_request_view(request):
    allowed_hostels = request.user.accessible_hostels()
    req_type = request.POST.get("request_type", "")
    reason = request.POST.get("reason", "").strip()
    if req_type not in ApprovalRequest.RequestType.values or not reason:
        messages.error(request, "Provide a valid request type and reason.")
        return redirect("payments:approvals")

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        amount = Decimal("0")
    if not amount.is_finite() or amount <= 0:
        messages.error(request, "Amount must be greater than 0.")
        return redirect("payments:approvals")

    hostel = allowed_hostels.filter(pk=request.POST.get("hostel")).first()
    payment = None
    tenancy = None
    payload = {}

    if req_type == ApprovalRequest.RequestType.VOID_PAYMENT:
        payment = get_object_or_404(Payment.objects.select_related("tenancy__room__hostel"), pk=request.POST.get("payment_id"))
        tenancy = payment.tenancy
        hostel = payment.tenancy.room.hostel
        amount = payment.amount
    elif req_type == ApprovalRequest.RequestType.DEPOSIT_REFUND:
        tenancy = get_object_or_404(Tenancy.objects.select_related("room__hostel"), pk=request.POST.get("tenancy_id"))
        hostel = tenancy.room.hostel
    elif req_type == ApprovalRequest.RequestType.HIGH_EXPENSE:
        if not hostel:
            messages.error(request, "Select a hostel for the expense approval request.")
            return redirect("payments:approvals")
        payload = {
            "category": request.POST.get("category", Expense.Category.MAINTENANCE),
            "description": request.POST.get("description", reason)[:200],
            "vendor_name": request.POST.get("vendor_name", "")[:120],
        }

    ApprovalRequest.objects.create(
        request_type=req_type,
        hostel=hostel,
        tenancy=tenancy,
        payment=payment,
        amount=amount,
        reason=reason,
        payload=payload,
        requested_by=request.user,
    )
    messages.success(request, "Submitted for second-person (maker-checker) approval.")
    return redirect("payments:approvals")


@capability_required("can_manage_finance")
@require_POST
def review_approval_view(request, pk):
    req = get_object_or_404(
        ApprovalRequest.objects.select_related("hostel", "tenancy", "payment", "requested_by"),
        pk=pk,
    )
    if req.status != ApprovalRequest.Status.PENDING:
        messages.warning(request, "This approval request has already been processed.")
        return redirect("payments:approvals")

    # Strict maker-checker separation of duties: requester cannot approve their own request
    if req.requested_by_id == request.user.pk:
        return HttpResponseForbidden("Maker-checker rule: you cannot approve or reject your own request.")

    decision = request.POST.get("decision", "")
    notes = request.POST.get("review_notes", "").strip()

    if decision == "approve":
        if req.request_type == ApprovalRequest.RequestType.VOID_PAYMENT and req.payment and not req.payment.is_voided:
            req.payment.is_voided = True
            req.payment.voided_by = request.user
            req.payment.voided_at = timezone.now()
            req.payment.void_reason = req.reason
            req.payment.save(update_fields=["is_voided", "voided_by", "voided_at", "void_reason"])
            record_finance_audit(
                FinanceAuditLog.Action.PAYMENT_VOIDED,
                request.user,
                tenancy=req.tenancy,
                amount=req.amount,
                reference=req.payment.receipt_number,
                details=f"Maker-checker approved (requested by {req.requested_by.full_name}): {req.reason}",
            )
        elif req.request_type == ApprovalRequest.RequestType.DEPOSIT_REFUND and req.tenancy:
            DepositTransaction.objects.create(
                tenancy=req.tenancy,
                tx_type=DepositTransaction.TxType.REFUNDED,
                amount=req.amount,
                method=PaymentMethod.MOMO,
                recorded_by=request.user,
                notes=f"Approved refund: {req.reason}",
            )
            record_finance_audit(
                FinanceAuditLog.Action.DEPOSIT_REFUNDED,
                request.user,
                tenancy=req.tenancy,
                amount=req.amount,
                details=f"Maker-checker approved (requested by {req.requested_by.full_name}): {req.reason}",
            )
        elif req.request_type == ApprovalRequest.RequestType.HIGH_EXPENSE and req.hostel:
            Expense.objects.create(
                hostel=req.hostel,
                category=req.payload.get("category", Expense.Category.MAINTENANCE),
                vendor_name=req.payload.get("vendor_name", ""),
                description=req.payload.get("description", req.reason)[:200],
                amount=req.amount,
                recorded_by=request.user,
            )
            record_finance_audit(
                FinanceAuditLog.Action.EXPENSE_RECORDED,
                request.user,
                hostel=req.hostel,
                amount=req.amount,
                details=f"Maker-checker approved high-value expense: {req.reason}",
            )

        req.status = ApprovalRequest.Status.APPROVED
        req.reviewed_by = request.user
        req.review_notes = notes
        req.reviewed_at = timezone.now()
        req.save(update_fields=["status", "reviewed_by", "review_notes", "reviewed_at"])
        messages.success(request, f"Approved {req.get_request_type_display()} (GH₵ {req.amount:,.2f}).")
    elif decision == "reject":
        req.status = ApprovalRequest.Status.REJECTED
        req.reviewed_by = request.user
        req.review_notes = notes
        req.reviewed_at = timezone.now()
        req.save(update_fields=["status", "reviewed_by", "review_notes", "reviewed_at"])
        messages.info(request, f"Rejected {req.get_request_type_display()}.")
    else:
        messages.error(request, "Invalid review decision.")

    return redirect("payments:approvals")


@login_required
def daily_cashup_view(request):
    if getattr(request.user, "is_tenant", False) or (
        not request.user.can_manage_finance and request.user.role != "CARETAKER"
    ):
        return HttpResponseForbidden("Access denied: finance or caretaker role required.")

    allowed_hostels = request.user.accessible_hostels().order_by("name")
    today = timezone.localdate()

    if request.method == "POST":
        hostel = get_object_or_404(allowed_hostels, pk=request.POST.get("hostel"))
        try:
            cashup_date = date.fromisoformat(request.POST.get("cashup_date") or str(today))
        except ValueError:
            cashup_date = today
        try:
            counted_cash = Decimal(request.POST.get("counted_cash", "0") or "0")
            counted_momo = Decimal(request.POST.get("counted_momo", "0") or "0")
        except Exception:
            messages.error(request, "Enter valid numeric cash and MoMo totals.")
            return redirect("payments:cashup")

        if not (counted_cash.is_finite() and counted_momo.is_finite()) or counted_cash < 0 or counted_momo < 0:
            messages.error(request, "Counted amounts cannot be negative.")
            return redirect("payments:cashup")

        pay_cash = (
            Payment.objects.filter(
                is_voided=False,
                tenancy__room__hostel=hostel,
                payment_date=cashup_date,
                method=PaymentMethod.CASH,
            ).aggregate(t=Sum("amount"))["t"]
            or Decimal("0.00")
        )
        dep_cash = (
            DepositTransaction.objects.filter(
                tenancy__room__hostel=hostel,
                tx_date=cashup_date,
                tx_type=DepositTransaction.TxType.COLLECTED,
                method=PaymentMethod.CASH,
            ).aggregate(t=Sum("amount"))["t"]
            or Decimal("0.00")
        )
        pay_momo = (
            Payment.objects.filter(
                is_voided=False,
                tenancy__room__hostel=hostel,
                payment_date=cashup_date,
                method=PaymentMethod.MOMO,
            ).aggregate(t=Sum("amount"))["t"]
            or Decimal("0.00")
        )
        dep_momo = (
            DepositTransaction.objects.filter(
                tenancy__room__hostel=hostel,
                tx_date=cashup_date,
                tx_type=DepositTransaction.TxType.COLLECTED,
                method=PaymentMethod.MOMO,
            ).aggregate(t=Sum("amount"))["t"]
            or Decimal("0.00")
        )

        DailyCashUp.objects.update_or_create(
            hostel=hostel,
            cashup_date=cashup_date,
            defaults={
                "expected_cash": pay_cash + dep_cash,
                "counted_cash": counted_cash,
                "expected_momo": pay_momo + dep_momo,
                "counted_momo": counted_momo,
                "handover_to": request.POST.get("handover_to", "").strip()[:120],
                "notes": request.POST.get("notes", "").strip(),
                "submitted_by": request.user,
            },
        )
        messages.success(request, f"Daily cash-up saved for {hostel.name} ({cashup_date}).")
        return redirect("payments:cashup")

    cashups = DailyCashUp.objects.filter(hostel__in=allowed_hostels).select_related(
        "hostel", "submitted_by", "verified_by"
    )[:60]
    return render(
        request,
        "payments/cashup.html",
        {
            "hostels": allowed_hostels,
            "cashups": cashups,
            "today": today,
        },
    )


@capability_required("can_manage_finance")
@require_POST
def verify_cashup_view(request, pk):
    cashup = get_object_or_404(DailyCashUp, pk=pk)
    if cashup.submitted_by_id == request.user.pk:
        return HttpResponseForbidden("A second staff member must verify this cash-up.")
    cashup.verified_by = request.user
    cashup.verified_at = timezone.now()
    cashup.save(update_fields=["verified_by", "verified_at"])
    messages.success(request, f"Verified cash-up for {cashup.hostel.name} ({cashup.cashup_date}).")
    return redirect("payments:cashup")


@capability_required("can_manage_finance")
def utilities_view(request):
    allowed_hostels = request.user.accessible_hostels().order_by("name")
    rooms = Room.objects.filter(is_active=True, hostel__in=allowed_hostels).select_related("hostel")

    if request.method == "POST":
        hostel = get_object_or_404(allowed_hostels, pk=request.POST.get("hostel"))
        room_id = request.POST.get("room", "").strip()
        room = rooms.filter(pk=room_id, hostel=hostel).first() if room_id else None
        util_type = request.POST.get("utility_type", UtilityBill.UtilityType.ELECTRICITY)
        period = request.POST.get("billing_period", "").strip()[:40]
        try:
            amount = Decimal(request.POST.get("amount", "0"))
        except Exception:
            amount = Decimal("0")

        prev_r = request.POST.get("previous_reading", "").strip()
        curr_r = request.POST.get("current_reading", "").strip()
        prev_val = Decimal(prev_r) if prev_r else None
        curr_val = Decimal(curr_r) if curr_r else None
        due_str = request.POST.get("due_date", "").strip()
        due_date = None
        if due_str:
            try:
                due_date = date.fromisoformat(due_str)
            except ValueError:
                due_date = None

        if not period or not amount.is_finite() or amount <= 0:
            messages.error(request, "Provide a billing period and valid amount.")
            return redirect("payments:utilities")

        UtilityBill.objects.create(
            hostel=hostel,
            room=room,
            utility_type=util_type if util_type in UtilityBill.UtilityType.values else UtilityBill.UtilityType.ELECTRICITY,
            billing_period=period,
            previous_reading=prev_val,
            current_reading=curr_val,
            amount=amount,
            due_date=due_date,
            notes=request.POST.get("notes", "").strip(),
            recorded_by=request.user,
        )
        messages.success(request, f"Recorded utility bill ({period}) for {hostel.name}.")
        return redirect("payments:utilities")

    bills = UtilityBill.objects.filter(hostel__in=allowed_hostels).select_related("hostel", "room", "recorded_by")[:100]
    return render(
        request,
        "payments/utilities.html",
        {
            "hostels": allowed_hostels,
            "rooms": rooms,
            "bills": bills,
            "utility_types": UtilityBill.UtilityType.choices,
        },
    )


@capability_required("can_manage_finance")
@require_POST
def toggle_utility_paid_view(request, pk):
    bill = get_object_or_404(UtilityBill.objects.select_related("hostel"), pk=pk)
    if bill.status == UtilityBill.Status.UNPAID:
        bill.status = UtilityBill.Status.PAID
        bill.save(update_fields=["status"])
        cat = Expense.Category.ELECTRICITY if bill.utility_type == UtilityBill.UtilityType.ELECTRICITY else (
            Expense.Category.WATER if bill.utility_type == UtilityBill.UtilityType.WATER else Expense.Category.OTHER
        )
        Expense.objects.create(
            hostel=bill.hostel,
            category=cat,
            description=f"{bill.get_utility_type_display()} ({bill.billing_period})",
            amount=bill.amount,
            recorded_by=request.user,
        )
        messages.success(request, f"Marked {bill.billing_period} bill as Paid and logged to Expenses.")
    else:
        bill.status = UtilityBill.Status.UNPAID
        bill.save(update_fields=["status"])
        messages.info(request, "Marked utility bill as Unpaid.")
    return redirect("payments:utilities")


@capability_required("can_manage_finance")
def payment_plans_view(request):
    allowed_hostels = request.user.accessible_hostels()
    active_tenancies = Tenancy.objects.active().filter(room__hostel__in=allowed_hostels).select_related("room", "room__hostel")

    if request.method == "POST":
        tenancy = get_object_or_404(active_tenancies, pk=request.POST.get("tenancy"))
        label = request.POST.get("label", "Instalment").strip()[:80] or "Instalment"
        try:
            due = date.fromisoformat(request.POST.get("due_date", ""))
            amount_due = Decimal(request.POST.get("amount_due", "0"))
        except Exception:
            messages.error(request, "Provide a valid due date and amount.")
            return redirect("payments:payment_plans")

        if not amount_due.is_finite() or amount_due <= 0:
            messages.error(request, "Instalment amount must be greater than 0.")
            return redirect("payments:payment_plans")

        PaymentPlanInstallment.objects.create(
            tenancy=tenancy,
            label=label,
            due_date=due,
            amount_due=amount_due,
            created_by=request.user,
        )
        messages.success(request, f"Added payment plan instalment '{label}' for {tenancy.full_name}.")
        return redirect("payments:payment_plans")

    installments = PaymentPlanInstallment.objects.filter(
        tenancy__room__hostel__in=allowed_hostels
    ).select_related("tenancy", "tenancy__room", "tenancy__room__hostel")[:100]
    return render(
        request,
        "payments/payment_plans.html",
        {
            "tenancies": active_tenancies,
            "installments": installments,
            "today": timezone.localdate(),
        },
    )
