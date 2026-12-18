from importlib import import_module

from django.core.exceptions import ImproperlyConfigured

from .environment import value

profile = value("ENV", "development")
if profile not in {"development", "testing", "production"}:
    raise ImproperlyConfigured("PANELSIGHT_ENV must be development, testing or production.")
settings = import_module(f"panelsight.settings.{profile}")
globals().update({name: getattr(settings, name) for name in dir(settings) if name.isupper()})
