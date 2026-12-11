"""Client für den internen privacy-service (POST /pseudonymize).

Fail-closed: Jede Störung auf dem Prüfweg wird zu einer Ausnahme; der Aufrufer
ruft den externen Anbieter dann nicht auf.

COMPLIANCE: Text und Mapping werden nie geloggt; Ausnahmen enthalten nur
Statuscodes bzw. Fehlerklassen.
"""

import httpx


class PrivacyUnavailable(Exception):
    """privacy-service nicht erreichbar, Timeout, 503 oder unerwartete Antwort."""


class PrivacyTooLarge(Exception):
    """Text überschreitet die Größengrenze des privacy-service (HTTP 413)."""

    def __init__(self, max_chars: int | None = None):
        super().__init__(f"too_large (max_chars={max_chars})")
        self.max_chars = max_chars


async def pseudonymize(
    base_url: str, text: str, user_id: str, tenant_id: str, timeout: float = 10.0
) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{base_url.rstrip('/')}/pseudonymize",
                json={"text": text, "user_id": user_id, "tenant_id": tenant_id},
            )
    except httpx.HTTPError as exc:
        raise PrivacyUnavailable(exc.__class__.__name__) from None

    if resp.status_code == 413:
        try:
            max_chars = int(resp.json()["max_chars"])
        except (ValueError, KeyError, TypeError):
            max_chars = None
        raise PrivacyTooLarge(max_chars)
    if resp.status_code != 200:
        raise PrivacyUnavailable(f"HTTP {resp.status_code}")

    try:
        data = resp.json()
    except ValueError:
        raise PrivacyUnavailable("invalid_json") from None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("text"), str)
        or not isinstance(data.get("mapping"), dict)
        or not isinstance(data.get("findings"), list)
    ):
        raise PrivacyUnavailable("invalid_response")
    return data
