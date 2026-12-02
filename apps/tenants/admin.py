from django.contrib import admin

from .models import MaintenanceRequest, Tenancy


@admin.register(Tenancy)
class TenancyAdmin(admin.ModelAdmin):
    list_display = (
        "full_name",
        "room",
        "phone_e164",
        "amount_due",
        "start_date",
        "end_date",
        "status",
    )
    list_filter = ("status", "room__hostel", "room__floor", "id_type")
    search_fields = ("full_name", "phone_e164", "email", "room__room_number")


@admin.register(MaintenanceRequest)
class MaintenanceRequestAdmin(admin.ModelAdmin):
    list_display = ("title", "tenancy", "priority", "status", "created_at")
    list_filter = ("status", "priority", "tenancy__room__hostel")
    search_fields = ("title", "description", "tenancy__full_name")
