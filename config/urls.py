from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.accounts.views import RoleAwareLoginView, dashboard_view, home_view, privacy_view, terms_view
from apps.pwa.views import manifest_view, offline_view, service_worker_view

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", home_view, name="home"),
    path("privacy/", privacy_view, name="privacy"),
    path("terms/", terms_view, name="terms"),
    path("staff/", RoleAwareLoginView.as_view(), name="login"),
    path("staff", RoleAwareLoginView.as_view()),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("dashboard/", dashboard_view, name="dashboard"),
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
