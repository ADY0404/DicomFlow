import json
import logging

from django.conf import settings

from apps.accounts.models import User
from apps.notifications.models import PushSubscription, SystemEvent

logger = logging.getLogger(__name__)


def _send_webpush_payload(sub: PushSubscription, payload: dict) -> bool:
    vapid_private = getattr(settings, "VAPID_PRIVATE_KEY", "")
    vapid_public = getattr(settings, "VAPID_PUBLIC_KEY", "")
    vapid_claims = getattr(settings, "VAPID_CLAIMS_EMAIL", "mailto:admin@hostelflow.app")
    if not vapid_private or not vapid_public:
        return False
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return False

    try:
        webpush(
            subscription_info={
                "endpoint": sub.endpoint,
                "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
            },
            data=json.dumps(payload),
            vapid_private_key=vapid_private,
            vapid_claims={"sub": vapid_claims},
            ttl=3600,
        )
        return True
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            sub.is_active = False
            sub.save(update_fields=["is_active"])
        logger.warning("WebPush failed for sub %s: %s", sub.pk, exc)
    except Exception as exc:
        logger.warning("WebPush unexpected error: %s", exc)
    return False


def send_push_to_users(user_ids, title: str, body: str, url: str = "/dashboard/") -> int:
    if not user_ids or not getattr(settings, "VAPID_PRIVATE_KEY", ""):
        return 0
    subs = PushSubscription.objects.filter(user_id__in=user_ids, is_active=True)
    sent = 0
    payload = {"title": title, "body": body, "url": url}
    for sub in subs:
        if _send_webpush_payload(sub, payload):
            sent += 1
    return sent


def send_push_for_event(event: SystemEvent) -> int:
    """Resolve role-scoped recipients for a SystemEvent and dispatch Web Push."""
    if not getattr(settings, "VAPID_PRIVATE_KEY", ""):
        return 0

    qs = User.objects.filter(is_active=True)
    if event.actor_id:
        qs = qs.exclude(pk=event.actor_id)

    if event.target_user_id:
        qs = qs.filter(pk=event.target_user_id)
    elif event.audience == SystemEvent.Audience.STAFF:
        qs = qs.exclude(role=User.Role.TENANT)
    elif event.audience == SystemEvent.Audience.FINANCE:
        qs = qs.filter(role__in=[User.Role.OWNER, User.Role.FINANCE_OFFICER])
    elif event.audience == SystemEvent.Audience.SECRETARY:
        qs = qs.filter(role__in=[User.Role.OWNER, User.Role.SECRETARY])
    elif event.audience == SystemEvent.Audience.ADMIN:
        qs = qs.filter(role=User.Role.OWNER)
    elif event.audience == SystemEvent.Audience.TENANT:
        qs = qs.filter(role=User.Role.TENANT)
        if event.hostel_id:
            qs = qs.filter(tenancies__room__hostel_id=event.hostel_id, tenancies__status="ACTIVE")
    # Audience.ALL keeps all active users (filtered by hostel for tenants if hostel is set)
    elif event.audience == SystemEvent.Audience.ALL and event.hostel_id:
        from django.db.models import Q
        qs = qs.filter(
            ~Q(role=User.Role.TENANT)
            | Q(tenancies__room__hostel_id=event.hostel_id, tenancies__status="ACTIVE")
        )

    user_ids = list(qs.values_list("pk", flat=True).distinct())
    return send_push_to_users(
        user_ids,
        title="HostelFlow Update",
        body=event.title,
        url=event.url or "/dashboard/",
    )
