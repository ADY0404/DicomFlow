from django.contrib import admin

from .models import Announcement, Hostel, Room, SiteConfiguration

admin.site.site_header = "HostelFlow System Administration"
admin.site.site_title = "HostelFlow Admin"
admin.site.index_title = "Full System Customization & Database Control"


@admin.register(SiteConfiguration)
class SiteConfigurationAdmin(admin.ModelAdmin):
    fieldsets = (
        (
            "Brand & Contact Identity",
            {
                "fields": (
                    "site_name",
                    "tagline",
                    "currency_symbol",
                    "support_email",
                    "support_phone",
                    "footer_text",
                )
            },
        ),
        (
            "Public Website Hero & System Banner",
            {
                "fields": (
                    "hero_badge",
                    "hero_title",
                    "hero_subtitle",
                    "maintenance_banner",
                )
            },
        ),
        (
            "Digital Lease & Core Modules",
            {
                "fields": (
                    "current_academic_year",
                    "default_lease_clauses",
                    "enable_public_registration",
                    "enable_tenant_payments",
                    "enable_maintenance_tickets",
                    "enable_messaging_portal",
                )
            },
        ),
        (
            "Feature Toggles (Turn Any Module Off When Not In Use)",
            {
                "fields": (
                    "enable_payment_links",
                    "enable_sms_reminders",
                    "enable_deposit_settlement",
                    "enable_floor_plan",
                    "enable_checkin_qr",
                    "enable_asset_tracking",
                    "enable_pdf_attachments",
                    "enable_room_swaps",
                    "enable_rollover_wizard",
                    "enable_automated_backups",
                    "enable_portfolio_comparison",
                    "enable_visitor_log",
                    "enable_parcel_desk",
                    "enable_incident_log",
                    "enable_late_fees",
                    "enable_statement_reconcile",
                    "enable_expense_invoices",
                    "enable_maintenance_proof",
                    "enable_resident_polls",
                    "enable_bed_reservations",
                    "enable_landlord_payouts",
                )
            },
        ),
    )
    list_display = ("site_name", "currency_symbol", "support_email", "enable_public_registration", "updated_at")

    def has_add_permission(self, request):
        return not SiteConfiguration.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Hostel)
class HostelAdmin(admin.ModelAdmin):
    list_display = ("name", "has_multiple_floors", "enable_deposits", "default_deposit", "is_active")
    list_filter = ("has_multiple_floors", "enable_deposits", "is_active")
    search_fields = ("name",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("room_number", "hostel", "floor", "capacity", "rent_per_person", "is_active")
    list_filter = ("hostel", "floor", "is_active")
    search_fields = ("room_number", "hostel__name")


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ("title", "hostel", "event_at", "is_active", "created_by", "created_at")
    list_filter = ("is_active", "hostel")
    search_fields = ("title", "body")
