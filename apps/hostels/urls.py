from django.urls import path

from . import floor_plan, importers, views

app_name = "hostels"

urlpatterns = [
    path("rooms/", views.room_occupancy_view, name="rooms"),
    path("rooms/floor-plan/", floor_plan.floor_plan_view, name="floor_plan"),
    path("rooms/floor-plan/transfer/", floor_plan.floor_plan_transfer_view, name="floor_plan_transfer"),
    path("settings/features/save/", views.save_feature_toggles_view, name="save_feature_toggles"),
    path("announcements/", views.announcements_view, name="announcements"),
    path("announcements/<uuid:pk>/toggle/", views.toggle_announcement_view, name="toggle_announcement"),
    path("announcements/<uuid:pk>/delete/", views.delete_announcement_view, name="delete_announcement"),
    path("settings/", views.owner_settings_view, name="settings"),
    path("settings/staff-rbac/", views.staff_rbac_view, name="staff_rbac"),
    path("settings/import/", importers.import_excel_view, name="import_excel"),
    path("settings/import/template/<str:kind>.xlsx", importers.download_import_template_view, name="download_template"),
    path("settings/posters/", views.qr_posters_view, name="posters"),
    path("settings/branding/save/", views.save_site_config_view, name="save_site_config"),
    path("settings/hostels/save/", views.save_hostel_view, name="save_hostel"),
    path("settings/rooms/create/", views.create_room_view, name="create_room"),
    path("settings/rooms/bulk-create/", views.bulk_create_rooms_view, name="bulk_create_rooms"),
    path("settings/staff/create/", views.create_staff_view, name="create_staff"),
    path("settings/staff/<uuid:pk>/toggle/", views.toggle_staff_active_view, name="toggle_staff"),
    path("settings/staff/<uuid:pk>/reset-password/", views.reset_staff_password_view, name="reset_staff_password"),
    path("settings/staff/<uuid:pk>/email-credentials/", views.email_staff_credentials_view, name="email_staff_credentials"),
    path("settings/rbac/group/", views.save_group_rbac_view, name="save_group_rbac"),
    path("settings/rbac/user/<uuid:pk>/", views.save_user_rbac_view, name="save_user_rbac"),
]
