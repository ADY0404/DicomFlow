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

    def __str__(self):
        return f"{self.sender.full_name} -> {self.recipient.full_name}"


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
