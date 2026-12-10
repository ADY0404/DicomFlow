"""Academic Year / Semester Archiving & Rollover Wizard (Owner-only)."""

from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.accounts.rbac import owner_required
from apps.hostels.features import feature_required
from apps.hostels.models import SiteConfiguration
from apps.tenants.models import RenewalDecision, Tenancy


@login_required
@owner_required
@feature_required("enable_rollover_wizard")
def rollover_wizard_view(request):
    """Archive graduated/move-out cohorts and roll over approved renewals into the next academic year."""
    cfg = SiteConfiguration.get_solo()
    current_year = cfg.current_academic_year or "2025/2026"
    hostels = request.user.accessible_hostels()
    selected_hostel_id = request.GET.get("hostel") or request.POST.get("hostel") or ""

    active_qs = Tenancy.objects.with_financials().filter(
        status=Tenancy.Status.ACTIVE, room__hostel__in=hostels
    ).select_related("room", "room__hostel")
    if selected_hostel_id:
        active_qs = active_qs.filter(room__hostel_id=selected_hostel_id)

    stay_decisions = RenewalDecision.objects.filter(
        tenancy__in=active_qs,
        decision=RenewalDecision.Decision.STAY,
        status=RenewalDecision.Status.PENDING,
    ).select_related("tenancy", "preferred_room", "tenancy__room")
    moveout_decisions = RenewalDecision.objects.filter(
        tenancy__in=active_qs,
        decision=RenewalDecision.Decision.LEAVE,
        status=RenewalDecision.Status.PENDING,
    ).select_related("tenancy")

    if request.method == "POST":
        next_year = (request.POST.get("next_academic_year") or "").strip()[:20]
        new_start_raw = request.POST.get("new_start_date") or ""
        new_end_raw = request.POST.get("new_end_date") or ""
        archive_unrenewed = request.POST.get("archive_unrenewed") == "on"

        if not next_year or not new_start_raw or not new_end_raw:
            messages.error(request, "Provide the next academic year label and new lease start/end dates.")
            return redirect("tenants:rollover")

        try:
            new_start = date.fromisoformat(new_start_raw)
            new_end = date.fromisoformat(new_end_raw)
        except ValueError:
            messages.error(request, "Invalid lease dates.")
            return redirect("tenants:rollover")

        archived_count = 0
        rolled_count = 0
        now = timezone.now()

        with transaction.atomic():
            # 1. Process STAY renewals -> archive old term, create fresh term in next_year
            renewed_ids = set()
            for dec in stay_decisions:
                old = dec.tenancy
                target_room = dec.preferred_room or old.room
                old.status = Tenancy.Status.ARCHIVED
                old.archived_at = now
                old.save(update_fields=["status", "archived_at"])
                Tenancy.objects.create(
                    user=old.user,
                    room=target_room,
                    full_name=old.full_name,
                    profile_picture=old.profile_picture,
                    phone_e164=old.phone_e164,
                    email=old.email,
                    guardian_contact=old.guardian_contact,
                    id_type=old.id_type,
                    id_number=old.id_number,
                    start_date=new_start,
                    end_date=new_end,
                    amount_due=target_room.rent_per_person,
                    deposit_due=Decimal("0.00"),
                    is_confirmed=True,
                    status=Tenancy.Status.ACTIVE,
                    gender=old.gender,
                    roommate_preference=old.roommate_preference,
                    bed_label=old.bed_label if target_room.pk == old.room_id else "",
                    academic_year=next_year,
                    consent_accepted=old.consent_accepted,
                    consent_accepted_at=old.consent_accepted_at,
                )
                dec.status = RenewalDecision.Status.PROCESSED
                dec.processed_at = now
                dec.save(update_fields=["status", "processed_at"])
                renewed_ids.add(old.pk)
                rolled_count += 1
                archived_count += 1

            # 2. Archive MOVE_OUT decisions
            for dec in moveout_decisions:
                old = dec.tenancy
                if old.pk not in renewed_ids and old.status == Tenancy.Status.ACTIVE:
                    old.status = Tenancy.Status.ARCHIVED
                    old.archived_at = now
                    old.save(update_fields=["status", "archived_at"])
                    archived_count += 1
                dec.status = RenewalDecision.Status.PROCESSED
                dec.processed_at = now
                dec.save(update_fields=["status", "processed_at"])

            # 3. Optionally archive all remaining active tenancies from the old cohort
            if archive_unrenewed:
                remaining = active_qs.exclude(pk__in=renewed_ids).exclude(academic_year=next_year)
                archived_count += remaining.update(status=Tenancy.Status.ARCHIVED, archived_at=now)

            cfg.current_academic_year = next_year
            cfg.save(update_fields=["current_academic_year", "updated_at"])

        messages.success(
            request,
            f"Rollover to {next_year} complete: {rolled_count} renewal(s) promoted, {archived_count} tenancy record(s) archived.",
        )
        return redirect("tenants:rollover")

    # Suggest next academic year string
    suggested_next = "2026/2027"
    if "/" in current_year:
        parts = current_year.split("/")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            suggested_next = f"{int(parts[0]) + 1}/{int(parts[1]) + 1}"

    return render(
        request,
        "tenants/rollover.html",
        {
            "current_year": current_year,
            "suggested_next": suggested_next,
            "hostels": hostels,
            "selected_hostel_id": selected_hostel_id,
            "active_count": active_qs.count(),
            "stay_decisions": stay_decisions,
            "moveout_decisions": moveout_decisions,
            "default_start": date.today(),
            "default_end": date(date.today().year + 1, date.today().month, min(date.today().day, 28)),
        },
    )
