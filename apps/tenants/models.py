import re
import uuid
from decimal import Decimal
from urllib.parse import quote

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import DecimalField, ExpressionWrapper, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone


def normalize_name(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).lower()


def normalize_ghana_phone(raw: str) -> str:
    """Normalize Ghana numbers like '024 123 4567' or '+233241234567' to '+233241234567'."""
    digits = re.sub(r"[^\d+]", "", (raw or "").strip())
    if digits.startswith("+233") and len(digits) == 13:
        return digits
    if digits.startswith("233") and len(digits) == 12:
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 10:
        return f"+233{digits[1:]}"
    if digits.startswith("+") and 10 <= len(digits) <= 16:
        return digits
    raise ValidationError("Enter a valid Ghana phone number (e.g., 0241234567 or +233241234567).")


GHANA_MOMO_PREFIXES = {
    "MTN": ("24", "25", "53", "54", "55", "59"),
    "Telecel": ("20", "50"),
    "AT": ("26", "27", "56", "57"),
}


def detect_ghana_momo_network(phone_e164: str) -> str:
    """Return Ghana Mobile Money network ('MTN', 'Telecel', 'AT', or 'Other') for a +233 number."""
    digits = re.sub(r"[^\d]", "", phone_e164 or "")
    if digits.startswith("233") and len(digits) == 12:
        prefix = digits[3:5]
        for network, prefixes in GHANA_MOMO_PREFIXES.items():
            if prefix in prefixes:
                return network
    return "Other"


class TenancyQuerySet(models.QuerySet):
    def active(self):
        return self.filter(status=Tenancy.Status.ACTIVE)

    def with_financials(self):
        from apps.payments.models import DepositTransaction, Payment

        dec_field = DecimalField(max_digits=10, decimal_places=2)
        zero = Value(Decimal("0.00"), output_field=dec_field)

        rent_paid_sq = (
            Payment.objects.filter(tenancy_id=OuterRef("pk"), is_voided=False)
            .values("tenancy_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        dep_collected_sq = (
            DepositTransaction.objects.filter(tenancy_id=OuterRef("pk"), tx_type="COLLECTED")
            .values("tenancy_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        dep_settled_sq = (
            DepositTransaction.objects.filter(
                tenancy_id=OuterRef("pk"),
                tx_type__in=["REFUNDED", "RETAINED"],
            )
            .values("tenancy_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        dmg_billed_sq = (
            RoomInspection.objects.filter(tenancy_id=OuterRef("pk"), is_voided=False)
            .values("tenancy_id")
            .annotate(total=Sum("damage_charge"))
            .values("total")[:1]
        )
        dmg_paid_sq = (
            RoomInspection.objects.filter(tenancy_id=OuterRef("pk"), is_voided=False)
            .values("tenancy_id")
            .annotate(total=Sum("damage_paid"))
            .values("total")[:1]
        )

        amount_paid_expr = Coalesce(Subquery(rent_paid_sq, output_field=dec_field), zero, output_field=dec_field)
        dep_col_expr = Coalesce(Subquery(dep_collected_sq, output_field=dec_field), zero, output_field=dec_field)
        dep_set_expr = Coalesce(Subquery(dep_settled_sq, output_field=dec_field), zero, output_field=dec_field)
        dmg_bill_expr = Coalesce(Subquery(dmg_billed_sq, output_field=dec_field), zero, output_field=dec_field)
        dmg_paid_expr = Coalesce(Subquery(dmg_paid_sq, output_field=dec_field), zero, output_field=dec_field)

        return self.annotate(
            amount_paid=amount_paid_expr,
            balance=ExpressionWrapper(F("amount_due") - amount_paid_expr, output_field=dec_field),
            deposit_collected=dep_col_expr,
            deposit_balance=ExpressionWrapper(F("deposit_due") - dep_col_expr, output_field=dec_field),
            deposit_held=ExpressionWrapper(dep_col_expr - dep_set_expr, output_field=dec_field),
            damage_billed=dmg_bill_expr,
            damage_paid_total=dmg_paid_expr,
            damage_balance_total=ExpressionWrapper(dmg_bill_expr - dmg_paid_expr, output_field=dec_field),
        )


class Tenancy(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        ARCHIVED = "ARCHIVED", "Archived"

    class IDType(models.TextChoices):
        GHANA_CARD = "GHANA_CARD", "Ghana Card"
        STUDENT_ID = "STUDENT_ID", "Student ID"
        PASSPORT = "PASSPORT", "Passport"
        VOTER_ID = "VOTER_ID", "Voter ID"
        OTHER = "OTHER", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tenancies",
    )
    room = models.ForeignKey("hostels.Room", on_delete=models.PROTECT, related_name="tenancies")
    full_name = models.CharField(max_length=150)
    normalized_name = models.CharField(max_length=150, db_index=True, editable=False)
    profile_picture = models.ImageField(upload_to="tenants/photos/", blank=True, null=True)
    phone_e164 = models.CharField(max_length=20, db_index=True)
    email = models.EmailField(blank=True, default="")
    guardian_contact = models.CharField(max_length=150)
    id_type = models.CharField(max_length=30, choices=IDType.choices, default=IDType.GHANA_CARD)
    id_number = models.CharField(max_length=60)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True, db_index=True)
    amount_due = models.DecimalField(max_digits=10, decimal_places=2)
    deposit_due = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    is_custom_rent = models.BooleanField(default=False)
    is_confirmed = models.BooleanField(default=True, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    gender = models.CharField(
        max_length=16,
        choices=[("UNSPECIFIED", "Unspecified"), ("MALE", "Male"), ("FEMALE", "Female")],
        default="UNSPECIFIED",
    )
    roommate_preference = models.CharField(max_length=120, blank=True, default="")
    bed_label = models.CharField(max_length=16, blank=True, default="")
    academic_year = models.CharField(max_length=20, blank=True, default="2025/2026", db_index=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="checked_in_tenancies",
    )
    consent_accepted = models.BooleanField(default=False)
    consent_accepted_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenancyQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "end_date"], name="idx_tenancy_status_end"),
            models.Index(fields=["room", "status"], name="idx_tenancy_room_status"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="ck_tenancy_end_gte_start",
            ),
            models.CheckConstraint(
                condition=Q(amount_due__gte=0),
                name="ck_tenancy_amount_due_gte_0",
            ),
            models.UniqueConstraint(
                fields=["room", "normalized_name"],
                condition=Q(status="ACTIVE"),
                name="uq_active_tenant_per_room",
            ),
        ]

    def clean(self):
        super().clean()
        if self.phone_e164:
            self.phone_e164 = normalize_ghana_phone(self.phone_e164)
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})

    def save(self, *args, **kwargs):
        self.full_name = re.sub(r"\s+", " ", (self.full_name or "").strip())
        self.normalized_name = normalize_name(self.full_name)
        if self.amount_due is None and self.room_id:
            self.amount_due = self.room.rent_per_person
        if self._state.adding and self.deposit_due == Decimal("0.00") and self.room_id:
            hostel = self.room.hostel
            if hostel.enable_deposits and hostel.default_deposit > 0:
                self.deposit_due = hostel.default_deposit
        super().save(*args, **kwargs)

    @property
    def days_left(self) -> int | None:
        if not self.end_date:
            return None
        return (self.end_date - timezone.localdate()).days

    @property
    def initials(self) -> str:
        parts = [p[0].upper() for p in (self.full_name or "").split() if p]
        return "".join(parts[:2]) or "T"

    def get_payment_status(self, amount_paid: Decimal) -> str:
        if amount_paid >= self.amount_due:
            return "Completed"
        if amount_paid == 0:
            return "Not Paid"
        return "Partial"

    def whatsapp_reminder_url(self, balance: Decimal) -> str:
        wa_digits = self.phone_e164.lstrip("+")
        msg = (
            f"Hello {self.full_name}, this is a friendly reminder regarding your hostel rent "
            f"for {self.room.hostel.name} (Room {self.room.room_number}). "
            f"Your outstanding balance is GH₵ {balance:,.2f}. Thank you."
        )
        return f"https://wa.me/{wa_digits}?text={quote(msg)}"

    @property
    def masked_id_number(self) -> str:
        raw = (self.id_number or "").strip()
        if len(raw) <= 4 or raw == "REDACTED":
            return raw
        return f"{raw[:4]}{'*' * max(3, len(raw) - 6)}{raw[-2:]}"

    def __str__(self):
        return f"{self.full_name} — {self.room}"


class MaintenanceRequest(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        RESOLVED = "RESOLVED", "Resolved"

    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        URGENT = "URGENT", "Urgent"

    SLA_HOURS = {
        "URGENT": 6,
        "HIGH": 24,
        "MEDIUM": 48,
        "LOW": 96,
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="maintenance_requests",
    )
    title = models.CharField(max_length=150)
    description = models.TextField()
    priority = models.CharField(max_length=12, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    photo = models.ImageField(upload_to="maintenance/photos/", blank=True, null=True)
    sla_due_at = models.DateTimeField(null=True, blank=True, db_index=True)
    assigned_technician = models.CharField(max_length=120, blank=True, default="")
    technician_phone = models.CharField(max_length=30, blank=True, default="")
    repair_cost = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    resolution_notes = models.TextField(blank=True, default="")
    tenant_confirmed_at = models.DateTimeField(null=True, blank=True)
    tenant_feedback = models.CharField(max_length=255, blank=True, default="")
    resolved_photo = models.ImageField(upload_to="maintenance/after/", blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "priority"], name="idx_maint_status_prio"),
        ]

    def save(self, *args, **kwargs):
        if not self.sla_due_at:
            from datetime import timedelta
            hours = self.SLA_HOURS.get(self.priority, 48)
            base_time = self.created_at or timezone.now()
            self.sla_due_at = base_time + timedelta(hours=hours)
        super().save(*args, **kwargs)

    @property
    def is_sla_breached(self) -> bool:
        if self.status == self.Status.RESOLVED or not self.sla_due_at:
            return False
        return timezone.now() > self.sla_due_at

    def __str__(self):
        return f"{self.title} ({self.tenancy.room})"


class LeaseAgreement(models.Model):
    """Digital tenancy agreement with tenant e-signature capture."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting Signature"
        SIGNED = "SIGNED", "Signed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.OneToOneField(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="lease_agreement",
    )
    terms_text = models.TextField()
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    signer_name = models.CharField(max_length=150, blank=True, default="")
    signature_data = models.TextField(blank=True, default="")
    signed_at = models.DateTimeField(null=True, blank=True)
    signed_ip = models.GenericIPAddressField(null=True, blank=True)
    signed_user_agent = models.CharField(max_length=255, blank=True, default="")
    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_leases",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Lease Agreement ({self.tenancy.full_name} - {self.get_status_display()})"


class RoomInventoryItem(models.Model):
    """Photo-backed Move-In / Move-Out room inventory checklist item."""

    class Condition(models.TextChoices):
        GOOD = "GOOD", "Good"
        FAIR = "FAIR", "Fair / Wear"
        DAMAGED = "DAMAGED", "Damaged"
        MISSING = "MISSING", "Missing"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="inventory_items",
    )
    item_name = models.CharField(max_length=80)
    quantity = models.PositiveSmallIntegerField(default=1)
    checkin_condition = models.CharField(
        max_length=16,
        choices=Condition.choices,
        default=Condition.GOOD,
    )
    checkin_photo = models.ImageField(upload_to="inventory/checkin/", blank=True, null=True)
    checkin_notes = models.CharField(max_length=255, blank=True, default="")
    checkout_condition = models.CharField(
        max_length=16,
        choices=Condition.choices,
        blank=True,
        default="",
    )
    checkout_photo = models.ImageField(upload_to="inventory/checkout/", blank=True, null=True)
    checkout_notes = models.CharField(max_length=255, blank=True, default="")
    recorded_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inventory_items_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["item_name", "created_at"]

    def __str__(self):
        return f"{self.item_name} x{self.quantity} ({self.tenancy.full_name})"


class RoomInspection(models.Model):
    """Check-In / Check-Out room condition checklist and key log tied to deposit settlement."""

    class InspectionType(models.TextChoices):
        CHECK_IN = "CHECK_IN", "Check-In"
        CHECK_OUT = "CHECK_OUT", "Check-Out"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="inspections",
    )
    inspection_type = models.CharField(
        max_length=16,
        choices=InspectionType.choices,
        default=InspectionType.CHECK_IN,
    )
    keys_count = models.PositiveSmallIntegerField(default=1)
    fan_ok = models.BooleanField(default=True)
    lights_ok = models.BooleanField(default=True)
    lock_ok = models.BooleanField(default=True)
    mattress_ok = models.BooleanField(default=True)
    walls_ok = models.BooleanField(default=True)
    damage_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    damage_paid = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    notes = models.TextField(blank=True, default="")
    inspected_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="room_inspections",
    )
    inspected_at = models.DateTimeField(auto_now_add=True)
    is_voided = models.BooleanField(default=False, db_index=True)
    void_reason = models.CharField(max_length=255, blank=True, default="")
    voided_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="voided_inspections",
    )
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-inspected_at"]

    @property
    def damage_balance(self) -> Decimal:
        if self.is_voided:
            return Decimal("0.00")
        return max(Decimal("0.00"), self.damage_charge - self.damage_paid)

    def __str__(self):
        return f"{self.get_inspection_type_display()} ({self.tenancy.full_name})"


class RenewalDecision(models.Model):
    """Resident end-of-lease decision: Stay (with optional room change) or Move Out."""

    class Decision(models.TextChoices):
        STAY = "STAY", "Staying / Renewing"
        LEAVE = "LEAVE", "Not Staying / Moving Out"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Review"
        PROCESSED = "PROCESSED", "Processed"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.OneToOneField(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="renewal_decision",
    )
    decision = models.CharField(max_length=12, choices=Decision.choices)
    preferred_room = models.ForeignKey(
        "hostels.Room",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="renewal_requests",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    notes = models.TextField(blank=True, default="")
    submitted_at = models.DateTimeField(auto_now=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.tenancy.full_name}: {self.get_decision_display()} ({self.status})"


class SecretaryTask(models.Model):
    """Communication/reminder follow-up reassigned by Finance Officer to the Secretary."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        DONE = "DONE", "Done"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(
        Tenancy,
        on_delete=models.CASCADE,
        related_name="secretary_tasks",
    )
    requested_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="reassigned_secretary_tasks",
    )
    note = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True)
    completed_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="completed_secretary_tasks",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "-created_at"]

    def __str__(self):
        return f"Follow-up: {self.tenancy.full_name} ({self.get_status_display()})"


class WaitlistEntry(models.Model):
    """Waitlist & optional hold-fee reservation for full hostels or rooms."""

    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting"
        OFFERED = "OFFERED", "Room Offered"
        CONVERTED = "CONVERTED", "Converted to Tenancy"
        CANCELLED = "CANCELLED", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.CASCADE, related_name="waitlist_entries")
    preferred_room = models.ForeignKey(
        "hostels.Room", null=True, blank=True, on_delete=models.SET_NULL, related_name="waitlist_entries"
    )
    full_name = models.CharField(max_length=150)
    phone_e164 = models.CharField(max_length=20)
    email = models.EmailField(blank=True, default="")
    gender = models.CharField(
        max_length=16,
        choices=[("UNSPECIFIED", "Unspecified"), ("MALE", "Male"), ("FEMALE", "Female")],
        default="UNSPECIFIED",
    )
    hold_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.WAITING, db_index=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "created_at"]

    def __str__(self):
        return f"Waitlist: {self.full_name} ({self.hostel.name})"


class RecurringMaintenanceJob(models.Model):
    """Scheduled recurring facility jobs such as water tank cleaning, fumigation, and generator servicing."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.CASCADE, related_name="recurring_jobs")
    title = models.CharField(max_length=140)
    interval_days = models.PositiveIntegerField(default=90)
    next_due_date = models.DateField(db_index=True)
    last_completed_at = models.DateTimeField(null=True, blank=True)
    estimated_cost = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    vendor_name = models.CharField(max_length=120, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["next_due_date", "title"]

    def __str__(self):
        return f"{self.title} ({self.hostel.name}) - Due {self.next_due_date}"


class IssuedAsset(models.Model):
    """Keys, padlocks, Wi-Fi vouchers, and room assets issued to residents."""

    class AssetType(models.TextChoices):
        ROOM_KEY = "ROOM_KEY", "Room Key"
        PADLOCK = "PADLOCK", "Padlock"
        WIFI_VOUCHER = "WIFI_VOUCHER", "Wi-Fi Voucher"
        ACCESS_CARD = "ACCESS_CARD", "Gate / Access Card"
        FURNITURE = "FURNITURE", "Furniture / Mattress"
        OTHER = "OTHER", "Other Asset"

    class ReturnCondition(models.TextChoices):
        GOOD = "GOOD", "Returned Good"
        DAMAGED = "DAMAGED", "Returned Damaged"
        LOST = "LOST", "Lost / Unreturned"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="issued_assets")
    asset_type = models.CharField(max_length=20, choices=AssetType.choices, default=AssetType.ROOM_KEY)
    label = models.CharField(max_length=120, help_text="e.g., Key #G04-A, Padlock #12, Wi-Fi Code")
    quantity = models.PositiveSmallIntegerField(default=1)
    issued_at = models.DateTimeField(default=timezone.now)
    issued_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="assets_issued"
    )
    returned_at = models.DateTimeField(null=True, blank=True, db_index=True)
    returned_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="assets_returned"
    )
    return_condition = models.CharField(max_length=16, choices=ReturnCondition.choices, blank=True, default="")
    notes = models.CharField(max_length=240, blank=True, default="")

    class Meta:
        ordering = ["returned_at", "-issued_at"]

    @property
    def is_returned(self) -> bool:
        return self.returned_at is not None

    def __str__(self):
        return f"{self.get_asset_type_display()} ({self.label}) - {self.tenancy.full_name}"


class RoomSwapRequest(models.Model):
    """Resident-initiated room-swap request requiring management approval."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Review"
        APPROVED = "APPROVED", "Approved & Swapped"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="swap_requests")
    from_room = models.ForeignKey("hostels.Room", on_delete=models.PROTECT, related_name="swap_requests_from")
    target_room = models.ForeignKey("hostels.Room", on_delete=models.PROTECT, related_name="swap_requests_to")
    reason = models.TextField(blank=True, default="")
    rent_difference = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    reviewed_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_swaps"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=240, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Swap {self.tenancy.full_name}: {self.from_room.room_number} -> {self.target_room.room_number}"


class BackupSnapshot(models.Model):
    """Audit record of generated/emailed full-system backup export snapshots."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="backup_snapshots"
    )
    trigger = models.CharField(max_length=32, default="MANUAL")
    emailed_to = models.CharField(max_length=255, blank=True, default="")
    summary = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Backup {self.created_at:%Y-%m-%d %H:%M} ({self.trigger})"


class VisitorLog(models.Model):
    """Gate security check-in / check-out log for resident visitors."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.CASCADE, related_name="visitor_logs")
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="visitor_logs")
    visitor_name = models.CharField(max_length=140)
    visitor_phone = models.CharField(max_length=30, blank=True, default="")
    id_number = models.CharField(max_length=60, blank=True, default="")
    purpose = models.CharField(max_length=180, blank=True, default="")
    checked_in_at = models.DateTimeField(default=timezone.now, db_index=True)
    checked_out_at = models.DateTimeField(null=True, blank=True, db_index=True)
    logged_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="logged_visitors"
    )

    class Meta:
        ordering = ["checked_out_at", "-checked_in_at"]

    @property
    def is_inside(self) -> bool:
        return self.checked_out_at is None

    def __str__(self):
        return f"{self.visitor_name} visiting {self.tenancy.full_name}"


class ParcelDelivery(models.Model):
    """Front-desk package & courier delivery log with pickup confirmation."""

    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting for Pickup"
        PICKED_UP = "PICKED_UP", "Picked Up"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.CASCADE, related_name="parcels")
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="parcels")
    courier_name = models.CharField(max_length=120, blank=True, default="")
    tracking_ref = models.CharField(max_length=80, blank=True, default="")
    description = models.CharField(max_length=200)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.WAITING, db_index=True)
    received_at = models.DateTimeField(default=timezone.now)
    received_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="received_parcels"
    )
    picked_up_at = models.DateTimeField(null=True, blank=True)
    picked_up_by_name = models.CharField(max_length=140, blank=True, default="")

    class Meta:
        ordering = ["status", "-received_at"]

    def __str__(self):
        return f"Parcel for {self.tenancy.full_name}: {self.description}"


class IncidentLog(models.Model):
    """Disciplinary, curfew, noise, or property-conduct incident log per resident."""

    class Category(models.TextChoices):
        CURFEW = "CURFEW", "Curfew Breach"
        NOISE = "NOISE", "Noise Complaint"
        DAMAGE = "DAMAGE", "Property Damage"
        CONDUCT = "CONDUCT", "Conduct / Rules"
        OTHER = "OTHER", "Other"

    class Severity(models.TextChoices):
        LOW = "LOW", "Low (Note)"
        MEDIUM = "MEDIUM", "Medium (Warning)"
        HIGH = "HIGH", "High (Final Warning)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="incidents")
    category = models.CharField(max_length=16, choices=Category.choices, default=Category.CONDUCT)
    severity = models.CharField(max_length=12, choices=Severity.choices, default=Severity.LOW)
    summary = models.TextField()
    action_taken = models.CharField(max_length=240, blank=True, default="")
    blocks_renewal = models.BooleanField(default=False)
    reported_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="reported_incidents"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} ({self.severity}) - {self.tenancy.full_name}"


class ResidentPoll(models.Model):
    """Quick 1-click pulse satisfaction poll shown inside the Tenant Portal."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", null=True, blank=True, on_delete=models.CASCADE, related_name="polls")
    question = models.CharField(max_length=220)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.question


class PollResponse(models.Model):
    """1-to-5 star satisfaction rating submitted by a resident for a ResidentPoll."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    poll = models.ForeignKey(ResidentPoll, on_delete=models.CASCADE, related_name="responses")
    tenancy = models.ForeignKey(Tenancy, on_delete=models.CASCADE, related_name="poll_responses")
    rating = models.PositiveSmallIntegerField(default=5)
    comment = models.CharField(max_length=240, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["poll", "tenancy"], name="uq_poll_response_tenancy"),
        ]

    def __str__(self):
        return f"{self.tenancy.full_name}: {self.rating}/5"


class BedReservation(models.Model):
    """Online prospective-student bed hold reservation with expiry & hold fee."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Hold Fee"
        PAID = "PAID", "Held (Deposit Paid)"
        CONVERTED = "CONVERTED", "Converted to Tenancy"
        EXPIRED = "EXPIRED", "Expired / Released"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey("hostels.Hostel", on_delete=models.CASCADE, related_name="bed_reservations")
    room = models.ForeignKey("hostels.Room", on_delete=models.CASCADE, related_name="bed_reservations")
    bed_label = models.CharField(max_length=16, blank=True, default="")
    full_name = models.CharField(max_length=150)
    phone_e164 = models.CharField(max_length=20)
    email = models.EmailField(blank=True, default="")
    hold_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("100.00"))
    reference = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Hold {self.reference}: {self.full_name} ({self.room})"
