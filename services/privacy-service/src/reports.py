"""Funde der letzten Anfrage je Nutzer für „Fehltreffer melden“.

Nur im Arbeitsspeicher, standardmäßig 15 Minuten. Nie auf Platte, nie im Log.
"""

import secrets
import time


class ReportStore:
    def __init__(self, ttl: float = 900, clock=time.monotonic):
        self._ttl = ttl
        self._clock = clock
        self._entries: dict[str, tuple[float, str, list[dict]]] = {}

    def _purge(self) -> None:
        now = self._clock()
        for token in [t for t, (exp, _, _) in self._entries.items() if exp <= now]:
            del self._entries[token]

    def put(self, user_id: str, items: list[dict]) -> str:
        self._purge()
        token = secrets.token_urlsafe(16)
        self._entries[token] = (self._clock() + self._ttl, user_id, items)
        return token

    def get(self, token: str, user_id: str) -> list[dict] | None:
        self._purge()
        entry = self._entries.get(token)
        if entry is None or entry[1] != user_id:
            return None
        return entry[2]
