"""WhatsApp Business Cloud API transport adapter.

Pure transport concerns live here so the domain service
(:mod:`app.services.whatsapp`) stays testable without Meta credentials:

* webhook signature verification (HMAC-SHA256 over the **raw** request body),
* phone number normalisation to E.164,
* outbound text / template messages through the Graph API,
* media metadata + media download (voice notes),
* read receipts (best effort).

Everything degrades to a labelled ``simulated`` result when
``WHATSAPP_TOKEN`` / ``WHATSAPP_PHONE_NUMBER_ID`` are absent or
``WHATSAPP_DRY_RUN`` is enabled. No function raises for a provider outage: the
caller records the failure instead of losing the conversation.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from typing import Any

import httpx

from app.core.config import settings

log = logging.getLogger("agroconnect.integrations.whatsapp")

GRAPH_BASE = "https://graph.facebook.com"
SIGNATURE_HEADER = "X-Hub-Signature-256"


def is_configured() -> bool:
    """True when the Cloud API can actually be called."""
    return bool(settings.whatsapp_token and settings.whatsapp_phone_number_id)


def mode() -> str:
    """``live`` or ``dry_run`` - used to label every reply."""
    if is_configured() and not settings.whatsapp_dry_run:
        return "live"
    return "dry_run"


def _api_version() -> str:
    version = (settings.whatsapp_api_version or "v21.0").strip()
    return version if version.startswith("v") else f"v{version}"


def messages_url() -> str:
    return f"{GRAPH_BASE}/{_api_version()}/{settings.whatsapp_phone_number_id}/messages"


def media_url(media_id: str) -> str:
    return f"{GRAPH_BASE}/{_api_version()}/{media_id}"


# --------------------------------------------------------------------------- #
# Signature + phone helpers
# --------------------------------------------------------------------------- #
def verify_signature(raw_body: bytes, signature_header: str | None, secret: str | None = None) -> dict[str, Any]:
    """Verify ``X-Hub-Signature-256`` against the raw request body.

    Returns a structured verdict instead of raising so the router can decide the
    status code and the response can state *why* a request was rejected.
    When no app secret is configured the webhook is accepted but explicitly
    labelled ``unverified`` (dry-run/demo deployments have no Meta secret).
    """
    secret = settings.whatsapp_app_secret if secret is None else secret
    if not secret:
        return {
            "verified": True,
            "method": "skipped_no_app_secret",
            "detail": "WHATSAPP_APP_SECRET not configured - signature not checked",
            "signature_present": bool(signature_header),
        }
    if not signature_header:
        return {"verified": False, "method": "missing_signature", "detail": "missing X-Hub-Signature-256 header",
                "signature_present": False}
    algorithm, _, provided = signature_header.partition("=")
    if algorithm.strip().lower() != "sha256" or not provided:
        return {"verified": False, "method": "malformed_signature",
                "detail": "expected 'sha256=<hex digest>'", "signature_present": True}
    expected = hmac.new(secret.encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    if hmac.compare_digest(expected, provided.strip().lower()):
        return {"verified": True, "method": "hmac_sha256", "detail": "signature verified",
                "signature_present": True}
    return {"verified": False, "method": "signature_mismatch",
            "detail": "HMAC-SHA256 digest does not match the request body", "signature_present": True}


def sign_payload(raw_body: bytes, secret: str | None = None) -> str:
    """Build the ``X-Hub-Signature-256`` value (used by tests and the simulator)."""
    secret = settings.whatsapp_app_secret if secret is None else secret
    digest = hmac.new((secret or "").encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    return f"sha256={digest}"


_PHONE_STRIP_RE = re.compile(r"[^0-9+]")


def normalise_phone(phone: str | None) -> str | None:
    """Normalise a WhatsApp/national number to ``+234...`` E.164 form."""
    if not phone:
        return None
    value = _PHONE_STRIP_RE.sub("", str(phone).strip())
    if not value:
        return None
    if value.startswith("00"):
        value = "+" + value[2:]
    if value.startswith("+"):
        digits = value[1:]
    else:
        digits = value
        if digits.startswith("234"):
            pass
        elif digits.startswith("0") and len(digits) == 11:
            digits = "234" + digits[1:]
        elif len(digits) == 10:
            digits = "234" + digits
    if len(digits) < 10:
        return None
    return f"+{digits}"


def wa_id(phone: str | None) -> str | None:
    """Digits-only id WhatsApp uses in ``from``/``to`` fields."""
    normalised = normalise_phone(phone)
    return normalised.lstrip("+") if normalised else None


# --------------------------------------------------------------------------- #
# Outbound calls
# --------------------------------------------------------------------------- #
def _post(payload: dict[str, Any]) -> dict[str, Any]:
    if mode() != "live":
        log.info("WHATSAPP (dry-run) payload: %s", str(payload)[:300])
        return {
            "channel": "whatsapp",
            "provider": "cloud_api",
            "status": "simulated",
            "detail": "WHATSAPP_TOKEN/WHATSAPP_PHONE_NUMBER_ID missing or WHATSAPP_DRY_RUN enabled",
            "simulated": True,
            "payload": payload,
        }
    try:
        response = httpx.post(
            messages_url(),
            headers={"Authorization": f"Bearer {settings.whatsapp_token}", "Content-Type": "application/json"},
            json=payload,
            timeout=15.0,
        )
        ok = response.status_code < 400
        body: Any
        try:
            body = response.json()
        except Exception:
            body = {"raw": response.text[:500]}
        message_id = None
        if isinstance(body, dict):
            messages = body.get("messages") or []
            if messages and isinstance(messages[0], dict):
                message_id = messages[0].get("id")
        return {
            "channel": "whatsapp",
            "provider": "cloud_api",
            "status": "sent" if ok else "failed",
            "detail": "" if ok else response.text[:400],
            "simulated": False,
            "provider_message_id": message_id,
            "http_status": response.status_code,
        }
    except Exception as exc:  # never raise on provider outage
        log.warning("whatsapp send failed: %s", exc)
        return {"channel": "whatsapp", "provider": "cloud_api", "status": "failed",
                "detail": str(exc), "simulated": False}


def send_text(phone: str | None, body: str, *, preview_url: bool = False) -> dict[str, Any]:
    target = normalise_phone(phone)
    if not target:
        return {"channel": "whatsapp", "provider": "cloud_api", "status": "failed",
                "detail": "no valid phone number", "simulated": mode() != "live"}
    return _post({
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": wa_id(target),
        "type": "text",
        "text": {"preview_url": preview_url, "body": body[:4096]},
    })


def send_template(
    phone: str | None,
    template_name: str,
    *,
    language_code: str = "en",
    components: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    target = normalise_phone(phone)
    if not target:
        return {"channel": "whatsapp", "provider": "cloud_api", "status": "failed",
                "detail": "no valid phone number", "simulated": mode() != "live"}
    payload: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": wa_id(target),
        "type": "template",
        "template": {"name": template_name, "language": {"code": language_code}},
    }
    if components:
        payload["template"]["components"] = components
    result = _post(payload)
    result["template"] = template_name
    return result


def mark_read(provider_message_id: str | None) -> dict[str, Any]:
    if not provider_message_id or mode() != "live":
        return {"status": "simulated" if mode() != "live" else "skipped", "provider_message_id": provider_message_id}
    try:
        response = httpx.post(
            messages_url(),
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
            json={"messaging_product": "whatsapp", "status": "read", "message_id": provider_message_id},
            timeout=10.0,
        )
        return {"status": "sent" if response.status_code < 400 else "failed",
                "http_status": response.status_code, "provider_message_id": provider_message_id}
    except Exception as exc:  # pragma: no cover - network dependent
        return {"status": "failed", "detail": str(exc), "provider_message_id": provider_message_id}


# --------------------------------------------------------------------------- #
# Media (voice notes)
# --------------------------------------------------------------------------- #
def fetch_media_info(media_id: str | None) -> dict[str, Any] | None:
    """Resolve a media id to its temporary download URL + metadata."""
    if not media_id or mode() != "live":
        return None
    try:
        response = httpx.get(
            media_url(media_id),
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
            timeout=15.0,
        )
        if response.status_code >= 400:
            log.warning("whatsapp media lookup failed: %s", response.text[:200])
            return None
        return response.json()
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("whatsapp media lookup error: %s", exc)
        return None


def download_media(media_id: str | None) -> tuple[bytes | None, dict[str, Any] | None]:
    """Download media bytes (returns ``(None, info)`` when dry-run/unavailable)."""
    info = fetch_media_info(media_id)
    if not info:
        return None, None
    url = info.get("url")
    if not url:
        return None, info
    try:
        response = httpx.get(
            url,
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
            timeout=30.0,
        )
        if response.status_code >= 400:
            return None, info
        return response.content, info
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("whatsapp media download error: %s", exc)
        return None, info
