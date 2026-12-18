from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET

from common.security.permissions import require_capability, role_for

from .navigation import PAGES


@require_GET
def home(request):
    if not request.user.is_authenticated:
        return redirect("login")
    role = role_for(request.user)
    if not role:
        raise PermissionDenied
    return redirect("setup" if role == "ADMIN" else "inspection")


def page_view(page):
    @require_GET
    @require_capability(page["name"])
    def view(request):
        return render(request, "core/workspace.html", {"page": page})
    return view


page_views = {page["name"]: page_view(page) for page in PAGES}


@require_GET
def live(request):
    return JsonResponse({"status": "alive"})


@require_GET
def ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM accounts_user LIMIT 1")
            cursor.fetchone()
            cursor.execute("SELECT 1 FROM django_session LIMIT 1")
            cursor.fetchone()
    except DatabaseError:
        return JsonResponse({"status": "not_ready"}, status=503)
    return JsonResponse({"status": "ready"})


def error_page(request, status):
    # Error rendering must remain available when the session database is down.
    html = render_to_string("core/error.html", {"status": status})
    return HttpResponse(html, status=status)


def bad_request(request, exception=None):
    return error_page(request, 400)


def forbidden(request, exception=None):
    return error_page(request, 403)


def not_found(request, exception=None):
    return error_page(request, 404)


def server_error(request):
    return error_page(request, 500)


def csrf_failure(request, reason=""):
    return forbidden(request)
