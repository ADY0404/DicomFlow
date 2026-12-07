import json
import logging

from django.conf import settings

from apps.accounts.models import User
from apps.notifications.models import PushSubscription, SystemEvent

logger = logging.getLogger(__name__)


def _send_webpush_payload(sub: PushSubscription, payload: dict) -> bool:
    from apps.notifications.models import MessageDeliveryLog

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
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.PUSH,
            recipient=sub.user.email[:180],
            subject=str(payload.get("title", "Push"))[:200],
            status=MessageDeliveryLog.Status.SENT,
        )
        return True
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            sub.is_active = False
            sub.save(update_fields=["is_active"])
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.PUSH,
            recipient=sub.user.email[:180],
            subject=str(payload.get("title", "Push"))[:200],
            status=MessageDeliveryLog.Status.FAILED,
            error_message=str(exc)[:500],
        )
        logger.warning("WebPush failed for sub %s: %s", sub.pk, exc)
    except Exception as exc:
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.PUSH,
            recipient=sub.user.email[:180],
            subject=str(payload.get("title", "Push"))[:200],
            status=MessageDeliveryLog.Status.FAILED,
            error_message=str(exc)[:500],
        )
        logger.warning("WebPush unexpected error: %s", exc)
    return False


EVENT_TITLES = {
    "PAYMENT": "Payment Update",
    "EXPENSE": "Expense Recorded",
    "MAINTENANCE": "Maintenance Alert",
    "ANNOUNCEMENT": "Hostel Notice",
    "MESSAGE": "New Message",
    "REGISTRATION": "New Registration",
    "RENEWAL": "Renewal Update",
    "INVENTORY": "Room Inventory Update",
    "LEASE": "Lease Update",
}


def compute_user_badge_count(user: User) -> int:
    """Compute an actionable badge count for a recipient (unread messages + role-relevant pending items)."""
    from apps.notifications.models import DirectMessage
    from apps.payments.models import OnlinePaymentAttempt
    from apps.tenants.models import MaintenanceRequest, RenewalDecision, Tenancy

    count = DirectMessage.objects.filter(recipient=user, is_read=False).count()
    if getattr(user, "is_tenant", False):
        return count

    if user.is_owner or user.can_manage_finance:
        count += OnlinePaymentAttempt.objects.filter(
            provider="PORTAL_SUBMISSION",
            status=OnlinePaymentAttempt.Status.PENDING,
        ).count()
    if user.is_owner or user.can_manage_tenants:
        count += Tenancy.objects.filter(status=Tenancy.Status.ACTIVE, is_confirmed=False).count()
        count += RenewalDecision.objects.filter(status=RenewalDecision.Status.PENDING).count()
        count += MaintenanceRequest.objects.filter(
            status__in=[MaintenanceRequest.Status.OPEN, MaintenanceRequest.Status.IN_PROGRESS]
        ).count()
    return count


def send_push_to_users(
    user_ids,
    title: str,
    body: str,
    url: str = "/dashboard/",
    tag: str = "hf-general",
) -> int:
    if not user_ids or not getattr(settings, "VAPID_PRIVATE_KEY", ""):
        return 0
    subs = PushSubscription.objects.filter(user_id__in=user_ids, is_active=True).select_related("user")
    badge_cache: dict = {}
    sent = 0
    for sub in subs:
        if sub.user_id not in badge_cache:
            badge_cache[sub.user_id] = compute_user_badge_count(sub.user)
        payload = {
            "title": title,
            "body": body,
            "url": url,
            "tag": tag,
            "badge": badge_cache[sub.user_id],
        }
        if _send_webpush_payload(sub, payload):
            sent += 1
    return sent


def send_push_for_event(event: SystemEvent) -> int:
    """Resolve role-scoped recipients for a SystemEvent and dispatch Web Push."""
    if not getattr(settings, "VAPID_PRIVATE_KEY", ""):
        return 0

    from django.db.models import Q

    qs = User.objects.filter(is_active=True)
    if event.actor_id:
        qs = qs.exclude(pk=event.actor_id)

    admin_q = Q(role__in=[User.Role.ADMIN, User.Role.OWNER]) | Q(is_superuser=True)

    if event.target_user_id:
        qs = qs.filter(pk=event.target_user_id)
    elif event.audience == SystemEvent.Audience.STAFF:
        qs = qs.exclude(role=User.Role.TENANT)
    elif event.audience == SystemEvent.Audience.FINANCE:
        qs = qs.filter(admin_q | Q(role=User.Role.FINANCE_OFFICER))
    elif event.audience == SystemEvent.Audience.SECRETARY:
        qs = qs.filter(admin_q | Q(role=User.Role.SECRETARY))
    elif event.audience == SystemEvent.Audience.ADMIN:
        qs = qs.filter(admin_q)
    elif event.audience == SystemEvent.Audience.TENANT:
        qs = qs.filter(role=User.Role.TENANT)
        if event.hostel_id:
            qs = qs.filter(tenancies__room__hostel_id=event.hostel_id, tenancies__status="ACTIVE")
    # Audience.ALL keeps all active users (filtered by hostel for tenants if hostel is set)
    elif event.audience == SystemEvent.Audience.ALL and event.hostel_id:
        qs = qs.filter(
            ~Q(role=User.Role.TENANT)
            | Q(tenancies__room__hostel_id=event.hostel_id, tenancies__status="ACTIVE")
        )

    user_ids = list(qs.values_list("pk", flat=True).distinct())
    event_key = (event.event_type or "").upper()
    push_title = EVENT_TITLES.get(event_key, "HostelFlow Update")
    push_tag = f"hf-{event_key.lower() or 'general'}-{event.hostel_id or 'all'}"
    return send_push_to_users(
        user_ids,
        title=push_title,
        body=event.title,
        url=event.url or "/dashboard/",
        tag=push_tag,
    )
