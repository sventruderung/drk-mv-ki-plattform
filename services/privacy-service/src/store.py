"""Postgres-Zugriff des privacy-service (globale Tabellen, siehe 09_privacy.sql).

COMPLIANCE: Private Namen nur als HMAC; keine Texte, keine Mappings.
"""

import hashlib
import hmac
from dataclasses import dataclass

from .spans import CATEGORIES

_DEFAULT_MAX = 200_000


@dataclass(frozen=True)
class PrivacySettings:
    enabled: bool
    categories: frozenset[str]
    max_chars: int


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


def parse_settings(values: dict[str, str]) -> PrivacySettings:
    enabled = values.get("privacy_enabled", "true").strip().lower() != "false"
    # Leere oder ungültige Liste = alle Kategorien (gleiche Regel wie api-gateway)
    cats = frozenset(
        c.strip().upper() for c in values.get("privacy_categories", "").split(",")
        if c.strip().upper() in CATEGORIES
    ) or frozenset(CATEGORIES)
    try:
        max_chars = int(values.get("privacy_max_chars", _DEFAULT_MAX))
    except ValueError:
        max_chars = _DEFAULT_MAX
    return PrivacySettings(enabled=enabled, categories=cats, max_chars=max_chars)


def name_hmac(key: bytes, term: str) -> str:
    return hmac.new(key, _norm(term).encode(), hashlib.sha256).hexdigest()


class Store:
    def __init__(self, pool, hmac_key: bytes):
        self._pool = pool
        self._key = hmac_key

    async def load_settings(self) -> PrivacySettings:
        rows = await self._pool.fetch(
            "SELECT key, value FROM system_settings WHERE key LIKE 'privacy_%'"
        )
        return parse_settings({r["key"]: r["value"] for r in rows})

    async def load_allowlist(self) -> tuple[set[str], set[str]]:
        rows = await self._pool.fetch("SELECT term_norm, status FROM privacy_allowlist")
        active = {r["term_norm"] for r in rows if r["status"] == "aktiv"}
        revoked = {r["term_norm"] for r in rows if r["status"] == "widerrufen"}
        return active, revoked

    async def is_known_private(self, term: str) -> bool:
        row = await self._pool.fetchrow(
            "UPDATE privacy_private_hashes SET last_seen = now() WHERE hmac = $1 RETURNING 1",
            name_hmac(self._key, term),
        )
        return row is not None

    async def remember_private(self, term: str) -> None:
        await self._pool.execute(
            "INSERT INTO privacy_private_hashes (hmac) VALUES ($1) "
            "ON CONFLICT (hmac) DO UPDATE SET last_seen = now()",
            name_hmac(self._key, term),
        )

    async def remember_public(self, term: str) -> None:
        # ON CONFLICT DO NOTHING: ein widerrufener Eintrag bleibt widerrufen
        await self._pool.execute(
            "INSERT INTO privacy_allowlist (term, term_norm, category, source, created_by) "
            "VALUES ($1, $2, 'PERSON', 'learned', 'privacy-service') "
            "ON CONFLICT (term_norm) DO NOTHING",
            " ".join(term.split()), _norm(term),
        )

    async def record_stats(self, categories: dict[str, int], had_findings: bool) -> None:
        counts = dict(categories)
        counts["_requests"] = 1
        if had_findings:
            counts["_with_findings"] = 1
        async with self._pool.acquire() as conn:
            for cat, n in counts.items():
                await conn.execute(
                    "INSERT INTO privacy_stats (month, category, value) "
                    "VALUES (date_trunc('month', now())::date, $1, $2) "
                    "ON CONFLICT (month, category) DO UPDATE "
                    "SET value = privacy_stats.value + $2",
                    cat, n,
                )

    async def housekeeping(self) -> None:
        await self._pool.execute(
            "DELETE FROM privacy_private_hashes WHERE last_seen < now() - interval '90 days'"
        )

    async def check_model(self, model_name: str) -> None:
        """Neues Erkennungsmodell → gelerntes Gedächtnis leeren (Spec Abschnitt 6)."""
        row = await self._pool.fetchrow(
            "SELECT value FROM system_settings WHERE key = 'privacy_model'"
        )
        if row is not None and row["value"] == model_name:
            return
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM privacy_allowlist WHERE source = 'learned' AND status = 'aktiv'"
                )
                await conn.execute("DELETE FROM privacy_private_hashes")
                await conn.execute(
                    "INSERT INTO system_settings (key, value, updated_at, updated_by) "
                    "VALUES ('privacy_model', $1, now(), 'privacy-service') "
                    "ON CONFLICT (key) DO UPDATE SET value = $1, updated_at = now()",
                    model_name,
                )
