"""Voice channel service: transcription + structured instruction extraction.

Two responsibilities, both designed to work with no paid provider configured:

1. **Transcription** - a provider abstraction. `WhisperSpeechProvider` calls the
   OpenAI transcription API when ``settings.llm_api_key`` is present and the LLM
   provider is not the deterministic `heuristic` mode. Otherwise the
   `TranscriptSpeechProvider` accepts a transcript supplied by the caller (the
   mobile app, an IVR or the WhatsApp voice-note pipeline) and labels the result
   ``provider="transcript_fallback"``. Nothing is ever presented as a live
   transcription when it is not one.

2. **Extraction** - a deterministic rule engine that pulls crop, quantity, unit,
   price, location and harvest date out of free text in English, Yoruba, Hausa
   and Igbo. Every extracted value keeps its provenance (`match`, `source`) and
   nothing is applied to a financial record: the caller receives
   ``needs_confirmation`` / ``confirm_required`` and applies the values only
   after an explicit confirmation step.

Language detection is a rule table, not a model: it reports
``language_method="keyword_rules"`` and a confidence derived from the share of
recognised markers, so callers can demand confirmation when confidence is low.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.integrations import voice as voice_integration
from app.services import units as unit_service
from app.services.geo import KWARA_LGAS, STATE_CENTROIDS

log = logging.getLogger("agroconnect.voice")

SUPPORTED_LANGUAGES = ("en", "yo", "ha", "ig")
LANGUAGE_LABELS = {"en": "English", "yo": "Yoruba", "ha": "Hausa", "ig": "Igbo"}

# Confidence below this threshold forces an explicit confirmation for money.
LANGUAGE_CONFIDENCE_THRESHOLD = 0.75


# --------------------------------------------------------------------------- #
# Reference vocabulary (platform configuration, not market data)
# --------------------------------------------------------------------------- #
# canonical crop -> aliases heard in the four supported languages.
CROP_ALIASES: dict[str, tuple[str, ...]] = {
    "tomato": ("tomato", "tomatoes", "tomati", "tomatos", "ata", "ata tomati", "tumatir"),
    "pepper": ("pepper", "peppers", "ata rodo", "rodo", "tatashe", "shito", "barkono"),
    "onion": ("onion", "onions", "alubasa", "alubarika", "albasa", "yabas"),
    "okra": ("okra", "ila", "oku", "kubewa"),
    "maize": ("maize", "corn", "agbado", "masara", "oka"),
    "rice": ("rice", "iresi", "shinkafa", "osikapa"),
    "yam": ("yam", "isu", "doya", "ji"),
    "cassava": ("cassava", "ege", "rogo", "gari", "akpu"),
    "plantain": ("plantain", "ogede", "ayaba", "unere"),
    "cowpea": ("cowpea", "beans", "ewa", "wake", "akidi"),
    "sorghum": ("sorghum", "guinea corn", "dawa", "oka baba"),
    "soybean": ("soybean", "soya", "soya beans", "waken soya"),
    "groundnut": ("groundnut", "groundnuts", "peanut", "epa", "gyada", "ahuekere"),
    "mango": ("mango", "mangoro", "mangwaro", "mangoro"),
    "ginger": ("ginger", "atale", "citta", "jinja"),
    "sesame": ("sesame", "benne seed", "sesame seed", "ridi"),
}

# unit token -> canonical unit code used by app.services.units
UNIT_ALIASES: dict[str, str] = {
    "kg": "kg",
    "kgs": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "g",
    "gram": "g",
    "grams": "g",
    "tonne": "tonne",
    "tonnes": "tonne",
    "ton": "tonne",
    "tons": "tonne",
    "bag": "bag_50",
    "bags": "bag_50",
    "crate": "crate",
    "crates": "crate",
    "basket": "basket",
    "baskets": "basket",
    "tuber": "tuber",
    "tubers": "tuber",
    "bunch": "bunch",
    "bunches": "bunch",
    "piece": "piece",
    "pieces": "piece",
    "litre": "litre",
    "litres": "litre",
    "liter": "litre",
    "liters": "litre",
}

# Ambiguous unit tokens are resolved against the crop default (e.g. a bag of
# maize is 100 kg while a bag of rice is 50 kg in Nigerian trade).
_AMBIGUOUS_BAG_UNITS = {"bag", "bags"}

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    "okan": 1, "meji": 2, "meta": 3, "merin": 4, "marun": 5, "daya": 1,
    "biyu": 2, "uku": 3, "hudu": 4, "biyar": 5, "otu": 1, "abuo": 2,
    "ato": 3, "ano": 4, "ise": 5,
}

_LANGUAGE_MARKERS: dict[str, tuple[str, ...]] = {
    "en": (
        "the", "i have", "i want", "i need", "please", "good morning", "good afternoon",
        "how much", "price", "sell", "buy", "deliver", "order", "harvest", "hello", "thanks",
    ),
    "yo": (
        "bawo", "eku", "e ku", "pele", "se daada", "mo fe", "mo ni", "ta", "ra",
        "elo ni", "elomi", "owo", "oba", "jare", "abeg", "soro", "fun mi", "ni ile",
        "ata", "agbado", "isu", "ege", "alubasa", "ogede",
    ),
    "ha": (
        "sannu", "ina kwana", "ina wuni", "yaya", "nawa", "farashi", "sayar", "saya",
        "ina son", "nakeso", "godiya", "don Allah", "kai", "dauko", "masara", "shinkafa",
        "doya", "albasa", "gyada",
    ),
    "ig": (
        "ndewo", "kedu", "nnoo", "biko", "daalu", "ego ole", "ole", "ego", "choro",
        "izu", "ree", "zuta", "bufe", "osi", "ji", "akpu", "osikapa", "yabas",
    ),
}

_FINANCIAL_MARKERS = (
    "price", "cost", "naira", "ngn", "₦", "n", "per crate", "per bag", "per kg",
    "each", "sell at", "buy at", "for", "total", "budget", "pay",
)


def _fold(text: str) -> str:
    """Lowercase + strip diacritics so Yoruba tone marks do not break matching."""
    normalised = unicodedata.normalize("NFKD", text or "")
    ascii_text = "".join(ch for ch in normalised if not unicodedata.combining(ch))
    return ascii_text.lower()


# Public alias: diacritic-insensitive normalisation shared with the intent engine.
fold_text = _fold


def _clean_number(raw: str) -> float | None:
    raw = (raw or "").strip().replace(",", "").replace(" ", "")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# Language detection
# --------------------------------------------------------------------------- #
@dataclass
class LanguageGuess:
    language: str
    confidence: float
    method: str = "keyword_rules"
    matched: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "language_label": LANGUAGE_LABELS.get(self.language, self.language),
            "language_confidence": round(self.confidence, 3),
            "language_method": self.method,
            "matched_markers": self.matched[:8],
            "scores": {k: round(v, 3) for k, v in self.scores.items()},
        }


def detect_language(text: str, *, hint: str | None = None) -> LanguageGuess:
    """Rule-table language detection over English/Yoruba/Hausa/Igbo markers."""
    folded = _fold(text)
    tokens = set(re.findall(r"[a-z']+", folded))
    scores: dict[str, float] = {}
    matched: dict[str, list[str]] = {}
    for language, markers in _LANGUAGE_MARKERS.items():
        hits: list[str] = []
        for marker in markers:
            if " " in marker:
                if marker in folded:
                    hits.append(marker)
            elif marker in tokens:
                hits.append(marker)
        scores[language] = float(len(hits))
        matched[language] = hits

    total = sum(scores.values())
    if hint and hint in SUPPORTED_LANGUAGES and total == 0:
        return LanguageGuess(hint, 0.4, "caller_hint", [], scores)
    if total == 0:
        default = hint if hint in SUPPORTED_LANGUAGES else "en"
        return LanguageGuess(default, 0.3, "default_no_markers", [], scores)

    best = max(SUPPORTED_LANGUAGES, key=lambda lang: (scores.get(lang, 0.0), lang == hint))
    confidence = scores[best] / total
    # A single weak marker shared by several languages is not real evidence.
    if scores[best] <= 1 and total > 1:
        confidence = min(confidence, 0.4)
    return LanguageGuess(best, confidence, "keyword_rules", matched[best], scores)


# --------------------------------------------------------------------------- #
# Transcription providers
# --------------------------------------------------------------------------- #
@dataclass
class TranscriptionResult:
    text: str
    provider: str
    model: str | None = None
    requested_language: str | None = None
    language: str | None = None
    language_confidence: float | None = None
    duration_seconds: float | None = None
    simulated: bool = True
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "provider": self.provider,
            "model": self.model,
            "requested_language": self.requested_language,
            "language": self.language,
            "language_confidence": (
                round(self.language_confidence, 3) if self.language_confidence is not None else None
            ),
            "duration_seconds": self.duration_seconds,
            "simulated": self.simulated,
            "detail": self.detail,
        }


class SpeechProvider:
    """Provider contract: turn audio bytes into text."""

    name = "base"

    def available(self) -> bool:  # pragma: no cover - trivial
        return False

    def transcribe(self, audio: bytes, *, filename: str, language: str | None = None,
                   content_type: str | None = None) -> TranscriptionResult:  # pragma: no cover
        raise NotImplementedError


class WhisperSpeechProvider(SpeechProvider):
    """OpenAI Whisper transcription (live provider, requires an API key).

    The HTTP edge lives in :mod:`app.integrations.voice`; this class is the
    domain-facing provider so callers can swap in another engine.
    """

    name = "openai_whisper"

    def available(self) -> bool:
        return voice_integration.is_configured()

    def transcribe(self, audio: bytes, *, filename: str, language: str | None = None,
                   content_type: str | None = None) -> TranscriptionResult:
        result = voice_integration.transcribe(
            audio, filename=filename, content_type=content_type, language=language
        )
        return TranscriptionResult(
            text=result.get("text") or "",
            provider=self.name,
            model=result.get("model") or voice_integration.whisper_model(),
            requested_language=language,
            language=result.get("language"),
            language_confidence=0.9 if result.get("language") else None,
            duration_seconds=result.get("duration_seconds"),
            simulated=bool(result.get("simulated", True)),
            detail=result.get("detail", ""),
        )


class TranscriptSpeechProvider(SpeechProvider):
    """Deterministic fallback: the caller supplies the transcript text."""

    name = "transcript_fallback"

    def available(self) -> bool:
        return True

    def transcribe(self, audio: bytes, *, filename: str, language: str | None = None,
                   content_type: str | None = None) -> TranscriptionResult:  # pragma: no cover
        return TranscriptionResult(text="", provider=self.name, requested_language=language,
                                   simulated=True, detail="no transcript supplied")


def speech_provider() -> SpeechProvider:
    whisper = WhisperSpeechProvider()
    return whisper if whisper.available() else TranscriptSpeechProvider()


def transcribe(
    audio: bytes | None = None,
    *,
    transcript: str | None = None,
    filename: str = "voice-note.m4a",
    content_type: str | None = None,
    language: str | None = None,
) -> TranscriptionResult:
    """Transcribe audio, or accept a supplied transcript, always labelled."""
    if transcript is not None and transcript.strip():
        guess = detect_language(transcript, hint=language)
        return TranscriptionResult(
            text=transcript.strip(),
            provider=TranscriptSpeechProvider.name,
            requested_language=language,
            language=guess.language,
            language_confidence=guess.confidence if guess.method == "keyword_rules" else None,
            simulated=True,
            detail="transcript supplied by caller; no speech provider was called",
        )
    if audio:
        provider = speech_provider()
        result = provider.transcribe(audio, filename=filename, language=language, content_type=content_type)
        if result.text:
            guess = detect_language(result.text, hint=language)
            result.language = result.language or guess.language
            if result.language_confidence is None:
                result.language_confidence = guess.confidence
            return result
        if provider.name != TranscriptSpeechProvider.name:
            # Live provider failed -> labelled fallback that still needs text.
            return TranscriptionResult(
                text="", provider=f"{provider.name}_unavailable", model=voice_integration.whisper_model(),
                requested_language=language, simulated=True,
                detail=result.detail or "speech provider returned no text",
            )
    return TranscriptionResult(
        text="", provider=TranscriptSpeechProvider.name, requested_language=language,
        simulated=True,
        detail="no audio could be transcribed and no transcript was supplied; send `transcript`",
    )


def text_to_speech(text: str, *, language: str | None = None) -> dict[str, Any]:
    """Optional TTS: text is always returned; audio only with a live provider."""
    result = voice_integration.synthesize(text, language=language)
    return {
        "text": text,
        "language": language or "en",
        "provider": result.get("provider", "text_only"),
        "audio_url": result.get("audio_url"),
        "simulated": bool(result.get("simulated", True)),
        "detail": result.get("detail", ""),
    }


# --------------------------------------------------------------------------- #
# Structured extraction
# --------------------------------------------------------------------------- #
_CROP_PATTERNS = [
    (crop, re.compile(r"\b" + r"\b|\b".join(re.escape(alias) for alias in aliases) + r"\b"))
    for crop, aliases in CROP_ALIASES.items()
]

_QUANTITY_RE = re.compile(
    r"(?P<qty>\d+(?:[.,]\d+)?|\b(?:" + "|".join(_NUMBER_WORDS) + r")\b)\s*"
    r"(?P<unit>" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

# Some speakers put the unit first ("bags 40", "crates 200").
_UNIT_FIRST_QUANTITY_RE = re.compile(
    r"(?P<unit>" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")\s*"
    r"(?P<qty>\d+(?:[.,]\d+)?|\b(?:" + "|".join(_NUMBER_WORDS) + r")\b)",
    re.IGNORECASE,
)

_PRICE_RE = re.compile(
    r"(?:(?:₦|ngn|naira|n)\s*(?P<p1>\d[\d,]*(?:\.\d+)?)(?P<k1>k)?)"
    r"|(?:(?P<p2>\d[\d,]*(?:\.\d+)?)(?P<k2>k)?\s*(?:naira|ngn|₦))"
    # English/Yoruba/Hausa/Igbo price prepositions: at / for / price / cost / @ / ni / na / maka
    r"|(?:\b(?:at|for|price(?: is)?|cost(?: is)?|@|ni|na|maka|farashi|iye|ego|nawa)\s*(?:₦|ngn|naira)?\s*"
    r"(?P<p3>\d[\d,]*(?:\.\d+)?)(?P<k3>k)?)"
    # bare amount that is explicitly a rate: "18000 per crate", "18000 each"
    r"|(?:(?P<p4>\d[\d,]*(?:\.\d+)?)(?P<k4>k)?\s*(?:per\s+(?:unit|crate|bag|kg|basket|tuber|bunch|piece|litre)|each))",
    re.IGNORECASE,
)

_PRICE_PER_UNIT_RE = re.compile(r"per\s+(?P<unit>" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")\b",
                                re.IGNORECASE)

_RELATIVE_DAYS = {
    "today": 0, "tomorrow": 1, "day after tomorrow": 2, "next week": 7,
    "next month": 30, "in a week": 7, "in two weeks": 14,
}
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
    "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

_LOCATION_NAMES = {**{name.lower(): name for name in KWARA_LGAS}, **{name.lower(): name for name in STATE_CENTROIDS}}


def _find_crop(folded: str) -> tuple[str | None, str | None]:
    for crop, pattern in _CROP_PATTERNS:
        match = pattern.search(folded)
        if match:
            return crop, match.group(0)
    return None, None


def _resolve_unit(token: str, crop: str | None) -> tuple[str, str]:
    token = token.lower()
    if token in _AMBIGUOUS_BAG_UNITS:
        # Nigerian trade convention: bag_50 for rice/groundnut/cowpea/sesame,
        # bag_100 for grains and roots. Resolved from the crop table.
        if crop in {"maize", "onion", "cassava", "sorghum", "soybean"}:
            return "bag_100", f"ambiguous '{token}' resolved to 100 kg bag for {crop}"
        return "bag_50", f"ambiguous '{token}' resolved to 50 kg standard bag"
    return UNIT_ALIASES.get(token, "kg"), ""


def _find_quantity(folded: str, crop: str | None) -> tuple[float | None, str | None, str | None, list[str]]:
    notes: list[str] = []
    match = _QUANTITY_RE.search(folded) or _UNIT_FIRST_QUANTITY_RE.search(folded)
    if not match:
        return None, None, None, notes
    raw_qty = match.group("qty").lower()
    qty = _NUMBER_WORDS.get(raw_qty) if raw_qty in _NUMBER_WORDS else _clean_number(raw_qty)
    if qty is None:
        return None, None, None, notes
    unit_code, note = _resolve_unit(match.group("unit"), crop)
    if note:
        notes.append(note)
    return float(qty), unit_code, match.group(0), notes


def _find_price(text: str) -> tuple[float | None, str | None, bool]:
    """Return (unit_price, matched_text, is_per_unit)."""
    match = _PRICE_RE.search(text)
    if not match:
        return None, None, False
    groups = match.groupdict()
    raw = groups.get("p1") or groups.get("p2") or groups.get("p3") or groups.get("p4")
    suffix = groups.get("k1") or groups.get("k2") or groups.get("k3") or groups.get("k4")
    value = _clean_number(raw or "")
    if value is None:
        return None, None, False
    if suffix:
        value *= 1000
    # A price must be plausible for Nigerian produce (>= 50 naira).
    if value < 50:
        return None, None, False
    per_unit = bool(_PRICE_PER_UNIT_RE.search(text)) or "per crate" in text or "each" in text
    return float(value), match.group(0).strip(), per_unit


def _find_location(folded: str) -> dict[str, Any] | None:
    for key in sorted(_LOCATION_NAMES, key=len, reverse=True):
        if re.search(r"\b" + re.escape(key) + r"\b", folded):
            canonical = _LOCATION_NAMES[key]
            if canonical in KWARA_LGAS:
                return {"state": "Kwara", "lga": canonical, "raw": canonical, "resolution": "known Kwara LGA"}
            return {"state": canonical, "lga": None, "raw": canonical, "resolution": "known Nigerian state"}
    return None


def _find_harvest_date(folded: str, today: date) -> tuple[str | None, str | None]:
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", folded)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).isoformat(), iso.group(0)
        except ValueError:
            pass
    slash = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", folded)
    if slash:
        day, month = int(slash.group(1)), int(slash.group(2))
        year = slash.group(3)
        year_val = today.year if not year else (int(year) + 2000 if len(year) == 2 else int(year))
        try:
            return date(year_val, month, day).isoformat(), slash.group(0)
        except ValueError:
            pass
    for phrase in sorted(_RELATIVE_DAYS, key=len, reverse=True):
        if phrase in folded:
            return (today + timedelta(days=_RELATIVE_DAYS[phrase])).isoformat(), phrase
    in_days = re.search(r"in\s+(\d{1,2})\s+days?", folded)
    if in_days:
        return (today + timedelta(days=int(in_days.group(1)))).isoformat(), in_days.group(0)
    for name, weekday in _WEEKDAYS.items():
        if re.search(r"\b(?:next\s+)?" + name + r"\b", folded):
            delta = (weekday - today.weekday()) % 7 or 7
            return (today + timedelta(days=delta)).isoformat(), name
    month_match = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")\b", folded
    )
    if month_match:
        day = int(month_match.group(1))
        month = _MONTHS[month_match.group(2)]
        year_val = today.year if month >= today.month else today.year + 1
        try:
            return date(year_val, month, day).isoformat(), month_match.group(0)
        except ValueError:
            pass
    return None, None


def extract_instruction(
    text: str,
    *,
    language: str | None = None,
    today: date | None = None,
    crop_hint: str | None = None,
) -> dict[str, Any]:
    """Deterministically extract a draft produce instruction from free text.

    Financial values are returned with ``applied=False`` and
    ``needs_confirmation=True``: nothing is written to a listing or an order
    until the caller confirms.
    """
    today = today or datetime.now().date()
    raw_text = (text or "").strip()
    folded = _fold(raw_text)
    guess = detect_language(raw_text, hint=language)

    crop, crop_alias = _find_crop(folded)
    crop_source = "keyword_match" if crop else ""
    if crop is None and crop_hint:
        hinted = _fold(crop_hint)
        for canonical, aliases in CROP_ALIASES.items():
            if hinted == canonical or hinted in aliases:
                crop, crop_alias, crop_source = canonical, crop_hint, "crop_hint"
                break

    quantity, unit, quantity_match, unit_notes = _find_quantity(folded, crop)
    unit_price, price_match, price_is_per_unit = _find_price(raw_text)

    factor = 1.0
    factor_note = "no unit identified"
    quantity_kg = None
    if quantity is not None and unit is not None:
        factor, factor_note = unit_service.default_kg_per_unit(unit, crop)
        quantity_kg = unit_service.to_kg(quantity, unit, factor)

    total_price = None
    if unit_price is not None and quantity is not None:
        # Only a per-unit price can be multiplied out; a stated lump sum is kept
        # as the unit price with an explicit assumption note.
        total_price = round(unit_price * quantity, 2) if price_is_per_unit else None

    location = _find_location(folded)
    harvest_date, harvest_match = _find_harvest_date(folded, today)

    financial_instruction = unit_price is not None
    missing = [
        field_name
        for field_name, value in (
            ("crop", crop), ("quantity", quantity), ("unit", unit),
            ("unit_price", unit_price), ("location", location),
        )
        if value is None
    ]
    assumptions: list[str] = []
    if unit_notes:
        assumptions.extend(unit_notes)
    if unit and quantity is not None:
        assumptions.append(f"{quantity:g} {unit} = {factor:g} kg per unit ({factor_note})")
    if unit_price is not None and not price_is_per_unit:
        assumptions.append("price treated as a unit price; total is computed only for explicit per-unit prices")
    if crop is None:
        assumptions.append("crop not recognised; caller must select it")
    if harvest_date is None:
        assumptions.append("harvest date not stated; caller must confirm")

    language_confidence = guess.confidence
    confirm_required = bool(financial_instruction and language_confidence < LANGUAGE_CONFIDENCE_THRESHOLD)
    confidence_parts = [
        1.0 if crop else 0.0,
        1.0 if quantity is not None else 0.0,
        1.0 if unit is not None else 0.0,
        1.0 if unit_price is not None else 0.0,
        1.0 if location else 0.0,
    ]
    extraction_confidence = round(sum(confidence_parts) / len(confidence_parts), 3)

    return {
        "text": raw_text,
        "crop": crop,
        "crop_alias": crop_alias,
        "crop_source": crop_source,
        "quantity": quantity,
        "unit": unit,
        "quantity_match": quantity_match,
        "unit_price": unit_price,
        "price_match": price_match,
        "price_is_per_unit": price_is_per_unit,
        "total_price": total_price,
        "currency": "NGN",
        "quantity_kg": quantity_kg,
        "kg_per_unit": factor if quantity is not None else None,
        "unit_factor_note": factor_note,
        "location": location,
        "harvest_date": harvest_date,
        "harvest_date_match": harvest_match,
        "language": guess.language,
        "language_label": LANGUAGE_LABELS.get(guess.language, guess.language),
        "language_confidence": round(language_confidence, 3),
        "language_method": guess.method,
        "confidence": extraction_confidence,
        "financial_instruction": financial_instruction,
        "needs_confirmation": bool(missing) or financial_instruction,
        "confirm_required": confirm_required,
        "confirm_threshold": LANGUAGE_CONFIDENCE_THRESHOLD,
        "confirmed": False,
        "applied": False,
        "missing_fields": missing,
        "assumptions": assumptions,
        "source": "rule_extraction",
    }
