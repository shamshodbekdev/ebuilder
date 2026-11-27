"""Domain error hierarchy.

Every error has a stable machine-readable ``code``. The presentation layer maps codes to
localized user-facing messages, so wording can change without touching business logic.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base class for violations of business rules."""

    code: str = "domain_error"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.code)


class ValidationError(DomainError):
    code = "validation_error"


class NotFoundError(DomainError):
    code = "not_found"


class InvalidStateTransitionError(DomainError):
    code = "invalid_state_transition"
