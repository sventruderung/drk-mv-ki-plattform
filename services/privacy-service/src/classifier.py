"""Einstufung gefundener Personen: öffentlich (historisch/allgemein bekannt) oder privat.

Reihenfolge: Gedächtnis „privat“ (HMAC) → lokales LLM → Ergebnis merken.
Jeder Name wird einzeln angefragt (Batching verfälscht die Einstufung).
Fehler/Timeout/ungültige Antwort ⇒ privat (es wird ersetzt), nichts gemerkt.
"""

import asyncio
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
    "properties": {"oeffentlich": {"type": "boolean"}},
    "required": ["oeffentlich"],
}

_BUDGET_S = 5.0  # Gesamtbudget je classify_persons-Aufruf
_MAX_PARALLEL = 4


def _norm(name: str) -> str:
    return " ".join(name.split()).lower()


def make_ollama_ask(base_url: str, model: str, timeout: float = _BUDGET_S) -> AskLlm:
    """Fragt je Aufruf genau EINEN Namen (Liste mit einem Eintrag); Fehler → Exception."""

    async def ask(items: list[tuple[str, str]]) -> dict[str, bool]:
        (name, context), = items
        payload = {
            "model": model,
            "stream": False,
            "format": _SCHEMA,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": _SYSTEM + " Beurteile nur diesen einen Namen."},
                {"role": "user", "content": json.dumps(
                    {"name": name, "kontext": context}, ensure_ascii=False)},
            ],
        }
        if "qwen3" in model.lower():
            payload["think"] = False
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{base_url}/api/chat", json=payload)
            resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        verdict = data["oeffentlich"]
        if not isinstance(verdict, bool):
            raise ValueError("oeffentlich ist kein Boolean")
        return {_norm(name): verdict}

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
    terms = list(unknown)
    sem = asyncio.Semaphore(_MAX_PARALLEL)

    async def one(term: str) -> dict[str, bool]:
        async with sem:
            return await ask_llm([(originals.get(term, term), unknown[term])])

    tasks = [asyncio.ensure_future(one(t)) for t in terms]
    # Gesamtbudget für den ganzen Aufruf; was bis dahin nicht entschieden ist → privat
    _, pending = await asyncio.wait(tasks, timeout=_BUDGET_S)
    for t in pending:
        t.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    results = [
        (t.exception() or t.result()) if not t.cancelled() else TimeoutError()
        for t in tasks
    ]
    failed = sum(isinstance(r, BaseException) for r in results)
    if failed:
        logger.warning("privacy.classify_failed", names=failed, total=len(terms))
    public: set[str] = set()
    for term, res in zip(terms, results, strict=True):
        if isinstance(res, BaseException):  # Fehler/Timeout → privat, nichts merken
            continue
        if res.get(term, False):
            public.add(term)
            await store.remember_public(originals.get(term, term))
        else:
            await store.remember_private(term)
    return public
