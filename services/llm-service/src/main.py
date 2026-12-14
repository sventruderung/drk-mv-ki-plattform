import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from drk_shared.logging import configure_logging, get_logger

from . import db, privacy_client, providers
from .config import Settings
from .notice import MSG_TOO_LARGE, MSG_UNAVAILABLE
from .privacy_stream import with_privacy

settings = Settings()
configure_logging(level=settings.log_level, service_name="llm-service")
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_pool(settings)
    logger.info("llm-service.startup")
    yield
    await db.close_pool()
    logger.info("llm-service.shutdown")


app = FastAPI(
    title="KI-Plattform — LLM Service", version="0.1.0", lifespan=lifespan
)


class GenerateRequest(BaseModel):
    message: str
    tenant_id: str
    conversation_id: str | None = None
    model: str | None = None
    user_id: str | None = None


def _message_response(text: str) -> StreamingResponse:
    """Genau eine NDJSON-Zeile mit Hinweis (HTTP 200) — kein Anbieteraufruf."""

    async def one_line():
        yield (json.dumps({"response": text, "done": True}) + "\n").encode()

    return StreamingResponse(one_line(), media_type="text/event-stream")


@app.get("/api/v1/health")
async def health():
    return {"status": "ok", "service": "llm-service"}


@app.post("/api/v1/generate")
async def generate(body: GenerateRequest) -> StreamingResponse:
    # Vorrang: explizit angefragtes Modell → im UI gesetztes Standardmodell
    # (DB, ohne Neustart wirksam) → Env-Vorgabe.
    model_id = body.model or await db.get_default_model() or settings.ollama_default_model
    model = await db.get_model(model_id)
    if model is None or not model["enabled"]:
        raise HTTPException(
            status_code=422, detail=f"Modell '{model_id}' nicht verfügbar."
        )

    # COMPLIANCE: Kein Logging von body.message — nur Metadaten.
    # Bei externen Providern wird der Provider protokolliert (Nachvollziehbarkeit).
    logger.info(
        "llm.generate",
        tenant_id=body.tenant_id,
        model=model_id,
        provider=model["provider"],
    )

    match model["provider"]:
        case "local":
            stream = providers.stream_local(
                body.message, model_id, settings.ollama_base_url
            )
        case "anthropic" | "openai" as provider:
            api_key = await db.get_api_key(provider)
            if not api_key:
                raise HTTPException(
                    status_code=503,
                    detail=f"Kein API-Key für {provider} hinterlegt "
                    "(Verwaltungs-UI → Einstellungen).",
                )
            # Fail-closed: ohne Ergebnis des privacy-service kein Versand nach außen.
            try:
                result = await privacy_client.pseudonymize(
                    settings.privacy_service_url,
                    body.message,
                    body.user_id or "",
                    body.tenant_id,
                )
            except privacy_client.PrivacyTooLarge as exc:
                logger.warning(
                    "llm.privacy_too_large", provider=provider, max_chars=exc.max_chars
                )
                return _message_response(MSG_TOO_LARGE)
            except privacy_client.PrivacyUnavailable as exc:
                logger.warning("llm.privacy_unavailable", provider=provider, reason=str(exc))
                return _message_response(MSG_UNAVAILABLE)
            # COMPLIANCE: nur Anzahl und Anbieter loggen — nie Text oder Mapping.
            logger.info("llm.privacy", provider=provider, count=len(result["findings"]))
            if provider == "anthropic":
                upstream = providers.stream_anthropic(result["text"], model_id, api_key)
            else:
                upstream = providers.stream_openai(result["text"], model_id, api_key)
            stream = with_privacy(upstream, result, provider)
        case _:
            raise HTTPException(status_code=500, detail="Unbekannter Provider.")

    return StreamingResponse(stream, media_type="text/event-stream")
