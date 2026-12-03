import hashlib
from django.core.cache import cache
from django.contrib.messages import get_messages


CACHEABLE_PREFIXES = (
    "/dashboard/",
    "/tenants/",
    "/tenant-accounts/",
    "/rooms/",
    "/payments/",
    "/expenses/",
    "/reports/",
    "/announcements/",
    "/maintenance/",
    "/renewals/",
    "/activity/",
    "/settings/",
)


class FastPageCacheMiddleware:
    """
    Ultra-fast short-TTL (12s) per-user GET cache for warm views,
    instantly invalidated on any POST/PUT/DELETE mutation.
    Skips caching during tests or when flash messages are present.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings

        if getattr(settings, "IS_TEST_CMD", False):
            return self.get_response(request)

        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            response = self.get_response(request)
            cache.clear()
            return response

        if (
            request.method == "GET"
            and getattr(request, "user", None)
            and request.user.is_authenticated
            and any(request.path.startswith(p) for p in CACHEABLE_PREFIXES)
            and not request.path.startswith("/payments/paystack/")
            and not request.path.startswith("/exports/")
        ):
            # Don't serve cached HTML if there are pending flash messages to display
            storage = get_messages(request)
            has_msgs = bool(len(storage))
            storage.used = False

            if not has_msgs:
                hx_flag = "1" if (request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")) else "0"
                raw_key = f"{request.user.pk}:{request.user.role}:{hx_flag}:{request.get_full_path()}"
                cache_key = "hf:page:" + hashlib.md5(raw_key.encode("utf-8")).hexdigest()
                cached = cache.get(cache_key)
                if cached is not None:
                    return cached

                response = self.get_response(request)
                if response.status_code == 200 and not response.streaming:
                    cache.set(cache_key, response, 12)
                return response

        return self.get_response(request)
