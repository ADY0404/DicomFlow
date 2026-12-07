from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.notifications.models import ActivityLog, SystemEvent, log_activity, publish_event
from apps.tenants.models import LeaseAgreement, Tenancy


def build_default_lease_terms(tenancy: Tenancy) -> str:
    from apps.hostels.models import SiteConfiguration

    cfg = SiteConfiguration.get_solo()
    brand = (cfg.site_name or "HostelFlow").strip()
    hostel_name = tenancy.room.hostel.name
    room_label = f"Room {tenancy.room.room_number}"
    if tenancy.room.floor:
        room_label = f"{tenancy.room.get_floor_display()}, {room_label}"
    start_str = tenancy.start_date.strftime("%d %B %Y") if tenancy.start_date else "Upon Check-In"
    end_str = tenancy.end_date.strftime("%d %B %Y") if tenancy.end_date else "End of Academic Term"
    terms = (
        f"1. PARTIES & PREMISES\n"
        f"This Tenancy Agreement is entered into between Management of {hostel_name} ('Landlord') "
        f"and {tenancy.full_name} ({tenancy.get_id_type_display()}: {tenancy.id_number}, 'Tenant') "
        f"for residential accommodation at {hostel_name}, {room_label}.\n\n"
        f"2. LEASE DURATION\n"
        f"The tenancy commences on {start_str} and expires on {end_str}, unless renewed in writing "
        f"through the {brand} portal prior to expiry.\n\n"
        f"3. RENT & SECURITY DEPOSIT\n"
        f"Agreed rent for the term is GHc {tenancy.amount_due:,.2f}. "
        f"Refundable security deposit / caution fee is GHc {tenancy.deposit_due:,.2f}. "
        f"Deposits are refunded after a satisfactory move-out room inspection, less any verified damage charges.\n\n"
        f"4. OCCUPANCY & CONDUCT\n"
        f"The Tenant shall occupy the assigned bed/room strictly for residential purposes, shall not sublet "
        f"or transfer occupancy without written consent, and shall observe quiet hours, sanitation standards, "
        f"and hostel security regulations.\n\n"
        f"5. ROOM INVENTORY & MAINTENANCE\n"
        f"The Tenant agrees to maintain all hostel furnishings listed on the Move-In Inventory Checklist "
        f"in good condition and promptly report any faults through the Maintenance portal.\n\n"
        f"6. RENEWAL & MOVE-OUT\n"
        f"The Tenant shall submit a Stay/Move-Out decision before lease expiry and surrender all room keys "
        f"during move-out inspection."
    )
    extra = (cfg.default_lease_clauses or "").strip()
    if extra:
        terms = f"{terms}\n\n7. ADDITIONAL HOUSE RULES & CLAUSES\n{extra}"
    return terms


def _client_ip(request) -> str | None:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


@login_required
def lease_agreement_view(request, pk):
    tenancy = get_object_or_404(
        Tenancy.objects.select_related("room", "room__hostel", "user"),
        pk=pk,
    )
    user = request.user
    is_owner_tenant = getattr(user, "is_tenant", False) and (
        tenancy.user_id == user.pk or (tenancy.email and tenancy.email.lower() == user.email.lower())
    )
    is_staff_viewer = not getattr(user, "is_tenant", False)

    if not (is_owner_tenant or is_staff_viewer):
        return HttpResponseForbidden("You do not have access to this lease agreement.")

    lease, _ = LeaseAgreement.objects.get_or_create(
        tenancy=tenancy,
        defaults={
            "terms_text": build_default_lease_terms(tenancy),
            "created_by": user if is_staff_viewer else None,
        },
    )

    if request.method == "POST":
        action = request.POST.get("action", "").strip()

        if action == "update_terms":
            if not (is_staff_viewer and user.can_manage_tenants):
                return HttpResponseForbidden("You do not have permission to edit lease clauses.")
            if lease.status != LeaseAgreement.Status.SIGNED:
                new_terms = request.POST.get("terms_text", "").strip()
                if new_terms:
                    lease.terms_text = new_terms
                    lease.save(update_fields=["terms_text", "updated_at"])
                    messages.success(request, "Lease agreement terms updated.")
                    publish_event(
                        "LEASE",
                        f"Lease agreement ready for signature ({tenancy.full_name})",
                        audience=SystemEvent.Audience.TENANT,
                        hostel=tenancy.room.hostel,
                        target_user=tenancy.user,
                        actor=user,
                        url=f"/tenants/{tenancy.pk}/lease/",
                    )
            return redirect("tenants:lease_agreement", pk=tenancy.pk)

        if action == "sign":
            if not (is_owner_tenant or user.can_manage_tenants):
                return HttpResponseForbidden("You do not have permission to sign this lease agreement.")
            if lease.status == LeaseAgreement.Status.SIGNED:
                messages.info(request, "This lease agreement is already signed.")
                return redirect("tenants:lease_agreement", pk=tenancy.pk)

            signer_name = request.POST.get("signer_name", "").strip()
            agreed = request.POST.get("agree_terms") == "on"
            sig_data = request.POST.get("signature_data", "").strip()

            if not agreed or not signer_name:
                messages.error(request, "Enter your full legal name and accept the agreement terms to sign.")
                return redirect("tenants:lease_agreement", pk=tenancy.pk)

            if sig_data and not sig_data.startswith("data:image/png;base64,"):
                sig_data = ""
            if len(sig_data) > 250_000:
                sig_data = ""

            lease.signer_name = signer_name
            lease.signature_data = sig_data
            lease.status = LeaseAgreement.Status.SIGNED
            lease.signed_at = timezone.now()
            lease.signed_ip = _client_ip(request)
            lease.signed_user_agent = (request.META.get("HTTP_USER_AGENT") or "")[:255]
            lease.save()

            log_activity(
                user,
                f"Signed digital lease agreement ({tenancy.room})",
                details=f"Signed by {signer_name}",
                category=ActivityLog.Category.TENANT,
            )
            publish_event(
                "LEASE",
                f"{tenancy.full_name} signed their digital lease agreement",
                audience=SystemEvent.Audience.STAFF,
                hostel=tenancy.room.hostel,
                actor=user,
                url=f"/tenants/{tenancy.pk}/lease/",
                send_push=True,
            )
            messages.success(request, "Digital lease agreement signed and recorded.")
            return redirect("tenants:lease_agreement", pk=tenancy.pk)

    return render(
        request,
        "tenants/lease_agreement.html",
        {
            "tenancy": tenancy,
            "lease": lease,
            "is_owner_tenant": is_owner_tenant,
            "is_staff_viewer": is_staff_viewer,
            "base_template": "base.html" if is_owner_tenant else "app_base.html",
        },
    )
