from django.core.exceptions import ImproperlyConfigured

from .environment import BASE_DIR, boolean, items, path, value

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "apps.accounts",
    "apps.acquisitions",
    "apps.core",
    "apps.projects",
    "apps.references",
    "apps.inspections",
    "apps.results",
    "apps.history",
    "django.contrib.staticfiles",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "common.security.middleware.RequestSizeMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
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
def live_workflow_enabled(name, *, auto=False):
    configured = value(name, "auto").lower()
    if configured in {"", "auto"}:
        return auto
    return boolean(name)


REFERENCE_LIVE_ENABLED = live_workflow_enabled("REFERENCE_LIVE_ENABLED")
INSPECTION_LIVE_ENABLED = live_workflow_enabled("INSPECTION_LIVE_ENABLED")
LOCAL_INFERENCE_AUTOSTART = False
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
DATA_UPLOAD_MAX_NUMBER_FILES = 1
DATA_UPLOAD_MAX_NUMBER_FIELDS = 20
FILE_UPLOAD_HANDLERS = [
    "common.image_acquisition.uploads.BoundedUploadHandler",
    "django.core.files.uploadhandler.MemoryFileUploadHandler",
    "django.core.files.uploadhandler.TemporaryFileUploadHandler",
]
IMAGE_MAX_BYTES = int(value("IMAGE_MAX_BYTES", str(20 * 1024 * 1024)))
IMAGE_MAX_PIXELS = int(value("IMAGE_MAX_PIXELS", "24000000"))
IMAGE_MAX_SIDE = int(value("IMAGE_MAX_SIDE", "16000"))
IMAGE_MIN_SIDE = int(value("IMAGE_MIN_SIDE", "32"))
IMAGE_MIN_CROP_SIDE = int(value("IMAGE_MIN_CROP_SIDE", "32"))
IMAGE_BLUR_THRESHOLD = float(value("IMAGE_BLUR_THRESHOLD", "60"))
IMAGE_DARK_FRACTION = float(value("IMAGE_DARK_FRACTION", "0.35"))
IMAGE_BRIGHT_FRACTION = float(value("IMAGE_BRIGHT_FRACTION", "0.35"))
IMAGE_TTL_SECONDS = int(value("IMAGE_TTL_SECONDS", "86400"))
if (min(IMAGE_MAX_BYTES, IMAGE_MAX_PIXELS, IMAGE_MAX_SIDE, IMAGE_MIN_SIDE,
        IMAGE_MIN_CROP_SIDE, IMAGE_TTL_SECONDS) <= 0 or IMAGE_BLUR_THRESHOLD < 0
        or not 0 <= IMAGE_DARK_FRACTION <= 1 or not 0 <= IMAGE_BRIGHT_FRACTION <= 1):
    raise ImproperlyConfigured("Invalid image acquisition limits or quality thresholds.")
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
INFERENCE_PROVIDER = value("INFERENCE_PROVIDER") or "abby"
ABBY_CONFIG = {"base_url": value("ABBY_BASE_URL") or "https://api.abby.abb.com",
               "api_key": value("ABBY_API_KEY"),
               "model": value("ABBY_MODEL") or "gemini-3.8-flash"}
GEMINI_CONFIG = {"api_key": value("GEMINI_API_KEY"), "model": value("GEMINI_MODEL")}
INSPECTION_ENGINE = {
    "PANELSIGHT_" + name: value(name)
    for name in (
        "ABBY_CHAT_PATH", "ABBY_AUTH_HEADER", "ABBY_AUTH_SCHEME", "ABBY_CA_BUNDLE",
        "ABBY_CONNECT_TIMEOUT_SECONDS", "ABBY_REQUEST_TIMEOUT_SECONDS",
        "ABBY_RESPONSE_FORMAT", "ABBY_IMAGE_PART_STYLE", "ABBY_REASONING_EFFORT",
        "ABBY_CONFIRMED_CAPABILITIES", "ABBY_TEMPERATURE", "ABBY_MAX_OUTPUT_TOKENS",
        "ABBY_VERIFY_MAX_OUTPUT_TOKENS", "ABBY_BOX_ORDER", "ABBY_BOX_SCALE",
        "INFERENCE_OUTBOUND_MAX_SIDE", "INFERENCE_OUTBOUND_FORMAT",
        "INFERENCE_OUTBOUND_JPEG_QUALITY", "TARGETED_VERIFICATION_ENABLED",
        "TARGETED_VERIFICATION_MAX_REQUESTS", "TARGETED_VERIFICATION_SET_OF_MARK",
        "INFERENCE_CACHE_ENABLED", "INFERENCE_CACHE_TTL_SECONDS", "INFERENCE_CACHE_MAX_ENTRIES",
        "INFERENCE_MAX_CONCURRENCY", "INFERENCE_MAX_CONCURRENT_IMAGES", "INFERENCE_MAX_RETRIES",
        "INFERENCE_RETRY_AMBIGUOUS", "INFERENCE_DEADLINE_SECONDS", "INFERENCE_MAX_REQUESTS_PER_IMAGE",
    )
}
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
