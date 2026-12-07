from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.accounts import api as accounts_api
from apps.accounts.views import (
    RoleAwareLoginView,
    change_password_view,
    dashboard_view,
    global_search_view,
    health_check_view,
    home_view,
    privacy_view,
    setup_wizard_view,
    signout_other_devices_view,
    terms_view,
)
from apps.pwa.views import manifest_view, offline_view, service_worker_view

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("", home_view, name="home"),
    path("privacy/", privacy_view, name="privacy"),
    path("terms/", terms_view, name="terms"),
    path("staff/", RoleAwareLoginView.as_view(), name="login"),
    path("staff", RoleAwareLoginView.as_view()),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("health/", health_check_view, name="health_check"),
    path("dashboard/", dashboard_view, name="dashboard"),
    path("setup-wizard/", setup_wizard_view, name="setup_wizard"),
    path("account/change-password/", change_password_view, name="change_password"),
    path("account/signout-other-devices/", signout_other_devices_view, name="signout_other_devices"),
    path("search/", global_search_view, name="global_search"),
    # Lightweight staff-only hostel-scoped JSON API
    path("api/v1/hostels/", accounts_api.api_hostels_view, name="api_hostels"),
    path("api/v1/tenants/", accounts_api.api_tenants_view, name="api_tenants"),
    path("api/v1/payments/", accounts_api.api_payments_view, name="api_payments"),
    path("api/v1/summary/", accounts_api.api_summary_view, name="api_summary"),
    # Core domain apps
    path("", include("apps.tenants.urls")),
    path("", include("apps.payments.urls")),
    path("", include("apps.hostels.urls")),
    path("", include("apps.notifications.urls")),
    # PWA endpoints
    path("manifest.webmanifest", manifest_view, name="pwa_manifest"),
    path("sw.js", service_worker_view, name="pwa_sw"),
    path("offline/", offline_view, name="pwa_offline"),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
