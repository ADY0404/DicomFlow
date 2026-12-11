from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from apps.notifications.mailer import send_branded_email as send_mail
from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.models import Hostel
from apps.notifications.models import send_tracked_email
from apps.notifications.sms import send_sms
from apps.payments.forms import RecordPaymentForm
from apps.payments.models import (
    DepositTransaction,
    Expense,
    FinanceAuditLog,
    Payment,
    PaymentMethod,
    record_finance_audit,
)
from apps.tenants.models import RoomInspection, Tenancy

MAX_DECIMAL_AMOUNT = Decimal("99999999.99")


def _email_rent_receipt(payment: Payment, remaining_balance: Decimal):
    from apps.hostels.models import SiteConfiguration
    from apps.notifications.pdf_gen import generate_receipt_pdf

    tenancy = payment.tenancy
    if not tenancy.email:
        return
    cfg = SiteConfiguration.get_solo()
    attachments = None
    if cfg.enable_pdf_attachments:
        try:
            pdf_bytes = generate_receipt_pdf(payment, remaining_balance, brand_name=cfg.site_name or "HostelFlow")
            attachments = [(f"Receipt-{payment.receipt_number}.pdf", pdf_bytes, "application/pdf")]
        except Exception:
            attachments = None
    send_tracked_email(
        subject=f"Payment Receipt {payment.receipt_number} - {tenancy.room.hostel.name}",
        message=(
            f"Hello {tenancy.full_name},\n\n"
            f"Thank you for your payment.\n"
            f"Receipt No: {payment.receipt_number}\n"
            f"Hostel / Room: {tenancy.room.hostel.name} - Room {tenancy.room.room_number}\n"
            f"Amount Paid: GH₵ {payment.amount:,.2f} ({payment.get_method_display()})\n"
            f"Date: {payment.payment_date}\n"
            f"Remaining Balance: GH₵ {max(Decimal('0.00'), remaining_balance):,.2f}\n\n"
            f"Received by: {payment.received_by.full_name}"
        ),
        recipient_list=[tenancy.email],
        attachments=attachments,
    )


@capability_required("can_manage_finance")
def payment_list_view(request):
    from django.core.paginator import Paginator
    from django.db.models import Q

    hostel_id = request.GET.get("hostel", "")
    method = request.GET.get("method", "")
    query = request.GET.get("q", "").strip()
    allowed_hostels = request.user.accessible_hostels()

    qs = Payment.objects.filter(tenancy__room__hostel__in=allowed_hostels).select_related(
        "tenancy",
        "tenancy__room",
        "tenancy__room__hostel",
        "received_by",
    )
    if hostel_id:
        qs = qs.filter(tenancy__room__hostel_id=hostel_id)
    if method:
        qs = qs.filter(method=method)
    if query:
        qs = qs.filter(
            Q(receipt_number__icontains=query)
            | Q(tenancy__full_name__icontains=query)
            | Q(tenancy__room__room_number__icontains=query)
            | Q(reference_no__icontains=query)
        )

    page_obj = Paginator(qs, 50).get_page(request.GET.get("page"))

    return render(
        request,
        "payments/list.html",
        {
            "payments": page_obj.object_list,
            "page_obj": page_obj,
            "hostels": allowed_hostels,
            "methods": PaymentMethod.choices,
            "selected_hostel_id": hostel_id,
            "selected_method": method,
            "query": query,
        },
    )


@login_required
def record_payment_view(request):
    if getattr(request.user, "is_tenant", False) or (
        not request.user.can_manage_finance and request.user.role != "CARETAKER"
    ):
        return HttpResponseForbidden("Access denied: you do not have permission to record payments.")
    preselected_id = request.GET.get("tenancy") or request.POST.get("tenancy")
    active_tenancies = list(
        Tenancy.objects.active()
        .select_related("room", "room__hostel")
        .with_financials()
        .order_by("room__hostel__name", "room__room_number", "full_name")
    )

    if request.method == "POST":
        form = RecordPaymentForm(request.POST)
        if form.is_valid():
            tenancy = form.cleaned_data["tenancy"]
            category = form.cleaned_data["category"]
            amount = form.cleaned_data["amount"]
            method = form.cleaned_data["method"]
            reference_no = form.cleaned_data.get("reference_no", "")
            payment_date = form.cleaned_data["payment_date"]
            notes = form.cleaned_data.get("notes", "")

            if category == RecordPaymentForm.Category.DEPOSIT:
                with transaction.atomic():
                    locked_tenancy = Tenancy.objects.select_for_update().select_related("room__hostel").get(pk=tenancy.pk)
                    tenancy_fin = Tenancy.objects.with_financials().get(pk=locked_tenancy.pk)
                    if not locked_tenancy.room.hostel.enable_deposits and tenancy_fin.deposit_due <= 0:
                        messages.error(request, "Deposits are disabled for this hostel and no deposit is billed.")
                        return redirect("payments:create")
                    if tenancy_fin.deposit_due > 0 and tenancy_fin.deposit_balance <= 0:
                        messages.error(request, f"Security deposit is already paid in full for {locked_tenancy.full_name}.")
                        return redirect("payments:create")
                    if tenancy_fin.deposit_due > 0 and amount > tenancy_fin.deposit_balance:
                        messages.error(
                            request,
                            f"Amount (GH₵ {amount:,.2f}) exceeds remaining security deposit balance of GH₵ {tenancy_fin.deposit_balance:,.2f}.",
                        )
                        return redirect("payments:create")
                    DepositTransaction.objects.create(
                        tenancy=locked_tenancy,
                        tx_type=DepositTransaction.TxType.COLLECTED,
                        amount=amount,
                        method=method,
                        tx_date=payment_date,
                        recorded_by=request.user,
                        notes=notes or reference_no,
                    )
                    record_finance_audit(
                        FinanceAuditLog.Action.DEPOSIT_COLLECTED,
                        request.user,
                        tenancy=locked_tenancy,
                        amount=amount,
                        reference=reference_no,
                        details=notes or f"Security deposit collected via {method}",
                    )
                    remaining_dep = max(Decimal("0.00"), tenancy_fin.deposit_balance - amount) if tenancy_fin.deposit_due > 0 else Decimal("0.00")
                    if locked_tenancy.email:
                        def _send_dep_email():
                            send_mail(
                                subject=f"Security Deposit Receipt - {locked_tenancy.room.hostel.name}",
                                message=(
                                    f"Hello {locked_tenancy.full_name},\n\n"
                                    f"We received your Security Deposit payment of GH₵ {amount:,.2f} "
                                    f"({dict(PaymentMethod.choices).get(method, method)}) on {payment_date}.\n"
                                    f"Remaining Security Deposit Balance: GH₵ {remaining_dep:,.2f}.\n\n"
                                    f"Received by: {request.user.full_name}"
                                ),
                                from_email=settings.DEFAULT_FROM_EMAIL,
                                recipient_list=[locked_tenancy.email],
                                fail_silently=True,
                            )
                        transaction.on_commit(_send_dep_email)

                messages.success(
                    request,
                    f"Security deposit of GH₵ {amount:,.2f} recorded for {tenancy.full_name}.",
                )
                return redirect("tenants:detail", pk=tenancy.pk)

            if category == RecordPaymentForm.Category.DAMAGE:
                with transaction.atomic():
                    locked_tenancy = Tenancy.objects.select_for_update().select_related("room__hostel").get(pk=tenancy.pk)
                    tenancy_fin = Tenancy.objects.with_financials().get(pk=locked_tenancy.pk)
                    if tenancy_fin.damage_balance_total <= 0:
                        messages.error(request, f"No unpaid room inspection bill for {locked_tenancy.full_name}.")
                        return redirect("payments:create")
                    if amount > tenancy_fin.damage_balance_total:
                        messages.error(
                            request,
                            f"Amount (GH₵ {amount:,.2f}) exceeds remaining inspection bill of GH₵ {tenancy_fin.damage_balance_total:,.2f}.",
                        )
                        return redirect("payments:create")
                    remaining_to_apply = amount
                    for ins in RoomInspection.objects.select_for_update().filter(
                        tenancy=locked_tenancy, is_voided=False, damage_charge__gt=0
                    ).order_by("inspected_at"):
                        if remaining_to_apply <= 0:
                            break
                        owed = ins.damage_balance
                        if owed <= 0:
                            continue
                        applied = min(remaining_to_apply, owed)
                        ins.damage_paid += applied
                        ins.save(update_fields=["damage_paid"])
                        remaining_to_apply -= applied
                    remaining_dmg = max(Decimal("0.00"), tenancy_fin.damage_balance_total - amount)
                    if locked_tenancy.email:
                        def _send_dmg_email():
                            send_mail(
                                subject=f"Inspection Damage Payment Receipt - {locked_tenancy.room.hostel.name}",
                                message=(
                                    f"Hello {locked_tenancy.full_name},\n\n"
                                    f"We received your Room Inspection / Damage payment of GH₵ {amount:,.2f} "
                                    f"({dict(PaymentMethod.choices).get(method, method)}) on {payment_date}.\n"
                                    f"Remaining Inspection Bill Balance: GH₵ {remaining_dmg:,.2f}.\n\n"
                                    f"Received by: {request.user.full_name}"
                                ),
                                from_email=settings.DEFAULT_FROM_EMAIL,
                                recipient_list=[locked_tenancy.email],
                                fail_silently=True,
                            )
                        transaction.on_commit(_send_dmg_email)

                messages.success(
                    request,
                    f"Inspection damage payment of GH₵ {amount:,.2f} recorded for {tenancy.full_name}.",
                )
                return redirect("tenants:detail", pk=tenancy.pk)

            with transaction.atomic():
                locked_tenancy = Tenancy.objects.select_for_update().get(pk=tenancy.pk)
                current_fin = Tenancy.objects.with_financials().get(pk=locked_tenancy.pk)
                if current_fin.balance <= 0:
                    messages.error(request, f"Rent is already paid in full for {locked_tenancy.full_name}.")
                    return redirect("payments:create")
                if amount > current_fin.balance:
                    messages.error(
                        request,
                        f"Amount (GH₵ {amount:,.2f}) exceeds remaining rent balance of GH₵ {current_fin.balance:,.2f}.",
                    )
                    return redirect("payments:create")

                payment = Payment.objects.create(
                    tenancy=locked_tenancy,
                    amount=amount,
                    method=method,
                    reference_no=reference_no,
                    payment_date=payment_date,
                    received_by=request.user,
                )
                record_finance_audit(
                    FinanceAuditLog.Action.PAYMENT_RECORDED,
                    request.user,
                    tenancy=locked_tenancy,
                    amount=amount,
                    reference=payment.receipt_number,
                    details=f"Method: {method}" + (f", Ref: {reference_no}" if reference_no else ""),
                )
                refreshed = Tenancy.objects.with_financials().get(pk=locked_tenancy.pk)
                remaining_balance = refreshed.balance

                def _send_receipts():
                    from apps.notifications.models import SystemEvent, publish_event
                    from apps.notifications.sms import send_payment_receipt_alert

                    _email_rent_receipt(payment, remaining_balance)
                    send_payment_receipt_alert(payment, remaining_balance)
                    publish_event(
                        "PAYMENT",
                        f"Payment received: GHc {payment.amount:,.2f} from {locked_tenancy.full_name}",
                        audience=SystemEvent.Audience.FINANCE,
                        hostel=locked_tenancy.room.hostel,
                        actor=request.user,
                        url=f"/payments/{payment.pk}/receipt/",
                        send_push=True,
                    )
                    if locked_tenancy.user_id:
                        publish_event(
                            "PAYMENT",
                            f"Your payment of GHc {payment.amount:,.2f} ({payment.receipt_number}) was confirmed",
                            audience=SystemEvent.Audience.TENANT,
                            hostel=locked_tenancy.room.hostel,
                            target_user=locked_tenancy.user,
                            actor=request.user,
                            url=f"/payments/{payment.pk}/receipt/",
                            send_push=True,
                        )

                transaction.on_commit(_send_receipts)

            messages.success(request, f"Payment {payment.receipt_number} recorded.")
            return redirect("payments:receipt", pk=payment.pk)
    else:
        initial = {"payment_date": timezone.localdate()}
        if preselected_id:
            initial["tenancy"] = preselected_id
        form = RecordPaymentForm(initial=initial)

    return render(
        request,
        "payments/create.html",
        {
            "form": form,
            "active_tenancies": active_tenancies,
            "preselected_id": str(preselected_id or ""),
            "methods": PaymentMethod.choices,
        },
    )


@login_required
def payment_receipt_view(request, pk):
    payment = get_object_or_404(
        Payment.objects.select_related(
            "tenancy",
            "tenancy__room",
            "tenancy__room__hostel",
            "received_by",
        ),
        pk=pk,
    )
    is_tenant_view = getattr(request.user, "is_tenant", False)
    if is_tenant_view:
        owns = (
            payment.tenancy.user_id == request.user.id
            or (payment.tenancy.email and payment.tenancy.email.lower() == request.user.email.lower())
        )
        if not owns:
            from django.http import HttpResponseForbidden
            return HttpResponseForbidden("You can only view your own receipts.")

    tenancy_fin = Tenancy.objects.with_financials().get(pk=payment.tenancy_id)
    from apps.notifications.sms import build_whatsapp_receipt_url
    wa_receipt_url = build_whatsapp_receipt_url(payment, tenancy_fin.balance)
    template_name = "payments/tenant_receipt.html" if is_tenant_view else "payments/receipt.html"
    return render(
        request,
        template_name,
        {
            "payment": payment,
            "tenancy_fin": tenancy_fin,
            "wa_receipt_url": wa_receipt_url,
        },
    )


@capability_required("can_manage_finance")
@require_POST
def void_payment_view(request, pk):
    payment = get_object_or_404(Payment, pk=pk)
    reason = request.POST.get("void_reason", "").strip()
    if not reason:
        messages.error(request, "Please provide a reason before voiding a payment.")
        return redirect("payments:receipt", pk=pk)

    payment.is_voided = True
    payment.voided_by = request.user
    payment.voided_at = timezone.now()
    payment.void_reason = reason
    payment.save(update_fields=["is_voided", "voided_by", "voided_at", "void_reason"])
    record_finance_audit(
        FinanceAuditLog.Action.PAYMENT_VOIDED,
        request.user,
        tenancy=payment.tenancy,
        amount=payment.amount,
        reference=payment.receipt_number,
        details=f"Reason: {reason}",
    )
    messages.warning(request, f"Payment {payment.receipt_number} has been voided.")
    return redirect("payments:receipt", pk=pk)


@capability_required("can_manage_finance")
def expense_list_view(request):
    hostel_id = request.GET.get("hostel", "")
    category = request.GET.get("category", "")
    allowed_hostels = request.user.accessible_hostels()

    if request.method == "POST":
        hostel = get_object_or_404(allowed_hostels, pk=request.POST.get("hostel"))
        cat = request.POST.get("category", Expense.Category.MAINTENANCE)
        vendor_name = request.POST.get("vendor_name", "").strip()[:120]
        vendor_phone = request.POST.get("vendor_phone", "").strip()[:30]
        pay_method = request.POST.get("payment_method", PaymentMethod.MOMO)
        reference_no = request.POST.get("reference_no", "").strip()[:80]
        description = request.POST.get("description", "").strip()
        exp_date = request.POST.get("expense_date") or timezone.localdate()
        try:
            amount = Decimal(request.POST.get("amount", "0"))
        except Exception:
            amount = Decimal("0")

        if not description or not amount.is_finite() or amount <= 0 or amount > MAX_DECIMAL_AMOUNT:
            messages.error(request, "Provide a description and a valid amount greater than 0.")
        else:
            exp = Expense.objects.create(
                hostel=hostel,
                category=cat,
                vendor_name=vendor_name,
                vendor_phone=vendor_phone,
                payment_method=pay_method if pay_method in dict(PaymentMethod.choices) else PaymentMethod.MOMO,
                reference_no=reference_no,
                receipt_file=request.FILES.get("receipt_file"),
                description=description,
                amount=amount,
                expense_date=exp_date,
                recorded_by=request.user,
            )
            record_finance_audit(
                FinanceAuditLog.Action.EXPENSE_RECORDED,
                request.user,
                hostel=hostel,
                amount=amount,
                reference=reference_no,
                details=f"{exp.get_category_display()}: {description}",
            )
            from apps.notifications.models import SystemEvent, publish_event
            publish_event(
                "EXPENSE",
                f"Recorded expense GHc {amount:,.2f} ({exp.get_category_display()}) for {hostel.name}",
                audience=SystemEvent.Audience.FINANCE,
                hostel=hostel,
                actor=request.user,
                url="/expenses/",
            )
            messages.success(request, f"Recorded expense of GH₵ {amount:,.2f} for {hostel.name}.")
        return redirect("payments:expenses")

    qs = Expense.objects.filter(hostel__in=allowed_hostels).select_related("hostel", "recorded_by", "maintenance_request")
    if hostel_id:
        qs = qs.filter(hostel_id=hostel_id)
    if category:
        qs = qs.filter(category=category)

    from django.core.paginator import Paginator

    total_expenses = qs.aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
    page_obj = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(
        request,
        "payments/expenses.html",
        {
            "expenses": page_obj.object_list,
            "page_obj": page_obj,
            "total_expenses": total_expenses,
            "hostels": allowed_hostels,
            "categories": Expense.Category.choices,
            "methods": PaymentMethod.choices,
            "selected_hostel_id": hostel_id,
            "selected_category": category,
            "today": timezone.localdate(),
        },
    )


@capability_required("can_manage_finance")
@require_POST
def delete_expense_view(request, pk):
    expense = get_object_or_404(Expense.objects.select_related("hostel"), pk=pk)
    record_finance_audit(
        FinanceAuditLog.Action.EXPENSE_DELETED,
        request.user,
        hostel=expense.hostel,
        amount=expense.amount,
        reference=expense.reference_no,
        details=f"Deleted {expense.get_category_display()}: {expense.description}",
    )
    expense.delete()
    messages.warning(request, "Expense deleted.")
    return redirect("payments:expenses")


@login_required
def audit_log_view(request):
    """Owner-only immutable finance audit log screen."""
    from django.core.paginator import Paginator

    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can view the Finance Audit Log.")

    action_filter = request.GET.get("action", "").strip()
    qs = FinanceAuditLog.objects.select_related("actor", "hostel", "tenancy")
    if action_filter and action_filter in FinanceAuditLog.Action.values:
        qs = qs.filter(action=action_filter)

    paginator = Paginator(qs, 40)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "payments/audit_log.html",
        {
            "page_obj": page_obj,
            "entries": page_obj.object_list,
            "actions": FinanceAuditLog.Action.choices,
            "selected_action": action_filter,
        },
    )


@capability_required("can_manage_finance")
def bulk_record_payments_view(request):
    hostel_id = request.GET.get("hostel", "")
    show_all = request.GET.get("show_all") == "1"
    allowed_hostels = request.user.accessible_hostels()

    qs = (
        Tenancy.objects.active()
        .filter(room__hostel__in=allowed_hostels)
        .select_related("room", "room__hostel")
        .with_financials()
        .order_by("room__hostel__name", "room__room_number", "full_name")
    )
    if hostel_id:
        qs = qs.filter(room__hostel_id=hostel_id)
    if not show_all:
        qs = qs.filter(balance__gt=0)

    tenancies = list(qs)

    if request.method == "POST":
        pay_date_str = request.POST.get("payment_date") or str(timezone.localdate())
        try:
            from datetime import date
            pay_date = date.fromisoformat(pay_date_str)
        except ValueError:
            pay_date = timezone.localdate()

        recorded_rent = 0
        recorded_deposits = 0
        total_amount = Decimal("0.00")
        notifications = []

        with transaction.atomic():
            for t in tenancies:
                raw_amt = (request.POST.get(f"amount_{t.pk}") or "").strip()
                if not raw_amt:
                    continue
                try:
                    amount = Decimal(raw_amt)
                except Exception:
                    continue
                if amount <= 0:
                    continue

                category = request.POST.get(f"category_{t.pk}", "RENT")
                method = request.POST.get(f"method_{t.pk}", PaymentMethod.MOMO)
                if method not in (PaymentMethod.MOMO, PaymentMethod.CASH, PaymentMethod.BANK):
                    method = PaymentMethod.MOMO
                ref = (request.POST.get(f"ref_{t.pk}") or "").strip()

                if category == "DEPOSIT":
                    if not t.room.hostel.enable_deposits:
                        continue
                    DepositTransaction.objects.create(
                        tenancy=t,
                        tx_type=DepositTransaction.TxType.COLLECTED,
                        amount=amount,
                        method=method,
                        tx_date=pay_date,
                        recorded_by=request.user,
                        notes=ref or "Bulk deposit entry",
                    )
                    recorded_deposits += 1
                    total_amount += amount
                else:
                    locked = Tenancy.objects.select_for_update().get(pk=t.pk)
                    payment = Payment.objects.create(
                        tenancy=locked,
                        amount=amount,
                        method=method,
                        reference_no=ref,
                        payment_date=pay_date,
                        received_by=request.user,
                    )
                    refreshed = Tenancy.objects.with_financials().get(pk=locked.pk)
                    notifications.append((payment, refreshed.balance))
                    recorded_rent += 1
                    total_amount += amount

            def _notify_all():
                for pay, bal in notifications:
                    _email_rent_receipt(pay, bal)
                    send_sms(
                        pay.tenancy.phone_e164,
                        f"HostelFlow Receipt {pay.receipt_number}: Paid GH₵ {pay.amount:,.2f}. "
                        f"Balance: GH₵ {max(Decimal('0.00'), bal):,.2f}.",
                    )

            if notifications:
                transaction.on_commit(_notify_all)

        count = recorded_rent + recorded_deposits
        if count == 0:
            messages.warning(request, "No amounts entered. Enter at least one payment amount above GH₵ 0.00.")
            return redirect(request.get_full_path())

        messages.success(
            request,
            f"Recorded {count} payment(s) totaling GH₵ {total_amount:,.2f} "
            f"({recorded_rent} rent, {recorded_deposits} deposit).",
        )
        return redirect("payments:list")

    return render(
        request,
        "payments/bulk_create.html",
        {
            "tenancies": tenancies,
            "hostels": Hostel.objects.filter(is_active=True).order_by("name"),
            "methods": PaymentMethod.choices,
            "selected_hostel_id": hostel_id,
            "show_all": show_all,
            "today": timezone.localdate(),
        },
    )
