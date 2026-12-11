"""Domain error raised by pure business rules.

The API layer maps ``code`` to the error envelope ``{"error", "message", "details"}``.
"""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """A business rule was violated. ``code`` is a stable machine-readable identifier."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = dict(details) if details else {}
