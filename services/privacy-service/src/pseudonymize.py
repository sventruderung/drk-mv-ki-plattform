"""Platzhalter vergeben und Text ersetzen.

- Gleicher Wortlaut (ohne Groß-/Kleinschreibung) → gleicher Platzhalter.
- Einzelner Name, der Teil eines vollständigen Namens derselben Nachricht ist
  („Haack“ / „Simone Haack“, „Finn“ / „Finn Albrecht“) → Platzhalter der Person.
- Nicht erkannte Wiederholungen ersetzter Begriffe werden ebenfalls ersetzt.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .spans import Span


@dataclass
class PseudoResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)


class PseudonymizationError(Exception):
    """Sicherheitsprüfung fehlgeschlagen → Anfrage muss scheitern (fail-closed)."""


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


def _term_regex(term: str) -> re.Pattern:
    # whitespace-tolerant: beliebige Leerraum-Folgen zwischen den Wörtern
    body = r"\s+".join(re.escape(t) for t in term.split())
    return re.compile(r"(?<!\w)" + body + r"(?!\w)", re.IGNORECASE)


_RANK = {"pattern": 0, "ner": 1, "repeat": 2}


def _union_spans(spans: list[Span]) -> list[Span]:
    """Überlappende Spans zu einem umfassenden Span vereinigen (Kategorie des
    längsten, bei Gleichstand ranghöchsten Teils)."""
    out: list[Span] = []
    cluster: list[Span] = []
    end = -1

    def flush():
        if cluster:
            best = min(cluster, key=lambda x: (-(x.end - x.start), _RANK.get(x.source, 9)))
            out.append(Span(min(x.start for x in cluster), max(x.end for x in cluster),
                            best.category, best.source))

    for sp in sorted(spans, key=lambda x: (x.start, -x.end)):
        if cluster and sp.start < end:
            cluster.append(sp)
            end = max(end, sp.end)
        else:
            flush()
            cluster, end = [sp], sp.end
    flush()
    return out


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

    # Wiederholungen aller ersetzten Begriffe finden; überlappende Funde werden zu einem
    # umfassenden Fund vereinigt (nie verwerfen → kein Klartext-Rest). Der umfassende Text
    # kann ein neuer Begriff sein, dessen Wiederholungen wieder gesucht werden müssen.
    while True:
        repeats: list[Span] = []
        for (category, _), term in originals.items():
            repeats += [Span(m.start(), m.end(), category, "repeat")
                        for m in _term_regex(term).finditer(text)]
        final = _union_spans(keep + repeats)
        new_key = False
        for s in final:
            key = (s.category, _norm(text[s.start:s.end]))
            if key not in keys:
                keys[key] = new_placeholder(s.category, text[s.start:s.end])
                originals[key] = text[s.start:s.end]
                new_key = True
        if not new_key:
            break

    out = text
    for s in reversed(final):
        out = out[:s.start] + keys[(s.category, _norm(text[s.start:s.end]))] + out[s.end:]

    # Fail-closed: kein Original darf im Ergebnis stehen bleiben
    for term in originals.values():
        if _term_regex(term).search(out):
            raise PseudonymizationError("Original nach Ersetzung noch im Text")

    # Nur Platzhalter, die im Ergebnis vorkommen, in Zuordnung und Funde übernehmen
    used = {ph for ph in result.mapping if ph in out}
    result.mapping = {ph: v for ph, v in result.mapping.items() if ph in used}
    result.findings = [f for f in result.findings if f["placeholder"] in used]
    result.text = out
    return result
