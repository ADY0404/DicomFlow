import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


def generate_receipt_number() -> str:
    year = timezone.localdate().year
    token = secrets.token_hex(3).upper()
    return f"RCP-{year}-{token}"


class PaymentMethod(models.TextChoices):
    MOMO = "MOMO", "Mobile Money (MoMo)"
    CASH = "CASH", "Cash"
    BANK = "BANK", "Bank Transfer"


class Payment(models.Model):
    """Rent payment record. Kept strictly separate from refundable security deposits."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        "tenants.Tenancy",
        on_delete=models.PROTECT,
        related_name="payments",
    )
    receipt_number = models.CharField(
        max_length=32,
        unique=True,
        default=generate_receipt_number,
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        default=PaymentMethod.MOMO,
    )
    reference_no = models.CharField(max_length=80, blank=True, default="")
    payment_date = models.DateField(default=timezone.localdate, db_index=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_payments",
    )
    is_voided = models.BooleanField(default=False, db_index=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="voided_payments",
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-payment_date", "-created_at"]
        indexes = [
            models.Index(fields=["tenancy", "is_voided"], name="idx_payment_tenancy_void"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="ck_payment_amount_gt_0",
            ),
        ]

    def __str__(self):
        return f"{self.receipt_number} — GH₵ {self.amount:,.2f} ({self.tenancy.full_name})"


class DepositTransaction(models.Model):
    """Refundable security deposit / caution fee ledger, isolated from rent balance."""

    class TxType(models.TextChoices):
        COLLECTED = "COLLECTED", "Collected"
        REFUNDED = "REFUNDED", "Refunded to Tenant"
        RETAINED = "RETAINED", "Retained for Damages"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        "tenants.Tenancy",
        on_delete=models.PROTECT,
        related_name="deposit_transactions",
    )
    tx_type = models.CharField(max_length=16, choices=TxType.choices, default=TxType.COLLECTED)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        default=PaymentMethod.MOMO,
    )
    tx_date = models.DateField(default=timezone.localdate, db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_deposits",
    )
    inspection = models.ForeignKey(
        "tenants.RoomInspection",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="deposit_transactions",
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-tx_date", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="ck_deposit_amount_gt_0",
            ),
        ]

    def __str__(self):
        return f"{self.get_tx_type_display()} GH₵ {self.amount:,.2f} ({self.tenancy.full_name})"


class Expense(models.Model):
    """Hostel operating expense & vendor tracking for Net Operating Income."""

    class Category(models.TextChoices):
        ELECTRICITY = "ELECTRICITY", "Electricity (ECG)"
        WATER = "WATER", "Water (GWCL)"
        MAINTENANCE = "MAINTENANCE", "Repairs & Maintenance"
        CLEANING = "CLEANING", "Cleaning & Sanitation"
        STAFF = "STAFF", "Staff & Security"
        INTERNET = "INTERNET", "Internet & Wi-Fi"
        SUPPLIES = "SUPPLIES", "Hostel Supplies"
        OTHER = "OTHER", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey(
        "hostels.Hostel",
        on_delete=models.PROTECT,
        related_name="expenses",
    )
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.MAINTENANCE)
    vendor_name = models.CharField(max_length=120, blank=True, default="")
    vendor_phone = models.CharField(max_length=30, blank=True, default="")
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        default=PaymentMethod.MOMO,
    )
    reference_no = models.CharField(max_length=80, blank=True, default="")
    expense_date = models.DateField(default=timezone.localdate, db_index=True)
    maintenance_request = models.ForeignKey(
        "tenants.MaintenanceRequest",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="expenses",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_expenses",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-expense_date", "-created_at"]
        indexes = [
            models.Index(fields=["hostel", "expense_date"], name="idx_expense_hostel_date"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="ck_expense_amount_gt_0",
            ),
        ]

    def __str__(self):
        return f"{self.hostel.name} — {self.get_category_display()} (GH₵ {self.amount:,.2f})"


class OnlinePaymentAttempt(models.Model):
    """Tracks online MoMo/Card checkout sessions (Paystack) and tenant portal payment submissions."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    class Category(models.TextChoices):
        RENT = "RENT", "Rent"
        DEPOSIT = "DEPOSIT", "Security Deposit"
        DAMAGE = "DAMAGE", "Room Inspection / Damage Bill"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        "tenants.Tenancy",
        on_delete=models.PROTECT,
        related_name="online_attempts",
    )
    category = models.CharField(
        max_length=16,
        choices=Category.choices,
        default=Category.RENT,
        db_index=True,
    )
    method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        default=PaymentMethod.MOMO,
    )
    reference = models.CharField(max_length=64, unique=True)
    payer_reference = models.CharField(max_length=100, blank=True, default="")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    provider = models.CharField(max_length=24, default="PAYSTACK")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment = models.OneToOneField(
        Payment,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="online_attempt",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} ({self.status}) GH₵ {self.amount:,.2f}"
