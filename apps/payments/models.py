import secrets
import uuid

from django.conf import settings
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


def generate_receipt_number() -> str:
    """Legacy migration default; new Payment instances use sequential per-year numbering in save()."""
    year = timezone.localdate().year
    token = secrets.token_hex(3).upper()
    return f"RCP-{year}-{token}"


class ReceiptSequence(models.Model):
    """Per-year atomic counter for gap-free sequential receipt numbers (RCP-YYYY-00001)."""

    year = models.PositiveIntegerField(primary_key=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.year}: {self.last_number}"


def next_receipt_number(year: int | None = None) -> str:
    target_year = year or timezone.localdate().year
    with transaction.atomic():
        seq, _ = ReceiptSequence.objects.select_for_update().get_or_create(
            year=target_year, defaults={"last_number": 0}
        )
        seq.last_number += 1
        seq.save(update_fields=["last_number"])
        return f"RCP-{target_year}-{seq.last_number:05d}"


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
        blank=True,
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

    def save(self, *args, **kwargs):
        if not self.receipt_number:
            year = self.payment_date.year if self.payment_date else timezone.localdate().year
            self.receipt_number = next_receipt_number(year)
        super().save(*args, **kwargs)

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
    receipt_file = models.FileField(upload_to="expenses/invoices/", blank=True, null=True)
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


class FinanceAuditLog(models.Model):
    """Immutable audit trail for every finance mutation (payments, voids, deposits, expenses, portal reviews)."""

    class Action(models.TextChoices):
        PAYMENT_RECORDED = "PAYMENT_RECORDED", "Payment Recorded"
        PAYMENT_VOIDED = "PAYMENT_VOIDED", "Payment Voided"
        DEPOSIT_COLLECTED = "DEPOSIT_COLLECTED", "Deposit Collected"
        DEPOSIT_REFUNDED = "DEPOSIT_REFUNDED", "Deposit Refunded"
        DEPOSIT_RETAINED = "DEPOSIT_RETAINED", "Deposit Retained"
        DAMAGE_PAID = "DAMAGE_PAID", "Inspection Damage Paid"
        EXPENSE_RECORDED = "EXPENSE_RECORDED", "Expense Recorded"
        EXPENSE_DELETED = "EXPENSE_DELETED", "Expense Deleted"
        PORTAL_APPROVED = "PORTAL_APPROVED", "Portal Payment Approved"
        PORTAL_REJECTED = "PORTAL_REJECTED", "Portal Payment Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    action = models.CharField(max_length=24, choices=Action.choices, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="finance_audit_entries",
    )
    hostel = models.ForeignKey(
        "hostels.Hostel",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="finance_audit_entries",
    )
    tenancy = models.ForeignKey(
        "tenants.Tenancy",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="finance_audit_entries",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    reference = models.CharField(max_length=100, blank=True, default="")
    details = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["action", "created_at"], name="idx_finaudit_action_created"),
        ]

    def __str__(self):
        return f"[{self.action}] {self.reference or self.amount or ''} ({self.created_at:%Y-%m-%d %H:%M})"


def record_finance_audit(
    action: str,
    actor,
    *,
    hostel=None,
    tenancy=None,
    amount=None,
    reference: str = "",
    details: str = "",
):
    return FinanceAuditLog.objects.create(
        action=action,
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        hostel=hostel or (tenancy.room.hostel if tenancy and getattr(tenancy, "room_id", None) else None),
        tenancy=tenancy,
        amount=amount,
        reference=(reference or "")[:100],
        details=details or "",
    )


class ApprovalRequest(models.Model):
    """Maker-checker approval queue for high-risk finance actions (voids, refunds, high-value expenses)."""

    class RequestType(models.TextChoices):
        VOID_PAYMENT = "VOID_PAYMENT", "Void Payment"
        DEPOSIT_REFUND = "DEPOSIT_REFUND", "Deposit Refund / Release"
        HIGH_EXPENSE = "HIGH_EXPENSE", "High-Value Expense"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Second Approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_type = models.CharField(max_length=24, choices=RequestType.choices, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    hostel = models.ForeignKey("hostels.Hostel", null=True, blank=True, on_delete=models.SET_NULL)
    tenancy = models.ForeignKey("tenants.Tenancy", null=True, blank=True, on_delete=models.SET_NULL)
    payment = models.ForeignKey(Payment, null=True, blank=True, on_delete=models.SET_NULL)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_approvals",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_approvals",
    )
    review_notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.status}] {self.get_request_type_display()} GH₵ {self.amount:,.2f}"


class DailyCashUp(models.Model):
    """End-of-day cash & MoMo reconciliation submitted by staff/caretaker against system totals."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.PROTECT, related_name="cashups")
    cashup_date = models.DateField(default=timezone.localdate, db_index=True)
    expected_cash = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    counted_cash = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    expected_momo = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    counted_momo = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    handover_to = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_cashups",
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_cashups",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-cashup_date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["hostel", "cashup_date"],
                name="uq_cashup_hostel_date",
            ),
        ]

    @property
    def cash_variance(self):
        return self.counted_cash - self.expected_cash

    @property
    def momo_variance(self):
        return self.counted_momo - self.expected_momo

    @property
    def total_variance(self):
        return self.cash_variance + self.momo_variance

    def __str__(self):
        return f"Cash-Up {self.hostel.name} ({self.cashup_date})"


class UtilityBill(models.Model):
    """Electricity (ECG) & Water (GWCL) utility billing and meter tracking per hostel or room."""

    class UtilityType(models.TextChoices):
        ELECTRICITY = "ELECTRICITY", "Electricity (ECG)"
        WATER = "WATER", "Water (GWCL)"
        OTHER = "OTHER", "Other Utility"

    class Status(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PAID = "PAID", "Paid"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.PROTECT, related_name="utility_bills")
    room = models.ForeignKey("hostels.Room", null=True, blank=True, on_delete=models.SET_NULL, related_name="utility_bills")
    utility_type = models.CharField(max_length=16, choices=UtilityType.choices, default=UtilityType.ELECTRICITY)
    billing_period = models.CharField(max_length=40, help_text="e.g., Dec 2026")
    previous_reading = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    current_reading = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UNPAID, db_index=True)
    notes = models.TextField(blank=True, default="")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="recorded_utilities")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def units_used(self):
        if self.previous_reading is not None and self.current_reading is not None:
            return max(0, self.current_reading - self.previous_reading)
        return None

    def __str__(self):
        scope = f"{self.hostel.name} Rm {self.room.room_number}" if self.room_id else self.hostel.name
        return f"{self.get_utility_type_display()} ({self.billing_period}) - {scope}"


class PaymentPlanInstallment(models.Model):
    """Structured rent payment plan instalments with individual due dates."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PARTIAL = "PARTIAL", "Partial"
        PAID = "PAID", "Paid"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey("tenants.Tenancy", on_delete=models.CASCADE, related_name="installments")
    label = models.CharField(max_length=80, default="Instalment")
    due_date = models.DateField(db_index=True)
    amount_due = models.DecimalField(max_digits=10, decimal_places=2)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "created_at"]

    @property
    def balance(self):
        return max(0, self.amount_due - self.amount_paid)

    def __str__(self):
        return f"{self.tenancy.full_name} - {self.label} (Due {self.due_date})"


class LateFeeCharge(models.Model):
    """Audit record of an automated or manual late fee applied to an overdue tenancy."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey("tenants.Tenancy", on_delete=models.CASCADE, related_name="late_fees")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=200, blank=True, default="")
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="applied_late_fees"
    )
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-applied_at"]

    def __str__(self):
        return f"Late Fee GH₵ {self.amount:,.2f} - {self.tenancy.full_name}"
