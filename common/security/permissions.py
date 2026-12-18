"""Central role policy for the application and its navigation."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from apps.accounts.models import Role

POLICY = {
    "setup": frozenset({Role.ADMIN}),
    "inspection": frozenset({Role.ADMIN, Role.INSPECTOR}),
    "results": frozenset({Role.ADMIN, Role.INSPECTOR}),
    "history": frozenset({Role.ADMIN}),
    "reference_management": frozenset({Role.ADMIN}),
    "final_disposition": frozenset({Role.ADMIN}),
}


def role_for(user):
    if not user.is_authenticated or not user.is_active:
        return None
    role = getattr(user, "role", None)
    return role if role in Role.values else None


def permitted(user, capability):
    return role_for(user) in POLICY.get(capability, ())


def require_capability(capability):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not permitted(request.user, capability):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapped
    return decorate
