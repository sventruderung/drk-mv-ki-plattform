"""privacy-service: Erkennung und Pseudonymisierung personenbezogener Daten.

Nur im internen Docker-Netz erreichbar. COMPLIANCE: keine Texte, keine Mappings
im Log oder auf Platte.
"""

import asyncio
from contextlib import asynccontextmanager

import asyncpg
from drk_shared.logging import configure_logging, get_logger
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import pseudonymize, service
from .classifier import make_ollama_ask
from .config import Settings
from .detector import GlinerDetector
from .reports import ReportStore
from .store import Store

settings = Settings()
configure_logging(level=settings.log_level, service_name="privacy-service")
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if len(settings.privacy_hmac_key) < 32:
        raise RuntimeError("PRIVACY_HMAC_KEY fehlt oder ist zu kurz (mind. 32 Zeichen).")
    app.state.ready = False
    pool = await asyncpg.create_pool(
        host=settings.postgres_host, port=settings.postgres_port,
        database=settings.postgres_db, user=settings.postgres_user,
        password=settings.postgres_password, min_size=1, max_size=5,
    )
    store = Store(pool, settings.privacy_hmac_key.encode())
    detector = GlinerDetector(settings.gliner_model, settings.gliner_threshold,
                              settings.chunk_chars)
    app.state.deps = service.Deps(
        store=store, detector=detector,
        ask_llm=make_ollama_ask(settings.ollama_base_url, settings.ollama_default_model,
                                settings.classify_timeout),
        reports=ReportStore(ttl=settings.report_ttl),
    )
    await asyncio.to_thread(detector.load)
    await store.check_model(settings.gliner_model)
    app.state.ready = True
    logger.info("privacy-service.ready", device=detector.device, model=settings.gliner_model)
    yield
    await pool.close()


class CatchAllErrors:
    """Unerwartete Fehler → 500 {"detail": "internal_error"}.

    COMPLIANCE: Fehlermeldungen und Tracebacks können Ausschnitte des Textes enthalten,
    deshalb wird nur der Name der Fehlerklasse geloggt. Als ASGI-Middleware statt
    exception_handler(Exception), weil Starlette den Fehler dort nach der Antwort
    erneut auslöst und der Server dann den vollständigen Traceback loggt.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as e:  # noqa: BLE001 – bewusst alles abfangen
            logger.error("privacy.unhandled_error", error=type(e).__name__)
            if not started:
                response = JSONResponse(status_code=500, content={"detail": "internal_error"})
                await response(scope, receive, send)


app = FastAPI(title="KI-Plattform — Privacy Service", version="0.1.0", lifespan=lifespan)
app.state.ready = False
app.add_middleware(CatchAllErrors)


class PseudoRequest(BaseModel):
    text: str
    user_id: str = Field(pattern=r"\S")
    tenant_id: str = ""


@app.get("/health")
async def health():
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"status": "loading"})
    return {"status": "ok"}


@app.post("/pseudonymize")
async def pseudonymize_endpoint(body: PseudoRequest):
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"detail": "not_ready"})
    try:
        return await service.process(body.text, body.user_id, app.state.deps)
    except service.Disabled:
        return JSONResponse(status_code=503, content={"detail": "disabled"})
    except pseudonymize.PseudonymizationError:
        # fail-closed: der Aufrufer sendet nichts an externe Anbieter
        logger.error("privacy.safety_check_failed")
        return JSONResponse(status_code=500, content={"detail": "safety_check_failed"})
    except service.TooLarge as e:
        return JSONResponse(status_code=413,
                            content={"detail": "too_large", "max_chars": e.max_chars})


@app.get("/report/{token}")
async def report(token: str, user_id: str = Query(pattern=r"\S")):
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"detail": "not_ready"})
    items = app.state.deps.reports.get(token, user_id)
    if items is None:
        raise HTTPException(status_code=404, detail="Meldung abgelaufen oder unbekannt.")
    return {"items": items}
