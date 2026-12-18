"""Typed engine exceptions.

Every exception carries a stable machine-readable ``code``. Provider exceptions also
state whether a retry is safe (``retryable``) and whether a paid request may already
have been processed by the provider (``ambiguous_outcome``).
"""
from __future__ import annotations


class EngineError(Exception):
    code = "engine_error"
    retryable = False
    ambiguous_outcome = False

    def __init__(self, message: str = "", *, code: str | None = None, **details):
        super().__init__(message or self.__class__.__name__)
        if code:
            self.code = code
        self.details = details


class ConfigError(EngineError):
    code = "config_error"


class InputValidationError(EngineError):
    """Raised before any provider request when the engine input is invalid or tampered."""
    code = "input_invalid"


class GeometryError(EngineError):
    code = "invalid_geometry"


class ResponseValidationError(EngineError):
    """Provider replied, but the content violates the provider response contract."""
    code = "response_invalid"


class MarkerMappingError(EngineError):
    code = "marker_mapping_invalid"


class BudgetExceededError(EngineError):
    code = "budget_exceeded"


class DeadlineExceededError(EngineError):
    code = "deadline_exceeded"


class EngineClosedError(EngineError):
    code = "engine_closed"


class ProviderError(EngineError):
    code = "provider_error"

    def __init__(self, message: str = "", *, status: int | None = None,
                 retry_after: float | None = None, code: str | None = None, **details):
        super().__init__(message, code=code, **details)
        self.status = status
        self.retry_after = retry_after
        self.attempts = 0


class ProviderNotConfiguredError(ProviderError):
    code = "provider_not_configured"


class ProviderAuthError(ProviderError):
    code = "provider_auth"


class ProviderCapabilityError(ProviderError):
    """The gateway rejected a request parameter (for example a response format)."""
    code = "provider_capability_rejected"


class ProviderRequestError(ProviderError):
    code = "provider_request_rejected"


class ProviderRateLimitError(ProviderError):
    code = "provider_rate_limited"
    retryable = True


class ProviderServerError(ProviderError):
    code = "provider_server_error"
    retryable = True
    # A 5xx may be returned after the gateway forwarded the paid request upstream.
    ambiguous_outcome = True


class ProviderConnectError(ProviderError):
    """Connection could not be established. The request was not sent."""
    code = "provider_connect_error"
    retryable = True


class ProviderTimeoutError(ProviderError):
    """Read/write timeout after the request was sent. The provider may have processed it."""
    code = "provider_timeout"
    retryable = True
    ambiguous_outcome = True


class ProviderNetworkError(ProviderError):
    code = "provider_network_error"
    retryable = True
    ambiguous_outcome = True


class ProviderResponseError(ProviderError):
    code = "provider_response_invalid"


class ProviderTruncatedError(ProviderError):
    code = "provider_response_truncated"


class ProviderRefusalError(ProviderError):
    code = "provider_refusal"
