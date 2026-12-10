"""Signed one-tap debtor payment links (Paystack / MoMo pre-filled checkout + auto-reconciliation)."""

from decimal import Decimal, InvalidOperation
import secrets
from urllib.parse import quote

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import SiteConfiguration
from apps.notifications.mailer import send_branded_email
from apps.notifications.sms import send_sms
from apps.payments.models import OnlinePaymentAttempt, PaymentMethod
from apps.tenants.models import Tenancy

PAYMENT_LINK_SALT = "hf-debtor-paylink-v1"
PAYMENT_LINK_MAX_AGE = 60 * 60 * 24 * 30  # 30 days


def make_payment_link_token(tenancy_id) -> str:
    signer = signing.TimestampSigner(salt=PAYMENT_LINK_SALT)
    return signer.sign(str(tenancy_id))


def build_payment_link_url(request, tenancy: Tenancy) -> str:
    token = make_payment_link_token(tenancy.pk)
    return request.build_absolute_uri(reverse("payments:pay_link", kwargs={"token": token}))


@feature_required("enable_payment_links", fallback_url="home")
def payment_link_view(request, token: str):
    """Public one-tap checkout page pre-filled with a resident's exact balance."""
    signer = signing.TimestampSigner(salt=PAYMENT_LINK_SALT)
    try:
        tenancy_id = signer.unsign(token, max_age=PAYMENT_LINK_MAX_AGE)
    except signing.BadSignature:
        return render(request, "payments/pay_link.html", {"invalid_link": True}, status=400)

    tenancy = get_object_or_404(
        Tenancy.objects.with_financials().select_related("room", "room__hostel"),
        pk=tenancy_id,
    )
    paystack_enabled = bool(settings.PAYSTACK_SECRET_KEY)
    rent_due = max(Decimal("0.00"), tenancy.balance)
    deposit_due = max(Decimal("0.00"), tenancy.deposit_balance)
    damage_due = max(Decimal("0.00"), tenancy.damage_balance_total)
    default_category = (
        "RENT" if rent_due > 0 else ("DEPOSIT" if deposit_due > 0 else "DAMAGE")
    )
    default_amount = rent_due if rent_due > 0 else (deposit_due if deposit_due > 0 else damage_due)

    if request.method == "POST":
        category = (request.POST.get("category") or default_category).upper()
        if category not in ("RENT", "DEPOSIT", "DAMAGE"):
            category = "RENT"
        try:
            amount = Decimal(request.POST.get("amount", "0")).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError):
            messages.error(request, "Enter a valid payment amount.")
            return redirect("payments:pay_link", token=token)

        if amount <= 0:
            messages.error(request, "Payment amount must be greater than zero.")
            return redirect("payments:pay_link", token=token)

        payer_ref = (request.POST.get("payer_reference") or "").strip()[:120]
        method = (request.POST.get("method") or PaymentMethod.MOMO).upper()
        if method not in (PaymentMethod.MOMO, PaymentMethod.BANK):
            method = PaymentMethod.MOMO

        if paystack_enabled and request.POST.get("gateway") == "paystack":
            reference = f"HF-LNK-{secrets.token_hex(6).upper()}"
            attempt = OnlinePaymentAttempt.objects.create(
                tenancy=tenancy,
                category=category,
                method=method,
                reference=reference,
                amount=amount,
                provider="PAYSTACK",
                payer_reference=payer_ref,
            )
            email = tenancy.email or f"{tenancy.phone_e164.lstrip('+')}@tenants.hostelflow.local"
            callback_url = request.build_absolute_uri(reverse("payments:paystack_callback"))
            try:
                resp = requests.post(
                    "https://api.paystack.co/transaction/initialize",
                    headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}"},
                    json={
                        "email": email,
                        "amount": int(amount * 100),
                        "currency": "GHS",
                        "reference": reference,
                        "callback_url": callback_url,
                        "channels": ["mobile_money", "card", "bank"],
                        "metadata": {
                            "tenancy_id": str(tenancy.pk),
                            "category": category,
                            "source": "payment_link",
                        },
                    },
                    timeout=15,
                )
                data = resp.json()
                if resp.ok and data.get("status") and data.get("data", {}).get("authorization_url"):
                    return redirect(data["data"]["authorization_url"])
                attempt.status = OnlinePaymentAttempt.Status.FAILED
                attempt.raw_response = data
                attempt.save(update_fields=["status", "raw_response"])
                messages.error(request, data.get("message") or "Could not initialize Paystack checkout.")
            except Exception:
                attempt.status = OnlinePaymentAttempt.Status.FAILED
                attempt.save(update_fields=["status"])
                messages.error(request, "Could not connect to Paystack right now. Please try again.")
            return redirect("payments:pay_link", token=token)

        # Manual MoMo / Bank reference submission fallback (when Paystack keys aren't configured)
        if not payer_ref:
            messages.error(request, "Please enter your MoMo number or bank transaction reference.")
            return redirect("payments:pay_link", token=token)
        reference = f"HF-REF-{secrets.token_hex(5).upper()}"
        OnlinePaymentAttempt.objects.create(
            tenancy=tenancy,
            category=category,
            method=method,
            reference=reference,
            amount=amount,
            provider="PORTAL_SUBMISSION",
            payer_reference=payer_ref,
        )
        return render(
            request,
            "payments/pay_link.html",
            {
                "tenancy": tenancy,
                "submitted": True,
                "submitted_ref": reference,
                "submitted_amount": amount,
                "paystack_enabled": paystack_enabled,
            },
        )

    return render(
        request,
        "payments/pay_link.html",
        {
            "tenancy": tenancy,
            "token": token,
            "paystack_enabled": paystack_enabled,
            "rent_due": rent_due,
            "deposit_due": deposit_due,
            "damage_due": damage_due,
            "default_category": default_category,
            "default_amount": default_amount,
            "total_due": rent_due + deposit_due + damage_due,
        },
    )


@login_required
@capability_required("can_manage_finance", "can_manage_comms")
@feature_required("enable_payment_links")
@require_POST
def send_payment_link_view(request, tenancy_id):
    """Generate and dispatch a one-tap payment link to a debtor via Email and/or SMS."""
    tenancy = get_object_or_404(
        Tenancy.objects.with_financials().select_related("room", "room__hostel"),
        pk=tenancy_id,
    )
    pay_url = build_payment_link_url(request, tenancy)
    total_due = (
        max(Decimal("0.00"), tenancy.balance)
        + max(Decimal("0.00"), tenancy.deposit_balance)
        + max(Decimal("0.00"), tenancy.damage_balance_total)
    )
    brand = SiteConfiguration.get_solo().site_name or "HostelFlow"
    channel = (request.POST.get("channel") or "email").lower()

    if channel == "whatsapp":
        phone = (tenancy.phone_e164 or "").lstrip("+")
        if not phone:
            messages.error(request, f"{tenancy.full_name} has no phone number on file.")
            return redirect("tenants:detail", pk=tenancy.pk)
        msg = (
            f"Hello {tenancy.full_name}, your current balance at {tenancy.room.hostel.name} "
            f"(Room {tenancy.room.room_number}) is GH₵ {total_due:,.2f}. "
            f"Pay securely in one tap here: {pay_url}"
        )
        return redirect(f"https://wa.me/{phone}?text={quote(msg)}")

    if channel == "sms":
        msg = (
            f"{brand}: Hi {tenancy.full_name}, your balance for {tenancy.room.hostel.name} "
            f"Rm {tenancy.room.room_number} is GHS {total_due:,.2f}. Pay now: {pay_url}"
        )
        if send_sms(tenancy.phone_e164, msg):
            messages.success(request, f"SMS payment link sent to {tenancy.full_name} ({tenancy.phone_e164}).")
        else:
            messages.warning(
                request,
                f"SMS gateway is not configured or turned off. Copy this payment link: {pay_url}",
            )
        return redirect(request.POST.get("next") or reverse("tenants:detail", kwargs={"pk": tenancy.pk}))

    # Default: email
    if not tenancy.email:
        messages.error(request, f"{tenancy.full_name} has no email address on file.")
        return redirect("tenants:detail", pk=tenancy.pk)

    send_branded_email(
        subject=f"One-Tap Payment Link - {tenancy.room.hostel.name}",
        message=(
            f"Hello {tenancy.full_name},\n\n"
            f"You can clear your hostel balance online in one tap using the secure payment link below.\n\n"
            f"Hostel: {tenancy.room.hostel.name}\n"
            f"Room: {tenancy.room.room_number}\n"
            f"Total Balance Due: GH₵ {total_due:,.2f}\n\n"
            f"{pay_url}\n\n"
            f"Your receipt will be issued automatically once payment is confirmed."
        ),
        recipient_list=[tenancy.email],
        cta_url=pay_url,
        cta_label="Pay Balance Online",
        fail_silently=True,
    )
    messages.success(request, f"One-tap payment link emailed to {tenancy.email}.")
    return redirect(request.POST.get("next") or reverse("tenants:detail", kwargs={"pk": tenancy.pk}))
