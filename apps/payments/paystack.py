import hashlib
import hmac
import json
import secrets
from decimal import Decimal
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from apps.notifications.mailer import send_branded_email as send_mail
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.notifications.sms import send_sms
from apps.payments.models import DepositTransaction, OnlinePaymentAttempt, Payment, PaymentMethod
from apps.payments.views import _email_rent_receipt
from apps.tenants.models import RoomInspection, Tenancy, normalize_ghana_phone

User = get_user_model()


def _portal_redirect(tenancy: Tenancy, extra: dict | None = None):
    if extra:
        return redirect(f"{reverse('tenants:portal')}?{urlencode(extra)}")
    return redirect("tenants:portal")


def credit_payment_attempt(attempt: OnlinePaymentAttempt, actor) -> OnlinePaymentAttempt:
    """Credit a verified online or portal-submitted payment to the right ledger (Rent, Deposit, or Damage)."""
    with transaction.atomic():
        locked = OnlinePaymentAttempt.objects.select_for_update().select_related(
            "tenancy", "tenancy__room", "tenancy__room__hostel"
        ).get(pk=attempt.pk)
        if locked.status == OnlinePaymentAttempt.Status.SUCCESS:
            return locked

        ref_label = locked.payer_reference or f"{locked.provider}:{locked.reference}"

        if locked.category == OnlinePaymentAttempt.Category.DEPOSIT:
            DepositTransaction.objects.create(
                tenancy=locked.tenancy,
                tx_type=DepositTransaction.TxType.COLLECTED,
                amount=locked.amount,
                method=locked.method,
                recorded_by=actor,
                notes=f"Portal security deposit payment ({ref_label})",
            )
            locked.status = OnlinePaymentAttempt.Status.SUCCESS
            locked.verified_at = timezone.now()
            locked.save(update_fields=["status", "verified_at"])
            refreshed = Tenancy.objects.with_financials().get(pk=locked.tenancy_id)
            if locked.tenancy.email:
                def _notify_dep():
                    send_mail(
                        subject=f"Security Deposit Receipt {locked.reference} - {locked.tenancy.room.hostel.name}",
                        message=(
                            f"Hello {locked.tenancy.full_name},\n\n"
                            f"We received your Security Deposit payment of GH₵ {locked.amount:,.2f} "
                            f"via {locked.get_method_display()} (Ref: {ref_label}).\n"
                            f"Remaining Security Deposit Balance: GH₵ {max(Decimal('0.00'), refreshed.deposit_balance):,.2f}.\n\n"
                            f"Thank you."
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[locked.tenancy.email],
                        fail_silently=True,
                    )
                transaction.on_commit(_notify_dep)
            return locked

        if locked.category == OnlinePaymentAttempt.Category.DAMAGE:
            remaining_to_apply = locked.amount
            unpaid_inspections = (
                RoomInspection.objects.filter(tenancy=locked.tenancy, is_voided=False, damage_charge__gt=0)
                .order_by("inspected_at")
            )
            for ins in unpaid_inspections:
                if remaining_to_apply <= 0:
                    break
                owed = ins.damage_balance
                if owed <= 0:
                    continue
                applied = min(remaining_to_apply, owed)
                ins.damage_paid += applied
                ins.save(update_fields=["damage_paid"])
                remaining_to_apply -= applied

            locked.status = OnlinePaymentAttempt.Status.SUCCESS
            locked.verified_at = timezone.now()
            locked.save(update_fields=["status", "verified_at"])
            refreshed = Tenancy.objects.with_financials().get(pk=locked.tenancy_id)
            if locked.tenancy.email:
                def _notify_dmg():
                    send_mail(
                        subject=f"Inspection Bill Receipt {locked.reference} - {locked.tenancy.room.hostel.name}",
                        message=(
                            f"Hello {locked.tenancy.full_name},\n\n"
                            f"We received your Room Inspection / Damage payment of GH₵ {locked.amount:,.2f} "
                            f"via {locked.get_method_display()} (Ref: {ref_label}).\n"
                            f"Remaining Inspection Bill Balance: GH₵ {max(Decimal('0.00'), refreshed.damage_balance_total):,.2f}.\n\n"
                            f"Thank you."
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[locked.tenancy.email],
                        fail_silently=True,
                    )
                transaction.on_commit(_notify_dmg)
            return locked

        # Default: RENT
        payment = Payment.objects.create(
            tenancy=locked.tenancy,
            amount=locked.amount,
            method=locked.method,
            reference_no=ref_label[:100],
            payment_date=timezone.localdate(),
            received_by=actor,
        )
        locked.status = OnlinePaymentAttempt.Status.SUCCESS
        locked.payment = payment
        locked.verified_at = timezone.now()
        locked.save(update_fields=["status", "payment", "verified_at"])

        refreshed = Tenancy.objects.with_financials().get(pk=locked.tenancy_id)
        remaining = refreshed.balance

        def _notify():
            _email_rent_receipt(payment, remaining)
            send_sms(
                locked.tenancy.phone_e164,
                f"HostelFlow Receipt {payment.receipt_number}: Paid GH₵ {payment.amount:,.2f}. "
                f"Balance: GH₵ {max(Decimal('0.00'), remaining):,.2f}.",
            )

        transaction.on_commit(_notify)
        return locked


def _get_paystack_system_user():
    """Return a dedicated non-login system account for Paystack gateway audit attribution."""
    user, _ = User.objects.get_or_create(
        email="paystack@system.hostelflow.local",
        defaults={
            "username": "paystack-gateway",
            "full_name": "Paystack Gateway",
            "role": User.Role.ADMIN,
            "is_active": False,
        },
    )
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=["password"])
    return user


def _finalize_paystack_reference(
    reference: str,
    paid_amount_pesewas=None,
    currency: str | None = None,
) -> OnlinePaymentAttempt | None:
    attempt = (
        OnlinePaymentAttempt.objects.select_related("tenancy", "tenancy__room", "tenancy__room__hostel")
        .filter(reference=reference)
        .first()
    )
    if not attempt:
        return None
    if attempt.status == OnlinePaymentAttempt.Status.SUCCESS:
        return attempt

    expected_pesewas = int((attempt.amount * 100).quantize(Decimal("1")))
    try:
        paid_pesewas = int(paid_amount_pesewas)
    except (TypeError, ValueError):
        return None

    if paid_pesewas != expected_pesewas or (currency or "").upper() != "GHS":
        return None

    system_actor = _get_paystack_system_user()
    return credit_payment_attempt(attempt, system_actor)


@login_required
@require_POST
def paystack_init_view(request, tenancy_id):
    if not settings.PAYSTACK_SECRET_KEY:
        messages.error(request, "Online payments are not configured yet.")
        return redirect("tenants:portal")

    tenancy = get_object_or_404(Tenancy.objects.active().with_financials(), pk=tenancy_id)
    if not _user_owns_tenancy(request.user, tenancy):
        return HttpResponseForbidden("You can only pay for your own tenancy.")

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        amount = Decimal("0")

    category = request.POST.get("category", OnlinePaymentAttempt.Category.RENT)
    if category not in OnlinePaymentAttempt.Category.values:
        category = OnlinePaymentAttempt.Category.RENT

    if not amount.is_finite() or amount <= 0:
        messages.error(request, "Enter a valid payment amount in GH₵.")
        return _portal_redirect(tenancy)

    reference = f"HF-{secrets.token_hex(6).upper()}"
    attempt = OnlinePaymentAttempt.objects.create(
        tenancy=tenancy,
        category=category,
        method=PaymentMethod.MOMO,
        reference=reference,
        amount=amount,
        provider="PAYSTACK",
    )

    callback_url = request.build_absolute_uri(reverse("payments:paystack_callback"))
    email = tenancy.email or f"tenant-{tenancy.pk.hex[:8]}@hostelflow.local"
    payload = {
        "email": email,
        "amount": int((amount * 100).quantize(Decimal("1"))),  # pesewas
        "currency": "GHS",
        "reference": reference,
        "callback_url": callback_url,
        "channels": ["mobile_money", "card"],
    }

    try:
        resp = requests.post(
            "https://api.paystack.co/transaction/initialize",
            headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"},
            json=payload,
            timeout=15,
        )
        data = resp.json()
        if resp.ok and data.get("status") and data.get("data", {}).get("authorization_url"):
            return redirect(data["data"]["authorization_url"])
    except Exception:
        pass

    attempt.status = OnlinePaymentAttempt.Status.FAILED
    attempt.save(update_fields=["status"])
    messages.error(request, "Could not connect to Paystack. Please try again or submit a transfer reference below.")
    return _portal_redirect(tenancy)


def _user_owns_tenancy(user, tenancy: Tenancy) -> bool:
    if not user or not user.is_authenticated:
        return False
    if not getattr(user, "is_tenant", False):
        return True
    return tenancy.user_id == user.id or (
        bool(tenancy.email) and tenancy.email.lower() == user.email.lower()
    )


@login_required
@require_POST
def portal_pay_now_view(request, tenancy_id):
    """Authenticated tenant online payment endpoint: credits Rent, Deposit, or Inspection Bill and returns a receipt."""
    tenancy = get_object_or_404(Tenancy.objects.active().select_related("room", "room__hostel").with_financials(), pk=tenancy_id)
    if not _user_owns_tenancy(request.user, tenancy):
        return HttpResponseForbidden("You can only pay for your own tenancy.")

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        amount = Decimal("0")

    category = request.POST.get("category", OnlinePaymentAttempt.Category.RENT)
    if category not in OnlinePaymentAttempt.Category.values:
        category = OnlinePaymentAttempt.Category.RENT

    method = request.POST.get("method", PaymentMethod.MOMO)
    if method not in PaymentMethod.values:
        method = PaymentMethod.MOMO

    payer_reference = request.POST.get("payer_reference", "").strip()[:100]
    if not amount.is_finite() or amount <= 0:
        return _portal_redirect(tenancy, {"tab": "pay", "payment_error": "Enter a valid payment amount in GH₵."})

    # If Paystack is configured and tenant clicked Paystack checkout, route to Paystack
    if settings.PAYSTACK_SECRET_KEY and request.POST.get("gateway") == "paystack":
        return paystack_init_view(request, tenancy_id)

    # Never self-credit without a verified Paystack transaction; record as PENDING for staff verification
    if not payer_reference:
        return _portal_redirect(
            tenancy,
            {"tab": "pay", "payment_error": "Enter your Mobile Money or Bank transaction reference ID for staff verification."},
        )

    OnlinePaymentAttempt.objects.create(
        tenancy=tenancy,
        category=category,
        method=method,
        reference=f"PORTAL-{secrets.token_hex(6).upper()}",
        payer_reference=payer_reference,
        amount=amount,
        provider="PORTAL_SUBMISSION",
        status=OnlinePaymentAttempt.Status.PENDING,
    )
    return _portal_redirect(tenancy, {"tab": "pay", "payment_submitted": "1"})


@login_required
def portal_receipt_view(request, attempt_id):
    attempt = get_object_or_404(
        OnlinePaymentAttempt.objects.select_related("tenancy", "tenancy__room", "tenancy__room__hostel", "payment"),
        pk=attempt_id,
        status=OnlinePaymentAttempt.Status.SUCCESS,
    )
    if not _user_owns_tenancy(request.user, attempt.tenancy):
        return HttpResponseForbidden("You can only view your own receipts.")

    tenancy_fin = Tenancy.objects.with_financials().get(pk=attempt.tenancy_id)
    return render(
        request,
        "payments/portal_receipt.html",
        {
            "attempt": attempt,
            "tenancy_fin": tenancy_fin,
        },
    )


@login_required
@require_POST
def portal_submit_payment_view(request, tenancy_id):
    """Allow authenticated tenants on the self-service portal to submit MoMo/Bank payment details for staff verification."""
    tenancy = get_object_or_404(Tenancy.objects.active().select_related("room"), pk=tenancy_id)
    if not _user_owns_tenancy(request.user, tenancy):
        return HttpResponseForbidden("You can only submit payments for your own tenancy.")

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        amount = Decimal("0")

    category = request.POST.get("category", OnlinePaymentAttempt.Category.RENT)
    if category not in OnlinePaymentAttempt.Category.values:
        category = OnlinePaymentAttempt.Category.RENT

    method = request.POST.get("method", PaymentMethod.MOMO)
    if method not in PaymentMethod.values:
        method = PaymentMethod.MOMO

    payer_reference = request.POST.get("payer_reference", "").strip()[:100]
    if amount <= 0 or not payer_reference:
        return _portal_redirect(tenancy, {"tab": "pay", "payment_error": "Enter a valid amount and transaction reference ID."})

    OnlinePaymentAttempt.objects.create(
        tenancy=tenancy,
        category=category,
        method=method,
        reference=f"PORTAL-{secrets.token_hex(6).upper()}",
        payer_reference=payer_reference,
        amount=amount,
        provider="PORTAL_SUBMISSION",
        status=OnlinePaymentAttempt.Status.PENDING,
    )
    return _portal_redirect(tenancy, {"tab": "pay", "payment_submitted": "1"})


@capability_required("can_manage_finance")
@require_POST
def review_portal_payment_view(request, attempt_id):
    attempt = get_object_or_404(OnlinePaymentAttempt.objects.select_related("tenancy"), pk=attempt_id)
    decision = request.POST.get("decision", "")

    if attempt.status != OnlinePaymentAttempt.Status.PENDING:
        messages.warning(request, "This portal payment submission has already been processed.")
        return redirect("tenants:detail", pk=attempt.tenancy_id)

    if decision == "approve":
        from apps.payments.models import FinanceAuditLog, record_finance_audit

        credit_payment_attempt(attempt, request.user)
        record_finance_audit(
            FinanceAuditLog.Action.PORTAL_APPROVED,
            request.user,
            tenancy=attempt.tenancy,
            amount=attempt.amount,
            reference=attempt.payer_reference or attempt.reference,
            details=f"Approved portal {attempt.get_category_display()} submission",
        )
        messages.success(
            request,
            f"Approved and credited GH₵ {attempt.amount:,.2f} ({attempt.get_category_display()}) for {attempt.tenancy.full_name}.",
        )
    elif decision == "reject":
        from apps.payments.models import FinanceAuditLog, record_finance_audit

        attempt.status = OnlinePaymentAttempt.Status.FAILED
        attempt.verified_at = timezone.now()
        attempt.save(update_fields=["status", "verified_at"])
        record_finance_audit(
            FinanceAuditLog.Action.PORTAL_REJECTED,
            request.user,
            tenancy=attempt.tenancy,
            amount=attempt.amount,
            reference=attempt.payer_reference or attempt.reference,
            details=f"Rejected portal {attempt.get_category_display()} submission",
        )
        messages.info(request, f"Rejected portal payment submission ({attempt.payer_reference or attempt.reference}).")
    else:
        messages.error(request, "Invalid review action.")

    return redirect("tenants:detail", pk=attempt.tenancy_id)


def paystack_callback_view(request):
    reference = request.GET.get("reference", "").strip()
    if not reference or not settings.PAYSTACK_SECRET_KEY:
        return redirect("tenants:portal")

    try:
        resp = requests.get(
            f"https://api.paystack.co/transaction/verify/{reference}",
            headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"},
            timeout=15,
        )
        data = resp.json()
        tx_data = data.get("data") or {}
        if resp.ok and tx_data.get("status") == "success":
            attempt = _finalize_paystack_reference(
                reference,
                paid_amount_pesewas=tx_data.get("amount"),
                currency=tx_data.get("currency"),
            )
            if attempt:
                if attempt.payment_id:
                    return redirect("payments:receipt", pk=attempt.payment_id)
                return redirect("payments:portal_receipt", attempt_id=attempt.pk)
    except Exception:
        pass

    return redirect("tenants:portal")


@csrf_exempt
@require_POST
def paystack_webhook_view(request):
    if not settings.PAYSTACK_SECRET_KEY:
        return HttpResponseBadRequest("Not configured")

    signature = request.headers.get("X-Paystack-Signature", "")
    computed = hmac.new(
        settings.PAYSTACK_SECRET_KEY.encode("utf-8"),
        request.body,
        hashlib.sha512,
    ).hexdigest()
    if not hmac.compare_digest(signature, computed):
        return HttpResponseBadRequest("Invalid signature")

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return HttpResponseBadRequest("Invalid JSON")

    if payload.get("event") == "charge.success":
        tx_data = payload.get("data") or {}
        reference = tx_data.get("reference", "")
        if reference:
            _finalize_paystack_reference(
                reference,
                paid_amount_pesewas=tx_data.get("amount"),
                currency=tx_data.get("currency"),
            )

    return HttpResponse("OK")
