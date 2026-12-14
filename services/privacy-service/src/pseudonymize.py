"""Platzhalter vergeben und Text ersetzen.

- Gleicher Wortlaut (ohne Groß-/Kleinschreibung) → gleicher Platzhalter.
- Einzelner Name, der Teil eines vollständigen Namens derselben Nachricht ist
  („Haack“ / „Simone Haack“, „Finn“ / „Finn Albrecht“) → Platzhalter der Person.
- Nicht erkannte Wiederholungen ersetzter Begriffe werden ebenfalls ersetzt.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .spans import Span, union_spans


@dataclass
class PseudoResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)


class PseudonymizationError(Exception):
    """Sicherheitsprüfung fehlgeschlagen → Anfrage muss scheitern (fail-closed)."""


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


_GENITIVE_END = r"(?=(?:['’]?s)?(?!\w))"


def _term_body(term: str) -> str:
    # whitespace-tolerant: beliebige Leerraum-Folgen zwischen den Wörtern
    return r"\s+".join(re.escape(t) for t in term.split())


def _term_regex(term: str) -> re.Pattern:
    # Genitiv-Anhang (s, 's, ’s) darf folgen, bleibt aber außerhalb des Fundes
    return re.compile(r"(?<!\w)" + _term_body(term) + _GENITIVE_END, re.IGNORECASE)


def _trie_pattern(terms: list[str]) -> str:
    """Begriffe (Normalform) als Präfixbaum-Regex: die Regex-Engine verzweigt Zeichen
    für Zeichen statt jede Alternative einzeln zu probieren → Aufwand unabhängig von
    der Zahl der Begriffe. Leerzeichen werden zu \\s+ (Leerraum-tolerant)."""
    end = ""  # Markierung „Begriff endet hier“
    root: dict = {}
    for term in terms:
        node = root
        for ch in term:
            node = node.setdefault(ch, {})
        node[end] = {}

    def build(node: dict) -> str:
        alts = [(r"\s+" if ch == " " else re.escape(ch)) + build(child)
                for ch, child in sorted(node.items()) if ch != end]
        if not alts:
            return ""
        if len(alts) == 1 and end not in node:
            return alts[0]
        # gierig optional: längerer Begriff zuerst, sonst Rückfall auf den kürzeren
        return "(?:" + "|".join(alts) + ")" + ("?" if end in node else "")

    return build(root)


def _fold(term: str) -> str:
    return " ".join(term.split()).casefold()


class _TermMatcher:
    """Alle Begriffe in EINER kompilierten Regex (statt einer Suche je Begriff).

    Gleiche Semantik wie _term_regex je Begriff: Leerraum-tolerant, ohne Beachtung der
    Groß-/Kleinschreibung, Genitiv außerhalb des Fundes, Wortgrenzen. Je Startposition
    wird der längste passende Begriff gefunden (null-breiter Treffer per Lookahead, damit
    auch überlappende Fundstellen erfasst werden); kürzere Begriffe an derselben Stelle
    liegen innerhalb des längeren Fundes.
    """

    def __init__(self, terms: dict[str, str]):
        # terms: Normalform → Kategorie (erste Kategorie gewinnt, wie bei union_spans)
        self._terms = terms
        self._by_fold: dict[str, str] = {}
        for term, category in terms.items():
            self._by_fold.setdefault(_fold(term), category)
        self._rx = (
            re.compile(r"(?<!\w)(?=(" + _trie_pattern(list(terms)) + ")" + _GENITIVE_END + ")",
                       re.IGNORECASE)
            if terms else None
        )

    def _category(self, found: str) -> str:
        category = self._by_fold.get(_fold(found))
        if category is None:  # seltene Unicode-Sonderfälle der Groß-/Kleinschreibung
            category = next((c for t, c in self._terms.items() if _term_regex(t).fullmatch(found)),
                            next(iter(self._terms.values())))
        return category

    def spans(self, text: str) -> list[Span]:
        if self._rx is None:
            return []
        return [Span(m.start(1), m.end(1), self._category(m.group(1)), "repeat")
                for m in self._rx.finditer(text)]

    def search(self, text: str) -> bool:
        return self._rx is not None and self._rx.search(text) is not None


def _matcher(originals: dict[tuple[str, str], str]) -> _TermMatcher:
    terms: dict[str, str] = {}
    for (category, _), term in originals.items():
        terms.setdefault(_norm(term), category)
    return _TermMatcher(terms)


def _resolve_key(keys: dict, category: str, covered: str) -> tuple[str, str]:
    return (category, _norm(covered))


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
    first_full: dict[str, str] = {}  # Namensteil → Platzhalter des ersten vollen Namens
    for k, ph in keys.items():
        if k[0] == "PERSON":
            for token in k[1].split():
                first_full.setdefault(token, ph)
    for s in keep:
        if not is_single_person(s):
            continue
        term = text[s.start:s.end]
        key = ("PERSON", _norm(term))
        if key in keys:
            continue
        match = first_full.get(key[1])
        keys[key] = match or new_placeholder("PERSON", term)
        originals[key] = term

    # Wiederholungen aller ersetzten Begriffe finden; überlappende Funde werden zu einem
    # umfassenden Fund vereinigt (nie verwerfen → kein Klartext-Rest). Der umfassende Text
    # kann ein neuer Begriff sein, dessen Wiederholungen wieder gesucht werden müssen.
    while True:
        repeats = _matcher(originals).spans(text)
        final = union_spans(keep + repeats)
        new_key = False
        for s in final:
            key = _resolve_key(keys, s.category, text[s.start:s.end])
            if key not in keys:
                keys[key] = new_placeholder(s.category, text[s.start:s.end])
                originals[key] = text[s.start:s.end]
                new_key = True
        if not new_key:
            break

    parts: list[str] = []
    pos = 0
    for s in final:
        key = _resolve_key(keys, s.category, text[s.start:s.end])
        parts += [text[pos:s.start], keys[key]]
        pos = s.end
    parts.append(text[pos:])
    out = "".join(parts)

    # Fail-closed: kein Original darf im Ergebnis stehen bleiben
    if _matcher(originals).search(out):
        raise PseudonymizationError("Original nach Ersetzung noch im Text")

    # Nur Platzhalter, die im Ergebnis vorkommen, in Zuordnung und Funde übernehmen
    used = {ph for ph in result.mapping if ph in out}
    result.mapping = {ph: v for ph, v in result.mapping.items() if ph in used}
    result.findings = [f for f in result.findings if f["placeholder"] in used]
    result.text = out
    return result
