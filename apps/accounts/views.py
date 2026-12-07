import hashlib
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

User = get_user_model()

from apps.accounts.rbac import staff_required
from apps.hostels.models import Hostel, Room
from apps.payments.models import DepositTransaction, Expense, OnlinePaymentAttempt, Payment
from apps.tenants.models import MaintenanceRequest, RenewalDecision, SecretaryTask, Tenancy

LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 900


def _client_ip(request) -> str:
    xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return xff or request.META.get("REMOTE_ADDR", "unknown")


def _login_throttle_key(scope: str, ip: str, identifier: str) -> str:
    raw = f"{scope}:{ip}:{(identifier or '').strip().lower()}"
    return "hf:login_fail:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ThrottledLoginMixin:
    throttle_scope = "staff"
    throttle_field = "username"

    def _get_throttle_key(self):
        identifier = self.request.POST.get(self.throttle_field, "")
        return _login_throttle_key(self.throttle_scope, _client_ip(self.request), identifier)

    def post(self, request, *args, **kwargs):
        key = self._get_throttle_key()
        if cache.get(key, 0) >= LOGIN_MAX_ATTEMPTS:
            form = self.get_form()
            form.add_error(
                None,
                "Too many failed login attempts. Please wait 15 minutes before trying again.",
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._get_throttle_key()
        attempts = cache.get(key, 0) + 1
        cache.set(key, attempts, LOGIN_LOCKOUT_SECONDS)
        return super().form_invalid(form)

    def _clear_throttle(self):
        cache.delete(self._get_throttle_key())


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


class RoleAwareLoginView(ThrottledLoginMixin, auth_views.LoginView):
    """Staff-only login at /staff/ using username and password."""

    template_name = "accounts/login.html"
    authentication_form = StaffUsernameAuthenticationForm
    throttle_scope = "staff"
    throttle_field = "username"

    def form_valid(self, form):
        from apps.notifications.models import ActivityLog, log_activity

        self._clear_throttle()
        user = form.get_user()
        auth_login(self.request, user, backend="django.contrib.auth.backends.ModelBackend")
        log_activity(user, "Signed in to Staff Portal", f"Username: {user.username}", ActivityLog.Category.AUTH)
        return redirect(self.get_success_url())

    def get_success_url(self):
        return self.get_redirect_url() or reverse("dashboard")


class TenantLoginView(ThrottledLoginMixin, auth_views.LoginView):
    """Dedicated Tenant Portal login at /portal/login/."""

    template_name = "tenants/portal_login.html"
    throttle_scope = "tenant"
    throttle_field = "username"

    def form_valid(self, form):
        from apps.notifications.models import ActivityLog, log_activity

        user = form.get_user()
        if not getattr(user, "is_tenant", False):
            form.add_error(None, "This login is for tenants. Staff members should use the Staff Login page.")
            return self.form_invalid(form)
        self._clear_throttle()
        auth_login(self.request, user)
        log_activity(user, "Signed in to Tenant Portal", f"Email: {user.email}", ActivityLog.Category.AUTH)
        return redirect(self.get_success_url())

    def get_success_url(self):
        return self.get_redirect_url() or reverse("tenants:portal")


@login_required
def dashboard_view(request):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")

    today = timezone.localdate()
    expiring_cutoff = today + timedelta(days=14)
    show_finance = request.user.is_owner or request.user.can_manage_finance

    allowed_hostels_qs = request.user.accessible_hostels().order_by("name")
    hostels = list(allowed_hostels_qs)
    rooms_summary = list(Room.objects.filter(is_active=True, hostel__in=allowed_hostels_qs).with_occupancy())
    over_capacity_count = sum(1 for r in rooms_summary if r.vacancies < 0)
    total_rooms = len(rooms_summary)
    total_capacity = sum(r.capacity for r in rooms_summary)
    total_occupied = sum(r.active_occupants for r in rooms_summary)
    total_vacancies = sum(max(0, r.vacancies) for r in rooms_summary)
    occupancy_pct = round((total_occupied / total_capacity) * 100, 1) if total_capacity > 0 else 0.0

    open_tickets_qs = MaintenanceRequest.objects.filter(
        tenancy__room__hostel__in=allowed_hostels_qs
    ).exclude(status=MaintenanceRequest.Status.RESOLVED)
    open_tickets_count = open_tickets_qs.count()
    unconfirmed_count = Tenancy.objects.active().filter(
        room__hostel__in=allowed_hostels_qs, is_confirmed=False
    ).count()
    pending_renewals_count = RenewalDecision.objects.filter(
        tenancy__room__hostel__in=allowed_hostels_qs, status=RenewalDecision.Status.PENDING
    ).count()
    open_secretary_tasks_count = SecretaryTask.objects.filter(
        tenancy__room__hostel__in=allowed_hostels_qs, status=SecretaryTask.Status.OPEN
    ).count()
    pending_portal_payments_count = OnlinePaymentAttempt.objects.filter(
        tenancy__room__hostel__in=allowed_hostels_qs,
        provider="PORTAL_SUBMISSION",
        status=OnlinePaymentAttempt.Status.PENDING,
    ).count()

    active_tenancies = list(
        Tenancy.objects.active()
        .filter(room__hostel__in=allowed_hostels_qs)
        .select_related("room", "room__hostel")
        .with_financials()
    )

    expiring_count = 0
    debtor_count = 0
    overdue_count = 0
    for t in active_tenancies:
        is_debtor = (t.balance > 0) or (t.deposit_balance > 0) or (t.damage_balance_total > 0)
        if is_debtor:
            debtor_count += 1
            if t.end_date and t.end_date < today:
                overdue_count += 1
        if t.end_date and today <= t.end_date <= expiring_cutoff:
            expiring_count += 1

    # Operational hostel rows (safe for non-finance roles: no financial totals)
    tickets_by_hostel = {}
    for row in open_tickets_qs.values("tenancy__room__hostel_id"):
        hid = row["tenancy__room__hostel_id"]
        tickets_by_hostel[hid] = tickets_by_hostel.get(hid, 0) + 1

    ops_hostel_rows = []
    for h in hostels:
        h_rooms = [r for r in rooms_summary if r.hostel_id == h.id]
        h_cap = sum(r.capacity for r in h_rooms)
        h_occ = sum(r.active_occupants for r in h_rooms)
        ops_hostel_rows.append({
            "hostel": h,
            "rooms_count": len(h_rooms),
            "occupied": h_occ,
            "capacity": h_cap,
            "vacancies": max(0, h_cap - h_occ),
            "occ_pct": round((h_occ / h_cap) * 100, 1) if h_cap > 0 else 0.0,
            "open_tickets": tickets_by_hostel.get(h.id, 0),
        })

    context = {
        "show_finance": show_finance,
        "hostels": hostels,
        "ops_hostel_rows": ops_hostel_rows,
        "active_count": len(active_tenancies),
        "debtor_count": debtor_count,
        "overdue_count": overdue_count,
        "expiring_count": expiring_count,
        "open_tickets_count": open_tickets_count,
        "over_capacity_count": over_capacity_count,
        "unconfirmed_count": unconfirmed_count,
        "pending_renewals_count": pending_renewals_count,
        "open_secretary_tasks_count": open_secretary_tasks_count,
        "pending_portal_payments_count": pending_portal_payments_count,
        "total_rooms": total_rooms,
        "total_capacity": total_capacity,
        "total_occupied": total_occupied,
        "total_vacancies": total_vacancies,
        "occupancy_pct": occupancy_pct,
    }

    if not show_finance:
        return render(request, "dashboard/index.html", context)

    expense_totals = {
        row["hostel_id"]: row["total"] or Decimal("0.00")
        for row in Expense.objects.filter(hostel__in=allowed_hostels_qs)
        .values("hostel_id")
        .annotate(total=Sum("amount"))
    }
    retained_for_inspection_by_hostel = {
        row["tenancy__room__hostel_id"]: row["total"] or Decimal("0.00")
        for row in DepositTransaction.objects.filter(
            tx_type=DepositTransaction.TxType.RETAINED,
            inspection__isnull=False,
            tenancy__status=Tenancy.Status.ACTIVE,
            tenancy__room__hostel__in=allowed_hostels_qs,
        )
        .values("tenancy__room__hostel_id")
        .annotate(total=Sum("amount"))
    }
    refunded_deposits_total = (
        DepositTransaction.objects.filter(
            tx_type=DepositTransaction.TxType.REFUNDED,
            tenancy__room__hostel__in=allowed_hostels_qs,
        )
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    total_rent_expected = Decimal("0.00")
    total_rent_paid = Decimal("0.00")
    total_deposit_billed = Decimal("0.00")
    total_deposit_collected = Decimal("0.00")
    total_deposits = Decimal("0.00")
    total_damage_billed = Decimal("0.00")
    total_damage_paid = Decimal("0.00")
    total_damage_owed = Decimal("0.00")
    total_expenses = Decimal("0.00")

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

    arrears_ageing = {
        "current": {"count": 0, "amount": Decimal("0.00")},
        "d0_30": {"count": 0, "amount": Decimal("0.00")},
        "d31_60": {"count": 0, "amount": Decimal("0.00")},
        "d60_plus": {"count": 0, "amount": Decimal("0.00")},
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

        owed_t = (
            max(Decimal("0.00"), t.balance)
            + max(Decimal("0.00"), t.deposit_balance)
            + max(Decimal("0.00"), t.damage_balance_total)
        )
        is_debtor = owed_t > 0
        if is_debtor:
            if t.end_date and t.end_date < today:
                days_over = (today - t.end_date).days
                if days_over <= 30:
                    key = "d0_30"
                elif days_over <= 60:
                    key = "d31_60"
                else:
                    key = "d60_plus"
            else:
                key = "current"
            arrears_ageing[key]["count"] += 1
            arrears_ageing[key]["amount"] += owed_t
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

    chart_data = {
        "labels": [b["hostel"].name for b in hostel_stats],
        "expected": [float(b["expected"]) for b in hostel_stats],
        "paid": [float(b["paid"]) for b in hostel_stats],
    }

    context.update({
        "hostel_stats": hostel_stats,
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
        "arrears_ageing": arrears_ageing,
        "chart_data": chart_data,
    })
    return render(request, "dashboard/index.html", context)


@staff_required
def global_search_view(request):
    """Hostel-scoped quick search (Ctrl+K) for residents, rooms, and receipts."""
    q = (request.GET.get("q") or "").strip()
    if len(q) < 2:
        return JsonResponse({"results": []})

    allowed_hostels = request.user.accessible_hostels()
    results = []

    tenancies = (
        Tenancy.objects.active()
        .filter(room__hostel__in=allowed_hostels)
        .filter(
            Q(full_name__icontains=q)
            | Q(phone_e164__icontains=q)
            | Q(room__room_number__icontains=q)
            | Q(room__hostel__name__icontains=q)
        )
        .select_related("room", "room__hostel")[:8]
    )
    for t in tenancies:
        results.append({
            "type": "Tenant",
            "title": t.full_name,
            "subtitle": f"{t.room.hostel.name} · Room {t.room.room_number} · {t.phone_e164}",
            "url": reverse("tenants:detail", args=[t.pk]),
        })

    if request.user.is_owner or request.user.can_manage_finance:
        payments = (
            Payment.objects.filter(tenancy__room__hostel__in=allowed_hostels)
            .filter(Q(receipt_number__icontains=q) | Q(reference_no__icontains=q))
            .select_related("tenancy")[:5]
        )
        for p in payments:
            results.append({
                "type": "Receipt",
                "title": f"{p.receipt_number} (GH₵ {p.amount:,.2f})",
                "subtitle": f"{p.tenancy.full_name} · {p.payment_date}",
                "url": reverse("payments:receipt", args=[p.pk]),
            })

    return JsonResponse({"results": results})


def health_check_view(request):
    """Lightweight liveness + database readiness check for uptime monitors and load balancers."""
    from django.db import connection

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return JsonResponse({"status": "ok", "db": "ok"})
    except Exception:
        return JsonResponse({"status": "error", "db": "unavailable"}, status=503)


@login_required
def change_password_view(request):
    """Force or allow authenticated users to set a new validated password and clear must_change_password."""
    from django.contrib import messages
    from django.contrib.auth import update_session_auth_hash
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    if request.method == "POST":
        new_pw = request.POST.get("new_password", "")
        confirm_pw = request.POST.get("confirm_password", "")
        if new_pw != confirm_pw:
            messages.error(request, "Passwords do not match.")
        else:
            try:
                validate_password(new_pw, user=request.user)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                request.user.set_password(new_pw)
                request.user.must_change_password = False
                request.user.save(update_fields=["password", "must_change_password"])
                update_session_auth_hash(request, request.user)
                messages.success(request, "Your password has been updated.")
                return redirect("tenants:portal" if request.user.is_tenant else "dashboard")

    return render(request, "accounts/change_password.html")


@login_required
def signout_other_devices_view(request):
    """Invalidate all other active sessions belonging to the current user."""
    from django.contrib import messages
    from django.contrib.sessions.models import Session
    from django.views.decorators.http import require_POST

    if request.method != "POST":
        return redirect("dashboard" if not request.user.is_tenant else "tenants:portal")

    current_key = request.session.session_key
    user_pk = str(request.user.pk)
    removed = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        if session.session_key == current_key:
            continue
        data = session.get_decoded()
        if str(data.get("_auth_user_id", "")) == user_pk:
            session.delete()
            removed += 1

    messages.success(request, f"Signed out {removed} other active session(s).")
    return redirect("tenants:portal" if request.user.is_tenant else "dashboard")


@login_required
def setup_wizard_view(request):
    """Owner-only first-run setup checklist guiding hostel onboarding."""
    from django.http import HttpResponseForbidden

    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can access the Setup Wizard.")

    has_hostels = Hostel.objects.filter(is_active=True).exists()
    has_rooms = Room.objects.filter(is_active=True).exists()
    has_staff = User.objects.exclude(role=User.Role.TENANT).count() > 1
    has_tenants = Tenancy.objects.exists()
    has_payments = Payment.objects.exists()

    steps = [
        {
            "title": "Add your hostels",
            "desc": "Configure hostel names, floors, and refundable security deposit rules.",
            "done": has_hostels,
            "url": reverse("hostels:settings"),
        },
        {
            "title": "Create rooms and rent rates",
            "desc": "Add rooms individually, in bulk, or via Excel import.",
            "done": has_rooms,
            "url": reverse("hostels:settings"),
        },
        {
            "title": "Add staff accounts and roles",
            "desc": "Create Finance Officer, Secretary, Supervisor, or Caretaker logins.",
            "done": has_staff,
            "url": reverse("hostels:staff_rbac"),
        },
        {
            "title": "Register or import residents",
            "desc": "Share the QR registration poster or import existing residents from Excel.",
            "done": has_tenants,
            "url": reverse("hostels:import_excel"),
        },
        {
            "title": "Record your first payment",
            "desc": "Log a rent or deposit payment and generate a sequential receipt.",
            "done": has_payments,
            "url": reverse("payments:create"),
        },
    ]
    completed_steps = sum(1 for s in steps if s["done"])
    total_steps = len(steps)
    progress_pct = int((completed_steps / total_steps) * 100)
    return render(
        request,
        "accounts/setup_wizard.html",
        {
            "steps": steps,
            "completed_steps": completed_steps,
            "total_steps": total_steps,
            "progress_pct": progress_pct,
        },
    )
