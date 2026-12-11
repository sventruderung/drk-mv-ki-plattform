"""Datenschutzfilter (Pseudonymisierung vor externen Modellen) — Gateway-Endpunkte.

Alle angemeldeten Nutzer:
- GET  /privacy/report/{token}   ersetzte Begriffe der eigenen Anfrage (15 Minuten gültig)
- POST /privacy/report/{token}   Fehltreffer melden → privacy_suggestions

Nur kv-admin:
- GET  /privacy/admin            Vorschläge, Freigabeliste, Gelerntes, Einstellungen, Statistik
- POST /privacy/suggestions/{id}/approve | reject
- POST /privacy/allowlist, DELETE /privacy/allowlist/{id}, POST /privacy/allowlist/import
- POST /privacy/learned/{id}/revoke
- PUT  /privacy/settings

COMPLIANCE: Keine Prompt-Texte, kein Mapping. Begriffe im Klartext nur in
privacy_suggestions/privacy_allowlist (Spec Abschnitt 6). Das Audit zu
privacy.suggest enthält nur die Anzahl, nie die gemeldeten Begriffe.
"""

from uuid import UUID

import httpx
from drk_shared.logging import get_logger
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ....db import plain_connection, tenant_connection
from ....privacy_logic import (
    CATEGORIES,
    REPORT_EXPIRED_MSG,
    normalize_term,
    parse_allowlist_csv,
    parse_settings,
    pick_items,
    pivot_stats,
    valid_token,
    validate_settings,
)
from .models import require_kv_admin

logger = get_logger(__name__)
router = APIRouter(prefix="/privacy", tags=["privacy"])

UNAVAILABLE_MSG = (
    "Die Datenschutzprüfung ist gerade nicht erreichbar. Bitte später erneut versuchen."
)
SETTINGS_KEYS = ("privacy_enabled", "privacy_categories", "privacy_max_chars")

_UPSERT_SUGGESTION = """
    INSERT INTO privacy_suggestions (term, term_norm, category, reason)
    VALUES ($1, $2, $3, NULLIF($4, ''))
    ON CONFLICT (term_norm, category) DO UPDATE
    SET count = privacy_suggestions.count + 1,
        updated_at = now(),
        status = CASE WHEN privacy_suggestions.status = 'abgelehnt' THEN 'offen'
                      ELSE privacy_suggestions.status END
"""
_COUNT_REPORT = """
    INSERT INTO privacy_stats (month, category, value)
    VALUES (date_trunc('month', now())::date, '_reports', 1)
    ON CONFLICT (month, category) DO UPDATE SET value = privacy_stats.value + 1
"""
_UPSERT_ALLOW_ADMIN = """
    INSERT INTO privacy_allowlist (term, term_norm, category, source, status, created_by)
    VALUES ($1, $2, $3, 'admin', 'aktiv', $4)
    ON CONFLICT (term_norm) DO UPDATE
    SET status = 'aktiv', source = 'admin', category = EXCLUDED.category
"""
_UPSERT_SETTING = """
    INSERT INTO system_settings (key, value, updated_at, updated_by)
    VALUES ($1, $2, now(), $3)
    ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = now(), updated_by = $3
"""


async def _audit(request: Request, action: str, object_id: str, info: str) -> None:
    async with tenant_connection(request.state.tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO audit_log (tenant_id, actor, action, object_type, object_id, info)
            VALUES ($1, $2, $3, 'privacy', $4, $5)
            """,
            request.state.tenant_id, request.state.user_id or "", action, object_id, info,
        )


async def _fetch_report(request: Request, token: str) -> list[dict]:
    """Funde einer Anfrage vom privacy-service — nur für denselben Nutzer (user_id)."""
    if not valid_token(token):
        raise HTTPException(status_code=404, detail=REPORT_EXPIRED_MSG)
    base = request.app.state.settings.privacy_service_url
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{base}/report/{token}",
                params={"user_id": request.state.user_id or ""},
            )
    except httpx.HTTPError as e:
        logger.info("privacy.report.unreachable", error=type(e).__name__)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MSG) from None
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail=REPORT_EXPIRED_MSG)
    if resp.status_code != 200:
        logger.info("privacy.report.failed", status=resp.status_code)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MSG)
    return list(resp.json().get("items", []))


# ── Fehltreffer melden (alle angemeldeten Nutzer) ─────────────────────────────

@router.get("/report/{token}")
async def get_report(token: str, request: Request):
    return {"items": await _fetch_report(request, token)}


class ReportRequest(BaseModel):
    indices: list[int] = Field(default_factory=list, max_length=500)
    reason: str = Field(default="", max_length=500)


@router.post("/report/{token}")
async def submit_report(token: str, body: ReportRequest, request: Request):
    items = pick_items(await _fetch_report(request, token), body.indices)
    if not items:
        raise HTTPException(status_code=422, detail="Bitte mindestens einen Begriff auswählen.")
    reason = body.reason.strip()
    async with plain_connection() as conn:
        async with conn.transaction():
            for item in items:
                term = str(item["term"]).strip()
                await conn.execute(
                    _UPSERT_SUGGESTION, term, normalize_term(term), item["category"], reason
                )
            await conn.execute(_COUNT_REPORT)
    # AUDIT: nur die Anzahl — die Begriffe selbst stehen nur in privacy_suggestions
    await _audit(request, "privacy.suggest", "report", f"{len(items)} Begriff(e) gemeldet")
    logger.info("privacy.suggest", count=len(items))
    return {"submitted": len(items)}


# ── Verwaltung (kv-admin) ─────────────────────────────────────────────────────

@router.get("/admin")
async def admin_overview(request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        # Datensparsamkeit (Spec Abschnitt 6): abgelehnte Vorschläge nach 30 Tagen löschen
        await conn.execute(
            "DELETE FROM privacy_suggestions "
            "WHERE status = 'abgelehnt' AND updated_at < now() - interval '30 days'"
        )
        suggestions = await conn.fetch(
            "SELECT id, term, category, reason, count, created_at, updated_at "
            "FROM privacy_suggestions WHERE status = 'offen' "
            "ORDER BY count DESC, updated_at DESC"
        )
        allowlist = await conn.fetch(
            "SELECT id, term, category, source, created_at FROM privacy_allowlist "
            "WHERE source IN ('admin', 'suggestion') AND status = 'aktiv' ORDER BY term_norm"
        )
        learned = await conn.fetch(
            "SELECT id, term, category, status, created_at FROM privacy_allowlist "
            "WHERE source = 'learned' ORDER BY status, term_norm"
        )
        settings_rows = await conn.fetch(
            "SELECT key, value FROM system_settings WHERE key = ANY($1::text[])",
            list(SETTINGS_KEYS),
        )
        stats_rows = await conn.fetch(
            "SELECT month, category, value FROM privacy_stats "
            "WHERE month >= (date_trunc('month', now()) - interval '11 months')::date"
        )
    return {
        "suggestions": [dict(r) for r in suggestions],
        "allowlist": [dict(r) for r in allowlist],
        "learned": [dict(r) for r in learned],
        "settings": parse_settings({r["key"]: r["value"] for r in settings_rows}),
        "stats": pivot_stats([dict(r) for r in stats_rows]),
    }


async def _raise_not_open(conn, suggestion_id: UUID) -> None:
    """Kein offener Vorschlag: 409 wenn bereits bearbeitet, sonst 404."""
    exists = await conn.fetchval(
        "SELECT 1 FROM privacy_suggestions WHERE id = $1", suggestion_id
    )
    if exists:
        raise HTTPException(status_code=409, detail="Vorschlag ist bereits bearbeitet.")
    raise HTTPException(status_code=404, detail="Vorschlag nicht gefunden.")


@router.post("/suggestions/{suggestion_id}/approve")
async def approve_suggestion(suggestion_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "UPDATE privacy_suggestions SET status = 'freigegeben', updated_at = now() "
                "WHERE id = $1 AND status = 'offen' RETURNING term, term_norm, category",
                suggestion_id,
            )
            if row is None:
                await _raise_not_open(conn, suggestion_id)
            await conn.execute(
                """
                INSERT INTO privacy_allowlist
                    (term, term_norm, category, source, status, created_by)
                VALUES ($1, $2, $3, 'suggestion', 'aktiv', $4)
                ON CONFLICT (term_norm) DO UPDATE
                SET category = EXCLUDED.category,
                    status = 'aktiv',
                    source = CASE WHEN privacy_allowlist.source = 'admin'
                                  THEN 'admin' ELSE 'suggestion' END
                """,
                row["term"], row["term_norm"], row["category"], request.state.user_id or "",
            )
    await _audit(
        request, "privacy.allowlist", str(suggestion_id),
        f"Vorschlag freigegeben: {row['term']} ({row['category']})",
    )
    return {"id": str(suggestion_id), "status": "freigegeben"}


@router.post("/suggestions/{suggestion_id}/reject")
async def reject_suggestion(suggestion_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "UPDATE privacy_suggestions SET status = 'abgelehnt', updated_at = now() "
            "WHERE id = $1 AND status = 'offen' RETURNING id",
            suggestion_id,
        )
        if row is None:
            await _raise_not_open(conn, suggestion_id)
    # Kein Begriff im Audit: ein abgelehnter Vorschlag kann ein echter Personenname sein
    await _audit(request, "privacy.allowlist", str(suggestion_id), "Vorschlag abgelehnt")
    return {"id": str(suggestion_id), "status": "abgelehnt"}


class AllowlistRequest(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    category: str = "PERSON"


@router.post("/allowlist")
async def add_allowlist(body: AllowlistRequest, request: Request):
    require_kv_admin(request)
    term = body.term.strip()
    category = body.category.strip().upper()
    if not term:
        raise HTTPException(status_code=422, detail="Bitte einen Begriff eingeben.")
    if category not in CATEGORIES:
        raise HTTPException(status_code=422, detail=f"Unbekannte Kategorie: {category}.")
    async with plain_connection() as conn:
        await conn.execute(
            _UPSERT_ALLOW_ADMIN, term, normalize_term(term), category,
            request.state.user_id or "",
        )
        entry_id = await conn.fetchval(
            "SELECT id FROM privacy_allowlist WHERE term_norm = $1", normalize_term(term)
        )
    await _audit(request, "privacy.allowlist", str(entry_id), f"hinzugefügt: {term} ({category})")
    return {"id": str(entry_id)}


@router.delete("/allowlist/{entry_id}")
async def remove_allowlist(entry_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "DELETE FROM privacy_allowlist "
            "WHERE id = $1 AND source IN ('admin', 'suggestion') RETURNING term",
            entry_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
    await _audit(request, "privacy.allowlist", str(entry_id), f"entfernt: {row['term']}")
    return {"deleted": str(entry_id)}


class ImportRequest(BaseModel):
    csv: str = Field(max_length=500_000)


@router.post("/allowlist/import")
async def import_allowlist(body: ImportRequest, request: Request):
    require_kv_admin(request)
    try:
        entries = parse_allowlist_csv(body.csv)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if not entries:
        raise HTTPException(status_code=422, detail="Keine Begriffe gefunden.")
    actor = request.state.user_id or ""
    async with plain_connection() as conn:
        async with conn.transaction():
            await conn.executemany(
                _UPSERT_ALLOW_ADMIN,
                [(term, normalize_term(term), cat, actor) for term, cat in entries],
            )
    await _audit(
        request, "privacy.allowlist", "import", f"CSV-Import: {len(entries)} Begriff(e)"
    )
    return {"imported": len(entries)}


@router.post("/learned/{entry_id}/revoke")
async def revoke_learned(entry_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "UPDATE privacy_allowlist SET status = 'widerrufen' "
            "WHERE id = $1 AND source = 'learned' RETURNING id",
            entry_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
    # Kein Name im Audit: zurückgenommen wird gerade, weil es eine private Person sein kann
    await _audit(
        request, "privacy.learned_revoke", str(entry_id),
        "Einstufung 'öffentlich' zurückgenommen — Name wird künftig ersetzt",
    )
    return {"id": str(entry_id), "status": "widerrufen"}


class PrivacySettingsRequest(BaseModel):
    enabled: bool
    categories: list[str]
    max_chars: int


@router.put("/settings")
async def update_settings(body: PrivacySettingsRequest, request: Request):
    require_kv_admin(request)
    try:
        validate_settings(body.enabled, body.categories, body.max_chars)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    categories = [c for c in CATEGORIES if c in body.categories]
    values = {
        "privacy_enabled": "true" if body.enabled else "false",
        "privacy_categories": ",".join(categories),
        "privacy_max_chars": str(body.max_chars),
    }
    async with plain_connection() as conn:
        async with conn.transaction():
            for key, value in values.items():
                await conn.execute(_UPSERT_SETTING, key, value, request.state.user_id or "")
    await _audit(
        request, "privacy.config", "settings",
        f"Filter aktiv: {body.enabled} | Kategorien: {', '.join(categories)} "
        f"| Größengrenze: {body.max_chars}"
        + ("" if body.enabled else " | EXTERNE MODELLE GESPERRT"),
    )
    logger.info("privacy.config", enabled=body.enabled, categories=len(categories))
    return {"enabled": body.enabled, "categories": categories, "max_chars": body.max_chars}
