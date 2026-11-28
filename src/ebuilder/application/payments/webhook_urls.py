"""Signed per-deposit webhook URLs.

Checkout.uz does not sign its webhook calls. Each invoice is therefore created with its own
webhook URL that carries an HMAC of the deposit id under a secret only we know. A request
without a valid token is rejected before any business logic runs. Even with a valid token the
request body is never trusted: it only triggers a server-to-server status check.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from ebuilder.domain.billing.entities import DepositId
    from ebuilder.domain.tenants.movies import PurchaseId

_TOKEN_BYTES = 16  # 128-bit tag: far beyond brute-force range for an online endpoint


class WebhookTokenSigner:
    """``purpose`` separates token spaces: a deposit token never validates a purchase URL."""

    def __init__(self, secret: bytes, *, purpose: str = "checkout") -> None:
        if len(secret) < 32:
            raise ValueError("webhook secret must be at least 32 bytes")
        self._secret = secret
        self._purpose = purpose

    def sign(self, record_id: UUID) -> str:
        message = f"{self._purpose}:{record_id}".encode()
        digest = hmac.new(self._secret, message, hashlib.sha256)
        return base64.urlsafe_b64encode(digest.digest()[:_TOKEN_BYTES]).rstrip(b"=").decode()

    def verify(self, record_id: UUID, token: str) -> bool:
        return hmac.compare_digest(self.sign(record_id), token)


class CheckoutWebhookUrls:
    PATH_PREFIX = "/payments/checkout/webhook"

    def __init__(self, public_url: str, signer: WebhookTokenSigner) -> None:
        self._base = public_url.rstrip("/")
        self._signer = signer

    def for_deposit(self, deposit_id: DepositId) -> str:
        return f"{self._base}{self.PATH_PREFIX}/{deposit_id}/{self._signer.sign(deposit_id)}"


class MoviePurchaseWebhookUrls:
    """Webhook URLs for purchases paid into bot owners' own Checkout.uz shops.

    Under the deposit prefix (already routed by Nginx) with a third path segment, so it can
    never be confused with a deposit URL; signed with a separate key and purpose.
    """

    PATH_PREFIX = f"{CheckoutWebhookUrls.PATH_PREFIX}/movie"

    def __init__(self, public_url: str, signer: WebhookTokenSigner) -> None:
        self._base = public_url.rstrip("/")
        self._signer = signer

    def for_purchase(self, purchase_id: PurchaseId) -> str:
        return f"{self._base}{self.PATH_PREFIX}/{purchase_id}/{self._signer.sign(purchase_id)}"

    def verify(self, purchase_id: PurchaseId, token: str) -> bool:
        return self._signer.verify(purchase_id, token)
