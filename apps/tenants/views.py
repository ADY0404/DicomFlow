import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from apps.notifications.mailer import send_branded_email as send_mail
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.rbac import capability_required, safe_next_url, staff_required
from apps.hostels.models import Announcement, Hostel, Room
from apps.payments.models import DepositTransaction, PaymentMethod
from apps.tenants.forms import TenantRegistrationForm
from apps.tenants.models import (
    MaintenanceRequest,
    RenewalDecision,
    RoomInspection,
    SecretaryTask,
    Tenancy,
    normalize_ghana_phone,
)

User = get_user_model()


def _notify_registration(tenancy: Tenancy):
    if tenancy.email:
        send_mail(
            subject=f"Registration Confirmed — {tenancy.room.hostel.name}",
            message=(
                f"Hello {tenancy.full_name},\n\n"
                f"Your registration at {tenancy.room.hostel.name} (Room {tenancy.room.room_number}) "
                f"has been received.\n"
                f"Rent Due: GH₵ {tenancy.amount_due:,.2f}\n"
                f"Lease dates will be confirmed by hostel management.\n\n"
                f"Thank you."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[tenancy.email],
            fail_silently=True,
        )

    owner_emails = list(
        User.objects.filter(role__in=[User.Role.ADMIN, User.Role.OWNER], is_active=True).values_list("email", flat=True)
    )
    if owner_emails:
        send_mail(
            subject=f"New Tenant Registered: {tenancy.full_name} ({tenancy.room.hostel.name})",
            message=(
                f"New tenant registration:\n"
                f"Name: {tenancy.full_name}\n"
                f"Hostel: {tenancy.room.hostel.name}\n"
                f"Room: {tenancy.room.room_number}\n"
                f"Phone: {tenancy.phone_e164}\n"
                f"Rent Due: GH₵ {tenancy.amount_due:,.2f}\n"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=owner_emails,
            fail_silently=True,
        )


def _client_ip(request) -> str:
    xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return xff or request.META.get("REMOTE_ADDR", "unknown")


def register_view(request):
    from django.core.cache import cache

    hostels = Hostel.objects.filter(is_active=True)
    selected_hostel = None
    selected_floor = ""
    selected_room_id = ""
    rooms = Room.objects.none()

    if request.method == "POST":
        ip = _client_ip(request)
        rate_key = f"hf:reg_rate:{ip}"
        attempts = cache.get(rate_key, 0)
        form = TenantRegistrationForm(request.POST, request.FILES)
        hostel_id = request.POST.get("hostel")
        selected_floor = request.POST.get("floor", "")
        selected_room_id = request.POST.get("room", "")
        if hostel_id:
            selected_hostel = Hostel.objects.filter(pk=hostel_id, is_active=True).first()
            if selected_hostel:
                rooms = Room.objects.filter(hostel=selected_hostel, is_active=True).with_occupancy()
                if selected_hostel.has_multiple_floors and selected_floor:
                    rooms = rooms.filter(floor=selected_floor)

        if attempts >= 5:
            form.add_error(None, "Too many registration attempts from your network. Please wait 10 minutes and try again.")
            return render(
                request,
                "tenants/register.html",
                {
                    "form": form,
                    "hostels": hostels,
                    "selected_hostel": selected_hostel,
                    "selected_floor": selected_floor,
                    "selected_room_id": selected_room_id,
                    "floors": Room.Floor.choices,
                    "rooms": rooms,
                    "id_types": Tenancy.IDType.choices,
                },
                status=429,
            )

        if form.is_valid():
            cache.set(rate_key, attempts + 1, 600)
            room = form.cleaned_data["room"]
            tenancy = Tenancy.objects.create(
                room=room,
                full_name=form.cleaned_data["full_name"],
                profile_picture=form.cleaned_data.get("profile_picture"),
                phone_e164=form.cleaned_data["phone"],
                email=form.cleaned_data["email"].strip().lower(),
                guardian_contact=form.cleaned_data["guardian_contact"],
                id_type=form.cleaned_data["id_type"],
                id_number=form.cleaned_data["id_number"],
                start_date=None,
                end_date=None,
                amount_due=room.rent_per_person,  # Always server-locked from room
                is_confirmed=False,
            )
            _notify_registration(tenancy)
            return render(request, "tenants/register_success.html", {"tenancy": tenancy})
    else:
        form = TenantRegistrationForm()

    context = {
        "form": form,
        "hostels": hostels,
        "selected_hostel": selected_hostel,
        "selected_floor": selected_floor,
        "selected_room_id": selected_room_id,
        "floors": Room.Floor.choices,
        "rooms": rooms,
        "id_types": Tenancy.IDType.choices,
    }
    return render(request, "tenants/register.html", context)


def register_hostel_fields(request):
    hostel_id = request.GET.get("hostel")
    selected_hostel = Hostel.objects.filter(pk=hostel_id, is_active=True).first() if hostel_id else None
    rooms = Room.objects.none()
    if selected_hostel and not selected_hostel.has_multiple_floors:
        rooms = Room.objects.filter(hostel=selected_hostel, is_active=True).with_occupancy()

    return render(
        request,
        "tenants/partials/register_hostel_fields.html",
        {
            "selected_hostel": selected_hostel,
            "selected_floor": "",
            "selected_room_id": "",
            "floors": Room.Floor.choices,
            "rooms": rooms,
        },
    )


def register_rooms(request):
    hostel_id = request.GET.get("hostel")
    floor = request.GET.get("floor", "")
    selected_hostel = Hostel.objects.filter(pk=hostel_id, is_active=True).first() if hostel_id else None
    rooms = Room.objects.none()
    if selected_hostel:
        rooms = Room.objects.filter(hostel=selected_hostel, is_active=True).with_occupancy()
        if selected_hostel.has_multiple_floors:
            rooms = rooms.filter(floor=floor) if floor else Room.objects.none()

    return render(
        request,
        "tenants/partials/register_room_options.html",
        {
            "selected_hostel": selected_hostel,
            "selected_floor": floor,
            "selected_room_id": "",
            "rooms": rooms,
        },
    )


def _decorate_tenancy(t: Tenancy, today):
    t.payment_status = t.get_payment_status(t.amount_paid)
    t.is_overdue = bool(t.balance > 0 and t.end_date and t.end_date < today)
    t.days_remaining = (t.end_date - today).days if t.end_date else None
    t.is_expiring_soon = t.days_remaining is not None and 0 <= t.days_remaining <= 14
    t.wa_url = t.whatsapp_reminder_url(t.balance) if t.balance > 0 else ""
    t.progress_pct = (
        min(100, int((t.amount_paid / t.amount_due) * 100)) if t.amount_due > 0 else 100
    )
    return t


@login_required
def tenant_list_view(request):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")
    today = timezone.localdate()
    status_filter = request.GET.get("filter", "all")
    hostel_id = request.GET.get("hostel", "")
    query = request.GET.get("q", "").strip()
    allowed_hostels = request.user.accessible_hostels()

    qs = Tenancy.objects.filter(room__hostel__in=allowed_hostels).select_related("room", "room__hostel").with_financials()

    if status_filter == "archived":
        qs = qs.filter(status=Tenancy.Status.ARCHIVED)
    else:
        qs = qs.filter(status=Tenancy.Status.ACTIVE)

    if hostel_id:
        qs = qs.filter(room__hostel_id=hostel_id)

    if query:
        qs = qs.filter(
            Q(full_name__icontains=query)
            | Q(phone_e164__icontains=query)
            | Q(room__room_number__icontains=query)
            | Q(room__hostel__name__icontains=query)
        )

    if status_filter == "debtors":
        qs = qs.filter(Q(balance__gt=0) | Q(deposit_balance__gt=0) | Q(damage_balance_total__gt=0))
    elif status_filter == "overdue":
        qs = qs.filter(balance__gt=0, end_date__lt=today)
    elif status_filter == "expiring":
        qs = qs.filter(end_date__gte=today, end_date__lte=today + timedelta(days=14))
    elif status_filter == "completed":
        qs = qs.filter(balance__lte=0)

    from django.core.paginator import Paginator

    page_obj = Paginator(qs, 30).get_page(request.GET.get("page"))
    tenancies = [_decorate_tenancy(t, today) for t in page_obj.object_list]

    context = {
        "tenancies": tenancies,
        "page_obj": page_obj,
        "hostels": allowed_hostels,
        "status_filter": status_filter,
        "selected_hostel_id": hostel_id,
        "query": query,
    }
    if request.headers.get("HX-Request") and not request.headers.get("HX-Boosted"):
        return render(request, "tenants/partials/tenant_cards.html", context)
    return render(request, "tenants/list.html", context)


@login_required
def tenant_detail_view(request, pk):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")
    today = timezone.localdate()
    tenancy = get_object_or_404(
        Tenancy.objects.select_related("room", "room__hostel").with_financials(),
        pk=pk,
    )
    if not request.user.can_access_hostel(tenancy.room.hostel_id):
        return HttpResponseForbidden("You do not have access to this hostel's residents.")
    tenancy = _decorate_tenancy(tenancy, today)
    payments = tenancy.payments.select_related("received_by").all()
    deposits = tenancy.deposit_transactions.select_related("recorded_by").all()
    inspections = tenancy.inspections.select_related("inspected_by", "voided_by").all()
    pending_portal_payments = tenancy.online_attempts.filter(
        provider="PORTAL_SUBMISSION", status="PENDING"
    ).order_by("-created_at")
    all_rooms = Room.objects.filter(is_active=True).select_related("hostel").order_by(
        "hostel__name", "floor", "room_number"
    )

    return render(
        request,
        "tenants/detail.html",
        {
            "tenancy": tenancy,
            "payments": payments,
            "deposits": deposits,
            "inspections": inspections,
            "pending_portal_payments": pending_portal_payments,
            "all_rooms": all_rooms,
            "payment_methods": PaymentMethod.choices,
            "inspection_types": RoomInspection.InspectionType.choices,
            "today": today,
            "default_lease_end": today + timedelta(days=365),
            "suggested_renew_start": (tenancy.end_date + timedelta(days=1)) if tenancy.end_date else today,
            "suggested_renew_end": (tenancy.end_date + timedelta(days=365)) if tenancy.end_date else (today + timedelta(days=365)),
        },
    )


@capability_required("can_manage_tenants")
@require_POST
def confirm_registration_view(request, pk):
    tenancy = get_object_or_404(Tenancy.objects.select_related("room", "room__hostel"), pk=pk)
    if not request.user.can_access_hostel(tenancy.room.hostel_id):
        return HttpResponseForbidden("You do not have access to this hostel's residents.")
    if not tenancy.is_confirmed:
        room_occ = Room.objects.with_occupancy().get(pk=tenancy.room_id)
        if room_occ.vacancies <= 0:
            messages.error(
                request,
                f"Room {room_occ.room_number} is already at full capacity ({room_occ.active_occupants}/{room_occ.capacity}). "
                f"Transfer or increase room capacity before confirming.",
            )
            return redirect("tenants:detail", pk=pk)
    submitted_email = (request.POST.get("email") or tenancy.email or "").strip().lower()
    if not submitted_email:
        messages.error(request, "Please enter a valid email address before confirming registration.")
        return redirect("tenants:detail", pk=pk)

    temp_password = secrets.token_urlsafe(8)
    existing_user = User.objects.filter(email__iexact=submitted_email).first()
    if existing_user:
        if not existing_user.is_tenant:
            messages.error(request, "That email belongs to a staff account. Use a tenant email address.")
            return redirect("tenants:detail", pk=pk)
        tenant_user = existing_user
        tenant_user.full_name = tenancy.full_name
        tenant_user.phone_e164 = tenancy.phone_e164
        tenant_user.is_active = True
        tenant_user.set_password(temp_password)
        tenant_user.save(update_fields=["full_name", "phone_e164", "is_active", "password"])
    else:
        tenant_user = User.objects.create_user(
            email=submitted_email,
            password=temp_password,
            full_name=tenancy.full_name,
            phone_e164=tenancy.phone_e164,
            role=User.Role.TENANT,
        )

    tenancy.email = submitted_email
    tenancy.user = tenant_user
    tenancy.is_confirmed = True
    tenancy.status = Tenancy.Status.ACTIVE
    tenancy.save(update_fields=["email", "user", "is_confirmed", "status"])

    login_url = request.build_absolute_uri(reverse("tenants:portal_login"))
    send_mail(
        subject=f"Your Tenant Portal Login Details - {tenancy.room.hostel.name}",
        message=(
            f"Hello {tenancy.full_name},\n\n"
            f"Your registration at {tenancy.room.hostel.name} (Room {tenancy.room.room_number}) "
            f"has been confirmed by management.\n\n"
            f"You can now sign in to your Tenant Portal to check your balance, make payments, "
            f"download receipts, and report maintenance issues:\n\n"
            f"Login URL: {login_url}\n"
            f"Email: {submitted_email}\n"
            f"Password: {temp_password}\n\n"
            f"Please keep your login details private.\n"
            f"Hostel Management"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[submitted_email],
        fail_silently=True,
    )
    messages.success(
        request,
        f"Registration confirmed for {tenancy.full_name}. Tenant account created and login details emailed to {submitted_email}.",
    )
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_tenants")
@require_POST
def set_lease_dates_view(request, pk):
    tenancy = get_object_or_404(Tenancy, pk=pk)
    from datetime import date
    try:
        start_date = date.fromisoformat(request.POST.get("start_date", ""))
        end_date = date.fromisoformat(request.POST.get("end_date", ""))
    except ValueError:
        messages.error(request, "Please provide valid lease start and end dates.")
        return redirect("tenants:detail", pk=pk)

    if end_date < start_date:
        messages.error(request, "Lease end date cannot be earlier than start date.")
        return redirect("tenants:detail", pk=pk)

    tenancy.start_date = start_date
    tenancy.end_date = end_date
    tenancy.save(update_fields=["start_date", "end_date"])
    messages.success(
        request,
        f"Lease duration set for {tenancy.full_name}: {start_date.strftime('%d %b %Y')} to {end_date.strftime('%d %b %Y')}.",
    )
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_tenants")
@require_POST
def renew_tenancy_view(request, pk):
    old = get_object_or_404(Tenancy.objects.select_related("room"), pk=pk)
    new_room_id = request.POST.get("room") or old.room_id
    new_room = get_object_or_404(Room, pk=new_room_id, is_active=True)
    start_date_str = request.POST.get("start_date", "")
    end_date_str = request.POST.get("end_date", "")
    archive_old = request.POST.get("archive_old") == "on"

    try:
        from datetime import date
        start_date = date.fromisoformat(start_date_str)
        end_date = date.fromisoformat(end_date_str)
    except ValueError:
        messages.error(request, "Provide valid renewal start and end dates.")
        return redirect("tenants:detail", pk=pk)

    if end_date < start_date:
        messages.error(request, "Renewal end date cannot be earlier than start date.")
        return redirect("tenants:detail", pk=pk)

    if archive_old and old.status == Tenancy.Status.ACTIVE:
        old.status = Tenancy.Status.ARCHIVED
        old.archived_at = timezone.now()
        old.save(update_fields=["status", "archived_at"])

    if Tenancy.objects.filter(
        room=new_room, normalized_name=old.normalized_name, status=Tenancy.Status.ACTIVE
    ).exists():
        messages.error(
            request,
            "An active tenancy with this name already exists in that room. "
            "Check 'Archive current lease' to renew in the same room.",
        )
        return redirect("tenants:detail", pk=pk)

    renewed = Tenancy.objects.create(
        user=old.user,
        room=new_room,
        full_name=old.full_name,
        profile_picture=old.profile_picture,
        phone_e164=old.phone_e164,
        email=old.email,
        guardian_contact=old.guardian_contact,
        id_type=old.id_type,
        id_number=old.id_number,
        start_date=start_date,
        end_date=end_date,
        is_confirmed=True,
        amount_due=new_room.rent_per_person,
        notes=f"Renewed from lease ending {old.end_date}.",
    )
    messages.success(request, f"Lease renewed for {renewed.full_name} in Room {new_room.room_number}.")
    return redirect("tenants:detail", pk=renewed.pk)


@login_required
@require_POST
def transfer_room_view(request, pk):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can transfer tenants between rooms.")

    tenancy = get_object_or_404(Tenancy.objects.select_related("room", "room__hostel"), pk=pk)
    new_room = get_object_or_404(Room.objects.select_related("hostel"), pk=request.POST.get("room"))
    update_rent = request.POST.get("update_rent") == "on"

    if new_room.pk == tenancy.room_id:
        messages.warning(request, "Tenant is already in that room.")
        return redirect("tenants:detail", pk=pk)

    dest_occ = Room.objects.with_occupancy().get(pk=new_room.pk)
    if dest_occ.vacancies <= 0:
        messages.error(
            request,
            f"Room {new_room.room_number} is already at full capacity ({dest_occ.active_occupants}/{dest_occ.capacity}).",
        )
        return redirect("tenants:detail", pk=pk)

    if Tenancy.objects.filter(
        room=new_room, normalized_name=tenancy.normalized_name, status=Tenancy.Status.ACTIVE
    ).exclude(pk=tenancy.pk).exists():
        messages.error(request, "Another active tenancy with this name already exists in the destination room.")
        return redirect("tenants:detail", pk=pk)

    old_label = f"{tenancy.room.hostel.name} Rm {tenancy.room.room_number}"
    tenancy.room = new_room
    fields = ["room", "notes"]
    if update_rent:
        tenancy.amount_due = new_room.rent_per_person
        fields.append("amount_due")
    tenancy.notes = (
        f"{tenancy.notes}\n[Transferred from {old_label} to {new_room.hostel.name} Rm {new_room.room_number}]"
    ).strip()
    tenancy.save(update_fields=fields)
    messages.success(request, f"Transferred {tenancy.full_name} to {new_room.hostel.name} Room {new_room.room_number}.")
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_tenants")
@require_POST
def log_inspection_view(request, pk):
    tenancy = get_object_or_404(Tenancy.objects.with_financials(), pk=pk)
    insp_type = request.POST.get("inspection_type", RoomInspection.InspectionType.CHECK_IN)
    if insp_type not in (RoomInspection.InspectionType.CHECK_IN, RoomInspection.InspectionType.CHECK_OUT):
        insp_type = RoomInspection.InspectionType.CHECK_IN

    try:
        keys_count = max(0, int(request.POST.get("keys_count", "1")))
    except ValueError:
        keys_count = 1

    try:
        damage_charge = max(Decimal("0.00"), Decimal(request.POST.get("damage_charge", "0") or "0"))
    except Exception:
        damage_charge = Decimal("0.00")

    notes = request.POST.get("notes", "").strip()
    deduct_from_deposit = request.POST.get("deduct_from_deposit") == "on"
    damage_paid = Decimal("0.00")

    inspection = RoomInspection.objects.create(
        tenancy=tenancy,
        inspection_type=insp_type,
        keys_count=keys_count,
        fan_ok=request.POST.get("fan_ok") == "on",
        lights_ok=request.POST.get("lights_ok") == "on",
        lock_ok=request.POST.get("lock_ok") == "on",
        mattress_ok=request.POST.get("mattress_ok") == "on",
        walls_ok=request.POST.get("walls_ok") == "on",
        damage_charge=damage_charge,
        damage_paid=Decimal("0.00"),
        notes=notes,
        inspected_by=request.user,
    )

    if damage_charge > 0 and deduct_from_deposit and tenancy.deposit_held > 0:
        covered = min(damage_charge, tenancy.deposit_held)
        DepositTransaction.objects.create(
            tenancy=tenancy,
            inspection=inspection,
            tx_type=DepositTransaction.TxType.RETAINED,
            amount=covered,
            method=PaymentMethod.CASH,
            recorded_by=request.user,
            notes=f"Auto-deducted for {insp_type.replace('_', '-').title()} inspection: {notes or 'Room damages'}",
        )
        damage_paid = covered
        inspection.damage_paid = damage_paid
        inspection.save(update_fields=["damage_paid"])
    msg = f"Logged {insp_type.replace('_', '-').title()} inspection for {tenancy.full_name}."
    if damage_charge > 0:
        msg += f" Billed GH₵ {damage_charge:,.2f}"
        if damage_paid > 0:
            msg += f" (GH₵ {damage_paid:,.2f} deducted from deposit)."
        else:
            msg += "."
    messages.success(request, msg)
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_finance")
@require_POST
def bill_deposit_view(request, pk):
    tenancy = get_object_or_404(Tenancy, pk=pk)
    try:
        deposit_due = Decimal(request.POST.get("deposit_due", "0"))
    except Exception:
        messages.error(request, "Enter a valid security deposit amount.")
        return redirect("tenants:detail", pk=pk)

    if deposit_due < 0:
        messages.error(request, "Security deposit cannot be negative.")
        return redirect("tenants:detail", pk=pk)

    tenancy.deposit_due = deposit_due
    tenancy.save(update_fields=["deposit_due"])
    messages.success(request, f"Security deposit billed to {tenancy.full_name}: GH₵ {deposit_due:,.2f}.")
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_finance")
@require_POST
def pay_inspection_charge_view(request, pk, inspection_pk):
    tenancy = get_object_or_404(Tenancy.objects.with_financials(), pk=pk)
    inspection = get_object_or_404(RoomInspection, pk=inspection_pk, tenancy=tenancy)
    if inspection.is_voided:
        messages.error(request, "Cannot record payment on a voided inspection.")
        return redirect("tenants:detail", pk=pk)
    remaining = inspection.damage_balance

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        messages.error(request, "Enter a valid payment amount.")
        return redirect("tenants:detail", pk=pk)

    if amount <= 0 or amount > remaining:
        messages.error(request, f"Payment must be between GH₵ 0.01 and GH₵ {remaining:,.2f}.")
        return redirect("tenants:detail", pk=pk)

    source = request.POST.get("source", "DIRECT")
    if source == "DEPOSIT":
        if amount > tenancy.deposit_held:
            messages.error(request, f"Only GH₵ {tenancy.deposit_held:,.2f} is held in deposit.")
            return redirect("tenants:detail", pk=pk)
        DepositTransaction.objects.create(
            tenancy=tenancy,
            inspection=inspection,
            tx_type=DepositTransaction.TxType.RETAINED,
            amount=amount,
            method=PaymentMethod.CASH,
            recorded_by=request.user,
            notes=f"Retained for inspection damage bill ({inspection.inspected_at.strftime('%d %b %Y')})",
        )

    inspection.damage_paid += amount
    inspection.save(update_fields=["damage_paid"])
    messages.success(request, f"Recorded GH₵ {amount:,.2f} toward inspection damage bill.")
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_finance")
@require_POST
def void_inspection_view(request, pk, inspection_pk):
    tenancy = get_object_or_404(Tenancy, pk=pk)
    inspection = get_object_or_404(RoomInspection, pk=inspection_pk, tenancy=tenancy)
    reason = request.POST.get("reason", "").strip()

    if inspection.is_voided:
        messages.warning(request, "This inspection billing is already voided.")
        return redirect("tenants:detail", pk=pk)

    if not reason:
        messages.error(request, "Please provide a reason before removing or voiding an inspection billing.")
        return redirect("tenants:detail", pk=pk)

    # Restore any security deposit amount that was retained/deducted for this inspection
    linked_retentions = inspection.deposit_transactions.filter(tx_type=DepositTransaction.TxType.RETAINED)
    restored_total = sum((tx.amount for tx in linked_retentions), Decimal("0.00"))
    linked_retentions.delete()

    inspection.is_voided = True
    inspection.void_reason = reason[:255]
    inspection.voided_by = request.user
    inspection.voided_at = timezone.now()
    inspection.save(update_fields=["is_voided", "void_reason", "voided_by", "voided_at"])

    msg = f"Inspection billing voided ({reason})."
    if restored_total > 0:
        msg += f" Restored GH₵ {restored_total:,.2f} back to deposit held."
    messages.success(request, msg)
    return redirect("tenants:detail", pk=pk)


def _decorate_portal_tab(action: str) -> str:
    if action in ("renewal_stay", "renewal_leave"):
        return "renewal"
    if action == "create_ticket":
        return "issue"
    return "payments"


@capability_required("can_manage_finance")
@require_POST
def settle_deposit_view(request, pk):
    tenancy = get_object_or_404(Tenancy.objects.with_financials(), pk=pk)
    tx_type = request.POST.get("tx_type")
    method = request.POST.get("method", PaymentMethod.CASH)
    notes = request.POST.get("notes", "").strip()

    try:
        amount = Decimal(request.POST.get("amount", "0"))
    except Exception:
        messages.error(request, "Invalid deposit amount.")
        return redirect("tenants:detail", pk=pk)

    if tx_type not in (DepositTransaction.TxType.REFUNDED, DepositTransaction.TxType.RETAINED):
        messages.error(request, "Invalid settlement action.")
        return redirect("tenants:detail", pk=pk)

    if amount <= 0 or amount > tenancy.deposit_held:
        messages.error(
            request,
            f"Amount must be between GH₵ 0.01 and GH₵ {tenancy.deposit_held:,.2f}.",
        )
        return redirect("tenants:detail", pk=pk)

    DepositTransaction.objects.create(
        tenancy=tenancy,
        tx_type=tx_type,
        amount=amount,
        method=method,
        recorded_by=request.user,
        notes=notes,
    )
    messages.success(request, f"Deposit settlement of GH₵ {amount:,.2f} recorded.")
    return redirect("tenants:detail", pk=pk)


@capability_required("can_manage_finance")
@require_POST
def override_rent_view(request, pk):
    tenancy = get_object_or_404(Tenancy, pk=pk)
    note = request.POST.get("note", "").strip()
    try:
        new_rent = Decimal(request.POST.get("amount_due", "0"))
    except Exception:
        messages.error(request, "Invalid rent amount.")
        return redirect("tenants:detail", pk=pk)

    if new_rent < 0:
        messages.error(request, "Rent amount cannot be negative.")
        return redirect("tenants:detail", pk=pk)

    tenancy.amount_due = new_rent
    tenancy.is_custom_rent = True
    if note:
        tenancy.notes = f"{tenancy.notes}\n[Rent override to GH₵ {new_rent:,.2f}] {note}".strip()
    tenancy.save(update_fields=["amount_due", "is_custom_rent", "notes"])
    messages.success(request, f"Rent updated to GH₵ {new_rent:,.2f}.")
    return redirect("tenants:detail", pk=pk)


def _find_tenant_tenancy(user):
    """Locate the signed-in tenant's tenancy robustly and auto-link user FK if matched by email/phone."""
    base_qs = Tenancy.objects.select_related("room", "room__hostel").with_financials()
    email = (user.email or "").strip()
    phone = (getattr(user, "phone_e164", "") or "").strip()

    # 1. Active tenancy directly linked to this user
    tenancy = base_qs.filter(status=Tenancy.Status.ACTIVE, user=user).order_by("-created_at").first()
    if tenancy:
        return tenancy

    # 2. Active tenancy matching email (case-insensitive)
    if email:
        tenancy = base_qs.filter(status=Tenancy.Status.ACTIVE, email__iexact=email).order_by("-created_at").first()
        if tenancy:
            if tenancy.user_id != user.id:
                Tenancy.objects.filter(pk=tenancy.pk).update(user=user)
                tenancy.user = user
            return tenancy

    # 3. Active tenancy matching phone number
    if phone:
        tenancy = base_qs.filter(status=Tenancy.Status.ACTIVE, phone_e164=phone).order_by("-created_at").first()
        if tenancy:
            if tenancy.user_id != user.id:
                Tenancy.objects.filter(pk=tenancy.pk).update(user=user)
                tenancy.user = user
            return tenancy

    # 4. Fallback: most recent tenancy (including archived) linked to this user or email
    q = Q(user=user)
    if email:
        q |= Q(email__iexact=email)
    return base_qs.filter(q).order_by("-created_at").first()


def tenant_portal_view(request):
    """Authenticated Tenant Portal: balances, online payments & receipts, maintenance tickets, and Stay/Leave renewal."""
    if not request.user.is_authenticated or not getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal_login")

    tenancy = _find_tenant_tenancy(request.user)
    payments = []
    deposit_transactions = []
    billed_inspections = []
    completed_portal_receipts = []
    pending_portal_payments = []
    tickets = []
    renewal_decision = None
    room_grid_groups = []
    lookup_error = ""
    ticket_success = ""
    renewal_success = ""
    active_tab = request.GET.get("tab", "payments")

    if tenancy:
        tenancy = _decorate_tenancy(tenancy, timezone.localdate())
        renewal_decision = RenewalDecision.objects.filter(tenancy=tenancy).first()
        can_choose_renewal = (
            (tenancy.days_remaining is not None and tenancy.days_remaining <= 31)
            or renewal_decision is not None
        )
        action = request.POST.get("action", "") if request.method == "POST" else ""
        if action:
            active_tab = _decorate_portal_tab(action)

        if action == "create_ticket":
            title = request.POST.get("title", "").strip()
            description = request.POST.get("description", "").strip()
            priority = request.POST.get("priority", MaintenanceRequest.Priority.MEDIUM)
            photo = request.FILES.get("photo")
            if title and description:
                tk = MaintenanceRequest.objects.create(
                    tenancy=tenancy,
                    title=title,
                    description=description,
                    priority=priority,
                    photo=photo,
                )
                from apps.notifications.models import SystemEvent, publish_event
                publish_event(
                    "MAINTENANCE",
                    f"New {tk.get_priority_display()} maintenance ticket: {tk.title} ({tenancy.room.room_number})",
                    audience=SystemEvent.Audience.STAFF,
                    hostel=tenancy.room.hostel,
                    actor=request.user,
                    url="/maintenance/",
                    send_push=True,
                )
                ticket_success = "Your maintenance request has been submitted to management."

        elif action == "confirm_ticket":
            ticket_id = request.POST.get("ticket_id")
            feedback = request.POST.get("tenant_feedback", "").strip()[:255]
            tk = MaintenanceRequest.objects.filter(
                pk=ticket_id,
                tenancy=tenancy,
                status=MaintenanceRequest.Status.RESOLVED,
            ).first()
            if tk:
                tk.tenant_confirmed_at = timezone.now()
                tk.tenant_feedback = feedback
                tk.save(update_fields=["tenant_confirmed_at", "tenant_feedback"])
                from apps.notifications.models import SystemEvent, publish_event
                publish_event(
                    "MAINTENANCE",
                    f"{tenancy.full_name} confirmed repair: {tk.title}",
                    audience=SystemEvent.Audience.STAFF,
                    hostel=tenancy.room.hostel,
                    actor=request.user,
                    url="/maintenance/",
                )
                ticket_success = f"Confirmed repair for '{tk.title}'. Thank you for your feedback!"

        elif action == "renewal_stay":
            if not can_choose_renewal:
                lookup_error = "Renewal selection opens within 1 month (31 days) of your lease end date."
            else:
                chosen_room_id = request.POST.get("preferred_room")
                chosen_room = (
                    Room.objects.filter(
                        pk=chosen_room_id,
                        hostel=tenancy.room.hostel,
                        is_active=True,
                    )
                    .select_related("hostel")
                    .with_occupancy()
                    .first()
                )
                if not chosen_room:
                    lookup_error = f"Please select an available room in {tenancy.room.hostel.name}."
                elif chosen_room.vacancies <= 0 and chosen_room.pk != tenancy.room_id:
                    lookup_error = f"Room {chosen_room.room_number} is currently full. Please choose an available room."
                else:
                    renewal_decision, _ = RenewalDecision.objects.update_or_create(
                        tenancy=tenancy,
                        defaults={
                            "decision": RenewalDecision.Decision.STAY,
                            "preferred_room": chosen_room,
                            "status": RenewalDecision.Status.PENDING,
                            "notes": request.POST.get("renewal_notes", "").strip(),
                        },
                    )
                    renewal_success = (
                        f"Renewal request saved: staying in {chosen_room.hostel.name} "
                        f"Room {chosen_room.room_number} (GH₵ {chosen_room.rent_per_person:,.2f})."
                    )

        elif action == "renewal_leave":
            if not can_choose_renewal:
                lookup_error = "Move-out selection opens within 1 month (31 days) of your lease end date."
            elif tenancy.balance <= 0:
                RenewalDecision.objects.update_or_create(
                    tenancy=tenancy,
                    defaults={
                        "decision": RenewalDecision.Decision.LEAVE,
                        "preferred_room": None,
                        "status": RenewalDecision.Status.PROCESSED,
                        "processed_at": timezone.now(),
                        "notes": "Resident opted out (paid in full, auto-removed from current residents).",
                    },
                )
                tenancy.status = Tenancy.Status.ARCHIVED
                tenancy.archived_at = timezone.now()
                tenancy.save(update_fields=["status", "archived_at"])
                renewal_success = (
                    "Your move-out notice has been processed and your name has been "
                    "removed from current residents. Thank you for staying with us."
                )
                tenancy = None
            else:
                renewal_decision, _ = RenewalDecision.objects.update_or_create(
                    tenancy=tenancy,
                    defaults={
                        "decision": RenewalDecision.Decision.LEAVE,
                        "preferred_room": None,
                        "status": RenewalDecision.Status.PENDING,
                        "notes": "Resident opted out with outstanding balance.",
                    },
                )
                renewal_success = (
                    f"Move-out notice recorded. Management will remove your name from current "
                    f"residents once your remaining balance of GH₵ {tenancy.balance:,.2f} is cleared."
                )

        if tenancy:
            payments = tenancy.payments.filter(is_voided=False).select_related("received_by")
            deposit_transactions = tenancy.deposit_transactions.all()
            billed_inspections = tenancy.inspections.filter(is_voided=False, damage_charge__gt=0)
            completed_portal_receipts = tenancy.online_attempts.filter(
                status="SUCCESS",
                category__in=["DEPOSIT", "DAMAGE"],
            ).order_by("-verified_at", "-created_at")
            pending_portal_payments = tenancy.online_attempts.filter(
                provider="PORTAL_SUBMISSION", status="PENDING"
            ).order_by("-created_at")
            tickets = tenancy.maintenance_requests.all()
            renewal_decision = RenewalDecision.objects.filter(tenancy=tenancy).first()

            # Only show rooms in the resident's own hostel
            hostel_rooms = list(
                Room.objects.filter(hostel=tenancy.room.hostel, is_active=True)
                .select_related("hostel")
                .with_occupancy()
                .order_by("floor", "room_number")
            )
            room_grid_groups = [(tenancy.room.hostel, hostel_rooms)]

    announcements = Announcement.objects.filter(is_active=True)
    if tenancy:
        announcements = announcements.filter(Q(hostel__isnull=True) | Q(hostel=tenancy.room.hostel))
    else:
        announcements = announcements.filter(hostel__isnull=True)

    from apps.hostels.models import SiteConfiguration
    from apps.tenants.checkin import build_checkin_verify_url
    from apps.tenants.models import ResidentPoll, RoomSwapRequest

    cfg = SiteConfiguration.get_solo()
    checkin_verify_url = (
        build_checkin_verify_url(request, tenancy)
        if tenancy and tenancy.is_confirmed and cfg.enable_checkin_qr
        else ""
    )
    swap_rooms = []
    swap_requests = []
    if tenancy and tenancy.is_confirmed and cfg.enable_room_swaps:
        swap_rooms = list(
            Room.objects.filter(hostel=tenancy.room.hostel, is_active=True)
            .exclude(pk=tenancy.room_id)
            .with_occupancy()
            .order_by("floor", "room_number")
        )
        swap_requests = list(
            RoomSwapRequest.objects.filter(tenancy=tenancy).select_related("target_room")[:5]
        )
    active_polls = []
    if tenancy and cfg.enable_resident_polls:
        active_polls = list(
            ResidentPoll.objects.filter(is_active=True)
            .filter(Q(hostel__isnull=True) | Q(hostel=tenancy.room.hostel))[:5]
        )

    return render(
        request,
        "tenants/portal.html",
        {
            "tenancy": tenancy,
            "checkin_verify_url": checkin_verify_url,
            "swap_rooms": swap_rooms,
            "swap_requests": swap_requests,
            "active_polls": active_polls,
            "payments": payments,
            "deposit_transactions": deposit_transactions,
            "billed_inspections": billed_inspections,
            "completed_portal_receipts": completed_portal_receipts,
            "pending_portal_payments": pending_portal_payments,
            "payment_submitted": request.GET.get("payment_submitted") == "1",
            "payment_paid": request.GET.get("payment_paid") == "1",
            "payment_error": request.GET.get("payment_error", ""),
            "tickets": tickets,
            "renewal_decision": renewal_decision,
            "show_renewal_section": bool(
                tenancy
                and (
                    (tenancy.days_remaining is not None and tenancy.days_remaining <= 31)
                    or renewal_decision is not None
                )
            ),
            "active_tab": active_tab if active_tab in ("payments", "pay", "checkin", "swap", "polls", "renewal", "issue") else "payments",
            "room_grid_groups": room_grid_groups,
            "announcements": announcements[:5],
            "paystack_enabled": bool(settings.PAYSTACK_SECRET_KEY),
            "lookup_error": lookup_error,
            "ticket_success": ticket_success,
            "renewal_success": renewal_success,
            "priorities": MaintenanceRequest.Priority.choices,
        },
    )


@login_required
def renewals_queue_view(request):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")
    allowed_hostels = request.user.accessible_hostels()
    decisions = list(
        RenewalDecision.objects.filter(tenancy__room__hostel__in=allowed_hostels).select_related(
            "tenancy",
            "tenancy__room",
            "tenancy__room__hostel",
            "preferred_room",
            "preferred_room__hostel",
        )
        .order_by("status", "-submitted_at")
    )
    if request.user.role == User.Role.FINANCE_OFFICER:
        tenancy_ids = [d.tenancy_id for d in decisions]
        fin_map = {
            t.pk: t
            for t in Tenancy.objects.filter(pk__in=tenancy_ids).with_financials()
        }
        filtered = []
        for d in decisions:
            if d.decision == RenewalDecision.Decision.LEAVE:
                fin = fin_map.get(d.tenancy_id)
                is_billed = bool(
                    fin
                    and (
                        fin.balance > 0
                        or fin.deposit_balance > 0
                        or fin.damage_billed > 0
                        or fin.damage_balance_total > 0
                    )
                )
                if not is_billed:
                    continue
            filtered.append(d)
        decisions = filtered

    today = timezone.localdate()
    return render(
        request,
        "tenants/renewals.html",
        {
            "decisions": decisions,
            "default_start": today,
            "default_end": today + timedelta(days=365),
        },
    )


@capability_required("can_manage_tenants")
@require_POST
def process_renewal_decision_view(request, pk):
    decision = get_object_or_404(
        RenewalDecision.objects.select_related("tenancy", "tenancy__room", "preferred_room"),
        pk=pk,
    )
    tenancy = decision.tenancy
    decision_action = request.POST.get("decision_action", "approve")

    if decision_action == "reject":
        reason = request.POST.get("reject_reason", "").strip()
        decision.status = RenewalDecision.Status.REJECTED
        decision.processed_at = timezone.now()
        if reason:
            decision.notes = f"{decision.notes}\n[Rejected] {reason}".strip()
        decision.save(update_fields=["status", "processed_at", "notes"])
        messages.info(request, f"Rejected renewal request for {tenancy.full_name}.")
        return redirect("tenants:renewals")

    if decision.decision == RenewalDecision.Decision.LEAVE:
        tenancy.status = Tenancy.Status.ARCHIVED
        tenancy.archived_at = timezone.now()
        tenancy.save(update_fields=["status", "archived_at"])
        decision.status = RenewalDecision.Status.PROCESSED
        decision.processed_at = timezone.now()
        decision.save(update_fields=["status", "processed_at"])
        messages.success(request, f"Removed {tenancy.full_name} from current residents (archived).")
        return redirect("tenants:renewals")

    # Decision == STAY: approve & create new tenancy in preferred room
    from datetime import date
    try:
        start_date = date.fromisoformat(request.POST.get("start_date", ""))
        end_date = date.fromisoformat(request.POST.get("end_date", ""))
    except ValueError:
        messages.error(request, "Provide valid start and end dates to approve renewal.")
        return redirect("tenants:renewals")

    target_room = decision.preferred_room or tenancy.room
    tenancy.status = Tenancy.Status.ARCHIVED
    tenancy.archived_at = timezone.now()
    tenancy.save(update_fields=["status", "archived_at"])

    renewed = Tenancy.objects.create(
        user=tenancy.user,
        room=target_room,
        full_name=tenancy.full_name,
        profile_picture=tenancy.profile_picture,
        phone_e164=tenancy.phone_e164,
        email=tenancy.email,
        guardian_contact=tenancy.guardian_contact,
        id_type=tenancy.id_type,
        id_number=tenancy.id_number,
        start_date=start_date,
        end_date=end_date,
        amount_due=target_room.rent_per_person,
        is_confirmed=True,
        notes=f"Renewed from lease ending {tenancy.end_date}.",
    )
    decision.status = RenewalDecision.Status.PROCESSED
    decision.processed_at = timezone.now()
    decision.save(update_fields=["status", "processed_at"])
    messages.success(
        request,
        f"Approved renewal for {renewed.full_name} in {target_room.hostel.name} Room {target_room.room_number}.",
    )
    return redirect("tenants:renewals")


@capability_required("can_manage_tenants")
def maintenance_list_view(request):
    status_filter = request.GET.get("status", "all")
    priority_filter = request.GET.get("priority", "all")
    hostel_id = request.GET.get("hostel", "")
    allowed_hostels = request.user.accessible_hostels()

    qs = MaintenanceRequest.objects.filter(tenancy__room__hostel__in=allowed_hostels).select_related(
        "tenancy", "tenancy__room", "tenancy__room__hostel", "tenancy__user"
    )
    if status_filter in (
        MaintenanceRequest.Status.OPEN,
        MaintenanceRequest.Status.IN_PROGRESS,
        MaintenanceRequest.Status.RESOLVED,
    ):
        qs = qs.filter(status=status_filter)
    if priority_filter in (
        MaintenanceRequest.Priority.LOW,
        MaintenanceRequest.Priority.MEDIUM,
        MaintenanceRequest.Priority.HIGH,
        MaintenanceRequest.Priority.URGENT,
    ):
        qs = qs.filter(priority=priority_filter)
    if hostel_id:
        qs = qs.filter(tenancy__room__hostel_id=hostel_id)

    from django.core.paginator import Paginator

    page_obj = Paginator(qs, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "tenants/maintenance.html",
        {
            "tickets": page_obj.object_list,
            "page_obj": page_obj,
            "hostels": allowed_hostels,
            "status_filter": status_filter,
            "priority_filter": priority_filter,
            "selected_hostel_id": hostel_id,
            "statuses": MaintenanceRequest.Status.choices,
            "priorities": MaintenanceRequest.Priority.choices,
        },
    )


@capability_required("can_manage_tenants")
@require_POST
def maintenance_update_view(request, pk):
    ticket = get_object_or_404(
        MaintenanceRequest.objects.select_related("tenancy", "tenancy__room", "tenancy__room__hostel", "tenancy__user"),
        pk=pk,
    )
    new_status = request.POST.get("status", ticket.status)
    new_priority = request.POST.get("priority", ticket.priority)
    notes = request.POST.get("resolution_notes", "").strip()
    technician = request.POST.get("assigned_technician", "").strip()[:120]
    tech_phone = request.POST.get("technician_phone", "").strip()[:30]
    log_as_expense = request.POST.get("log_as_expense") == "on"
    try:
        repair_cost = max(Decimal("0.00"), Decimal(request.POST.get("repair_cost", "0") or "0"))
    except Exception:
        repair_cost = ticket.repair_cost

    if new_status in (
        MaintenanceRequest.Status.OPEN,
        MaintenanceRequest.Status.IN_PROGRESS,
        MaintenanceRequest.Status.RESOLVED,
    ):
        ticket.status = new_status
        if new_priority in dict(MaintenanceRequest.Priority.choices):
            ticket.priority = new_priority
        ticket.assigned_technician = technician
        ticket.technician_phone = tech_phone
        if request.FILES.get("resolved_photo"):
            ticket.resolved_photo = request.FILES["resolved_photo"]
        ticket.repair_cost = repair_cost
        ticket.resolution_notes = notes
        ticket.resolved_at = timezone.now() if new_status == MaintenanceRequest.Status.RESOLVED else None
        ticket.save()

        if log_as_expense and repair_cost > 0:
            from apps.payments.models import Expense
            Expense.objects.update_or_create(
                maintenance_request=ticket,
                defaults={
                    "hostel": ticket.tenancy.room.hostel,
                    "category": Expense.Category.MAINTENANCE,
                    "vendor_name": technician or "Maintenance Technician",
                    "vendor_phone": tech_phone,
                    "description": f"Repair: {ticket.title} (Room {ticket.tenancy.room.room_number})",
                    "amount": repair_cost,
                    "recorded_by": request.user,
                },
            )

        from apps.notifications.models import SystemEvent, publish_event
        publish_event(
            "MAINTENANCE",
            f"Maintenance ticket '{ticket.title}' is now {ticket.get_status_display()}",
            audience=SystemEvent.Audience.TENANT,
            hostel=ticket.tenancy.room.hostel,
            target_user=ticket.tenancy.user,
            actor=request.user,
            url="/portal/?tab=issue",
            send_push=True,
        )
        messages.success(request, f"Updated ticket '{ticket.title}' to {ticket.get_status_display()}.")
    return redirect("tenants:maintenance_list")


@login_required
def tenant_accounts_view(request):
    if getattr(request.user, "is_tenant", False):
        return redirect("tenants:portal")

    query = request.GET.get("q", "").strip()
    accounts_qs = User.objects.filter(role=User.Role.TENANT).order_by("-created_at")
    if query:
        accounts_qs = accounts_qs.filter(
            Q(full_name__icontains=query)
            | Q(email__icontains=query)
            | Q(phone_e164__icontains=query)
        )

    accounts = list(accounts_qs)
    tenancies_by_user = {}
    for t in (
        Tenancy.objects.filter(user__in=accounts)
        .select_related("room", "room__hostel")
        .with_financials()
        .order_by("status", "-created_at")
    ):
        tenancies_by_user.setdefault(t.user_id, t)

    account_rows = [
        {"user": u, "tenancy": tenancies_by_user.get(u.id)}
        for u in accounts
    ]
    unconfirmed = list(
        Tenancy.objects.active()
        .filter(Q(is_confirmed=False) | Q(user__isnull=True))
        .select_related("room", "room__hostel")
        .order_by("-created_at")
    )

    return render(
        request,
        "tenants/accounts.html",
        {
            "account_rows": account_rows,
            "unconfirmed": unconfirmed,
            "query": query,
        },
    )


@capability_required("can_manage_tenants")
@require_POST
def update_tenant_account_view(request, pk):
    from apps.notifications.models import ActivityLog, log_activity

    tenant_user = get_object_or_404(User, pk=pk, role=User.Role.TENANT)
    full_name = request.POST.get("full_name", "").strip()
    email = request.POST.get("email", "").strip().lower()
    phone_raw = request.POST.get("phone", "").strip()
    new_password = request.POST.get("new_password", "").strip()

    if not full_name or not email:
        messages.error(request, "Full name and email address are required.")
        return redirect("tenants:accounts")

    if User.objects.exclude(pk=tenant_user.pk).filter(email__iexact=email).exists():
        messages.error(request, f"Another account already uses '{email}'.")
        return redirect("tenants:accounts")

    phone_e164 = tenant_user.phone_e164
    if phone_raw:
        try:
            phone_e164 = normalize_ghana_phone(phone_raw)
        except Exception:
            messages.error(request, "Enter a valid Ghana phone number (e.g., 0241234567).")
            return redirect("tenants:accounts")

    if new_password and len(new_password) < 8:
        messages.error(request, "Custom password must be at least 8 characters.")
        return redirect("tenants:accounts")

    tenant_user.full_name = full_name
    tenant_user.email = email
    tenant_user.phone_e164 = phone_e164
    update_fields = ["full_name", "email", "phone_e164"]
    if new_password:
        tenant_user.set_password(new_password)
        update_fields.append("password")
    tenant_user.save(update_fields=update_fields)

    # Sync linked active tenancies with updated account details
    Tenancy.objects.filter(user=tenant_user, status=Tenancy.Status.ACTIVE).update(
        full_name=full_name,
        email=email,
        phone_e164=phone_e164,
    )
    log_activity(
        request.user,
        f"Updated tenant account: {full_name}",
        f"Email: {email}, Phone: {phone_e164}",
        ActivityLog.Category.ACCOUNT,
    )
    messages.success(request, f"Updated tenant account for {full_name}.")
    return redirect("tenants:accounts")


@capability_required("can_manage_tenants")
@require_POST
def reset_tenant_password_view(request, pk):
    tenant_user = get_object_or_404(User, pk=pk, role=User.Role.TENANT)
    temp_password = secrets.token_urlsafe(8)
    tenant_user.set_password(temp_password)
    tenant_user.save(update_fields=["password"])

    login_url = request.build_absolute_uri(reverse("tenants:portal_login"))
    send_mail(
        subject="Your New Tenant Portal Password - HostelFlow",
        message=(
            f"Hello {tenant_user.full_name},\n\n"
            f"Hostel management has reset your Tenant Portal password.\n\n"
            f"Login URL: {login_url}\n"
            f"Email: {tenant_user.email}\n"
            f"New Password: {temp_password}\n\n"
            f"Hostel Management"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[tenant_user.email],
        fail_silently=True,
    )
    messages.success(request, f"Reset password and emailed new login details to {tenant_user.email}.")
    return redirect("tenants:accounts")


@capability_required("can_manage_tenants")
@require_POST
def toggle_tenant_account_view(request, pk):
    tenant_user = get_object_or_404(User, pk=pk, role=User.Role.TENANT)
    tenant_user.is_active = not tenant_user.is_active
    tenant_user.save(update_fields=["is_active"])
    state = "activated" if tenant_user.is_active else "deactivated"
    messages.success(request, f"Tenant account for {tenant_user.full_name} {state}.")
    return redirect("tenants:accounts")


def _build_reminder_email_body(tenancy_fin, portal_url: str) -> str:
    lines = [
        f"Hello {tenancy_fin.full_name},",
        "",
        f"This is a friendly payment reminder from {tenancy_fin.room.hostel.name} (Room {tenancy_fin.room.room_number}).",
        "",
        "Outstanding Balances:",
    ]
    if tenancy_fin.balance > 0:
        lines.append(f"- Rent Balance: GH₵ {tenancy_fin.balance:,.2f}")
    if tenancy_fin.deposit_balance > 0:
        lines.append(f"- Security Deposit Balance: GH₵ {tenancy_fin.deposit_balance:,.2f}")
    if tenancy_fin.damage_balance_total > 0:
        lines.append(f"- Room Inspection / Damage Bill: GH₵ {tenancy_fin.damage_balance_total:,.2f}")
    total_due = (
        max(Decimal("0.00"), tenancy_fin.balance)
        + max(Decimal("0.00"), tenancy_fin.deposit_balance)
        + max(Decimal("0.00"), tenancy_fin.damage_balance_total)
    )
    lines.extend([
        f"Total Outstanding: GH₵ {total_due:,.2f}",
        "",
        f"You can view your details and pay online via your Tenant Portal: {portal_url}",
        "",
        "Thank you,",
        "Hostel Management",
    ])
    return "\n".join(lines)


@login_required
@require_POST
def send_email_reminder_view(request, pk):
    if request.user.role == User.Role.FINANCE_OFFICER or not request.user.can_manage_comms:
        return HttpResponseForbidden("Finance Officers cannot send messages directly. Reassign to the Secretary instead.")

    tenancy = get_object_or_404(
        Tenancy.objects.select_related("room", "room__hostel").with_financials(),
        pk=pk,
    )
    if not request.user.can_access_hostel(tenancy.room.hostel_id):
        return HttpResponseForbidden("You do not have access to this hostel's residents.")
    if not tenancy.email:
        messages.error(request, f"{tenancy.full_name} does not have an email address on file.")
        return redirect(safe_next_url(request, reverse("tenants:detail", args=[pk])))

    portal_url = request.build_absolute_uri(reverse("tenants:portal_login"))
    send_mail(
        subject=f"Payment Reminder - {tenancy.room.hostel.name} (Room {tenancy.room.room_number})",
        message=_build_reminder_email_body(tenancy, portal_url),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[tenancy.email],
        fail_silently=True,
    )
    SecretaryTask.objects.filter(tenancy=tenancy, status=SecretaryTask.Status.OPEN).update(
        status=SecretaryTask.Status.DONE,
        completed_by=request.user,
        completed_at=timezone.now(),
    )
    messages.success(request, f"Email reminder sent to {tenancy.full_name} ({tenancy.email}).")
    return redirect(safe_next_url(request, reverse("tenants:detail", args=[pk])))


@login_required
@require_POST
def send_bulk_debtor_reminders_view(request):
    if request.user.role == User.Role.FINANCE_OFFICER or not request.user.can_manage_comms:
        return HttpResponseForbidden("Finance Officers cannot send messages directly.")

    debtors = (
        Tenancy.objects.active()
        .select_related("room", "room__hostel")
        .with_financials()
        .filter(Q(balance__gt=0) | Q(deposit_balance__gt=0) | Q(damage_balance_total__gt=0))
        .exclude(email="")
    )
    portal_url = request.build_absolute_uri(reverse("tenants:portal_login"))
    sent_count = 0
    for t in debtors:
        send_mail(
            subject=f"Payment Reminder - {t.room.hostel.name} (Room {t.room.room_number})",
            message=_build_reminder_email_body(t, portal_url),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[t.email],
            fail_silently=True,
        )
        sent_count += 1

    messages.success(request, f"Sent email reminders to {sent_count} debtor(s).")
    return redirect("tenants:list")


@staff_required
@require_POST
def reassign_to_secretary_view(request, pk):
    tenancy = get_object_or_404(Tenancy.objects.select_related("room", "room__hostel"), pk=pk)
    note = request.POST.get("note", "").strip() or "Please send payment reminder / follow-up to resident."
    SecretaryTask.objects.create(
        tenancy=tenancy,
        requested_by=request.user,
        note=note[:255],
    )
    messages.success(request, f"Reassigned reminder for {tenancy.full_name} to the Secretary.")
    return redirect(safe_next_url(request, reverse("tenants:detail", args=[pk])))


@login_required
@require_POST
def complete_secretary_task_view(request, task_pk):
    if request.user.role == User.Role.FINANCE_OFFICER or not request.user.can_manage_comms:
        return HttpResponseForbidden("Only the Secretary or Admin can complete reassigned communication tasks.")
    task = get_object_or_404(SecretaryTask, pk=task_pk)
    task.status = SecretaryTask.Status.DONE
    task.completed_by = request.user
    task.completed_at = timezone.now()
    task.save(update_fields=["status", "completed_by", "completed_at"])
    messages.success(request, f"Marked follow-up for {task.tenancy.full_name} as done.")
    return redirect("hostels:announcements")
