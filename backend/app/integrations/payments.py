"""Payment provider abstraction (demo / Paystack / Flutterwave).

Every adapter returns a small, explicit result dict so the payment service never
trusts a client-supplied status:

    initialize(...) -> {"authorization_url", "provider_reference", "status", "raw", ...}
    verify(reference) -> {"status": "paid"|"pending"|"failed", "amount", ...}
    verify_webhook(raw_body, headers) -> (payload, signature_valid)

Design rules
------------
* **Server-side verification only.** A checkout redirect never marks a payment
  paid; only ``verify`` or a signature-verified webhook does.
* **Demo provider is a sandbox.** Its checkout URL is deterministic
  (``{frontend}/payments/demo/{reference}``) and every result carries
  ``simulated=True`` so the API can label it. ``POST /payments/demo/{ref}/pay``
  replays the *same* signed webhook path used by live providers.
* **No credentials -> labelled failure, never a fake "live" result.**
  Paystack/Flutterwave raise ``ValidationFailed(code="provider_not_configured")``
  when their secret is missing, so operators see the misconfiguration.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx

from app.core.config import settings
from app.core.errors import ValidationFailed

def _demo_webhook_secret() -> str:
    """Key the demo provider signs its sandbox events with.

    Derived from ``settings.jwt_secret`` so a sandbox event cannot be forged by
    anyone who does not already hold the application secret. It is a sandbox
    signing key only - never a live provider credential.
    """
    return settings.jwt_secret or "agroconnect-demo-sandbox-webhook-secret"

SUPPORTED_PROVIDERS = ("demo", "paystack", "flutterwave")


def _to_minor(amount: float) -> int:
    return int(round(float(amount) * 100))


class PaymentProvider:
    """Base adapter. Subclasses must implement every method."""

    name = "base"
    is_demo = False

    def __init__(self, *, db=None):
        self.db = db

    # -- lifecycle ------------------------------------------------------- #
    def initialize(self, *, reference: str, amount: float, currency: str, email: str | None,
                   callback_url: str | None, metadata: dict | None = None) -> dict:
        raise NotImplementedError

    def verify(self, reference: str, *, payment=None) -> dict:
        raise NotImplementedError

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> tuple[dict, bool]:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"provider": self.name, "is_demo": self.is_demo}


class DemoProvider(PaymentProvider):
    """Deterministic sandbox provider - no network calls, always labelled."""

    name = "demo"
    is_demo = True

    def initialize(self, *, reference, amount, currency, email, callback_url, metadata=None) -> dict:
        url = f"{settings.frontend_base_url.rstrip('/')}/payments/demo/{reference}"
        return {
            "authorization_url": url,
            "provider_reference": f"demo-{reference}",
            "status": "initiated",
            "simulated": True,
            "raw": {
                "provider": "demo",
                "reference": reference,
                "amount": float(amount),
                "currency": currency,
                "callback_url": callback_url,
                "simulated": True,
                "note": "Sandbox checkout: POST /payments/demo/{reference}/pay replays a signed demo webhook.",
            },
        }

    def verify(self, reference, *, payment=None) -> dict:
        status = "pending"
        amount = None
        if payment is not None:
            amount = float(payment.amount)
            if payment.status == "paid":
                status = "paid"
            elif payment.status == "failed":
                status = "failed"
        return {
            "status": status,
            "amount": amount,
            "provider_reference": f"demo-{reference}",
            "channel": "demo_card",
            "simulated": True,
            "raw": {"provider": "demo", "reference": reference, "status": status, "simulated": True},
        }

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> tuple[dict, bool]:
        signature = {k.lower(): v for k, v in (headers or {}).items()}.get("x-demo-signature", "")
        expected = demo_signature(raw_body)
        valid = bool(signature) and hmac.compare_digest(signature, expected)
        try:
            payload = json.loads(raw_body or b"{}")
        except json.JSONDecodeError:
            payload = {}
        return payload, valid


def demo_signature(raw_body: bytes) -> str:
    """HMAC-SHA256 (keyed on ``settings.jwt_secret``) over the exact raw body."""
    return hmac.new(_demo_webhook_secret().encode(), raw_body or b"", hashlib.sha256).hexdigest()


def demo_event(reference: str, *, amount: float | None, status: str = "success",
               channel: str = "demo_card", payment_id: str | None = None) -> dict:
    """Build a deterministic demo ``charge`` event (same shape as a real one)."""
    event_status = "success" if status in {"success", "paid"} else status
    event_id = f"demo-{reference}-{event_status}"
    return {
        "event": "charge.success" if event_status == "success" else "charge.failed",
        "data": {
            "id": event_id,
            "reference": reference,
            "status": event_status,
            "amount": _to_minor(amount) if amount is not None else None,
            "currency": "NGN",
            "channel": channel,
            "payment_id": payment_id,
        },
    }


class PaystackProvider(PaymentProvider):
    """Paystack: initialize/verify REST + HMAC-SHA512 webhook signature."""

    name = "paystack"
    base_url = "https://api.paystack.co"

    def _secret(self) -> str:
        secret = settings.paystack_secret_key
        if not secret:
            raise ValidationFailed(
                "PAYSTACK_SECRET_KEY is not configured; use the demo provider or configure Paystack",
                code="provider_not_configured",
                details={"provider": "paystack", "missing": "PAYSTACK_SECRET_KEY"},
            )
        return secret

    def initialize(self, *, reference, amount, currency, email, callback_url, metadata=None) -> dict:
        secret = self._secret()
        body: dict[str, Any] = {
            "email": email or "demo@agroconnect.ng",
            "amount": _to_minor(amount),
            "currency": currency,
            "reference": reference,
        }
        if callback_url:
            body["callback_url"] = callback_url
        if metadata:
            body["metadata"] = metadata
        try:
            response = httpx.post(
                f"{self.base_url}/transaction/initialize",
                json=body,
                headers={"Authorization": f"Bearer {secret}"},
                timeout=15,
            )
        except httpx.HTTPError as exc:  # pragma: no cover - network path
            raise ValidationFailed(f"Paystack initialize failed: {exc}", code="provider_unreachable") from exc
        payload = response.json() if response.content else {}
        data = payload.get("data") or {}
        if response.status_code >= 400 or not payload.get("status", True):
            raise ValidationFailed(
                payload.get("message") or "Paystack initialize rejected the transaction",
                code="provider_error",
                details={"provider": "paystack", "status_code": response.status_code},
            )
        return {
            "authorization_url": data.get("authorization_url"),
            "provider_reference": data.get("reference") or reference,
            "status": "initiated",
            "simulated": False,
            "raw": payload,
        }

    def verify(self, reference, *, payment=None) -> dict:
        secret = self._secret()
        try:
            response = httpx.get(
                f"{self.base_url}/transaction/verify/{reference}",
                headers={"Authorization": f"Bearer {secret}"},
                timeout=15,
            )
        except httpx.HTTPError as exc:  # pragma: no cover - network path
            raise ValidationFailed(f"Paystack verify failed: {exc}", code="provider_unreachable") from exc
        payload = response.json() if response.content else {}
        data = payload.get("data") or {}
        raw_status = (data.get("status") or "").lower()
        status = {"success": "paid", "failed": "failed", "abandoned": "failed"}.get(raw_status, "pending")
        amount_minor = data.get("amount")
        return {
            "status": status,
            "amount": round(amount_minor / 100, 2) if amount_minor is not None else None,
            "provider_reference": data.get("reference") or reference,
            "channel": data.get("channel"),
            "simulated": False,
            "raw": payload,
        }

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> tuple[dict, bool]:
        lowered = {k.lower(): v for k, v in (headers or {}).items()}
        signature = lowered.get("x-paystack-signature", "")
        secret = settings.paystack_webhook_secret or settings.paystack_secret_key or ""
        expected = hmac.new(secret.encode(), raw_body or b"", hashlib.sha512).hexdigest()
        valid = bool(secret) and bool(signature) and hmac.compare_digest(signature, expected)
        try:
            payload = json.loads(raw_body or b"{}")
        except json.JSONDecodeError:
            payload = {}
        return payload, valid


class FlutterwaveProvider(PaymentProvider):
    """Flutterwave: verify-by-reference REST + ``verif-hash`` webhook header."""

    name = "flutterwave"
    base_url = "https://api.flutterwave.com/v3"

    def _secret(self) -> str:
        secret = settings.flutterwave_secret_key
        if not secret:
            raise ValidationFailed(
                "FLUTTERWAVE_SECRET_KEY is not configured; use the demo provider or configure Flutterwave",
                code="provider_not_configured",
                details={"provider": "flutterwave", "missing": "FLUTTERWAVE_SECRET_KEY"},
            )
        return secret

    def initialize(self, *, reference, amount, currency, email, callback_url, metadata=None) -> dict:
        secret = self._secret()
        body: dict[str, Any] = {
            "tx_ref": reference,
            "amount": float(amount),
            "currency": currency,
            "redirect_url": callback_url or settings.payment_callback_url,
            "customer": {"email": email or "demo@agroconnect.ng"},
        }
        if metadata:
            body["meta"] = metadata
        try:
            response = httpx.post(
                f"{self.base_url}/payments",
                json=body,
                headers={"Authorization": f"Bearer {secret}"},
                timeout=15,
            )
        except httpx.HTTPError as exc:  # pragma: no cover - network path
            raise ValidationFailed(f"Flutterwave initialize failed: {exc}", code="provider_unreachable") from exc
        payload = response.json() if response.content else {}
        data = payload.get("data") or {}
        if response.status_code >= 400 or payload.get("status") != "success":
            raise ValidationFailed(
                payload.get("message") or "Flutterwave initialize rejected the transaction",
                code="provider_error",
                details={"provider": "flutterwave", "status_code": response.status_code},
            )
        return {
            "authorization_url": data.get("link"),
            "provider_reference": reference,
            "status": "initiated",
            "simulated": False,
            "raw": payload,
        }

    def verify(self, reference, *, payment=None) -> dict:
        """Verify by reference (``tx_ref``), per Flutterwave's documented contract."""
        secret = self._secret()
        try:
            response = httpx.get(
                f"{self.base_url}/transactions/verify_by_reference",
                params={"tx_ref": reference},
                headers={"Authorization": f"Bearer {secret}"},
                timeout=15,
            )
        except httpx.HTTPError as exc:  # pragma: no cover - network path
            raise ValidationFailed(f"Flutterwave verify failed: {exc}", code="provider_unreachable") from exc
        payload = response.json() if response.content else {}
        data = payload.get("data") or {}
        raw_status = (data.get("status") or "").lower()
        status = {"successful": "paid", "success": "paid", "failed": "failed"}.get(raw_status, "pending")
        return {
            "status": status,
            "amount": data.get("amount"),
            "provider_reference": str(data.get("id") or data.get("tx_ref") or reference),
            "channel": data.get("payment_type"),
            "simulated": False,
            "raw": payload,
        }

    def verify_webhook(self, raw_body: bytes, headers: dict[str, str]) -> tuple[dict, bool]:
        lowered = {k.lower(): v for k, v in (headers or {}).items()}
        supplied = lowered.get("verif-hash", "")
        expected = settings.flutterwave_webhook_hash or ""
        valid = bool(expected) and bool(supplied) and hmac.compare_digest(supplied, expected)
        try:
            payload = json.loads(raw_body or b"{}")
        except json.JSONDecodeError:
            payload = {}
        return payload, valid


_PROVIDERS = {
    "demo": DemoProvider,
    "paystack": PaystackProvider,
    "flutterwave": FlutterwaveProvider,
}


def get_provider(name: str | None = None, *, db=None) -> PaymentProvider:
    """Resolve the configured (or explicitly requested) provider adapter."""
    resolved = (name or settings.payment_provider or "demo").lower()
    provider_cls = _PROVIDERS.get(resolved)
    if provider_cls is None:
        raise ValidationFailed(
            f"Unsupported payment provider '{resolved}'",
            details={"supported": list(SUPPORTED_PROVIDERS)},
        )
    return provider_cls(db=db)


def provider_status() -> dict:
    """Explicit live-vs-sandbox label for the meta/health endpoints."""
    configured = {
        "demo": True,
        "paystack": bool(settings.paystack_secret_key),
        "flutterwave": bool(settings.flutterwave_secret_key),
    }
    return {
        "active": settings.payment_provider,
        "is_demo": settings.payment_provider == "demo",
        "mode": "sandbox_demo" if settings.payment_provider == "demo" else "live",
        "configured": configured,
        "webhook_signature": {
            "demo": "HMAC-SHA256 (x-demo-signature, keyed on settings.jwt_secret)",
            "paystack": "HMAC-SHA512 (x-paystack-signature)",
            "flutterwave": "verif-hash header comparison",
        },
    }
