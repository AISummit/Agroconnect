"""Speech provider adapter (OpenAI Whisper transcription / TTS).

This module owns the HTTP edge only: credentials, request shape, response
parsing and error handling. It never raises for a provider failure - it returns
a structured, labelled result so the caller can fall back deterministically and
state which provider actually produced the text.

``is_configured()`` is the single source of truth for "can we call a speech
provider": it requires ``LLM_API_KEY`` *and* an LLM provider other than the
deterministic ``heuristic`` mode.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.core.config import settings

log = logging.getLogger("agroconnect.integrations.voice")

OPENAI_BASE = "https://api.openai.com/v1"
SUPPORTED_AUDIO_FORMATS = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/amr": ".amr",
}


def whisper_model() -> str:
    return getattr(settings, "whisper_model", "whisper-1")


def tts_model() -> str:
    return getattr(settings, "tts_model", "gpt-4o-mini-tts")


def is_configured() -> bool:
    return bool(settings.llm_api_key) and settings.llm_provider != "heuristic"


def provider_name() -> str:
    if not is_configured():
        return "none"
    return "openai_whisper"


def normalise_filename(filename: str | None, content_type: str | None) -> str:
    suffix = SUPPORTED_AUDIO_FORMATS.get((content_type or "").lower())
    if not suffix:
        suffix = Path(filename or "voice-note.m4a").suffix or ".m4a"
    return f"voice-note{suffix}"


def transcribe(
    audio: bytes,
    *,
    filename: str = "voice-note.m4a",
    content_type: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    """Call Whisper and return ``{ok, text, language, duration_seconds, ...}``."""
    if not is_configured():
        return {"ok": False, "provider": "none", "model": None, "text": "",
                "detail": "no speech provider configured (LLM_API_KEY absent or LLM_PROVIDER=heuristic)",
                "simulated": True}
    if not audio:
        return {"ok": False, "provider": "openai_whisper", "model": whisper_model(), "text": "",
                "detail": "empty audio payload", "simulated": True}

    data: dict[str, Any] = {"model": whisper_model(), "response_format": "verbose_json"}
    if language:
        data["language"] = language
    try:
        response = httpx.post(
            f"{OPENAI_BASE}/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            files={"file": (normalise_filename(filename, content_type), audio, content_type or "audio/m4a")},
            data=data,
            timeout=settings.llm_timeout_seconds,
        )
        if response.status_code >= 400:
            return {"ok": False, "provider": "openai_whisper", "model": whisper_model(), "text": "",
                    "detail": f"whisper_http_{response.status_code}: {response.text[:200]}",
                    "simulated": True, "http_status": response.status_code}
        body = response.json()
        return {
            "ok": bool((body.get("text") or "").strip()),
            "provider": "openai_whisper",
            "model": whisper_model(),
            "text": (body.get("text") or "").strip(),
            "language": body.get("language"),
            "duration_seconds": body.get("duration"),
            "simulated": False,
            "detail": "live transcription",
        }
    except Exception as exc:
        log.warning("whisper transcription failed: %s", exc)
        return {"ok": False, "provider": "openai_whisper", "model": whisper_model(), "text": "",
                "detail": f"whisper_error: {exc}", "simulated": True}


def synthesize(text: str, *, voice: str = "alloy", language: str | None = None) -> dict[str, Any]:
    """Optional text-to-speech. Audio is only produced by a live provider."""
    if not text.strip():
        return {"provider": "text_only", "audio_url": None, "simulated": True,
                "detail": "empty text"}
    if not is_configured():
        return {"provider": "text_only", "audio_url": None, "simulated": True,
                "detail": "no speech provider configured - reply text is authoritative"}
    try:
        response = httpx.post(
            f"{OPENAI_BASE}/audio/speech",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={"model": tts_model(), "voice": voice, "input": text[:4000], "response_format": "mp3"},
            timeout=settings.llm_timeout_seconds,
        )
        if response.status_code >= 400:
            return {"provider": "openai_tts", "audio_url": None, "simulated": True,
                    "detail": f"tts_http_{response.status_code}: {response.text[:200]}"}
        target_dir = Path(settings.upload_dir) / "voice"
        target_dir.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex[:12]}.mp3"
        (target_dir / name).write_bytes(response.content)
        return {
            "provider": "openai_tts",
            "audio_url": f"/uploads/voice/{name}",
            "bytes": len(response.content),
            "simulated": False,
            "detail": "live speech synthesis",
        }
    except Exception as exc:
        log.warning("tts failed: %s", exc)
        return {"provider": "openai_tts", "audio_url": None, "simulated": True, "detail": f"tts_error: {exc}"}
