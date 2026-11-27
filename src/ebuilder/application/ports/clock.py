from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime


class Clock(Protocol):
    """Source of the current time; injected so time-dependent rules are testable."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""
        ...
