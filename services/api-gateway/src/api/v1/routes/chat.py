from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import httpx

from drk_shared.tenant import get_tenant_id
from drk_shared.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None
    model: str | None = None  # None = lokales Standardmodell


@router.post("/")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    tenant_id = get_tenant_id()
    # COMPLIANCE: message wird nicht geloggt — nur Metadaten
    logger.info("chat.request", tenant_id=tenant_id, conversation_id=body.conversation_id)

    # Modell-Freigabe prüfen (externe Modelle nur für berechtigte Nutzer)
    if body.model:
        from .models import user_may_use

        if not await user_may_use(request.state.user_id, body.model):
            raise HTTPException(
                status_code=403,
                detail=f"Modell '{body.model}' ist für Sie nicht freigegeben.",
            )

    llm_url = request.app.state.settings.llm_service_url if hasattr(request.app.state, "settings") else "http://llm-service:8002"

    async def stream():
        async with httpx.AsyncClient(timeout=120) as client:
            async with client.stream(
                "POST",
                f"{llm_url}/api/v1/generate",
                json={
                    "message": body.message,
                    "tenant_id": tenant_id,
                    "conversation_id": body.conversation_id,
                    "model": body.model,
                    # Für die Fehltreffer-Meldung: der privacy-service bindet das
                    # Meldungs-Token an diesen Nutzer (Keycloak-sub)
                    "user_id": request.state.user_id,
                },
                headers={"X-Tenant-ID": tenant_id},
            ) as resp:
                if resp.status_code != 200:
                    raise HTTPException(status_code=resp.status_code)
                async for chunk in resp.aiter_bytes():
                    yield chunk

    return StreamingResponse(stream(), media_type="text/event-stream")
