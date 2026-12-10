from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from apps.notifications.mailer import send_branded_email as send_mail
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import CAPABILITIES, ROLE_DEFAULTS, RolePermissionConfig
from apps.accounts.rbac import capability_required, safe_next_url, staff_required
from apps.hostels.models import Announcement, Hostel, Room
from apps.tenants.models import Tenancy

User = get_user_model()


@staff_required
def room_occupancy_view(request):
    hostel_id = request.GET.get("hostel", "")
    hostels = request.user.accessible_hostels()

    rooms_qs = (
        Room.objects.filter(is_active=True, hostel__in=hostels)
        .select_related("hostel")
        .with_occupancy()
        .order_by("hostel__name", "floor", "room_number")
    )
    if hostel_id:
        rooms_qs = rooms_qs.filter(hostel_id=hostel_id)

    grouped = defaultdict(lambda: defaultdict(list))
    for room in rooms_qs:
        floor_label = room.get_floor_display() if room.floor else "Single Level"
        grouped[room.hostel][floor_label].append(room)

    hostel_groups = [
        {"hostel": h, "floors": list(floor_map.items())}
        for h, floor_map in grouped.items()
    ]

    return render(
        request,
        "hostels/rooms.html",
        {
            "hostels": hostels,
            "selected_hostel_id": hostel_id,
            "hostel_groups": hostel_groups,
        },
    )


@capability_required("can_manage_system")
def owner_settings_view(request):
    hostels = Hostel.objects.all().order_by("name")
    rooms = Room.objects.select_related("hostel").order_by("hostel__name", "floor", "room_number")
    staff_users = list(User.objects.exclude(role=User.Role.TENANT).order_by("role", "full_name"))
    for u in staff_users:
        u.eff_perms = u.effective_permissions()

    managed_roles = [
        (User.Role.FINANCE_OFFICER, "Finance Officer"),
        (User.Role.SECRETARY, "Secretary"),
        (User.Role.SUPERVISOR, "Supervisor"),
    ]
    group_configs = {cfg.role: cfg.permissions for cfg in RolePermissionConfig.objects.all()}
    group_rbac_rows = []
    for role_code, role_label in managed_roles:
        effective = dict(ROLE_DEFAULTS[role_code])
        effective.update(group_configs.get(role_code, {}))
        group_rbac_rows.append({"code": role_code, "label": role_label, "perms": effective})

    from .features import FEATURE_TOGGLES
    from .models import SiteConfiguration

    cfg = SiteConfiguration.get_solo()
    toggle_groups: dict[str, list[dict]] = {}
    for field_name, label, desc, group in FEATURE_TOGGLES:
        toggle_groups.setdefault(group, []).append(
            {
                "field": field_name,
                "label": label,
                "description": desc,
                "enabled": bool(getattr(cfg, field_name, True)),
            }
        )

    return render(
        request,
        "hostels/settings.html",
        {
            "hostels": hostels,
            "rooms": rooms,
            "staff_users": staff_users,
            "primary_roles": User.PRIMARY_ROLES,
            "capabilities": CAPABILITIES,
            "group_rbac_rows": group_rbac_rows,
            "floors": Room.Floor.choices,
            "feature_toggle_groups": list(toggle_groups.items()),
        },
    )


@login_required
@require_POST
def save_feature_toggles_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can manage feature toggles.")

    from .features import ALL_FEATURE_FIELDS
    from .models import SiteConfiguration

    cfg = SiteConfiguration.get_solo()
    for field_name in ALL_FEATURE_FIELDS:
        setattr(cfg, field_name, request.POST.get(field_name) == "on")
    year_val = (request.POST.get("current_academic_year") or "").strip()[:20]
    if year_val:
        cfg.current_academic_year = year_val
    cfg.save()
    messages.success(request, "Feature toggles updated across the system.")
    return redirect("hostels:settings")


@login_required
@require_POST
def save_site_config_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can customize system branding.")

    from .models import SiteConfiguration

    cfg = SiteConfiguration.get_solo()
    site_name = request.POST.get("site_name", "").strip()
    if site_name:
        cfg.site_name = site_name[:80]
    cfg.tagline = request.POST.get("tagline", cfg.tagline).strip()[:160]
    cfg.currency_symbol = request.POST.get("currency_symbol", cfg.currency_symbol).strip()[:10] or "GH₵"
    cfg.support_email = request.POST.get("support_email", "").strip()[:254]
    cfg.support_phone = request.POST.get("support_phone", "").strip()[:30]
    cfg.footer_text = request.POST.get("footer_text", cfg.footer_text).strip()[:180]
    cfg.hero_badge = request.POST.get("hero_badge", cfg.hero_badge).strip()[:120]
    cfg.hero_title = request.POST.get("hero_title", cfg.hero_title).strip()[:200]
    cfg.hero_subtitle = request.POST.get("hero_subtitle", cfg.hero_subtitle).strip()
    cfg.maintenance_banner = request.POST.get("maintenance_banner", "").strip()[:240]
    cfg.default_lease_clauses = request.POST.get("default_lease_clauses", "").strip()
    cfg.enable_public_registration = request.POST.get("enable_public_registration") == "on"
    cfg.enable_tenant_payments = request.POST.get("enable_tenant_payments") == "on"
    cfg.enable_maintenance_tickets = request.POST.get("enable_maintenance_tickets") == "on"
    cfg.enable_messaging_portal = request.POST.get("enable_messaging_portal") == "on"
    cfg.save()

    messages.success(request, f"System customization saved. Active brand name: '{cfg.site_name}'.")
    return redirect("hostels:settings")


@login_required
@require_POST
def save_hostel_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can manage hostels.")

    hostel_id = request.POST.get("hostel_id", "").strip()
    name = request.POST.get("name", "").strip()
    has_multiple_floors = request.POST.get("has_multiple_floors") == "on"
    enable_deposits = request.POST.get("enable_deposits") == "on"
    try:
        default_deposit = max(Decimal("0.00"), Decimal(request.POST.get("default_deposit", "0") or "0"))
    except Exception:
        default_deposit = Decimal("0.00")

    if not name:
        messages.error(request, "Hostel name is required.")
        return redirect("hostels:settings")

    if hostel_id:
        hostel = get_object_or_404(Hostel, pk=hostel_id)
        hostel.name = name
        hostel.has_multiple_floors = has_multiple_floors
        hostel.enable_deposits = enable_deposits
        hostel.default_deposit = default_deposit
        hostel.save()
        messages.success(request, f"Updated {hostel.name}.")
    else:
        if Hostel.objects.filter(name__iexact=name).exists():
            messages.error(request, f"A hostel named '{name}' already exists.")
            return redirect("hostels:settings")
        Hostel.objects.create(
            name=name,
            has_multiple_floors=has_multiple_floors,
            enable_deposits=enable_deposits,
            default_deposit=default_deposit,
        )
        messages.success(request, f"Created hostel '{name}'.")

    return redirect("hostels:settings")


@login_required
@require_POST
def create_room_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can manage rooms.")

    hostel = get_object_or_404(Hostel, pk=request.POST.get("hostel"))
    room_number = request.POST.get("room_number", "").strip()
    floor = (request.POST.get("floor") or "").strip() or None
    if not hostel.has_multiple_floors:
        floor = None

    try:
        capacity = int(request.POST.get("capacity", "1"))
        rent_per_person = Decimal(request.POST.get("rent_per_person", "0"))
    except Exception:
        messages.error(request, "Enter valid numbers for capacity and rent.")
        return redirect("hostels:settings")

    room = Room(
        hostel=hostel,
        floor=floor,
        room_number=room_number,
        capacity=capacity,
        rent_per_person=rent_per_person,
    )
    try:
        room.full_clean()
        room.save()
        messages.success(request, f"Added Room {room.room_number} to {hostel.name}.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    return redirect("hostels:settings")


@login_required
@require_POST
def bulk_create_rooms_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can manage rooms.")

    hostel = get_object_or_404(Hostel, pk=request.POST.get("hostel"))
    floor = (request.POST.get("floor") or "").strip() or None
    if hostel.has_multiple_floors and not floor:
        messages.error(request, f"{hostel.name} has multiple floors. Please select Ground or First Floor.")
        return redirect("hostels:settings")
    if not hostel.has_multiple_floors:
        floor = None

    try:
        capacity = int(request.POST.get("capacity", "2"))
        rent_per_person = Decimal(request.POST.get("rent_per_person", "0"))
    except Exception:
        messages.error(request, "Enter valid numbers for capacity and rent per person.")
        return redirect("hostels:settings")

    if capacity < 1 or rent_per_person < 0:
        messages.error(request, "Capacity must be at least 1 and rent cannot be negative.")
        return redirect("hostels:settings")

    custom_list = request.POST.get("room_numbers_csv", "").strip()
    room_numbers = []
    if custom_list:
        room_numbers = [n.strip() for n in custom_list.split(",") if n.strip()]
    else:
        prefix = request.POST.get("prefix", "").strip()
        try:
            start_num = int(request.POST.get("start_number", "1"))
            end_num = int(request.POST.get("end_number", "1"))
        except ValueError:
            messages.error(request, "Enter valid Start and End numbers (or a comma-separated list).")
            return redirect("hostels:settings")

        if end_num < start_num or (end_num - start_num) > 200:
            messages.error(request, "Range must be valid and at most 200 rooms per batch.")
            return redirect("hostels:settings")

        room_numbers = [f"{prefix}{n}" for n in range(start_num, end_num + 1)]

    existing = set(
        Room.objects.filter(hostel=hostel, room_number__in=room_numbers).values_list("room_number", flat=True)
    )
    to_create = [
        Room(
            hostel=hostel,
            floor=floor,
            room_number=rn,
            capacity=capacity,
            rent_per_person=rent_per_person,
        )
        for rn in dict.fromkeys(room_numbers)
        if rn not in existing
    ]

    if to_create:
        Room.objects.bulk_create(to_create)

    skipped = len(set(room_numbers)) - len(to_create)
    msg = f"Created {len(to_create)} room(s) in {hostel.name}."
    if skipped:
        msg += f" Skipped {skipped} existing room(s)."
    messages.success(request, msg)
    return redirect("hostels:settings")


def _rbac_redirect(request):
    return redirect(safe_next_url(request, reverse("hostels:settings")))


@capability_required("can_manage_system")
def staff_rbac_view(request):
    staff_users = list(User.objects.exclude(role=User.Role.TENANT).order_by("role", "full_name"))
    group_configs = {cfg.role: cfg.permissions for cfg in RolePermissionConfig.objects.all()}

    capability_details = [
        {
            "code": "can_view_overview",
            "short": "Overview",
            "title": "Overview & Residents",
            "desc": "Access Dashboard KPIs, Rooms & Occupancy, Tenants list, and My Activity.",
        },
        {
            "code": "can_manage_finance",
            "short": "Finance",
            "title": "Finance & P&L",
            "desc": "Record & void payments, manage security deposits, record vendor expenses, and export statements.",
        },
        {
            "code": "can_manage_comms",
            "short": "Comms",
            "title": "Communications",
            "desc": "Publish/delete Notice Board announcements, send tenant emails & reminders, and handle reassigned tasks.",
        },
        {
            "code": "can_manage_tenants",
            "short": "Tenants",
            "title": "Tenant Operations",
            "desc": "Confirm registrations, edit tenant portal accounts, set lease dates, approve renewals, and log room inspections.",
        },
        {
            "code": "can_manage_system",
            "short": "System",
            "title": "System Administration",
            "desc": "Manage hostels, rooms, Excel imports, staff accounts, and group/individual RBAC policies.",
        },
    ]

    for u in staff_users:
        u.eff_perms = u.effective_permissions()
        u.custom_map = u.custom_permissions if isinstance(u.custom_permissions, dict) else {}
        u.override_count = len(u.custom_map)
        u.perm_rows = []
        for cap in capability_details:
            code = cap["code"]
            if code in u.custom_map:
                source = "Override"
                override_val = "allow" if u.custom_map[code] else "deny"
            else:
                source = "Group"
                override_val = "inherit"
            u.perm_rows.append({
                "code": code,
                "short": cap["short"],
                "title": cap["title"],
                "allowed": bool(u.eff_perms.get(code, False)),
                "source": source,
                "override_val": override_val,
            })

    managed_roles = [
        (User.Role.FINANCE_OFFICER, "Finance Officer", "Handles rent, deposits, vendor expenses, and financial reporting."),
        (User.Role.SECRETARY, "Secretary", "Handles resident communications, notices, emails, registrations, and renewals."),
        (User.Role.SUPERVISOR, "Supervisor", "Monitors occupancy, maintenance tickets, and day-to-day hostel operations."),
    ]
    group_rbac_rows = []
    for role_code, role_label, role_desc in managed_roles:
        effective = dict(ROLE_DEFAULTS[role_code])
        effective.update(group_configs.get(role_code, {}))
        member_count = sum(1 for u in staff_users if u.role == role_code)
        group_rbac_rows.append({
            "code": role_code,
            "label": role_label,
            "desc": role_desc,
            "member_count": member_count,
            "perms": effective,
        })

    return render(
        request,
        "hostels/staff_rbac.html",
        {
            "staff_users": staff_users,
            "total_staff": len(staff_users),
            "active_staff": sum(1 for u in staff_users if u.is_active),
            "inactive_staff": sum(1 for u in staff_users if not u.is_active),
            "override_staff": sum(1 for u in staff_users if u.override_count > 0),
            "primary_roles": User.PRIMARY_ROLES,
            "capabilities": CAPABILITIES,
            "capability_details": capability_details,
            "group_rbac_rows": group_rbac_rows,
        },
    )


def _send_staff_credentials_email(request, staff: User, plain_password: str, *, is_reset: bool = False) -> bool:
    if not staff.email:
        return False
    from .models import SiteConfiguration

    brand = (SiteConfiguration.get_solo().site_name or "HostelFlow").strip()
    login_url = request.build_absolute_uri(reverse("login"))
    subject = (
        f"Your {brand} Staff Password Was Reset"
        if is_reset
        else f"Welcome to {brand} - Your Staff Login Credentials"
    )
    intro = (
        "Your staff password has been updated by an administrator."
        if is_reset
        else "A staff account has been created for you."
    )
    message = (
        f"Hello {staff.full_name},\n\n"
        f"{intro}\n\n"
        f"Role: {staff.get_role_display()}\n"
        f"Username: @{staff.username}\n"
        f"Email: {staff.email}\n"
        f"Temporary Password: {plain_password}\n\n"
        f"Sign in to the Staff Portal: {login_url}\n\n"
        "You will be prompted to set your own password after signing in.\n\n"
        f"Thank you,\n{brand} Administration"
    )
    try:
        sent = send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[staff.email],
            fail_silently=False,
            category="PORTAL ACCESS",
            cta_url=login_url,
            cta_label="Sign In to Staff Portal",
        )
        return bool(sent)
    except Exception:
        return False


@capability_required("can_manage_system")
@require_POST
def create_staff_view(request):
    full_name = request.POST.get("full_name", "").strip()
    username = request.POST.get("username", "").strip().lower()
    email = request.POST.get("email", "").strip().lower()
    phone = request.POST.get("phone", "").strip()
    password = request.POST.get("password", "")
    role = request.POST.get("role", User.Role.SUPERVISOR)
    send_email_flag = request.POST.get("send_credentials_email") == "on"

    if not full_name or not email or len(password) < 8:
        messages.error(request, "Full name, valid email, and a password (min 8 characters) are required.")
        return _rbac_redirect(request)

    try:
        validate_password(password)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _rbac_redirect(request)

    if User.objects.filter(email=email).exists():
        messages.error(request, f"An account with email '{email}' already exists.")
        return _rbac_redirect(request)

    if username and User.objects.filter(username__iexact=username).exists():
        messages.error(request, f"Username '{username}' is already taken.")
        return _rbac_redirect(request)

    valid_roles = {code for code, _ in User.PRIMARY_ROLES}
    if role not in valid_roles:
        role = User.Role.SUPERVISOR

    if role in (User.Role.ADMIN, User.Role.OWNER) and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can create Admin accounts.")

    created = User.objects.create_user(
        email=email,
        username=username or None,
        password=password,
        full_name=full_name,
        phone_e164=phone,
        role=role,
        is_staff=(role in (User.Role.ADMIN, User.Role.OWNER)),
        must_change_password=True,
    )
    msg = f"Created {role.replace('_', ' ').title()} account for {full_name} (username: @{created.username})."
    if send_email_flag:
        if _send_staff_credentials_email(request, created, password, is_reset=False):
            msg += f" Credentials emailed to {created.email}."
        else:
            messages.warning(request, f"Account created, but credentials email could not be sent to {created.email}.")
            return _rbac_redirect(request)
    messages.success(request, msg)
    return _rbac_redirect(request)


@capability_required("can_manage_system")
@require_POST
def reset_staff_password_view(request, pk):
    staff = get_object_or_404(User, pk=pk)
    if staff.is_owner and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can reset passwords for Admin/Owner accounts.")
    if staff.pk == request.user.pk:
        messages.error(request, "You cannot reset your own password from staff management.")
        return _rbac_redirect(request)
    new_password = request.POST.get("new_password", "")
    send_email_flag = request.POST.get("send_credentials_email") == "on"
    if len(new_password) < 8:
        messages.error(request, "New password must be at least 8 characters.")
        return _rbac_redirect(request)
    try:
        validate_password(new_password, user=staff)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _rbac_redirect(request)
    staff.set_password(new_password)
    staff.must_change_password = True
    staff.save(update_fields=["password", "must_change_password"])
    msg = f"Password reset successfully for {staff.full_name}."
    if send_email_flag:
        if _send_staff_credentials_email(request, staff, new_password, is_reset=True):
            msg += f" New credentials emailed to {staff.email}."
        else:
            messages.warning(request, f"Password reset, but credentials email could not be sent to {staff.email}.")
            return _rbac_redirect(request)
    messages.success(request, msg)
    return _rbac_redirect(request)


@capability_required("can_manage_system")
@require_POST
def email_staff_credentials_view(request, pk):
    """One-click generate a temporary password and email staff login credentials."""
    import secrets

    staff = get_object_or_404(User, pk=pk)
    if staff.is_owner and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can email credentials for Admin/Owner accounts.")
    if staff.pk == request.user.pk:
        messages.error(request, "You cannot reset your own credentials from staff management.")
        return _rbac_redirect(request)
    if not staff.email:
        messages.error(request, f"{staff.full_name} does not have an email address on file.")
        return _rbac_redirect(request)

    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789!@#$"
    temp_password = "Hf" + "".join(secrets.choice(alphabet) for _ in range(10)) + "9!"
    staff.set_password(temp_password)
    staff.must_change_password = True
    staff.save(update_fields=["password", "must_change_password"])

    if _send_staff_credentials_email(request, staff, temp_password, is_reset=True):
        messages.success(request, f"Temporary password generated and login credentials emailed to {staff.email}.")
    else:
        messages.error(request, f"Could not send credentials email to {staff.email}. Check your Brevo settings.")
    return _rbac_redirect(request)


@capability_required("can_manage_system")
@require_POST
def save_group_rbac_view(request):
    role = request.POST.get("role", "").strip()
    if role not in (User.Role.FINANCE_OFFICER, User.Role.SECRETARY, User.Role.SUPERVISOR):
        messages.error(request, "Invalid role group.")
        return _rbac_redirect(request)

    perms = {cap: (request.POST.get(cap) == "on") for cap, _ in CAPABILITIES}
    if perms.get("can_manage_system") and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can grant system administration permissions.")
    RolePermissionConfig.objects.update_or_create(
        role=role,
        defaults={"permissions": perms},
    )
    messages.success(request, f"Updated group permissions for {role.replace('_', ' ').title()}.")
    return _rbac_redirect(request)


@capability_required("can_manage_system")
@require_POST
def save_user_rbac_view(request, pk):
    staff = get_object_or_404(User, pk=pk)
    if staff.is_owner and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can modify Admin/Owner accounts.")

    new_role = request.POST.get("role", staff.role)
    valid_roles = {code for code, _ in User.PRIMARY_ROLES}
    if new_role in (User.Role.ADMIN, User.Role.OWNER) and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can assign the Admin role.")

    if new_role in valid_roles and staff.pk != request.user.pk:
        staff.role = new_role
        staff.is_staff = new_role == User.Role.ADMIN

    overrides = {}
    for cap, _ in CAPABILITIES:
        val = request.POST.get(f"perm_{cap}", "inherit")
        if val == "allow":
            if cap == "can_manage_system" and not request.user.is_owner:
                return HttpResponseForbidden("Only Owners/Admins can grant system administration permissions.")
            overrides[cap] = True
        elif val == "deny":
            overrides[cap] = False

    staff.custom_permissions = overrides
    staff.save(update_fields=["role", "is_staff", "custom_permissions"])
    messages.success(request, f"Updated role and permissions for {staff.full_name}.")
    return _rbac_redirect(request)


@capability_required("can_manage_system")
@require_POST
def toggle_staff_active_view(request, pk):
    staff = get_object_or_404(User, pk=pk)
    if staff.is_owner and not request.user.is_owner:
        return HttpResponseForbidden("Only Owners/Admins can activate or deactivate Admin/Owner accounts.")
    if staff.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own account.")
        return _rbac_redirect(request)

    staff.is_active = not staff.is_active
    staff.save(update_fields=["is_active"])
    state = "activated" if staff.is_active else "deactivated"
    messages.success(request, f"{staff.full_name} has been {state}.")
    return _rbac_redirect(request)


@staff_required
def qr_posters_view(request):
    if request.user.role == User.Role.FINANCE_OFFICER:
        return HttpResponseForbidden("QR Code Posters are not available for Finance Officers.")
    register_url = request.build_absolute_uri(reverse("tenants:register"))
    portal_url = request.build_absolute_uri(reverse("tenants:portal"))
    return render(
        request,
        "hostels/posters.html",
        {
            "register_url": register_url,
            "portal_url": portal_url,
        },
    )


@staff_required
def announcements_view(request):
    hostels = Hostel.objects.filter(is_active=True).order_by("name")

    if request.method == "POST":
        if request.user.role == User.Role.FINANCE_OFFICER or not request.user.can_manage_comms:
            return HttpResponseForbidden("You do not have permission to publish announcements.")

        title = request.POST.get("title", "").strip()
        body = request.POST.get("body", "").strip()
        hostel_id = request.POST.get("hostel", "").strip()
        event_at_raw = request.POST.get("event_at", "").strip()
        email_tenants = request.POST.get("email_tenants") == "on"

        if not title or not body:
            messages.error(request, "Announcement title and message are required.")
            return redirect("hostels:announcements")

        event_at = None
        if event_at_raw:
            try:
                naive_dt = datetime.fromisoformat(event_at_raw)
                event_at = timezone.make_aware(naive_dt, timezone.get_current_timezone())
            except ValueError:
                messages.error(request, "Provide a valid event date and time.")
                return redirect("hostels:announcements")

        hostel = Hostel.objects.filter(pk=hostel_id).first() if hostel_id else None
        ann = Announcement.objects.create(
            hostel=hostel,
            title=title,
            body=body,
            event_at=event_at,
            created_by=request.user,
        )
        from apps.notifications.models import SystemEvent, publish_event
        publish_event(
            "ANNOUNCEMENT",
            f"New notice: {ann.title}",
            audience=SystemEvent.Audience.ALL,
            hostel=hostel,
            actor=request.user,
            url="/announcements/",
            send_push=True,
        )

        emailed_count = 0
        if email_tenants:
            tenancies = Tenancy.objects.active().exclude(email="")
            if hostel:
                tenancies = tenancies.filter(room__hostel=hostel)
            emails = list(tenancies.values_list("email", flat=True).distinct())
            if emails:
                when_line = (
                    f"When: {timezone.localtime(event_at).strftime('%d %b %Y, %I:%M %p')}\n\n"
                    if event_at
                    else ""
                )
                send_mail(
                    subject=f"Hostel Notice: {ann.title}",
                    message=f"{when_line}{ann.body}\n\n- Hostel Manager",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=emails,
                    fail_silently=True,
                )
                emailed_count = len(emails)

        msg = f"Published notice '{ann.title}'."
        if emailed_count:
            msg += f" Emailed {emailed_count} resident(s)."
        messages.success(request, msg)
        return redirect("hostels:announcements")

    from apps.tenants.models import SecretaryTask

    announcements = Announcement.objects.select_related("hostel", "created_by").all()
    open_secretary_tasks = []
    if request.user.can_manage_comms and request.user.role != User.Role.FINANCE_OFFICER:
        open_secretary_tasks = list(
            SecretaryTask.objects.filter(status=SecretaryTask.Status.OPEN)
            .select_related("tenancy", "tenancy__room", "tenancy__room__hostel", "requested_by")
        )
    return render(
        request,
        "hostels/announcements.html",
        {
            "announcements": announcements,
            "hostels": hostels,
            "open_secretary_tasks": open_secretary_tasks,
            "can_publish_comms": request.user.can_manage_comms and request.user.role != User.Role.FINANCE_OFFICER,
        },
    )


@capability_required("can_manage_comms")
@require_POST
def toggle_announcement_view(request, pk):
    ann = get_object_or_404(Announcement, pk=pk)
    ann.is_active = not ann.is_active
    ann.save(update_fields=["is_active"])
    from apps.notifications.models import SystemEvent, publish_event
    publish_event(
        "ANNOUNCEMENT",
        f"Notice updated: {ann.title}",
        audience=SystemEvent.Audience.ALL,
        hostel=ann.hostel,
        actor=request.user,
        url="/announcements/",
    )
    messages.success(request, f"Notice '{ann.title}' updated.")
    return redirect("hostels:announcements")


@capability_required("can_manage_comms")
@require_POST
def delete_announcement_view(request, pk):
    if request.user.role == User.Role.FINANCE_OFFICER:
        return HttpResponseForbidden("Finance Officers cannot delete notices.")
    ann = get_object_or_404(Announcement, pk=pk)
    title = ann.title
    hostel = ann.hostel
    ann.delete()
    from apps.notifications.models import ActivityLog, SystemEvent, log_activity, publish_event
    log_activity(request.user, f"Deleted notice: {title}", category=ActivityLog.Category.GENERAL)
    publish_event(
        "ANNOUNCEMENT",
        f"Notice removed: {title}",
        audience=SystemEvent.Audience.ALL,
        hostel=hostel,
        actor=request.user,
        url="/announcements/",
    )
    messages.success(request, f"Notice '{title}' permanently deleted.")
    return redirect("hostels:announcements")
