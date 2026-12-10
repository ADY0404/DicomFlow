import uuid

from django.db import models


class ScheduledJobRun(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job_name = models.CharField(max_length=64)
    run_period_key = models.CharField(
        max_length=32,
        help_text="Idempotency key, e.g., ISO week '2026-W48'.",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SUCCESS)
    summary = models.JSONField(default=dict, blank=True)
    ran_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-ran_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["job_name", "run_period_key"],
                name="uq_job_run_period",
            ),
        ]

    def __str__(self):
        return f"{self.job_name} ({self.run_period_key}) — {self.status}"


class EmailMessage(models.Model):
    """Secretary & Admin email center supporting Drafts and Sent emails via Brevo."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SENT = "SENT", "Sent"

    class RecipientType(models.TextChoices):
        SINGLE_TENANT = "SINGLE_TENANT", "Single Tenant"
        HOSTEL_TENANTS = "HOSTEL_TENANTS", "All Tenants in a Hostel"
        ALL_TENANTS = "ALL_TENANTS", "All Active Tenants"
        CUSTOM = "CUSTOM", "Custom Email Address"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sender = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="composed_emails",
    )
    recipient_type = models.CharField(
        max_length=20,
        choices=RecipientType.choices,
        default=RecipientType.SINGLE_TENANT,
    )
    recipient_tenancy = models.ForeignKey(
        "tenants.Tenancy",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="received_emails",
    )
    recipient_hostel = models.ForeignKey(
        "hostels.Hostel",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bulk_emails",
    )
    recipient_emails = models.TextField(blank=True, default="")
    subject = models.CharField(max_length=200)
    body = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]

    def __str__(self):
        return f"[{self.status}] {self.subject}"


class ActivityLog(models.Model):
    """Per-user personal activity trail for all staff and tenants."""

    class Category(models.TextChoices):
        AUTH = "AUTH", "Sign In"
        PAYMENT = "PAYMENT", "Payments"
        EMAIL = "EMAIL", "Emails"
        MESSAGE = "MESSAGE", "Messages"
        TENANT = "TENANT", "Tenants"
        ACCOUNT = "ACCOUNT", "Account"
        GENERAL = "GENERAL", "General"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="activity_logs",
    )
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.GENERAL, db_index=True)
    action = models.CharField(max_length=140)
    details = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.full_name}: {self.action}"


class DirectMessage(models.Model):
    """Internal messaging portal between staff and tenants."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sender = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="sent_messages",
    )
    recipient = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="received_messages",
    )
    body = models.TextField()
    is_read = models.BooleanField(default=False, db_index=True)
    reactions = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read"], name="idx_dm_recipient_read"),
        ]

    def __str__(self):
        return f"{self.sender.full_name} -> {self.recipient.full_name}"


class PushSubscription(models.Model):
    """Browser / PWA Web Push (VAPID) subscription per user device."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
    )
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_used_at"]

    def __str__(self):
        return f"PushSub ({self.user.full_name})"


class SystemEvent(models.Model):
    """Role-scoped real-time change feed so staff and tenants see updates immediately."""

    class Audience(models.TextChoices):
        ALL = "ALL", "Everyone"
        STAFF = "STAFF", "All Staff"
        FINANCE = "FINANCE", "Admin & Finance"
        SECRETARY = "SECRETARY", "Admin & Secretary"
        ADMIN = "ADMIN", "Admin Only"
        TENANT = "TENANT", "Specific Tenant"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=32, db_index=True)
    audience = models.CharField(max_length=24, choices=Audience.choices, default=Audience.STAFF, db_index=True)
    hostel = models.ForeignKey(
        "hostels.Hostel",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="system_events",
    )
    target_user = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="targeted_events",
    )
    actor = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="triggered_events",
    )
    title = models.CharField(max_length=160)
    url = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["audience", "created_at"], name="idx_event_aud_created"),
        ]

    def __str__(self):
        return f"[{self.event_type}] {self.title}"


def publish_event(
    event_type: str,
    title: str,
    *,
    audience: str = SystemEvent.Audience.STAFF,
    hostel=None,
    target_user=None,
    actor=None,
    url: str = "",
    send_push: bool = False,
):
    """Record a role-scoped live update event, bust fast caches, and optionally send Web Push."""
    from django.core.cache import cache

    event = SystemEvent.objects.create(
        event_type=event_type[:32],
        audience=audience,
        hostel=hostel,
        target_user=target_user,
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        title=title[:160],
        url=url[:255],
    )
    cache.clear()
    if send_push:
        try:
            from apps.notifications.push import send_push_for_event
            send_push_for_event(event)
        except Exception:
            pass
    return event


def log_activity(user, action: str, details: str = "", category: str = ActivityLog.Category.GENERAL):
    """Safely record an activity event for any authenticated user."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return ActivityLog.objects.create(
        user=user,
        action=action[:140],
        details=details or "",
        category=category,
    )


class MessageDeliveryLog(models.Model):
    """Delivery audit log for outbound emails, SMS, and push notifications."""

    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        SMS = "SMS", "SMS"
        PUSH = "PUSH", "Web Push"

    class Status(models.TextChoices):
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    channel = models.CharField(max_length=12, choices=Channel.choices, db_index=True)
    recipient = models.CharField(max_length=180)
    subject = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SENT, db_index=True)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.channel}:{self.status}] {self.recipient}"


def send_tracked_email(
    subject: str,
    message: str,
    recipient_list: list[str],
    from_email: str | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> bool:
    """Send an email and record the delivery outcome in MessageDeliveryLog instead of silently swallowing errors."""
    from django.conf import settings as django_settings
    from apps.notifications.mailer import send_branded_email as send_mail

    recipients = [r.strip() for r in (recipient_list or []) if r and r.strip()]
    if not recipients:
        return False
    sender = from_email or django_settings.DEFAULT_FROM_EMAIL
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=sender,
            recipient_list=recipients,
            fail_silently=False,
            attachments=attachments,
        )
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.EMAIL,
            recipient=", ".join(recipients)[:180],
            subject=subject[:200],
            status=MessageDeliveryLog.Status.SENT,
        )
        return True
    except Exception as exc:
        MessageDeliveryLog.objects.create(
            channel=MessageDeliveryLog.Channel.EMAIL,
            recipient=", ".join(recipients)[:180],
            subject=subject[:200],
            status=MessageDeliveryLog.Status.FAILED,
            error_message=str(exc)[:500],
        )
        return False
