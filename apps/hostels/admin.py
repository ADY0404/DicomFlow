from django.contrib import admin

from .models import Hostel, Room


@admin.register(Hostel)
class HostelAdmin(admin.ModelAdmin):
    list_display = ("name", "has_multiple_floors", "enable_deposits", "is_active")
    list_filter = ("has_multiple_floors", "enable_deposits", "is_active")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("room_number", "hostel", "floor", "capacity", "rent_per_person", "is_active")
    list_filter = ("hostel", "floor", "is_active")
    search_fields = ("room_number", "hostel__name")
