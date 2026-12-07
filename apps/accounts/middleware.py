from django.core.cache import cache
from django.shortcuts import redirect
from django.urls import reverse

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https:; "
    "connect-src 'self' https://api.paystack.co; "
    "frame-ancestors 'self';"
)


class FastPageCacheMiddleware:
    """
    Security-hardened response header, forced password-change enforcement, & alert-cache invalidation.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Keep Django Admin header/title synced with SiteConfiguration.site_name (cached)
        if request.path.startswith("/admin") or "/admin/" in request.path:
            try:
                from django.contrib import admin
                from apps.hostels.models import SiteConfiguration

                brand = SiteConfiguration.get_solo().site_name or "HostelFlow"
                admin.site.site_header = f"{brand} System Administration"
                admin.site.site_title = f"{brand} Admin"
            except Exception:
                pass

        user = getattr(request, "user", None)
        if (
            user
            and user.is_authenticated
            and getattr(user, "must_change_password", False)
            and not request.path.startswith("/account/change-password/")
            and not request.path.startswith("/logout/")
            and not request.path.startswith("/static/")
            and not request.path.startswith("/health/")
        ):
            return redirect(reverse("change_password"))

        response = self.get_response(request)

        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            cache.delete("hf:staff_alerts:v1")

        content_type = response.get("Content-Type", "")
        if "text/html" in content_type:
            if "Content-Security-Policy" not in response:
                response["Content-Security-Policy"] = CSP_POLICY
            if user and user.is_authenticated and "Cache-Control" not in response:
                response["Cache-Control"] = "private, no-store"

        return response
