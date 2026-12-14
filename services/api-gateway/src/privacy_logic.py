"""Reine Hilfsfunktionen für die Datenschutzfilter-Endpunkte (ohne DB/HTTP, unit-testbar)."""

import re
from datetime import date

CATEGORIES: tuple[str, ...] = (
    "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
    "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
)
DEFAULT_CATEGORY = "PERSON"
DEFAULT_MAX_CHARS = 200_000
MIN_MAX_CHARS = 1_000
MAX_MAX_CHARS = 1_000_000
MAX_TERM_LEN = 200
MAX_IMPORT_TERMS = 5_000

REPORT_EXPIRED_MSG = (
    "Die Meldung ist abgelaufen (15 Minuten). "
    "Bitte die Anfrage erneut senden und direkt melden."
)

# Meldungs-Token nur aus URL-sicheren Zeichen — verhindert Pfad-Tricks beim Proxy
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,128}")
_HEADER_WORDS = {"begriff", "term"}


def normalize_term(term: str) -> str:
    """Vergleichsform eines Begriffs (term_norm). MUSS identisch sein mit
    _norm() im privacy-service: Leerraum zusammenfassen, dann lower()."""
    return " ".join(term.split()).lower()


def valid_token(token: str) -> bool:
    return _TOKEN_RE.fullmatch(token) is not None


def parse_allowlist_csv(text: str) -> list[tuple[str, str]]:
    """Ein Begriff je Zeile, optional ';KATEGORIE' (Standard PERSON).

    Leere Zeilen, eine Kopfzeile ('Begriff;Kategorie') und Dubletten (ohne
    Groß-/Kleinschreibung) werden übersprungen. Unbekannte Kategorien, zu lange
    Begriffe oder zu viele Zeilen → ValueError mit deutscher Meldung.
    """
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line_no, raw in enumerate(text.lstrip("﻿").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        term_part, _, cat_part = line.partition(";")
        term = term_part.strip().strip('"').strip()
        category = cat_part.strip().strip('"').strip().upper() or DEFAULT_CATEGORY
        if line_no == 1 and term.lower() in _HEADER_WORDS:
            continue
        if not term:
            continue
        if category not in CATEGORIES:
            raise ValueError(
                f"Zeile {line_no}: unbekannte Kategorie „{category}“ "
                f"(erlaubt: {', '.join(CATEGORIES)})."
            )
        if len(term) > MAX_TERM_LEN:
            raise ValueError(f"Zeile {line_no}: Begriff ist länger als {MAX_TERM_LEN} Zeichen.")
        key = normalize_term(term)
        if key in seen:
            continue
        seen.add(key)
        result.append((term, category))
    if len(result) > MAX_IMPORT_TERMS:
        raise ValueError(f"Höchstens {MAX_IMPORT_TERMS} Begriffe je Import.")
    return result


def validate_settings(enabled: bool, categories: list[str], max_chars: int) -> None:
    """Prüft die Einstellungen aus der Verwaltungs-UI; wirft ValueError (deutsch)."""
    unknown = [c for c in categories if c not in CATEGORIES]
    if unknown:
        raise ValueError(f"Unbekannte Kategorie(n): {', '.join(unknown)}.")
    if not categories:
        raise ValueError("Mindestens eine Kategorie muss aktiv sein.")
    if not MIN_MAX_CHARS <= max_chars <= MAX_MAX_CHARS:
        raise ValueError("Größengrenze muss zwischen 1.000 und 1.000.000 Zeichen liegen.")


def pick_items(items: list[dict], indices: list[int]) -> list[dict]:
    """Ausgewählte Funde per Index; ungültige Indizes ignorieren, Doppelte nur einmal."""
    picked: list[dict] = []
    seen: set[int] = set()
    for i in indices:
        if 0 <= i < len(items) and i not in seen:
            seen.add(i)
            picked.append(items[i])
    return picked


def parse_settings(raw: dict[str, str]) -> dict:
    """system_settings-Werte → Einstellungen. Fehlende Werte = sichere Standards
    (Filter an, alle Kategorien, 200.000 Zeichen). Eine leere oder ungültige
    Kategorienliste bedeutet „alle Kategorien“ (gleiche Regel wie im privacy-service)."""
    enabled = (raw.get("privacy_enabled") or "true").strip().lower() != "false"
    # Leere oder ungültige Liste = alle Kategorien (wie im privacy-service, store.py)
    wanted = {c.strip().upper() for c in (raw.get("privacy_categories") or "").split(",")}
    categories = [c for c in CATEGORIES if c in wanted] or list(CATEGORIES)
    try:
        max_chars = int(raw.get("privacy_max_chars") or DEFAULT_MAX_CHARS)
    except ValueError:
        max_chars = DEFAULT_MAX_CHARS
    return {"enabled": enabled, "categories": categories, "max_chars": max_chars}


def pivot_stats(rows: list[dict]) -> list[dict]:
    """privacy_stats-Zeilen (month, category, value) → je Monat ein Eintrag, neuester zuerst."""
    by_month: dict[date, dict[str, int]] = {}
    for r in rows:
        by_month.setdefault(r["month"], {})[r["category"]] = int(r["value"])
    return [
        {"month": m.isoformat(), "values": by_month[m]}
        for m in sorted(by_month, reverse=True)
    ]
