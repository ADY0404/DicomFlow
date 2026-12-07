from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from apps.notifications.mailer import send_branded_email as send_mail
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.hostels.models import Hostel
from apps.notifications.models import ActivityLog, DirectMessage, EmailMessage, log_activity
from apps.tenants.models import SecretaryTask, Tenancy

User = get_user_model()


def _can_use_email_center(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if getattr(user, "is_tenant", False) or user.role == User.Role.FINANCE_OFFICER:
        return False
    return bool(user.can_manage_comms)


def _resolve_email_recipients(recipient_type, tenancy_id, hostel_id, custom_emails_raw):
    tenancy = None
    hostel = None
    emails = []

    if recipient_type == EmailMessage.RecipientType.SINGLE_TENANT and tenancy_id:
        tenancy = Tenancy.objects.filter(pk=tenancy_id).first()
        if tenancy and tenancy.email:
            emails = [tenancy.email.strip().lower()]
    elif recipient_type == EmailMessage.RecipientType.HOSTEL_TENANTS and hostel_id:
        hostel = Hostel.objects.filter(pk=hostel_id).first()
        if hostel:
            emails = list(
                Tenancy.objects.active()
                .filter(room__hostel=hostel)
                .exclude(email="")
                .values_list("email", flat=True)
                .distinct()
            )
    elif recipient_type == EmailMessage.RecipientType.ALL_TENANTS:
        emails = list(
            Tenancy.objects.active()
            .exclude(email="")
            .values_list("email", flat=True)
            .distinct()
        )
    elif recipient_type == EmailMessage.RecipientType.CUSTOM and custom_emails_raw:
        emails = [e.strip().lower() for e in custom_emails_raw.split(",") if "@" in e.strip()]

    return tenancy, hostel, emails


@login_required
def email_center_view(request):
    if not _can_use_email_center(request.user):
        return HttpResponseForbidden("Only the Secretary or Admin can access the Email Center.")

    tab = request.GET.get("tab", "sent")
    edit_id = request.GET.get("edit", "").strip()
    editing_draft = None
    if edit_id:
        editing_draft = EmailMessage.objects.filter(pk=edit_id, status=EmailMessage.Status.DRAFT).first()
        if editing_draft:
            tab = "compose"

    if request.method == "POST":
        draft_id = request.POST.get("draft_id", "").strip()
        action = request.POST.get("submit_action", "draft")
        recipient_type = request.POST.get("recipient_type", EmailMessage.RecipientType.SINGLE_TENANT)
        tenancy_id = request.POST.get("recipient_tenancy", "").strip()
        hostel_id = request.POST.get("recipient_hostel", "").strip()
        custom_emails = request.POST.get("custom_emails", "").strip()
        subject = request.POST.get("subject", "").strip()
        body = request.POST.get("body", "").strip()

        if not subject or not body:
            messages.error(request, "Subject and message body are required.")
            return redirect(f"{reverse('notifications:emails')}?tab=compose")

        tenancy, hostel, resolved_emails = _resolve_email_recipients(
            recipient_type, tenancy_id, hostel_id, custom_emails
        )
        email_obj = (
            EmailMessage.objects.filter(pk=draft_id, status=EmailMessage.Status.DRAFT).first()
            if draft_id
            else None
        )
        if not email_obj:
            email_obj = EmailMessage(sender=request.user)

        email_obj.recipient_type = recipient_type
        email_obj.recipient_tenancy = tenancy
        email_obj.recipient_hostel = hostel
        email_obj.recipient_emails = ", ".join(resolved_emails) if resolved_emails else custom_emails
        email_obj.subject = subject
        email_obj.body = body

        if action == "send":
            if not resolved_emails:
                messages.error(request, "No valid recipient email address found for the selected audience.")
                email_obj.status = EmailMessage.Status.DRAFT
                email_obj.save()
                return redirect(f"{reverse('notifications:emails')}?tab=drafts")

            send_mail(
                subject=subject,
                message=f"{body}\n\n- Hostel Management",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=resolved_emails,
                fail_silently=True,
            )
            email_obj.status = EmailMessage.Status.SENT
            email_obj.sent_at = timezone.now()
            email_obj.save()
            log_activity(
                request.user,
                f"Sent email: {subject}",
                f"Recipients ({len(resolved_emails)}): {email_obj.recipient_emails[:180]}",
                ActivityLog.Category.EMAIL,
            )
            messages.success(request, f"Email '{subject}' sent to {len(resolved_emails)} recipient(s).")
            return redirect(f"{reverse('notifications:emails')}?tab=sent")
        else:
            email_obj.status = EmailMessage.Status.DRAFT
            email_obj.save()
            log_activity(
                request.user,
                f"Saved email draft: {subject}",
                email_obj.recipient_emails[:180],
                ActivityLog.Category.EMAIL,
            )
            messages.success(request, f"Draft '{subject}' saved.")
            return redirect(f"{reverse('notifications:emails')}?tab=drafts")

    sent_emails = EmailMessage.objects.filter(status=EmailMessage.Status.SENT).select_related(
        "sender", "recipient_tenancy", "recipient_hostel"
    )[:100]
    draft_emails = EmailMessage.objects.filter(status=EmailMessage.Status.DRAFT).select_related(
        "sender", "recipient_tenancy", "recipient_hostel"
    )[:100]
    active_tenancies = Tenancy.objects.active().exclude(email="").select_related("room", "room__hostel").order_by("full_name")
    hostels = Hostel.objects.filter(is_active=True).order_by("name")

    return render(
        request,
        "notifications/emails.html",
        {
            "tab": tab if tab in ("sent", "drafts", "compose") else "sent",
            "editing_draft": editing_draft,
            "sent_emails": sent_emails,
            "draft_emails": draft_emails,
            "sent_count": EmailMessage.objects.filter(status=EmailMessage.Status.SENT).count(),
            "draft_count": EmailMessage.objects.filter(status=EmailMessage.Status.DRAFT).count(),
            "active_tenancies": active_tenancies,
            "hostels": hostels,
            "recipient_types": EmailMessage.RecipientType.choices,
        },
    )


@login_required
@require_POST
def send_draft_email_view(request, pk):
    if not _can_use_email_center(request.user):
        return HttpResponseForbidden("Only the Secretary or Admin can send emails.")

    draft = get_object_or_404(EmailMessage, pk=pk, status=EmailMessage.Status.DRAFT)
    recipients = [e.strip() for e in draft.recipient_emails.split(",") if "@" in e.strip()]
    if not recipients:
        messages.error(request, "This draft has no valid recipient email address. Edit it first.")
        return redirect(f"{reverse('notifications:emails')}?edit={draft.pk}")

    send_mail(
        subject=draft.subject,
        message=f"{draft.body}\n\n- Hostel Management",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=recipients,
        fail_silently=True,
    )
    draft.status = EmailMessage.Status.SENT
    draft.sent_at = timezone.now()
    draft.save(update_fields=["status", "sent_at", "updated_at"])
    log_activity(
        request.user,
        f"Sent draft email: {draft.subject}",
        f"Recipients ({len(recipients)}): {draft.recipient_emails[:180]}",
        ActivityLog.Category.EMAIL,
    )
    messages.success(request, f"Email '{draft.subject}' sent to {len(recipients)} recipient(s).")
    return redirect(f"{reverse('notifications:emails')}?tab=sent")


@login_required
@require_POST
def delete_draft_email_view(request, pk):
    if not _can_use_email_center(request.user):
        return HttpResponseForbidden("Only the Secretary or Admin can delete drafts.")

    draft = get_object_or_404(EmailMessage, pk=pk, status=EmailMessage.Status.DRAFT)
    subject = draft.subject
    draft.delete()
    messages.success(request, f"Deleted draft '{subject}'.")
    return redirect(f"{reverse('notifications:emails')}?tab=drafts")


@login_required
def my_activity_view(request):
    """Personal activity history for EVERY user (staff and tenants), excluding sign-in logs."""
    category = request.GET.get("category", "").strip()
    status_filter = request.GET.get("status", "").strip()
    query = request.GET.get("q", "").strip()

    qs = ActivityLog.objects.filter(user=request.user).exclude(category=ActivityLog.Category.AUTH)
    if category and category != ActivityLog.Category.AUTH:
        qs = qs.filter(category=category)
    if query:
        qs = qs.filter(Q(action__icontains=query) | Q(details__icontains=query))

    raw_logs = list(qs[:150])
    enriched_logs = []
    for log in raw_logs:
        act_lower = (log.action or "").lower()
        if any(k in act_lower for k in ("sent", "emailed", "message", "reminder")):
            derived_status = "Sent"
            action_url = "/messages/" if log.category == ActivityLog.Category.MESSAGE else ("/emails/" if log.category == ActivityLog.Category.EMAIL else "")
        elif any(k in act_lower for k in ("deleted", "removed", "void", "disabled", "rejected")):
            derived_status = "Updated"
            action_url = ""
        elif any(k in act_lower for k in ("paid", "payment", "recorded", "billed", "deposit")):
            derived_status = "Recorded"
            action_url = "/payments/"
        else:
            derived_status = "Completed"
            action_url = "/tenants/" if log.category == ActivityLog.Category.TENANT else ""

        if status_filter and derived_status.lower() != status_filter.lower():
            continue
        log.derived_status = derived_status
        log.action_url = action_url
        enriched_logs.append(log)

    allowed_categories = [
        (val, label)
        for val, label in ActivityLog.Category.choices
        if val != ActivityLog.Category.AUTH
    ]
    is_tenant = getattr(request.user, "is_tenant", False)
    return render(
        request,
        "notifications/activity.html",
        {
            "logs": enriched_logs,
            "total_count": len(enriched_logs),
            "categories": allowed_categories,
            "selected_category": category,
            "selected_status": status_filter,
            "query": query,
            "is_tenant_shell": is_tenant,
            "base_template": "base.html" if is_tenant else "app_base.html",
        },
    )


def _allowed_message_contacts(user):
    """Role-aware contact directory for the Messaging Portal."""
    qs = User.objects.filter(is_active=True).exclude(pk=user.pk)
    if getattr(user, "is_tenant", False):
        # Tenants can message Hostel Management (Secretary & Admin) only
        return qs.filter(role__in=[User.Role.SECRETARY, User.Role.ADMIN, User.Role.OWNER]).order_by("role", "full_name")
    if user.role == User.Role.FINANCE_OFFICER:
        # Finance Officers coordinate with staff colleagues only (cannot message tenants directly)
        return qs.exclude(role=User.Role.TENANT).order_by("role", "full_name")
    # Admin, Secretary, Supervisor can message both staff and confirmed tenants
    return qs.order_by("role", "full_name")


def _user_initials(full_name: str) -> str:
    parts = [p[0].upper() for p in (full_name or "").split() if p]
    return "".join(parts[:2]) or "U"


@login_required
def messaging_portal_view(request):
    """Direct messaging portal for all roles (staff and tenants) with search, filters, reactions, and mobile split-view."""
    contacts = list(_allowed_message_contacts(request.user))
    allowed_ids = {c.id for c in contacts}
    for c in contacts:
        c.initials = _user_initials(c.full_name)

    if request.method == "POST":
        recipient_id = request.POST.get("recipient", "").strip()
        body = request.POST.get("body", "").strip()
        recipient = next((c for c in contacts if str(c.id) == recipient_id), None)
        if not recipient:
            messages.error(request, "Please select a valid recipient.")
            return redirect("notifications:messages")
        if not body:
            messages.error(request, "Message cannot be empty.")
            return redirect(f"{reverse('notifications:messages')}?with={recipient.pk}")

        DirectMessage.objects.create(
            sender=request.user,
            recipient=recipient,
            body=body,
        )
        from django.core.cache import cache
        from apps.notifications.models import SystemEvent, publish_event
        cache.delete(f"hf:unread:{recipient.pk}")
        publish_event(
            "MESSAGE",
            f"New message from {request.user.full_name}",
            audience=SystemEvent.Audience.TENANT if getattr(recipient, "is_tenant", False) else SystemEvent.Audience.STAFF,
            target_user=recipient,
            actor=request.user,
            url=f"/messages/?with={request.user.pk}",
            send_push=True,
        )
        log_activity(
            request.user,
            f"Sent message to {recipient.full_name}",
            body[:120],
            ActivityLog.Category.MESSAGE,
        )
        return redirect(f"{reverse('notifications:messages')}?with={recipient.pk}")

    filter_tab = request.GET.get("filter", "all")
    selected_id = request.GET.get("with", "").strip()
    active_partner = next((c for c in contacts if str(c.id) == selected_id), None)
    mobile_thread_open = bool(active_partner)

    # Build conversation list with latest message & unread count
    all_my_msgs = list(
        DirectMessage.objects.filter(Q(sender=request.user) | Q(recipient=request.user))
        .select_related("sender", "recipient")
        .order_by("-created_at")
    )
    conv_map = {}
    for m in all_my_msgs:
        partner = m.recipient if m.sender_id == request.user.id else m.sender
        if partner.id not in allowed_ids:
            continue
        partner.initials = _user_initials(partner.full_name)
        entry = conv_map.setdefault(
            partner.id,
            {"partner": partner, "last_msg": m, "unread": 0},
        )
        if m.recipient_id == request.user.id and not m.is_read:
            entry["unread"] += 1

    all_conversations = list(conv_map.values())
    total_chats_count = len(all_conversations)
    unread_chats_count = sum(1 for c in all_conversations if c["unread"] > 0)
    conversations = [c for c in all_conversations if c["unread"] > 0] if filter_tab == "unread" else all_conversations

    # On desktop, default to the first conversation only when NOT returning from Mark Unread
    explicit_partner = bool(active_partner)
    skip_autoselect = request.GET.get("unselected") == "1"
    if not active_partner and conversations and not skip_autoselect:
        active_partner = conversations[0]["partner"]

    thread_messages = []
    if active_partner:
        # Only mark messages as read when the user explicitly opens this conversation (?with=...)
        if explicit_partner:
            DirectMessage.objects.filter(
                sender=active_partner, recipient=request.user, is_read=False
            ).update(is_read=True)
            from django.core.cache import cache
            cache.delete(f"hf:unread:{request.user.pk}")
            if active_partner.id in conv_map:
                conv_map[active_partner.id]["unread"] = 0
                unread_chats_count = sum(1 for c in all_conversations if c["unread"] > 0)

        raw_thread = list(
            DirectMessage.objects.filter(
                Q(sender=request.user, recipient=active_partner)
                | Q(sender=active_partner, recipient=request.user)
            )
            .select_related("sender", "recipient")
            .order_by("created_at")
        )
        uid_str = str(request.user.id)
        for m in raw_thread:
            rx = m.reactions if isinstance(m.reactions, dict) else {}
            likes = rx.get("like", [])
            m.like_count = len(likes) if isinstance(likes, list) else 0
            m.user_liked = uid_str in likes if isinstance(likes, list) else False
            thread_messages.append(m)

    handoffs_count = 0
    if not getattr(request.user, "is_tenant", False) and request.user.can_manage_comms and request.user.role != User.Role.FINANCE_OFFICER:
        handoffs_count = SecretaryTask.objects.filter(status=SecretaryTask.Status.OPEN).count()

    is_tenant = getattr(request.user, "is_tenant", False)
    return render(
        request,
        "notifications/messages.html",
        {
            "contacts": contacts,
            "conversations": conversations,
            "active_partner": active_partner,
            "mobile_thread_open": mobile_thread_open,
            "thread_messages": thread_messages,
            "filter_tab": filter_tab,
            "total_chats_count": total_chats_count,
            "unread_chats_count": unread_chats_count,
            "handoffs_count": handoffs_count,
            "is_tenant_shell": is_tenant,
            "base_template": "base.html" if is_tenant else "app_base.html",
        },
    )


@login_required
@require_POST
def react_message_view(request, msg_pk):
    msg = get_object_or_404(
        DirectMessage,
        Q(sender=request.user) | Q(recipient=request.user),
        pk=msg_pk,
    )
    reaction_key = request.POST.get("reaction", "like")
    if reaction_key not in ("like",):
        reaction_key = "like"

    rx = dict(msg.reactions) if isinstance(msg.reactions, dict) else {}
    users = list(rx.get(reaction_key, []))
    uid_str = str(request.user.id)
    if uid_str in users:
        users.remove(uid_str)
    else:
        users.append(uid_str)
    rx[reaction_key] = users
    msg.reactions = rx
    msg.save(update_fields=["reactions"])

    partner_id = msg.recipient_id if msg.sender_id == request.user.id else msg.sender_id
    return redirect(f"{reverse('notifications:messages')}?with={partner_id}")


@login_required
@require_POST
def mark_thread_unread_view(request, partner_pk):
    latest_incoming = (
        DirectMessage.objects.filter(sender_id=partner_pk, recipient=request.user)
        .order_by("-created_at")
        .first()
    )
    if latest_incoming:
        latest_incoming.is_read = False
        latest_incoming.save(update_fields=["is_read"])
        from django.core.cache import cache
        cache.delete(f"hf:unread:{request.user.pk}")
        messages.info(request, "Conversation marked as unread.")
    return redirect(f"{reverse('notifications:messages')}?unselected=1")


@login_required
def notifications_poll_view(request):
    """Lightweight JSON polling endpoint for live unread counts, alerts, and role-scoped updates."""
    from apps.accounts.context_processors import topbar_notifications
    from apps.notifications.models import SystemEvent

    data = topbar_notifications(request)
    user = request.user

    # Role-scoped latest SystemEvent so everyone sees relevant updates in real time
    ev_qs = SystemEvent.objects.exclude(actor=user)
    if getattr(user, "is_tenant", False):
        active_hostel_ids = list(
            Tenancy.objects.active()
            .filter(Q(user=user) | Q(email__iexact=user.email))
            .values_list("room__hostel_id", flat=True)
        )
        ev_qs = ev_qs.filter(
            Q(target_user=user)
            | (
                Q(audience__in=[SystemEvent.Audience.ALL, SystemEvent.Audience.TENANT])
                & (Q(hostel__isnull=True) | Q(hostel_id__in=active_hostel_ids))
            )
        )
    elif user.role == User.Role.FINANCE_OFFICER:
        ev_qs = ev_qs.filter(
            Q(target_user=user)
            | Q(audience__in=[SystemEvent.Audience.ALL, SystemEvent.Audience.STAFF, SystemEvent.Audience.FINANCE])
        )
    elif user.role == User.Role.SECRETARY:
        ev_qs = ev_qs.filter(
            Q(target_user=user)
            | Q(audience__in=[SystemEvent.Audience.ALL, SystemEvent.Audience.STAFF, SystemEvent.Audience.SECRETARY])
        )
    elif user.is_owner:
        ev_qs = ev_qs.filter(
            Q(target_user=user)
            | Q(audience__in=[
                SystemEvent.Audience.ALL,
                SystemEvent.Audience.STAFF,
                SystemEvent.Audience.FINANCE,
                SystemEvent.Audience.SECRETARY,
                SystemEvent.Audience.ADMIN,
            ])
        )
    else:
        ev_qs = ev_qs.filter(
            Q(target_user=user)
            | Q(audience__in=[SystemEvent.Audience.ALL, SystemEvent.Audience.STAFF])
        )

    latest = ev_qs.order_by("-created_at").first()
    latest_event = None
    if latest:
        latest_event = {
            "id": str(latest.pk),
            "type": latest.event_type,
            "title": latest.title,
            "url": latest.url or ("/portal/" if getattr(user, "is_tenant", False) else "/dashboard/"),
            "ts": int(latest.created_at.timestamp()),
        }

    return JsonResponse({
        "unread_messages": data.get("unread_messages_count", 0),
        "alerts": data.get("topbar_alert_count", 0),
        "latest_event": latest_event,
    })


@login_required
@require_POST
def push_subscribe_view(request):
    """Save a Web Push (VAPID) subscription for the current user's browser/PWA."""
    import json
    from apps.notifications.models import PushSubscription

    try:
        payload = json.loads(request.body.decode("utf-8"))
        endpoint = (payload.get("endpoint") or "").strip()
        keys = payload.get("keys") or {}
        p256dh = (keys.get("p256dh") or "").strip()
        auth = (keys.get("auth") or "").strip()
    except Exception:
        return JsonResponse({"ok": False, "error": "Invalid JSON payload"}, status=400)

    if not endpoint or not p256dh or not auth:
        return JsonResponse({"ok": False, "error": "Missing subscription keys"}, status=400)

    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "p256dh": p256dh[:255],
            "auth": auth[:255],
            "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:255],
            "is_active": True,
        },
    )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def push_unsubscribe_view(request):
    """Deactivate a Web Push subscription for the current user."""
    import json
    from apps.notifications.models import PushSubscription

    try:
        payload = json.loads(request.body.decode("utf-8"))
        endpoint = (payload.get("endpoint") or "").strip()
    except Exception:
        endpoint = ""

    qs = PushSubscription.objects.filter(user=request.user)
    if endpoint:
        qs = qs.filter(endpoint=endpoint)
    qs.update(is_active=False)
    return JsonResponse({"ok": True})
