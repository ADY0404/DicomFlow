from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden


def capability_required(capability: str):
    """Enforce RBAC capability (group role + per-account override) on a view."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.has_capability(capability):
                return HttpResponseForbidden(
                    f"Access denied: your account does not have '{capability}' permission."
                )
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
