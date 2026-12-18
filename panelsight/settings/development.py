from .base import *
from .environment import boolean, items, local_secret

SECRET_KEY = local_secret()
DEBUG = boolean("DEBUG", True)
ALLOWED_HOSTS = items("ALLOWED_HOSTS", "localhost,127.0.0.1")
