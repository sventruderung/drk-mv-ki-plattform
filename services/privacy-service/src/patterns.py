"""Stufe 1: Muster für eindeutige Formate (E-Mail, IBAN, Telefon, Kennnummern,
Straße + Hausnummer, Geburtsdatum mit Kontext)."""

import re

from .sensitive import find_sensitive
from .spans import Span, union_spans

# Linear: Lookbehind verhindert Start mitten im Lokalteil, Quantoren sind begrenzt
# (RFC 5321: Lokalteil <= 64, Label <= 63).
_EMAIL = re.compile(
    # Lokalteil mit Unicode-Buchstaben (\w), sonst bleibt z. B. "mü" von
    # "müller@…" stehen. Lookbehind verhindert Start mitten im Lauf → linear.
    r"(?<![\w.%+-])[\w.%+-]{1,64}@"
    r"[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,24}"
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_PHONE = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[\s/-]?(?:\(0\)\s?)?|0)\d{2,5}(?:[\s/-]?\d+){1,4}(?!\w)"
)
_SVNR = re.compile(r"\b\d{2}\s?\d{6}\s?[A-Z]\s?\d{3}\b")
_TAX_ID = re.compile(r"\b\d{2}\s?\d{3}\s?\d{3}\s?\d{3}\b")
_PERSONNEL = re.compile(r"(?i:Personalnummer|Personal-Nr\.?|PNr\.?)[:\s]+([A-Z0-9-]{3,})")
# Linear: Start nur am Anfang eines Wortlaufs (Lookbehind) und begrenztes Präfix,
# sonst quadratisch bei Eingaben wie "A." * N (jedes "A" wäre ein Startpunkt).
_STREET = re.compile(
    r"(?<![\wäöüß.-])[A-ZÄÖÜ][\wäöüß.-]{0,40}?"
    r"(?i:straße|strasse|str\.|weg|platz|allee|ring|gasse|damm|ufer|chaussee)"
    r"\s+\d{1,4}\s?[a-zA-Z]?\b"
)
_BIRTH = re.compile(
    r"(?i:geb\.|geboren(?:\s+am)?|Geburtsdatum:?|Geburtstag:?)\s*"
    r"(\d{1,2}\.\s?\d{1,2}\.\s?(?:\d{4}|\d{2}))"
)


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def _phone_ok(raw: str) -> bool:
    return sum(c.isdigit() for c in raw) >= 7


def _spans(rx: re.Pattern, text: str, category: str, check=None) -> list[Span]:
    out = []
    for m in rx.finditer(text):
        group = 1 if m.re.groups else 0
        start, end = m.span(group)
        if check is None or check(m.group(group)):
            out.append(Span(start, end, category, "pattern"))
    return out


def find_patterns(text: str, categories: set[str]) -> list[Span]:
    spans: list[Span] = []
    if "EMAIL" in categories:
        spans += _spans(_EMAIL, text, "EMAIL")
    if "IBAN" in categories:
        spans += _spans(_IBAN, text, "IBAN", _iban_ok)
    if "TELEFON" in categories:
        spans += _spans(_PHONE, text, "TELEFON", _phone_ok)
    if "KENNUNG" in categories:
        spans += _spans(_SVNR, text, "KENNUNG")
        spans += _spans(_TAX_ID, text, "KENNUNG")
        spans += _spans(_PERSONNEL, text, "KENNUNG")
    if "ADRESSE" in categories:
        spans += _spans(_STREET, text, "ADRESSE")
    if "DATUM" in categories:
        spans += _spans(_BIRTH, text, "DATUM")
    spans += find_sensitive(text, categories)
    # Überlappungen der Muster untereinander auflösen (z. B. IBAN-Ziffern als Telefon)
    return union_spans(spans)
