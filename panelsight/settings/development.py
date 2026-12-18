from .base import *
from .environment import boolean, items, local_secret, value

SECRET_KEY = local_secret()
DEBUG = boolean("DEBUG", True)
ALLOWED_HOSTS = items("ALLOWED_HOSTS", "localhost,127.0.0.1")
LOCAL_INFERENCE_AUTOSTART = True
REFERENCE_LIVE_ENABLED = live_workflow_enabled("REFERENCE_LIVE_ENABLED", auto=bool(value("ABBY_API_KEY")))
INSPECTION_LIVE_ENABLED = live_workflow_enabled("INSPECTION_LIVE_ENABLED", auto=bool(value("ABBY_API_KEY")))
