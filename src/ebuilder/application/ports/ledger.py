from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.domain.billing.entities import Balance, LedgerEntry
    from ebuilder.domain.users.entities import UserId


@dataclass(frozen=True, slots=True)
class PostingResult:
    """Outcome of posting an entry.

    ``applied`` is False when an entry with the same idempotency key already existed. In that
    case ``entry`` is the original posting and the balance was not changed again.
    """

    entry: LedgerEntry
    applied: bool


class Ledger(Protocol):
    """Append-only money ledger with an atomically maintained balance projection."""

    async def post(self, entry: LedgerEntry) -> PostingResult:
        """Apply an entry exactly once.

        Raises ``InsufficientFundsError`` if a debit would make the balance negative. The check
        and the update are a single atomic statement, so concurrent debits cannot overdraw.
        """
        ...

    async def balance(self, user_id: UserId) -> Balance: ...

    async def history(
        self, user_id: UserId, *, limit: int = 20, before_id: int | None = None
    ) -> Sequence[LedgerEntry]:
        """Entries newest first, using keyset pagination on ``id``."""
        ...
