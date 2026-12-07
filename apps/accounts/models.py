import re
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models

CAPABILITIES = [
    ("can_view_overview", "Overview (Dashboard, Rooms & Tenants)"),
    ("can_manage_finance", "Finance (Payments, Expenses, Statements & Exports)"),
    ("can_manage_comms", "Communications (Announcements, Notices & Messages)"),
    ("can_manage_tenants", "Tenant Ops (Lease Dates, Renewals, Maintenance & Inspections)"),
    ("can_manage_system", "System Admin (Hostels, Rooms, Imports, Accounts & RBAC)"),
]

ROLE_DEFAULTS = {
    "ADMIN": {
        "can_view_overview": True,
        "can_manage_finance": True,
        "can_manage_comms": True,
        "can_manage_tenants": True,
        "can_manage_system": True,
    },
    "OWNER": {
        "can_view_overview": True,
        "can_manage_finance": True,
        "can_manage_comms": True,
        "can_manage_tenants": True,
        "can_manage_system": True,
    },
    "FINANCE_OFFICER": {
        "can_view_overview": True,
        "can_manage_finance": True,
        "can_manage_comms": False,
        "can_manage_tenants": False,
        "can_manage_system": False,
    },
    "SECRETARY": {
        "can_view_overview": True,
        "can_manage_finance": False,
        "can_manage_comms": True,
        "can_manage_tenants": True,
        "can_manage_system": False,
    },
    "SUPERVISOR": {
        "can_view_overview": True,
        "can_manage_finance": False,
        "can_manage_comms": False,
        "can_manage_tenants": False,
        "can_manage_system": False,
    },
    "CARETAKER": {
        "can_view_overview": True,
        "can_manage_finance": False,
        "can_manage_comms": True,
        "can_manage_tenants": True,
        "can_manage_system": False,
    },
    "TENANT": {
        "can_view_overview": False,
        "can_manage_finance": False,
        "can_manage_comms": False,
        "can_manage_tenants": False,
        "can_manage_system": False,
    },
}


class RolePermissionConfig(models.Model):
    """Group-level RBAC defaults editable by Admin for each role."""

    role = models.CharField(max_length=24, unique=True)
    permissions = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["role"]

    def save(self, *args, **kwargs):
        from django.core.cache import cache

        super().save(*args, **kwargs)
        cache.delete(f"hf:role_perms:{self.role}")

    def delete(self, *args, **kwargs):
        from django.core.cache import cache

        role = self.role
        result = super().delete(*args, **kwargs)
        cache.delete(f"hf:role_perms:{role}")
        return result

    def __str__(self):
        return f"RBAC Group: {self.role}"


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", User.Role.ADMIN)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("full_name", "Hostel Admin")
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        FINANCE_OFFICER = "FINANCE_OFFICER", "Finance Officer"
        SECRETARY = "SECRETARY", "Secretary"
        SUPERVISOR = "SUPERVISOR", "Supervisor"
        OWNER = "OWNER", "Owner / Admin"
        CARETAKER = "CARETAKER", "Caretaker"
        TENANT = "TENANT", "Tenant"

    PRIMARY_ROLES = [
        (Role.ADMIN, "Admin"),
        (Role.FINANCE_OFFICER, "Finance Officer"),
        (Role.SECRETARY, "Secretary"),
        (Role.SUPERVISOR, "Supervisor"),
        (Role.CARETAKER, "Caretaker"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=60, unique=True, null=True, blank=True, db_index=True)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=120)
    phone_e164 = models.CharField(max_length=20, blank=True, default="")
    role = models.CharField(max_length=24, choices=Role.choices, default=Role.SUPERVISOR)
    custom_permissions = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional per-account RBAC capability overrides (true/false).",
    )
    assigned_hostels = models.ManyToManyField(
        "hostels.Hostel",
        blank=True,
        related_name="caretakers",
        help_text="Optional: restrict staff to specific hostels. Leave empty for all hostels.",
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["full_name"]

    def _generate_unique_username(self) -> str:
        base_source = (self.email or self.full_name or "user").split("@")[0].lower()
        base = re.sub(r"[^a-z0-9._-]+", "", base_source)[:48] or "staff"
        candidate = base
        counter = 1
        while User.objects.exclude(pk=self.pk).filter(username__iexact=candidate).exists():
            candidate = f"{base[:44]}{counter}"
            counter += 1
        return candidate

    def save(self, *args, **kwargs):
        if self.username:
            self.username = self.username.strip().lower()
        else:
            self.username = self._generate_unique_username()
        if self.role in (self.Role.ADMIN, self.Role.OWNER):
            self.is_staff = True
            self.is_superuser = True
        self.__dict__.pop("_assigned_hostel_ids_cache", None)
        super().save(*args, **kwargs)

    def has_perm(self, perm, obj=None):
        if self.is_active and self.is_owner:
            return True
        return super().has_perm(perm, obj=obj)

    def has_module_perms(self, app_label):
        if self.is_active and self.is_owner:
            return True
        return super().has_module_perms(app_label)

    def __str__(self):
        return f"{self.full_name} ({self.get_role_display()})"

    @property
    def is_owner(self) -> bool:
        return self.role in (self.Role.ADMIN, self.Role.OWNER) or self.is_superuser

    @property
    def is_tenant(self) -> bool:
        return self.role == self.Role.TENANT and not self.is_superuser

    def effective_permissions(self) -> dict:
        if self.is_owner:
            return {k: True for k, _ in CAPABILITIES}
        from django.core.cache import cache

        perms = dict(ROLE_DEFAULTS.get(self.role, ROLE_DEFAULTS["SUPERVISOR"]))
        cache_key = f"hf:role_perms:{self.role}"
        group_perms = cache.get(cache_key)
        if group_perms is None:
            group_cfg = RolePermissionConfig.objects.filter(role=self.role).first()
            group_perms = group_cfg.permissions if (group_cfg and isinstance(group_cfg.permissions, dict)) else {}
            cache.set(cache_key, group_perms, 120)
        for k, v in group_perms.items():
            if k in perms:
                perms[k] = bool(v)
        if isinstance(self.custom_permissions, dict):
            for k, v in self.custom_permissions.items():
                if k in perms and v is not None:
                    perms[k] = bool(v)
        return perms

    def has_capability(self, cap: str) -> bool:
        return bool(self.effective_permissions().get(cap, False))

    @property
    def can_view_overview(self) -> bool:
        return self.has_capability("can_view_overview")

    @property
    def can_manage_finance(self) -> bool:
        return self.has_capability("can_manage_finance")

    @property
    def can_manage_comms(self) -> bool:
        return self.has_capability("can_manage_comms")

    @property
    def can_manage_tenants(self) -> bool:
        return self.has_capability("can_manage_tenants")

    @property
    def can_manage_system(self) -> bool:
        return self.has_capability("can_manage_system")

    def _get_assigned_hostel_ids(self) -> list:
        cached = self.__dict__.get("_assigned_hostel_ids_cache")
        if cached is None:
            cached = list(self.assigned_hostels.values_list("pk", flat=True))
            self._assigned_hostel_ids_cache = cached
        return cached

    def accessible_hostels(self):
        """Return active Hostel queryset scoped to this user's assigned_hostels (all if owner or unassigned)."""
        from apps.hostels.models import Hostel

        qs = Hostel.objects.filter(is_active=True)
        if self.is_owner:
            return qs
        assigned_ids = self._get_assigned_hostel_ids()
        if assigned_ids:
            return qs.filter(pk__in=assigned_ids)
        return qs

    def can_access_hostel(self, hostel_id) -> bool:
        if self.is_owner or not hostel_id:
            return True
        assigned_ids = self._get_assigned_hostel_ids()
        if not assigned_ids:
            return True
        return hostel_id in assigned_ids
