import secrets
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count, F, Q
from django.utils.text import slugify


def generate_registration_token() -> str:
    return secrets.token_urlsafe(12)


class Hostel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    has_multiple_floors = models.BooleanField(
        default=False,
        help_text="Enable if this hostel has Ground and First floors.",
    )
    enable_deposits = models.BooleanField(
        default=True,
        help_text="Track refundable security deposits / caution fees separately from rent.",
    )
    default_deposit = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Default refundable security deposit (GH₵) billed to new tenants.",
    )
    late_fee_grace_days = models.PositiveSmallIntegerField(default=14)
    late_fee_type = models.CharField(
        max_length=12,
        choices=[("NONE", "Disabled"), ("FLAT", "Flat Amount"), ("PERCENT", "Percentage")],
        default="NONE",
    )
    late_fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    landlord_name = models.CharField(max_length=140, blank=True, default="")
    landlord_email = models.EmailField(blank=True, default="")
    management_commission_pct = models.DecimalField(max_digits=5, decimal_places=2, default=10)
    registration_token = models.CharField(
        max_length=32,
        unique=True,
        default=generate_registration_token,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class RoomQuerySet(models.QuerySet):
    def with_occupancy(self):
        confirmed_active = Q(tenancies__status="ACTIVE", tenancies__is_confirmed=True)
        return self.annotate(
            active_occupants=Count(
                "tenancies",
                filter=confirmed_active,
                distinct=True,
            ),
            vacancies=F("capacity") - Count(
                "tenancies",
                filter=confirmed_active,
                distinct=True,
            ),
        )


class Room(models.Model):
    class Floor(models.TextChoices):
        GROUND = "GROUND", "Ground Floor"
        FIRST = "FIRST", "First Floor"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey(Hostel, on_delete=models.PROTECT, related_name="rooms")
    floor = models.CharField(
        max_length=16,
        choices=Floor.choices,
        null=True,
        blank=True,
    )
    room_number = models.CharField(max_length=20)
    capacity = models.PositiveSmallIntegerField(default=1)
    rent_per_person = models.DecimalField(max_digits=10, decimal_places=2)
    is_active = models.BooleanField(default=True)

    objects = RoomQuerySet.as_manager()

    class Meta:
        ordering = ["hostel__name", "floor", "room_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["hostel", "room_number"],
                name="uq_room_hostel_number",
            ),
            models.CheckConstraint(
                condition=Q(capacity__gte=1),
                name="ck_room_capacity_gte_1",
            ),
            models.CheckConstraint(
                condition=Q(rent_per_person__gte=0),
                name="ck_room_rent_gte_0",
            ),
        ]

    def clean(self):
        super().clean()
        if self.hostel_id:
            if self.hostel.has_multiple_floors and not self.floor:
                raise ValidationError({"floor": "Floor is required for multi-floor hostels."})
            if not self.hostel.has_multiple_floors and self.floor:
                raise ValidationError({"floor": "Floor must be empty for single-level hostels."})

    def __str__(self):
        if self.floor:
            return f"{self.hostel.name} · {self.get_floor_display()} · Room {self.room_number}"
        return f"{self.hostel.name} · Room {self.room_number}"


class Announcement(models.Model):
    """Notice board entry scoped to all hostels or a specific hostel."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostel = models.ForeignKey(
        Hostel,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="announcements",
        help_text="Leave empty to publish to all hostels.",
    )
    title = models.CharField(max_length=160)
    body = models.TextField()
    event_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Date and time the announced event will take place.",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="announcements",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        scope = self.hostel.name if self.hostel_id else "All Hostels"
        return f"{self.title} ({scope})"


class SiteConfiguration(models.Model):
    """Singleton no-code system customization managed directly from Database Admin (/admin/)."""

    site_name = models.CharField(max_length=80, default="HostelFlow")
    tagline = models.CharField(max_length=160, default="Hostel Rooms & Resident Portal")
    currency_symbol = models.CharField(max_length=10, default="GH₵")
    support_email = models.EmailField(blank=True, default="")
    support_phone = models.CharField(max_length=30, blank=True, default="")
    hero_badge = models.CharField(max_length=120, default="Accommodation Management")
    hero_title = models.CharField(
        max_length=200,
        default="Room registration, rent tracking, and resident maintenance in one place.",
    )
    hero_subtitle = models.TextField(
        default=(
            "Check available rooms and per-person rates, register your room online, "
            "verify your rent balance and receipts, or log a repair request with hostel management."
        )
    )
    footer_text = models.CharField(max_length=180, default="HostelFlow Hostel Management System")
    maintenance_banner = models.CharField(
        max_length=240,
        blank=True,
        default="",
        help_text="Optional system-wide announcement banner displayed across all pages.",
    )
    default_lease_clauses = models.TextField(
        blank=True,
        default="",
        help_text="Optional custom clauses automatically appended to new Digital Lease Agreements.",
    )
    current_academic_year = models.CharField(
        max_length=20,
        default="2025/2026",
        help_text="Active academic year / semester label used for rollovers and portfolio comparison.",
    )
    enable_public_registration = models.BooleanField(default=True)
    enable_tenant_payments = models.BooleanField(default=True)
    enable_maintenance_tickets = models.BooleanField(default=True)
    enable_messaging_portal = models.BooleanField(default=True)
    # Modular Feature Toggles (can be switched OFF anytime in Admin or Hostel Settings)
    enable_payment_links = models.BooleanField(
        default=True,
        verbose_name="Payment Links & Paystack Auto-Reconcile",
        help_text="One-tap pre-filled Paystack/MoMo debtor payment links with webhook auto-reconciliation.",
    )
    enable_sms_reminders = models.BooleanField(
        default=True,
        verbose_name="Automated SMS Reminders (Hubtel / Arkesel / mNotify)",
        help_text="Send SMS overdue reminders, move-in confirmations, and payment alerts.",
    )
    enable_deposit_settlement = models.BooleanField(
        default=True,
        verbose_name="Move-Out Deposit Settlement & Clearance",
        help_text="One-click deposit settlement netting damages and unpaid rent into a printable clearance certificate.",
    )
    enable_floor_plan = models.BooleanField(
        default=True,
        verbose_name="Interactive Bed-Slot Floor Plan",
        help_text="Visual bed-by-bed room occupancy map with gender matching and instant bed/room transfers.",
    )
    enable_checkin_qr = models.BooleanField(
        default=True,
        verbose_name="Digital Check-In QR Pass",
        help_text="Resident QR pass on the Tenant Portal for caretaker check-in and payment clearance verification.",
    )
    enable_asset_tracking = models.BooleanField(
        default=True,
        verbose_name="Bulk Key & Asset Tracking",
        help_text="Track room keys, padlocks, Wi-Fi vouchers, and issued room assets until move-out return.",
    )
    enable_pdf_attachments = models.BooleanField(
        default=True,
        verbose_name="Automated Receipt & Lease PDF Attachments",
        help_text="Attach formatted PDF receipts and leases directly to outgoing confirmation emails.",
    )
    enable_room_swaps = models.BooleanField(
        default=True,
        verbose_name="Tenant Room-Swap Requests",
        help_text="Allow confirmed residents to request room swaps with management approval and rent adjustment.",
    )
    enable_rollover_wizard = models.BooleanField(
        default=True,
        verbose_name="Academic Year Archiving & Rollover Wizard",
        help_text="Archive graduated cohorts and roll over approved renewals into the next academic year.",
    )
    enable_automated_backups = models.BooleanField(
        default=True,
        verbose_name="Scheduled Backups & Export Snapshots",
        help_text="Generate and email full ZIP ledger & resident backup snapshots on demand or via cron.",
    )
    enable_portfolio_comparison = models.BooleanField(
        default=True,
        verbose_name="Multi-Branch Portfolio Comparison",
        help_text="Compare occupancy, collection speed, maintenance cost per bed, and net yield across branches.",
    )
    enable_visitor_log = models.BooleanField(
        default=True,
        verbose_name="Gate Visitor Check-In / Check-Out Log",
        help_text="Log resident visitors at the gate with live Currently Inside tracking.",
    )
    enable_parcel_desk = models.BooleanField(
        default=True,
        verbose_name="Parcel & Delivery Desk",
        help_text="Log packages received at the gate, notify residents, and confirm pickup.",
    )
    enable_incident_log = models.BooleanField(
        default=True,
        verbose_name="Incident & Rule-Violation Log",
        help_text="Track curfew breaches, warnings, and conduct incidents linked to renewal eligibility.",
    )
    enable_late_fees = models.BooleanField(
        default=True,
        verbose_name="Automated Late-Fee Rules & Grace Periods",
        help_text="Configure per-hostel grace periods and apply flat or percentage late fees with audit trail.",
    )
    enable_statement_reconcile = models.BooleanField(
        default=True,
        verbose_name="MoMo / Bank CSV Auto-Reconciliation",
        help_text="Upload raw MoMo or bank CSV statements and auto-match incoming transfers to debtors.",
    )
    enable_expense_invoices = models.BooleanField(
        default=True,
        verbose_name="Expense Invoice Uploads & Vendor Statements",
        help_text="Attach receipt photos/PDFs to expenses and view vendor spend summaries.",
    )
    enable_maintenance_proof = models.BooleanField(
        default=True,
        verbose_name="Maintenance Before/After Photo Proof & SLA",
        help_text="Attach repair completion photos and track average ticket resolution SLA per hostel.",
    )
    enable_resident_polls = models.BooleanField(
        default=True,
        verbose_name="Resident Pulse Polls & Satisfaction Ratings",
        help_text="Run quick in-portal satisfaction polls and track hostel health scores.",
    )
    enable_bed_reservations = models.BooleanField(
        default=True,
        verbose_name="Online Bed Reservation with Hold Deposit",
        help_text="Allow prospective students to hold an open bed online for 48 hours with a hold deposit.",
    )
    enable_landlord_payouts = models.BooleanField(
        default=True,
        verbose_name="Landlord / Property-Owner Payout Statements",
        help_text="Auto-calculate management commission and generate monthly landlord payout statements.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "System Customization"
        verbose_name_plural = "System Customization"

    def save(self, *args, **kwargs):
        from django.core.cache import cache

        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete("hf:site_config:v1")

    @classmethod
    def get_solo(cls):
        from django.core.cache import cache

        cfg = cache.get("hf:site_config:v1")
        if cfg is not None:
            return cfg
        try:
            cfg, _ = cls.objects.get_or_create(pk=1)
        except Exception:
            cfg = cls()
        cache.set("hf:site_config:v1", cfg, 60)
        return cfg

    def __str__(self):
        return f"{self.site_name} System Customization"
