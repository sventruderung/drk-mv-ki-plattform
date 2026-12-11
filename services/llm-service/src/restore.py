"""Rückübersetzung von Platzhaltern im Antwort-Stream externer Modelle.

Externe Modelle bekommen nur Text mit Platzhaltern wie ``[PERSON_1]``.
``StreamRestorer`` ersetzt sie in der Antwort wieder durch die Originalwerte.
Ein Platzhalter kann über mehrere Stream-Abschnitte verteilt ankommen; deshalb
wird das Ende eines Abschnitts (höchstens 32 Zeichen) zurückgehalten, solange
es der Anfang eines Platzhalters sein kann.

COMPLIANCE: Mapping und Text werden nie geloggt.
"""

import re

CATEGORIES = (
    "PERSON",
    "EMAIL",
    "TELEFON",
    "ADRESSE",
    "IBAN",
    "DATUM",
    "KENNUNG",
    "GESUNDHEIT",
    "SENSIBEL",
)
MAX_HOLD = 32

_CATS = "|".join(CATEGORIES)
# Variante 1: mit eckigen Klammern, Leerzeichen innen erlaubt: [PERSON_1], [Person 1], [ PERSON_1 ]
# Variante 2: ohne (oder mit halber) Klammer, nur mit Unterstrich: PERSON_1
# Leerzeichen außerhalb der Klammern werden nie mitersetzt.
_PLACEHOLDER = re.compile(
    rf"\[\s*({_CATS})[ _](\d+)\s*\]|\[?({_CATS})_(\d+)\]?",
    re.IGNORECASE,
)
# Grammatik für einen noch unvollständigen Platzhalter am Abschnittsende
_PARTIAL = re.compile(r"\[?\s*([A-Za-z]*)([ _]\d*\s*)?")


def _could_start_placeholder(rest: str) -> bool:
    """True, wenn ``rest`` der Anfang eines Platzhalters sein kann."""
    if not rest or not (rest[0] == "[" or rest[0].isalpha()):
        return False
    m = _PARTIAL.fullmatch(rest)
    if m is None:
        return False
    letters = m.group(1).upper()
    if not letters:
        return rest[0] == "["
    if m.group(2) is not None:
        return letters in CATEGORIES
    return any(cat.startswith(letters) for cat in CATEGORIES)


class StreamRestorer:
    def __init__(self, mapping: dict[str, str]):
        self._mapping = mapping
        self._buf = ""

    def _replace(self, match: re.Match) -> str:
        category = match.group(1) or match.group(3)
        number = match.group(2) or match.group(4)
        key = f"[{category.upper()}_{int(number)}]"
        return self._mapping.get(key, match.group(0))

    def _restore(self, text: str) -> str:
        return _PLACEHOLDER.sub(self._replace, text)

    def _hold_start(self, text: str) -> int:
        for i in range(max(0, len(text) - MAX_HOLD), len(text)):
            if _could_start_placeholder(text[i:]):
                return i
        return len(text)

    def feed(self, chunk: str) -> str:
        """Nimmt einen Stream-Abschnitt an und gibt den sicher ausgebbaren Teil zurück."""
        self._buf += chunk
        cut = self._hold_start(self._buf)
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._restore(ready)

    def flush(self) -> str:
        """Gibt den zurückgehaltenen Rest aus (am Stream-Ende aufrufen)."""
        rest, self._buf = self._buf, ""
        return self._restore(rest)
