"""Remove configured secrets and common credential fields from log messages."""
import logging
import re

from django.conf import settings

SENSITIVE = re.compile(
    r"(?i)(password|passwd|api[_-]?key|authorization|secret|token)(\s*[:=]\s*)([^\s,;&]+)"
)
QUERY = re.compile(r"(/[^\s?'\"<>]*)\?[^\s'\"<>]*")
BEARER = re.compile(r"(?i)\bBearer\s+[^\s,;]+")


class RedactionFilter(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        values = [settings.SECRET_KEY, settings.ABBY_CONFIG.get("api_key"),
                  settings.GEMINI_CONFIG.get("api_key")]
        for value in values:
            if value:
                message = message.replace(value, "[redacted]")
        message = QUERY.sub(r"\1?[redacted]", message)
        message = BEARER.sub("Bearer [redacted]", message)
        message = SENSITIVE.sub(r"\1\2[redacted]", message)
        record.msg, record.args = message, ()
        # Exception text may contain credentials or private evidence.
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True
