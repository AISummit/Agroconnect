"""Outbound channel adapters (SMS, email, WhatsApp, push).

Every adapter returns a structured delivery result and never raises for a
provider outage: the caller records the failure so notifications stay visible
and retryable. Console adapters are used when no credential is configured and
report ``provider=console`` so the caller can label the delivery as simulated.
"""
from __future__ import annotations

import logging
import smtplib
from email.mime.text import MIMEText
from typing import Any

import httpx

from app.core.config import settings

log = logging.getLogger("agroconnect.messaging")


class DeliveryResult(dict):
    @property
    def ok(self) -> bool:
        return self.get("status") in {"sent", "simulated"}


def _result(channel: str, provider: str, status: str, detail: str = "", **extra: Any) -> DeliveryResult:
    return DeliveryResult(channel=channel, provider=provider, status=status, detail=detail, **extra)


def send_sms(phone: str | None, body: str) -> DeliveryResult:
    if not phone:
        return _result("sms", settings.sms_provider, "failed", "no phone number")
    if settings.sms_provider == "termii" and settings.termii_api_key:
        try:
            response = httpx.post(
                "https://api.ng.termii.com/api/sms/send",
                json={
                    "to": phone,
                    "from": settings.termii_sender_id,
                    "sms": body,
                    "type": "plain",
                    "channel": "generic",
                    "api_key": settings.termii_api_key,
                },
                timeout=10,
            )
            ok = response.status_code < 400
            return _result("sms", "termii", "sent" if ok else "failed", response.text[:500])
        except Exception as exc:
            return _result("sms", "termii", "failed", str(exc))
    if settings.sms_provider == "twilio" and settings.twilio_account_sid and settings.twilio_auth_token:
        try:
            sid = settings.twilio_account_sid
            response = httpx.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                auth=(sid, settings.twilio_auth_token),
                data={"To": phone, "From": settings.twilio_from_number or "", "Body": body},
                timeout=10,
            )
            ok = response.status_code < 400
            return _result("sms", "twilio", "sent" if ok else "failed", response.text[:500])
        except Exception as exc:
            return _result("sms", "twilio", "failed", str(exc))
    log.info("SMS (console) to %s: %s", phone, body)
    return _result("sms", "console", "simulated", "SMS_TERMII_API_KEY not configured")


def send_email(to: str | None, subject: str, body: str) -> DeliveryResult:
    if not to:
        return _result("email", settings.email_provider, "failed", "no email address")
    if settings.email_provider == "smtp" and settings.smtp_host:
        try:
            msg = MIMEText(body, "plain", "utf-8")
            msg["Subject"] = subject
            msg["From"] = settings.smtp_from
            msg["To"] = to
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
                server.starttls()
                if settings.smtp_user:
                    server.login(settings.smtp_user, settings.smtp_password or "")
                server.sendmail(settings.smtp_from, [to], msg.as_string())
            return _result("email", "smtp", "sent")
        except Exception as exc:
            return _result("email", "smtp", "failed", str(exc))
    log.info("EMAIL (console) to %s | %s | %s", to, subject, body[:200])
    return _result("email", "console", "simulated", "SMTP not configured")


def send_whatsapp_text(phone: str | None, body: str) -> DeliveryResult:
    if not phone:
        return _result("whatsapp", "cloud_api", "failed", "no phone number")
    if not (settings.whatsapp_token and settings.whatsapp_phone_number_id) or settings.whatsapp_dry_run:
        log.info("WHATSAPP (dry-run) to %s: %s", phone, body[:200])
        return _result("whatsapp", "cloud_api", "simulated", "WhatsApp credentials not configured or dry-run enabled")
    try:
        url = f"https://graph.facebook.com/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}/messages"
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
            json={"messaging_product": "whatsapp", "to": phone, "type": "text", "text": {"body": body}},
            timeout=15,
        )
        ok = response.status_code < 400
        return _result("whatsapp", "cloud_api", "sent" if ok else "failed", response.text[:500])
    except Exception as exc:
        return _result("whatsapp", "cloud_api", "failed", str(exc))


def send_push(device_token: str | None, title: str, body: str, data: dict | None = None) -> DeliveryResult:
    if not (settings.fcm_server_key and device_token):
        return _result("push", "console", "simulated", "FCM not configured")
    try:
        response = httpx.post(
            "https://fcm.googleapis.com/fcm/send",
            headers={"Authorization": f"key={settings.fcm_server_key}"},
            json={"to": device_token, "notification": {"title": title, "body": body}, "data": data or {}},
            timeout=10,
        )
        ok = response.status_code < 400
        return _result("push", "fcm", "sent" if ok else "failed", response.text[:300])
    except Exception as exc:
        return _result("push", "fcm", "failed", str(exc))
