"""Einstufung gefundener Personen: öffentlich (historisch/allgemein bekannt) oder privat.

Reihenfolge: Gedächtnis „privat“ (HMAC) → lokales LLM → Ergebnis merken.
Fehler oder fehlende Antwort ⇒ privat (es wird ersetzt).
"""

import json
from collections.abc import Awaitable, Callable

import httpx
from drk_shared.logging import get_logger

logger = get_logger(__name__)

AskLlm = Callable[[list[tuple[str, str]]], Awaitable[dict[str, bool]]]

_SYSTEM = (
    "Du stufst Personennamen ein. 'oeffentlich' ist nur dann true, wenn es sich um eine "
    "historische oder allgemein bekannte Persönlichkeit handelt, die unabhängig von diesem "
    "Text weithin bekannt ist (z. B. Komponisten, Dichter, Figuren der Weltliteratur, "
    "Personen der Zeitgeschichte). Lebende Mitarbeitende, Ensemblemitglieder, "
    "Privatpersonen, reine Vornamen und unbekannte Namen: false. Im Zweifel false. "
    "Antworte nur mit dem JSON-Objekt."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "personen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "oeffentlich": {"type": "boolean"}},
                "required": ["name", "oeffentlich"],
            },
        }
    },
    "required": ["personen"],
}


def make_ollama_ask(base_url: str, model: str, timeout: float = 5.0) -> AskLlm:
    async def ask(items: list[tuple[str, str]]) -> dict[str, bool]:
        payload = {
            "model": model,
            "stream": False,
            "format": _SCHEMA,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": json.dumps(
                    [{"name": n, "kontext": c} for n, c in items], ensure_ascii=False)},
            ],
        }
        if "qwen3" in model.lower():
            payload["think"] = False
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{base_url}/api/chat", json=payload)
            resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        return {
            " ".join(e["name"].split()).lower(): bool(e["oeffentlich"])
            for e in data.get("personen", [])
        }

    return ask


async def classify_persons(
    candidates: dict[str, str], store, ask_llm: AskLlm,
    originals: dict[str, str] | None = None,
) -> set[str]:
    """candidates: Normalform → Kontext; originals: Normalform → Originalschreibweise
    (für LLM-Anfrage und Freigabeliste; Schlüssel/HMAC bleiben normalisiert)."""
    originals = originals or {}
    unknown: dict[str, str] = {}
    for term, ctx in candidates.items():
        if not await store.is_known_private(term):
            unknown[term] = ctx
    if not unknown:
        return set()
    try:
        verdicts = await ask_llm([(originals.get(t, t), c) for t, c in unknown.items()])
    except Exception as e:  # Timeout, HTTP-, JSON-Fehler → alles privat, nichts merken
        logger.warning("privacy.classify_failed", error=type(e).__name__, names=len(unknown))
        return set()
    public: set[str] = set()
    for term in unknown:
        if verdicts.get(term, False):
            public.add(term)
            await store.remember_public(originals.get(term, term))
        else:
            await store.remember_private(term)
    return public
