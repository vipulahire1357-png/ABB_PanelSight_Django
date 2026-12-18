"""Database-backed login throttling using pseudonymous account and source keys."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import LoginThrottle

WINDOW = timedelta(minutes=10)
COOLDOWN = timedelta(minutes=5)
LIMITS = (5, 20)


def keys_for(request):
    values = (
        ("account", request.POST.get("username", "").strip().casefold()[:150]),
        ("source", request.META.get("REMOTE_ADDR") or "unknown"),
    )
    return [salted_hmac("panelsight.login." + kind, value, algorithm="sha256").hexdigest()
            for kind, value in values]


def retry_after(keys):
    now = timezone.now()
    until = LoginThrottle.objects.filter(key__in=keys, blocked_until__gt=now).values_list(
        "blocked_until", flat=True
    )
    return max((int((stamp - now).total_seconds()) + 1 for stamp in until), default=0)


def record_failure(keys):
    now = timezone.now()
    with transaction.atomic():
        # Insert before reading to acquire the SQLite writer lock.
        LoginThrottle.objects.bulk_create(
            [LoginThrottle(key=key, window_start=now) for key in keys], ignore_conflicts=True
        )
        for key, limit in zip(keys, LIMITS, strict=True):
            row = LoginThrottle.objects.get(key=key)
            if row.blocked_until and row.blocked_until > now:
                continue
            if row.blocked_until or now - row.window_start >= WINDOW:
                row.failures, row.window_start, row.blocked_until = 0, now, None
            row.failures += 1
            if row.failures >= limit:
                row.blocked_until = now + COOLDOWN
            row.save(update_fields=["failures", "window_start", "blocked_until"])
        LoginThrottle.objects.filter(window_start__lt=now - timedelta(days=1)).delete()


def record_success(key):
    LoginThrottle.objects.filter(key=key).delete()
