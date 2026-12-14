"""Erkennungsqualität und Laufzeit auf dem GX10 messen (Abnahmekriterien Spec Abschnitt 9).

Aufruf im Image:  python -m eval.run_eval
Exit-Code 0 nur, wenn Erkennung ≥ 95 % und 60.000 Zeichen < 3 s.
"""

import sys
import time

from src.detector import GlinerDetector
from src.patterns import find_patterns
from src.spans import CATEGORIES, merge_spans

from .testset import CASES, HOLDOUT

ALL = set(CATEGORIES)


def overlap(found: str, term: str) -> bool:
    """Fund und Soll-Begriff überlappen um mindestens die Hälfte der Länge des Soll-Begriffs."""
    f, t = found.lower(), term.lower()
    if t in f or f in t:
        common = min(len(f), len(t))
    else:
        common = max((k for k in range(1, min(len(f), len(t)) + 1)
                      if any(f[i:i + k] in t for i in range(len(f) - k + 1))), default=0)
    return common * 2 >= len(t)


def is_hit(found: list[tuple[str, str]], term: str, cat: str) -> bool:
    return any(c == cat and overlap(f, term) for f, c in found)


def main() -> int:
    det = GlinerDetector("urchade/gliner_multi_pii-v1", 0.4, 1200)
    det.load()
    hits = total = fp = 0
    grp = {"alt": [0, 0], "holdout": [0, 0]}
    missed, fps = [], []
    for case in [*CASES, *HOLDOUT]:
        g = grp["holdout" if case in HOLDOUT else "alt"]
        text = case["text"]
        spans = merge_spans(find_patterns(text, ALL) + det.detect(text, ALL))
        found = [(text[s.start:s.end], s.category) for s in spans]
        for term, cat in dict.fromkeys(case["soll"]):
            total += 1
            g[1] += 1
            if is_hit(found, term, cat):
                hits += 1
                g[0] += 1
            else:
                missed.append(f"{case['name']}: {term} ({cat})")
        for f, cat in found:
            if not any(overlap(f, t) for t, _ in case["soll"]) and not any(
                    overlap(f, p) for p in case["oeffentlich"]):
                fp += 1
                fps.append(f"{case['name']}: {f} -> {cat}")
    recall = hits / total
    base = " ".join(c["text"] for c in [*CASES, *HOLDOUT])
    doc = (base + " ") * (60_000 // len(base) + 1)
    # Aufwärmen (CUDA-Kernel, Speicher), damit die Messung dem laufenden Dienst entspricht
    det.detect(doc[:60_000], ALL)
    t = time.perf_counter()
    merge_spans(find_patterns(doc[:60_000], ALL) + det.detect(doc[:60_000], ALL))
    secs = time.perf_counter() - t
    print(f"Gerät: {det.device}")
    print(f"Erkennung: {hits}/{total} = {recall:.1%}")
    for name, (h, n) in grp.items():
        print(f"  Erkennung {name}: {h}/{n} = {h / max(n, 1):.1%}")
    print(f"Fehltreffer: {fp}")
    for m in missed:
        print("  verpasst:", m)
    for f in fps:
        print("  fehltreffer:", f)
    print(f"60.000 Zeichen: {secs:.2f} s")
    ok = recall >= 0.95 and secs < 3.0
    print("ABNAHME:", "OK" if ok else "NICHT ERFÜLLT")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
