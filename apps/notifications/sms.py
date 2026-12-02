import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def send_sms(phone_e164: str, message: str) -> bool:
    """
    Send an SMS via Arkesel or Hubtel (Ghana).
    Returns True if accepted by provider, False if unconfigured or failed.
    """
    provider = getattr(settings, "SMS_PROVIDER", "").lower()
    if not provider or not phone_e164 or not message:
        return False

    recipient = phone_e164.lstrip("+")
    sender_id = getattr(settings, "SMS_SENDER_ID", "HostelFlow")[:11]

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
            return resp.ok

        if provider == "hubtel" and settings.HUBTEL_CLIENT_ID and settings.HUBTEL_CLIENT_SECRET:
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
            return resp.ok
    except Exception as exc:
        logger.warning("SMS send failed via %s: %s", provider, exc)
    return False
