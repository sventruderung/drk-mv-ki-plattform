"""Ablauf einer Anfrage: Einstellungen → Muster + GLiNER → Einstufung → Ersetzen."""

import asyncio
import time
from dataclasses import dataclass

from drk_shared.logging import get_logger

from .classifier import classify_persons
from .patterns import find_patterns
from .pseudonymize import pseudonymize
from .reports import ReportStore
from .spans import union_spans

logger = get_logger(__name__)
_CONTEXT = 100
_last_housekeeping = 0.0


class Disabled(Exception):
    pass


class TooLarge(Exception):
    def __init__(self, max_chars: int):
        super().__init__(max_chars)
        self.max_chars = max_chars


@dataclass
class Deps:
    store: object
    detector: object
    ask_llm: object
    reports: ReportStore


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


async def process(text: str, user_id: str, deps: Deps) -> dict:
    global _last_housekeeping
    cfg = await deps.store.load_settings()
    if not cfg.enabled:
        raise Disabled()
    if len(text) > cfg.max_chars:
        raise TooLarge(cfg.max_chars)

    t0 = time.perf_counter()
    # CPU-lastige Schritte außerhalb der Event-Loop → /health und andere Anfragen
    # bleiben auch bei großen Texten erreichbar
    spans = await asyncio.to_thread(find_patterns, text, set(cfg.categories))
    spans += await asyncio.to_thread(deps.detector.detect, text, set(cfg.categories))
    spans = union_spans(spans)

    active, revoked = await deps.store.load_allowlist()
    candidates: dict[str, str] = {}
    originals: dict[str, str] = {}
    for s in spans:
        if s.category != "PERSON":
            continue
        term = _norm(text[s.start:s.end])
        if term in active or term in revoked or term in candidates:
            continue
        candidates[term] = text[max(0, s.start - _CONTEXT): s.end + _CONTEXT]
        originals[term] = " ".join(text[s.start:s.end].split())
    public = await classify_persons(candidates, deps.store, deps.ask_llm, originals)

    def is_allowed(term: str, category: str) -> bool:
        n = _norm(term)
        return n in active or (category == "PERSON" and n in public)

    result = await asyncio.to_thread(pseudonymize, text, spans, is_allowed)

    counts: dict[str, int] = {}
    for f in result.findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    token = None
    if result.findings:
        items = [{"term": result.mapping[f["placeholder"]], "category": f["category"]}
                 for f in result.findings]
        token = deps.reports.put(user_id, items)
    await deps.store.record_stats(counts, bool(result.findings))

    if time.monotonic() - _last_housekeeping > 3600:
        _last_housekeeping = time.monotonic()
        await deps.store.housekeeping()

    # COMPLIANCE: nur Anzahlen und Dauer loggen
    logger.info("privacy.pseudonymize", chars=len(text), findings=len(result.findings),
                ms=round((time.perf_counter() - t0) * 1000))
    return {"text": result.text, "mapping": result.mapping, "findings": result.findings,
            "report_token": token}
