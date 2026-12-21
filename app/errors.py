"""The errors a request can end in. Services raise these; one handler in main.py turns each into a response.

Every error response has the same body: {"detail": "<plain sentence>", "code": "<machine word>"}. A 422 from request
validation keeps FastAPI's list of fields in "detail", so the page can name the field.
"""
from __future__ import annotations


class DomainError(Exception):
    """A refusal the person can act on. Never a bug: bugs stay 500s with a reference and no personal data."""
    status = 400
    code = "bad_request"


class NotFound(DomainError):
    """Also used for another athlete's data, so the answer never confirms that an athlete exists."""
    status = 404
    code = "not_found"


class Forbidden(DomainError):
    """The person may not do this, or a consent it needs is off."""
    status = 403
    code = "forbidden"


class NotAllowed(DomainError, ValueError):
    """The request is understood but conflicts with the current state: a stale screen, a closed block, a rule."""
    status = 409
    code = "conflict"


class Invalid(DomainError, ValueError):
    """The values cannot be accepted, for a reason a schema could not express (an age range, a time zone)."""
    status = 422
    code = "invalid"


# HTTP status → code, for refusals raised as HTTPException by routes and for FastAPI's own errors.
CODES = {400: "bad_request", 401: "signed_out", 403: "forbidden", 404: "not_found", 409: "conflict", 412: "stale",
         413: "too_large", 415: "unsupported_media_type", 422: "invalid", 429: "rate_limited", 503: "unavailable"}
