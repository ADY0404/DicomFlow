from django.conf import settings
from django.core.cache import cache
from django.db.models import Q

from apps.notifications.models import DirectMessage
from apps.payments.models import OnlinePaymentAttempt
from apps.tenants.models import MaintenanceRequest, RenewalDecision, SecretaryTask, Tenancy


def topbar_notifications(request):
    """Cached, lightweight notification summary + SiteConfiguration for every page (< 1ms on cache hit)."""
    from apps.hostels.models import SiteConfiguration

    site_config = SiteConfiguration.get_solo()
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"site_config": site_config}

    vapid_public_key = getattr(settings, "VAPID_PUBLIC_KEY", "")
    is_tenant = getattr(user, "is_tenant", False)

    unread_key = f"hf:unread:{user.pk}"
    unread_messages_count = cache.get(unread_key)
    if unread_messages_count is None:
        unread_messages_count = DirectMessage.objects.filter(recipient=user, is_read=False).count()
        cache.set(unread_key, unread_messages_count, 30)

    if is_tenant:
        return {
            "site_config": site_config,
            "unread_messages_count": unread_messages_count,
            "vapid_public_key": vapid_public_key,
        }

    staff_key = "hf:staff_alerts:v1"
    staff_counts = cache.get(staff_key)
    if staff_counts is None:
        from django.db.models import Count

        tenancy_agg = Tenancy.objects.filter(status=Tenancy.Status.ACTIVE).aggregate(
            unconfirmed=Count("id", filter=Q(is_confirmed=False)),
            unset_leases=Count("id", filter=Q(start_date__isnull=True) | Q(end_date__isnull=True)),
        )
        staff_counts = {
            "unconfirmed_registrations": tenancy_agg["unconfirmed"] or 0,
            "pending_portal_payments": OnlinePaymentAttempt.objects.filter(
                provider="PORTAL_SUBMISSION",
                status=OnlinePaymentAttempt.Status.PENDING,
            ).count(),
            "open_maintenance": MaintenanceRequest.objects.filter(
                status__in=[MaintenanceRequest.Status.OPEN, MaintenanceRequest.Status.IN_PROGRESS]
            ).count(),
            "pending_renewals": RenewalDecision.objects.filter(
                status=RenewalDecision.Status.PENDING
            ).count(),
            "unset_leases": tenancy_agg["unset_leases"] or 0,
            "reassigned_tasks": SecretaryTask.objects.filter(status=SecretaryTask.Status.OPEN).count(),
        }
        cache.set(staff_key, staff_counts, 45)

    can_tenants = bool(getattr(user, "can_manage_tenants", False))
    can_finance = bool(getattr(user, "can_manage_finance", False))

    unconfirmed_registrations = staff_counts["unconfirmed_registrations"] if can_tenants else 0
    pending_portal_payments = staff_counts["pending_portal_payments"] if can_finance else 0
    open_maintenance = staff_counts["open_maintenance"] if can_tenants else 0
    pending_renewals = staff_counts["pending_renewals"] if can_tenants else 0
    unset_leases = staff_counts["unset_leases"] if can_tenants else 0
    reassigned_tasks = (
        staff_counts["reassigned_tasks"]
        if (user.can_manage_comms and user.role != "FINANCE_OFFICER")
        else 0
    )

    items = []
    if reassigned_tasks:
        items.append({
            "title": f"{reassigned_tasks} reassigned reminder" + ("s" if reassigned_tasks != 1 else "") + " from Finance",
            "subtitle": "Open Notice Board to send email/WhatsApp follow-up",
            "url_name": "hostels:announcements",
            "icon": "mail",
            "tone": "amber",
        })
    if unconfirmed_registrations:
        items.append({
            "title": f"{unconfirmed_registrations} registration" + ("s" if unconfirmed_registrations != 1 else "") + " to confirm",
            "subtitle": "Confirm to create tenant login & email credentials",
            "url_name": "tenants:list",
            "icon": "user-check",
            "tone": "teal",
        })
    if pending_portal_payments:
        items.append({
            "title": f"{pending_portal_payments} tenant payment" + ("s" if pending_portal_payments != 1 else "") + " to verify",
            "subtitle": "Submitted via tenant self-service portal",
            "url_name": "tenants:list",
            "icon": "credit-card",
            "tone": "teal",
        })
    if open_maintenance:
        items.append({
            "title": f"{open_maintenance} open maintenance issue" + ("s" if open_maintenance != 1 else ""),
            "subtitle": "Needs review or assignment",
            "url_name": "tenants:maintenance_list",
            "icon": "wrench",
            "tone": "amber",
        })
    if pending_renewals:
        items.append({
            "title": f"{pending_renewals} pending renewal / move-out" + ("s" if pending_renewals != 1 else ""),
            "subtitle": "Awaiting staff confirmation",
            "url_name": "tenants:renewals",
            "icon": "refresh-cw",
            "tone": "teal",
        })
    if unset_leases:
        items.append({
            "title": f"{unset_leases} tenant" + ("s" if unset_leases != 1 else "") + " awaiting lease dates",
            "subtitle": "Set lease duration on tenant profile",
            "url_name": "tenants:list",
            "icon": "calendar",
            "tone": "slate",
        })

    return {
        "site_config": site_config,
        "unread_messages_count": unread_messages_count,
        "topbar_alert_count": reassigned_tasks + unconfirmed_registrations + pending_portal_payments + open_maintenance + pending_renewals + unset_leases,
        "topbar_alerts": items,
        "vapid_public_key": vapid_public_key,
    }
