"""Fundstellen (Spans) und deren Zusammenführung."""

from dataclasses import dataclass

CATEGORIES: tuple[str, ...] = (
    "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
    "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
)

_SOURCE_RANK = {"pattern": 0, "ner": 1, "repeat": 2}


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    category: str
    source: str  # "pattern" | "ner" | "repeat"


def merge_spans(spans: list[Span]) -> list[Span]:
    """Überlappende Funde auflösen: längster Fund gewinnt, bei gleicher Länge
    Muster vor NER vor Wiederholung. Ergebnis nach Startposition sortiert."""
    ordered = sorted(
        spans,
        key=lambda s: (-(s.end - s.start), _SOURCE_RANK.get(s.source, 9), s.start),
    )
    chosen: list[Span] = []
    for s in ordered:
        if all(s.end <= c.start or s.start >= c.end for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)


def union_spans(spans: list[Span]) -> list[Span]:
    """Überlappende Spans zu einem umfassenden Span vereinigen (Kategorie des
    längsten, bei Gleichstand ranghöchsten Teils)."""
    out: list[Span] = []
    cluster: list[Span] = []
    end = -1

    def flush():
        if cluster:
            best = min(cluster, key=lambda x: (-(x.end - x.start), _SOURCE_RANK.get(x.source, 9)))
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
