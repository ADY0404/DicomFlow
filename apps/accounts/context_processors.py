from django.db.models import Q

from apps.notifications.models import DirectMessage
from apps.payments.models import OnlinePaymentAttempt
from apps.tenants.models import MaintenanceRequest, RenewalDecision, SecretaryTask, Tenancy


def topbar_notifications(request):
    """Lightweight notification summary for the staff top navigation bar and unread messages for all users."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}

    unread_messages_count = DirectMessage.objects.filter(recipient=user, is_read=False).count()

    if getattr(user, "is_tenant", False):
        return {"unread_messages_count": unread_messages_count}

    unconfirmed_registrations = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE,
        is_confirmed=False,
    ).count()
    pending_portal_payments = OnlinePaymentAttempt.objects.filter(
        provider="PORTAL_SUBMISSION",
        status=OnlinePaymentAttempt.Status.PENDING,
    ).count()
    open_maintenance = MaintenanceRequest.objects.filter(
        status__in=[MaintenanceRequest.Status.OPEN, MaintenanceRequest.Status.IN_PROGRESS]
    ).count()
    pending_renewals = RenewalDecision.objects.filter(
        status=RenewalDecision.Status.PENDING
    ).count()
    unset_leases = Tenancy.objects.filter(
        status=Tenancy.Status.ACTIVE
    ).filter(Q(start_date__isnull=True) | Q(end_date__isnull=True)).count()

    reassigned_tasks = 0
    if user.can_manage_comms and user.role != "FINANCE_OFFICER":
        reassigned_tasks = SecretaryTask.objects.filter(status=SecretaryTask.Status.OPEN).count()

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
        "unread_messages_count": unread_messages_count,
        "topbar_alert_count": reassigned_tasks + unconfirmed_registrations + pending_portal_payments + open_maintenance + pending_renewals + unset_leases,
        "topbar_alerts": items,
    }
