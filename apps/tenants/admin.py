from django.contrib import admin

from .models import (
    BackupSnapshot,
    BedReservation,
    IncidentLog,
    IssuedAsset,
    LeaseAgreement,
    MaintenanceRequest,
    ParcelDelivery,
    PollResponse,
    RecurringMaintenanceJob,
    RenewalDecision,
    ResidentPoll,
    RoomInspection,
    RoomInventoryItem,
    RoomSwapRequest,
    SecretaryTask,
    Tenancy,
    VisitorLog,
    WaitlistEntry,
)


@admin.register(Tenancy)
class TenancyAdmin(admin.ModelAdmin):
    list_display = (
        "full_name",
        "room",
        "phone_e164",
        "amount_due",
        "deposit_due",
        "start_date",
        "end_date",
        "is_confirmed",
        "status",
    )
    list_filter = ("status", "is_confirmed", "room__hostel", "room__floor", "id_type")
    search_fields = ("full_name", "phone_e164", "email", "id_number", "room__room_number")


@admin.register(LeaseAgreement)
class LeaseAgreementAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "status", "signer_name", "signed_at", "updated_at")
    list_filter = ("status",)
    search_fields = ("tenancy__full_name", "signer_name")


@admin.register(RoomInventoryItem)
class RoomInventoryItemAdmin(admin.ModelAdmin):
    list_display = ("item_name", "quantity", "tenancy", "checkin_condition", "checkout_condition", "updated_at")
    list_filter = ("checkin_condition", "checkout_condition", "tenancy__room__hostel")
    search_fields = ("item_name", "tenancy__full_name")


@admin.register(MaintenanceRequest)
class MaintenanceRequestAdmin(admin.ModelAdmin):
    list_display = ("title", "tenancy", "priority", "status", "assigned_technician", "repair_cost", "sla_due_at", "created_at")
    list_filter = ("status", "priority", "tenancy__room__hostel")
    search_fields = ("title", "description", "assigned_technician", "tenancy__full_name")


@admin.register(RoomInspection)
class RoomInspectionAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "inspection_type", "damage_charge", "damage_paid", "is_voided", "inspected_at")
    list_filter = ("inspection_type", "is_voided", "tenancy__room__hostel")
    search_fields = ("tenancy__full_name", "notes")


@admin.register(RenewalDecision)
class RenewalDecisionAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "decision", "preferred_room", "status", "submitted_at")
    list_filter = ("decision", "status")
    search_fields = ("tenancy__full_name",)


@admin.register(SecretaryTask)
class SecretaryTaskAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "requested_by", "status", "completed_by", "created_at")
    list_filter = ("status",)
    search_fields = ("tenancy__full_name", "note")


@admin.register(WaitlistEntry)
class WaitlistEntryAdmin(admin.ModelAdmin):
    list_display = ("full_name", "hostel", "phone_e164", "gender", "hold_fee", "status", "created_at")
    list_filter = ("hostel", "status", "gender")
    search_fields = ("full_name", "phone_e164", "email")


@admin.register(RecurringMaintenanceJob)
class RecurringMaintenanceJobAdmin(admin.ModelAdmin):
    list_display = ("title", "hostel", "interval_days", "next_due_date", "estimated_cost", "is_active")
    list_filter = ("hostel", "is_active")
    search_fields = ("title", "vendor_name")


@admin.register(IssuedAsset)
class IssuedAssetAdmin(admin.ModelAdmin):
    list_display = ("label", "asset_type", "quantity", "tenancy", "issued_at", "returned_at", "return_condition")
    list_filter = ("asset_type", "return_condition", "tenancy__room__hostel")
    search_fields = ("label", "tenancy__full_name", "notes")


@admin.register(RoomSwapRequest)
class RoomSwapRequestAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "from_room", "target_room", "rent_difference", "status", "created_at")
    list_filter = ("status", "from_room__hostel")
    search_fields = ("tenancy__full_name", "reason")


@admin.register(BackupSnapshot)
class BackupSnapshotAdmin(admin.ModelAdmin):
    list_display = ("created_at", "trigger", "created_by", "emailed_to")
    list_filter = ("trigger",)


@admin.register(VisitorLog)
class VisitorLogAdmin(admin.ModelAdmin):
    list_display = ("visitor_name", "tenancy", "hostel", "checked_in_at", "checked_out_at")
    list_filter = ("hostel",)
    search_fields = ("visitor_name", "visitor_phone", "tenancy__full_name")


@admin.register(ParcelDelivery)
class ParcelDeliveryAdmin(admin.ModelAdmin):
    list_display = ("description", "tenancy", "hostel", "courier_name", "status", "received_at")
    list_filter = ("hostel", "status")
    search_fields = ("description", "tracking_ref", "tenancy__full_name")


@admin.register(IncidentLog)
class IncidentLogAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "category", "severity", "blocks_renewal", "created_at")
    list_filter = ("category", "severity", "blocks_renewal")
    search_fields = ("tenancy__full_name", "summary")


@admin.register(ResidentPoll)
class ResidentPollAdmin(admin.ModelAdmin):
    list_display = ("question", "hostel", "is_active", "created_at")
    list_filter = ("is_active", "hostel")


@admin.register(PollResponse)
class PollResponseAdmin(admin.ModelAdmin):
    list_display = ("poll", "tenancy", "rating", "created_at")
    list_filter = ("rating",)


@admin.register(BedReservation)
class BedReservationAdmin(admin.ModelAdmin):
    list_display = ("reference", "full_name", "room", "hold_fee", "status", "expires_at")
    list_filter = ("status", "hostel")
    search_fields = ("reference", "full_name", "phone_e164")
