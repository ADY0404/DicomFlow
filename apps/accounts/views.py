import json
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

User = get_user_model()

from apps.hostels.models import Hostel, Room
from apps.payments.models import DepositTransaction, Expense
from apps.tenants.models import MaintenanceRequest, Tenancy


def home_view(request):
    hostels = list(Hostel.objects.filter(is_active=True).order_by("name"))
    rooms = list(Room.objects.filter(is_active=True).select_related("hostel").with_occupancy())

    rooms_by_hostel = {h.id: [] for h in hostels}
    for r in rooms:
        if r.hostel_id in rooms_by_hostel:
            rooms_by_hostel[r.hostel_id].append(r)

    hostel_cards = []
    for h in hostels:
        h_rooms = rooms_by_hostel[h.id]
        rents = [r.rent_per_person for r in h_rooms]
        available_spaces = sum(max(0, r.vacancies) for r in h_rooms)
        hostel_cards.append(
            {
                "hostel": h,
                "room_count": len(h_rooms),
                "available_spaces": available_spaces,
                "min_rent": min(rents) if rents else None,
                "max_rent": max(rents) if rents else None,
            }
        )

    return render(request, "public/home.html", {"hostel_cards": hostel_cards})


def privacy_view(request):
    return render(request, "public/privacy.html")


def terms_view(request):
    return render(request, "public/terms.html")


class StaffUsernameAuthenticationForm(forms.Form):
    """Authenticates staff accounts strictly by username and password."""

    username = forms.CharField(max_length=60, label="Username")
    password = forms.CharField(widget=forms.PasswordInput, label="Password")

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        username = (cleaned.get("username") or "").strip()
        password = cleaned.get("password") or ""
        if username and password:
            user = User.objects.filter(username__iexact=username).first()
            if not user or not user.check_password(password):
                raise forms.ValidationError("Invalid username or password. Please try again.")
            if not user.is_active:
                raise forms.ValidationError("This account is inactive.")
            if getattr(user, "is_tenant", False):
                raise forms.ValidationError("This login is for staff only. Please sign in through the Tenant Portal.")
            self.user_cache = user
        return cleaned

    def get_user(self):
        return self.user_cache


class RoleAwareLoginView(auth_views.LoginView):
    """Staff-only login at /staff/ using username and password."""

    template_name = "accounts/login.html"
    authentication_form = StaffUsernameAuthenticationForm

    def form_valid(self, form):
        from apps.notifications.models import ActivityLog, log_activity

        user = form.get_user()
        auth_login(self.request, user, backend="django.contrib.auth.backends.ModelBackend")
        log_activity(user, "Signed in to Staff Portal", f"Username: {user.username}", ActivityLog.Category.AUTH)
        return redirect(self.get_success_url())

    def get_success_url(self):
        return self.get_redirect_url() or reverse("dashboard")


class TenantLoginView(auth_views.LoginView):
    """Dedicated Tenant Portal login at /portal/login/."""

    template_name = "tenants/portal_login.html"

    def form_valid(self, form):
        from apps.notifications.models import ActivityLog, log_activity

        user = form.get_user()
        if not getattr(user, "is_tenant", False):
            form.add_error(None, "This login is for tenants. Staff members should use the Staff Login page.")
            return self.form_invalid(form)
        auth_login(self.request, user)
        log_activity(user, "Signed in to Tenant Portal", f"Email: {user.email}", ActivityLog.Category.AUTH)
        return redirect(self.get_success_url())

    def get_success_url(self):
        return self.get_redirect_url() or reverse("tenants:portal")


@login_required
def dashboard_view(request):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")
    from django.core.cache import cache

    cached_ctx = cache.get("hf:dashboard_ctx:v1")
    if cached_ctx is not None:
        return render(request, "dashboard/index.html", cached_ctx)

    today = timezone.localdate()
    expiring_cutoff = today + timedelta(days=14)
    hostels = list(Hostel.objects.filter(is_active=True).order_by("name"))
    active_tenancies = list(
        Tenancy.objects.active()
        .select_related("room", "room__hostel")
        .with_financials()
    )

    expense_totals = {
        row["hostel_id"]: row["total"] or Decimal("0.00")
        for row in Expense.objects.values("hostel_id").annotate(total=Sum("amount"))
    }
    # Retained deposit amounts linked to inspections (prevent double-counting cash inflow)
    retained_for_inspection_by_hostel = {
        row["tenancy__room__hostel_id"]: row["total"] or Decimal("0.00")
        for row in DepositTransaction.objects.filter(
            tx_type=DepositTransaction.TxType.RETAINED,
            inspection__isnull=False,
            tenancy__status=Tenancy.Status.ACTIVE,
        )
        .values("tenancy__room__hostel_id")
        .annotate(total=Sum("amount"))
    }
    refunded_deposits_total = (
        DepositTransaction.objects.filter(tx_type=DepositTransaction.TxType.REFUNDED)
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    total_expected = Decimal("0.00")
    total_paid = Decimal("0.00")
    total_rent_expected = Decimal("0.00")
    total_rent_paid = Decimal("0.00")
    total_deposit_billed = Decimal("0.00")
    total_deposit_collected = Decimal("0.00")
    total_deposits = Decimal("0.00")
    total_damage_billed = Decimal("0.00")
    total_damage_paid = Decimal("0.00")
    total_damage_owed = Decimal("0.00")
    total_expenses = Decimal("0.00")
    debtor_count = 0
    overdue_count = 0
    expiring_count = 0

    hostel_map = {
        h.id: {
            "hostel": h,
            "tenant_count": 0,
            "debtor_count": 0,
            "expected": Decimal("0.00"),
            "paid": Decimal("0.00"),
            "owed": Decimal("0.00"),
            "deposits": Decimal("0.00"),
            "damage_billed": Decimal("0.00"),
            "damage_paid": Decimal("0.00"),
            "damage_owed": Decimal("0.00"),
            "expenses": expense_totals.get(h.id, Decimal("0.00")),
            "net_profit": Decimal("0.00"),
            "collection_rate": Decimal("0.0"),
        }
        for h in hostels
    }

    for t in active_tenancies:
        total_rent_expected += t.amount_due
        total_rent_paid += t.amount_paid
        total_deposit_billed += t.deposit_due
        total_deposit_collected += t.deposit_collected
        total_deposits += t.deposit_held
        total_damage_billed += t.damage_billed
        total_damage_paid += t.damage_paid_total
        total_damage_owed += max(Decimal("0.00"), t.damage_balance_total)

        is_debtor = (t.balance > 0) or (t.deposit_balance > 0) or (t.damage_balance_total > 0)
        if is_debtor:
            debtor_count += 1
            if t.end_date and t.end_date < today:
                overdue_count += 1
        if t.end_date and today <= t.end_date <= expiring_cutoff:
            expiring_count += 1

        bucket = hostel_map.get(t.room.hostel_id)
        if bucket:
            bucket["tenant_count"] += 1
            bucket["expected"] += t.amount_due + t.deposit_due + t.damage_billed
            bucket["paid"] += t.amount_paid + t.deposit_collected
            bucket["deposits"] += t.deposit_held
            bucket["damage_billed"] += t.damage_billed
            bucket["damage_paid"] += t.damage_paid_total
            bucket["damage_owed"] += max(Decimal("0.00"), t.damage_balance_total)
            if is_debtor:
                bucket["debtor_count"] += 1

    total_damage_direct_paid = Decimal("0.00")
    hostel_stats = []
    for h in hostels:
        b = hostel_map[h.id]
        retained_h = retained_for_inspection_by_hostel.get(h.id, Decimal("0.00"))
        direct_dmg_h = max(Decimal("0.00"), b["damage_paid"] - retained_h)
        total_damage_direct_paid += direct_dmg_h
        b["paid"] += direct_dmg_h
        b["owed"] = max(Decimal("0.00"), b["expected"] - b["paid"])
        b["net_profit"] = b["paid"] - b["expenses"]
        total_expenses += b["expenses"]
        b["collection_rate"] = (
            round((b["paid"] / b["expected"]) * 100, 1) if b["expected"] > 0 else Decimal("0.0")
        )
        hostel_stats.append(b)

    total_expected = total_rent_expected + total_deposit_billed + total_damage_billed
    total_paid = total_rent_paid + total_deposit_collected + total_damage_direct_paid
    total_owed = (
        max(Decimal("0.00"), total_rent_expected - total_rent_paid)
        + max(Decimal("0.00"), total_deposit_billed - total_deposit_collected)
        + total_damage_owed
    )
    net_cash_flow = total_paid - refunded_deposits_total - total_expenses
    net_profit = total_rent_paid + total_damage_paid - total_expenses
    collection_rate = (total_paid / total_expected * 100) if total_expected > 0 else Decimal("0.0")

    rooms_summary = Room.objects.filter(is_active=True).with_occupancy()
    over_capacity_count = sum(1 for r in rooms_summary if r.vacancies < 0)
    open_tickets_count = MaintenanceRequest.objects.exclude(
        status=MaintenanceRequest.Status.RESOLVED
    ).count()

    chart_data = {
        "labels": [b["hostel"].name for b in hostel_stats],
        "expected": [float(b["expected"]) for b in hostel_stats],
        "paid": [float(b["paid"]) for b in hostel_stats],
    }

    context = {
        "hostels": hostels,
        "hostel_stats": hostel_stats,
        "active_count": len(active_tenancies),
        "debtor_count": debtor_count,
        "overdue_count": overdue_count,
        "expiring_count": expiring_count,
        "open_tickets_count": open_tickets_count,
        "total_expected": total_expected,
        "total_paid": total_paid,
        "total_owed": total_owed,
        "total_rent_expected": total_rent_expected,
        "total_rent_paid": total_rent_paid,
        "total_deposit_billed": total_deposit_billed,
        "total_deposit_collected": total_deposit_collected,
        "total_deposits": total_deposits,
        "total_damage_billed": total_damage_billed,
        "total_damage_paid": total_damage_paid,
        "total_damage_owed": total_damage_owed,
        "refunded_deposits_total": refunded_deposits_total,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "net_cash_flow": net_cash_flow,
        "collection_rate": round(collection_rate, 1),
        "over_capacity_count": over_capacity_count,
        "chart_data_json": json.dumps(chart_data),
    }
    cache.set("hf:dashboard_ctx:v1", context, 8)
    return render(request, "dashboard/index.html", context)
