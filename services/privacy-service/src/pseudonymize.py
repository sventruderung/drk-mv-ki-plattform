"""Platzhalter vergeben und Text ersetzen.

- Gleicher Wortlaut (ohne Groß-/Kleinschreibung) → gleicher Platzhalter.
- Einzelner Name, der Teil eines vollständigen Namens derselben Nachricht ist
  („Haack“ / „Simone Haack“, „Finn“ / „Finn Albrecht“) → Platzhalter der Person.
- Nicht erkannte Wiederholungen ersetzter Begriffe werden ebenfalls ersetzt.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .spans import Span, merge_spans


@dataclass
class PseudoResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


def pseudonymize(
    text: str, spans: list[Span], is_allowed: Callable[[str, str], bool]
) -> PseudoResult:
    keep = [s for s in spans if not is_allowed(text[s.start:s.end], s.category)]

    keys: dict[tuple[str, str], str] = {}  # (Kategorie, Normalform) → Platzhalter
    originals: dict[tuple[str, str], str] = {}
    counters: dict[str, int] = {}
    result = PseudoResult(text=text)

    def new_placeholder(category: str, original: str) -> str:
        counters[category] = counters.get(category, 0) + 1
        ph = f"[{category}_{counters[category]}]"
        result.mapping[ph] = original
        result.findings.append({"placeholder": ph, "category": category})
        return ph

    def is_single_person(s: Span) -> bool:
        return s.category == "PERSON" and len(text[s.start:s.end].split()) == 1

    # 1. Durchlauf: alles außer einzelnen Personennamen (in Textreihenfolge)
    for s in keep:
        if is_single_person(s):
            continue
        term = text[s.start:s.end]
        key = (s.category, _norm(term))
        if key not in keys:
            keys[key] = new_placeholder(s.category, term)
            originals[key] = term

    # 2. Durchlauf: einzelne Personennamen → vollständigem Namen zuordnen, falls möglich
    full_names = [(k[1].split(), ph) for k, ph in keys.items() if k[0] == "PERSON"]
    for s in keep:
        if not is_single_person(s):
            continue
        term = text[s.start:s.end]
        key = ("PERSON", _norm(term))
        if key in keys:
            continue
        match = next((ph for tokens, ph in full_names if key[1] in tokens), None)
        keys[key] = match or new_placeholder("PERSON", term)
        originals[key] = term

    # Wiederholungen aller ersetzten Begriffe finden
    repeats: list[Span] = []
    for (category, _), term in originals.items():
        rx = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)
        repeats += [Span(m.start(), m.end(), category, "repeat") for m in rx.finditer(text)]

    final = merge_spans(keep + repeats)
    out = text
    for s in reversed(final):
        ph = keys.get((s.category, _norm(text[s.start:s.end])))
        if ph is None:  # z. B. erlaubter Begriff, der in keep nicht vorkam
            continue
        out = out[:s.start] + ph + out[s.end:]
    result.text = out
    return result
