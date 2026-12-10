import logging
from decimal import Decimal
from urllib.parse import quote

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def send_sms(phone_e164: str, message: str) -> bool:
    """
    Send an SMS via Arkesel, Hubtel, or mNotify (Ghana).
    Respects SiteConfiguration.enable_sms_reminders and logs attempts to MessageDeliveryLog.
    """
    from apps.hostels.models import SiteConfiguration
    from apps.notifications.models import MessageDeliveryLog

    if not SiteConfiguration.get_solo().enable_sms_reminders:
        return False

    provider = getattr(settings, "SMS_PROVIDER", "").lower()
    if not provider or not phone_e164 or not message:
        return False

    recipient = phone_e164.lstrip("+")
    sender_id = getattr(settings, "SMS_SENDER_ID", "HostelFlow")[:11]
    ok = False
    err_msg = ""

    try:
        if provider == "arkesel" and settings.ARKESEL_API_KEY:
            resp = requests.post(
                "https://sms.arkesel.com/api/v2/sms/send",
                headers={"api-key": settings.ARKESEL_API_KEY},
                json={
                    "sender": sender_id,
                    "message": message,
                    "recipients": [recipient],
                },
                timeout=10,
            )
            ok = resp.ok
            if not ok:
                err_msg = f"Arkesel HTTP {resp.status_code}"

        elif provider == "hubtel" and settings.HUBTEL_CLIENT_ID and settings.HUBTEL_CLIENT_SECRET:
            resp = requests.get(
                "https://smsc.hubtel.com/v1/messages/send",
                params={
                    "clientid": settings.HUBTEL_CLIENT_ID,
                    "clientsecret": settings.HUBTEL_CLIENT_SECRET,
                    "from": sender_id,
                    "to": recipient,
                    "content": message,
                },
                timeout=10,
            )
            ok = resp.ok
            if not ok:
                err_msg = f"Hubtel HTTP {resp.status_code}"

        elif provider == "mnotify" and getattr(settings, "MNOTIFY_API_KEY", ""):
            resp = requests.post(
                f"https://api.mnotify.com/api/sms/quick?key={settings.MNOTIFY_API_KEY}",
                json={
                    "recipient": [recipient],
                    "sender": sender_id,
                    "message": message,
                    "is_schedule": "false",
                    "schedule_date": "",
                },
                timeout=10,
            )
            ok = resp.ok
            if not ok:
                err_msg = f"mNotify HTTP {resp.status_code}"
    except Exception as exc:
        err_msg = str(exc)[:300]
        logger.warning("SMS send failed via %s: %s", provider, exc)

    try:
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.SMS,
            recipient=phone_e164[:180],
            subject=f"SMS ({provider or 'unconfigured'})",
            status=MessageDeliveryLog.Status.SENT if ok else MessageDeliveryLog.Status.FAILED,
            error_message=err_msg[:500],
        )
    except Exception:
        pass
    return ok


def send_whatsapp(phone_e164: str, message: str) -> bool:
    """
    Send a WhatsApp text message via Meta WhatsApp Cloud API when configured.
    Returns True if accepted by Meta Graph API, False if unconfigured or failed.
    """
    token = getattr(settings, "WHATSAPP_TOKEN", "")
    phone_number_id = getattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "")
    api_version = getattr(settings, "WHATSAPP_API_VERSION", "v21.0")
    if not token or not phone_number_id or not phone_e164 or not message:
        return False

    recipient = phone_e164.lstrip("+")
    try:
        resp = requests.post(
            f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "messaging_product": "whatsapp",
                "to": recipient,
                "type": "text",
                "text": {"body": message},
            },
            timeout=10,
        )
        return resp.ok
    except Exception as exc:
        logger.warning("WhatsApp Cloud API send failed: %s", exc)
    return False


def build_receipt_message(payment, remaining_balance: Decimal) -> str:
    tenancy = payment.tenancy
    return (
        f"HostelFlow Official Receipt\n"
        f"Receipt #: {payment.receipt_number}\n"
        f"Tenant: {tenancy.full_name}\n"
        f"Room: {tenancy.room.hostel.name} - Rm {tenancy.room.room_number}\n"
        f"Amount Paid: GHc {payment.amount:,.2f} ({payment.get_method_display()})\n"
        f"Date: {payment.payment_date.strftime('%d %b %Y')}\n"
        f"Remaining Rent Balance: GHc {max(Decimal('0.00'), remaining_balance):,.2f}\n"
        f"Thank you for your payment."
    )


def build_whatsapp_receipt_url(payment, remaining_balance: Decimal) -> str:
    phone = getattr(payment.tenancy, "phone_e164", "") or ""
    if not phone:
        return ""
    wa_digits = phone.lstrip("+")
    msg = build_receipt_message(payment, remaining_balance)
    return f"https://wa.me/{wa_digits}?text={quote(msg)}"


def send_payment_receipt_alert(payment, remaining_balance: Decimal) -> dict:
    """Dispatch instant WhatsApp Cloud API and/or SMS receipt when configured."""
    phone = getattr(payment.tenancy, "phone_e164", "") or ""
    if not phone:
        return {"whatsapp": False, "sms": False}
    msg = build_receipt_message(payment, remaining_balance)
    wa_ok = send_whatsapp(phone, msg)
    sms_ok = send_sms(phone, msg) if not wa_ok else False
    return {"whatsapp": wa_ok, "sms": sms_ok}
