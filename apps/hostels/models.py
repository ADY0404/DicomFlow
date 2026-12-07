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
    enable_public_registration = models.BooleanField(default=True)
    enable_tenant_payments = models.BooleanField(default=True)
    enable_maintenance_tickets = models.BooleanField(default=True)
    enable_messaging_portal = models.BooleanField(default=True)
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
