"""Human-readable, collision-resistant business references."""
from __future__ import annotations

import secrets
import string
import time

_ALPHABET = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"


REFERENCE_PREFIXES = {
    "listing": "LST",
    "demand": "DMD",
    "quote": "QTE",
    "order": "ORD",
    "payment": "PAY",
    "delivery": "DLV",
    "ai_task": "AIT",
    "dispute": "DSP",
    "ticket": "TKT",
    "approval": "APR",
    "escrow": "ESC",
}


def reference(prefix: str, *, length: int = 6) -> str:
    """e.g. ``LST-2K7FQ9`` - time-sortable prefix plus cryptographic entropy."""
    base = int(time.time() * 1000)
    encoded = []
    while base:
        base, rem = divmod(base, len(_ALPHABET))
        encoded.append(_ALPHABET[rem])
    stamp = "".join(reversed(encoded))[-5:].rjust(5, "0")
    suffix = "".join(secrets.choice(_ALPHABET) for _ in range(length))
    return f"{prefix}-{stamp}{suffix}"


def business_reference(kind: str) -> str:
    return reference(REFERENCE_PREFIXES.get(kind, "AGR"))


def idempotency_key(kind: str) -> str:
    return f"{kind}-{secrets.token_urlsafe(18)}"
