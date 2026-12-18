from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from .base import *
from .environment import boolean, items, value

SECRET_KEY = value("DJANGO_SECRET")
if (len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 12
        or any(word in SECRET_KEY.lower() for word in ("changeme", "placeholder", "development"))):
    raise ImproperlyConfigured("Production requires a strong, unique PANELSIGHT_DJANGO_SECRET.")
if value("DEBUG", "false").lower() not in {"false", "0", "no"}:
    raise ImproperlyConfigured("Production DEBUG must be false.")
DEBUG = False
ALLOWED_HOSTS = items("ALLOWED_HOSTS")
if not ALLOWED_HOSTS or any(
    host.startswith(".") or any(c in host for c in "*/?#@") or any(c.isspace() for c in host)
    for host in ALLOWED_HOSTS
):
    raise ImproperlyConfigured("Production requires explicit PANELSIGHT_ALLOWED_HOSTS.")
for origin in CSRF_TRUSTED_ORIGINS:
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or "*" in origin or parsed.path
            or parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise ImproperlyConfigured("Production trusted origins must be explicit HTTPS origins.")
for name in ("DATABASE_PATH", "MEDIA_ROOT", "EVIDENCE_ROOT"):
    if not value(name) or not Path(value(name)).is_absolute():
        raise ImproperlyConfigured(f"Production PANELSIGHT_{name} must be an absolute path.")
try:
    SECURE_HSTS_SECONDS = int(value("HSTS_SECONDS", "31536000"))
    if SECURE_HSTS_SECONDS < 0:
        raise ValueError
except ValueError:
    raise ImproperlyConfigured("PANELSIGHT_HSTS_SECONDS must be a nonnegative integer.") from None
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_INCLUDE_SUBDOMAINS = boolean("HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = boolean("HSTS_PRELOAD", False)
if SECURE_HSTS_PRELOAD and (not SECURE_HSTS_SECONDS or not SECURE_HSTS_INCLUDE_SUBDOMAINS):
    raise ImproperlyConfigured("HSTS preload requires a duration and subdomain coverage.")
if boolean("TRUST_PROXY_SSL_HEADER", False):
    # Enable only behind a trusted proxy that strips and sets this header.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
