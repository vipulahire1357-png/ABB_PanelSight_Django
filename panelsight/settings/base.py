from django.core.exceptions import ImproperlyConfigured

from .environment import BASE_DIR, items, path, value

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",
    "apps.core",
    "apps.projects",
    "apps.references",
    "apps.inspections",
    "apps.results",
    "apps.history",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "common.security.middleware.RequestSizeMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "common.security.middleware.PrivateResponseMiddleware",
]
ROOT_URLCONF = "panelsight.urls"
WSGI_APPLICATION = "panelsight.wsgi.application"
ASGI_APPLICATION = "panelsight.asgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "apps.core.navigation.navigation",
    ]},
}]
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": path("DATABASE_PATH", "db.sqlite3"),
    "OPTIONS": {"timeout": 20},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 14}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = value("TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "static-collected"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = path("MEDIA_ROOT", ".local/media")
EVIDENCE_ROOT = path("EVIDENCE_ROOT", ".local/evidence")
# Private storage has no public URL or URL patterns.
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 8 * 60 * 60
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "apps.core.views.csrf_failure"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
try:
    MAX_REQUEST_BYTES = int(value("MAX_REQUEST_BYTES", str(2 * 1024 * 1024)))
    if MAX_REQUEST_BYTES <= 0:
        raise ValueError
except ValueError:
    raise ImproperlyConfigured("PANELSIGHT_MAX_REQUEST_BYTES must be a positive integer.") from None
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
CSRF_TRUSTED_ORIGINS = items("CSRF_TRUSTED_ORIGINS")
INFERENCE_PROVIDER = value("INFERENCE_PROVIDER")
ABBY_CONFIG = {"base_url": value("ABBY_BASE_URL"), "api_key": value("ABBY_API_KEY"),
               "model": value("ABBY_MODEL")}
GEMINI_CONFIG = {"api_key": value("GEMINI_API_KEY"), "model": value("GEMINI_MODEL")}
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "common.security.logging.RedactionFilter"}},
    "formatters": {"standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "standard",
                             "filters": ["redact"]}},
    "root": {"handlers": ["console"], "level": value("LOG_LEVEL", "INFO").upper()},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
