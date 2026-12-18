import logging

from django.conf import settings

from common.security.logging import RedactionFilter


def test_redacts_secrets_and_query_strings():
    record = logging.LogRecord("test", logging.INFO, "", 0,
                               "key %s password=private /path/?token=private", (settings.SECRET_KEY,),
                               None)
    assert RedactionFilter().filter(record)
    message = record.getMessage()
    assert settings.SECRET_KEY not in message
    assert "private" not in message
    assert "[redacted]" in message
