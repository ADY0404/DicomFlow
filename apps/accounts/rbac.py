from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.utils.http import url_has_allowed_host_and_scheme


def staff_required(view_func):
    """Require an authenticated non-tenant (staff) user."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if getattr(request.user, "is_tenant", False):
            return HttpResponseForbidden("Access denied: staff account required.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def owner_required(view_func):
    """Require an authenticated Owner/Admin user."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if getattr(request.user, "is_tenant", False) or not getattr(request.user, "is_owner", False):
            return HttpResponseForbidden("Access denied: Owner/Admin account required.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def capability_required(*capabilities: str):
    """Enforce RBAC capability (any of the given capabilities) on a staff view."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if getattr(request.user, "is_tenant", False) or not any(
                request.user.has_capability(c) for c in capabilities
            ):
                return HttpResponseForbidden(
                    f"Access denied: your account does not have '{', '.join(capabilities)}' permission."
                )
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def safe_next_url(request, fallback: str) -> str:
    """Return a validated same-host redirect URL from POST/GET `next`, or fallback."""
    candidate = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback
