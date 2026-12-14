"""
title: Externe Modelle
author: ST COMPUTER GmbH
version: 0.2.0
description: Stellt vom Administrator aktivierte externe KI-Modelle (OpenAI,
             Anthropic) in der Modellauswahl bereit. Die Nutzung wird pro
             Nutzer am Gateway geprüft — nicht freigegebene Modelle liefern
             einen klaren Hinweis. Personenbezogene Daten werden vor dem
             Versand lokal durch Platzhalter ersetzt; die Antwort kommt
             zurückübersetzt an. Hintergrundaufgaben (Titel, Tags) laufen
             immer über das lokale Standardmodell.
requirements: httpx
"""

import json

import httpx
from pydantic import BaseModel, Field


class Pipe:
    class Valves(BaseModel):
        gateway_url: str = Field(
            default="http://api-gateway:8000",
            description="Basis-URL des API-Gateways (Docker-intern)",
        )
        timeout_seconds: int = Field(default=300)
        admin_url: str = Field(
            default="",
            description="Basis-URL der Verwaltungsoberfläche für den Link "
            "„Fehltreffer melden“ (z. B. https://ki.tog.de/admin). "
            "Leer = aus dem Host der Anfrage ableiten.",
        )

    def __init__(self):
        self.valves = self.Valves()

    def pipes(self):
        """Aktivierte externe Modelle vom Gateway holen (öffentliche Liste,
        nur IDs/Namen — die Berechtigung wird pro Anfrage geprüft)."""
        try:
            resp = httpx.get(
                f"{self.valves.gateway_url}/api/v1/models/public", timeout=10
            )
            resp.raise_for_status()
            models = [m for m in resp.json() if m["provider"] != "local"]
        except httpx.HTTPError:
            return [{"id": "drk-extern-offline", "name": "Externe Modelle (Gateway nicht erreichbar)"}]
        if not models:
            return [{"id": "drk-extern-none", "name": "Externe Modelle (keine Modelle aktiviert)"}]
        # Unmissverständliche Kennzeichnung in der Modellauswahl
        provider_label = {"openai": "OpenAI", "anthropic": "Anthropic"}
        return [
            {
                "id": f"drk-ext-{m['id']}",
                "name": f"🌐 EXTERN ({provider_label.get(m['provider'], m['provider'])}): "
                + m["display_name"].replace(" (extern!)", ""),
            }
            for m in models
        ]

    @staticmethod
    def _last_user_message(body: dict) -> str:
        for message in reversed(body.get("messages", [])):
            if message.get("role") == "user":
                content = message.get("content", "")
                if isinstance(content, list):
                    content = " ".join(
                        p.get("text", "") for p in content if p.get("type") == "text"
                    )
                return content
        return ""

    def _report_url(self, request, token: str) -> str:
        """Link auf die Meldungsseite der Verwaltungsoberfläche."""
        if self.valves.admin_url:
            return f"{self.valves.admin_url.rstrip('/')}/#meldung={token}"
        host = request.headers.get("host", "") if request is not None else ""
        hostname, sep, port = host.rpartition(":")
        if sep and hostname and port.isdigit():
            # Direktzugriff per IP/Port (z. B. 192.168.168.12:3000) → Gateway auf :8000
            return f"http://{hostname}:8000/admin/#meldung={token}"
        # Hinter dem Reverse-Proxy (z. B. ki.tog.de) liegt /admin auf demselben Host
        return f"/admin/#meldung={token}"

    async def _local_task(self, question: str, token: str) -> str:
        """Hintergrundaufgabe (Titel/Tags/Folgefragen) über das lokale
        Standardmodell beantworten — ohne "model", also nie extern."""
        parts: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=self.valves.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{self.valves.gateway_url}/api/v1/chat/",
                    json={"message": question},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    if resp.status_code != 200:
                        return ""
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            parts.append(json.loads(line).get("response", ""))
                        except ValueError:
                            continue
        except httpx.HTTPError:
            return ""
        return "".join(parts)

    async def pipe(
        self,
        body: dict,
        __user__: dict,
        __request__,
        __event_emitter__=None,
        __task__=None,
    ):
        async def status(text: str, done: bool = False):
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": text, "done": done}}
                )

        token = __request__.cookies.get("oauth_id_token")
        if not token:
            yield "⚠️ Bitte über den Login anmelden."
            return

        if __task__:
            # Titel-/Tag-/Folgefragen-Erzeugung nie an externe Anbieter
            yield await self._local_task(self._last_user_message(body), token)
            return

        model_id = body.get("model", "")
        if "drk-ext-" not in model_id:
            yield "⚠️ Kein externes Modell aktiviert oder Gateway nicht erreichbar."
            return
        model = model_id.split("drk-ext-", 1)[1]

        question = self._last_user_message(body)
        if not question.strip():
            yield "Bitte eine Frage eingeben."
            return

        await status("🔒 Prüfe auf personenbezogene Daten …")
        status_open = True
        try:
            async with httpx.AsyncClient(timeout=self.valves.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{self.valves.gateway_url}/api/v1/chat/",
                    json={"message": question, "model": model},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    if resp.status_code == 403:
                        yield (
                            "⚠️ Dieses Modell ist für Sie nicht freigegeben. "
                            "Bitte wenden Sie sich an Ihren Administrator."
                        )
                        return
                    if resp.status_code == 401:
                        yield "⚠️ Sitzung abgelaufen. Bitte ab- und wieder anmelden."
                        return
                    if resp.status_code != 200:
                        yield f"⚠️ Fehler vom Gateway (HTTP {resp.status_code})."
                        return
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        if status_open:
                            status_open = False
                            await status("🔒 Datenschutzprüfung abgeschlossen", done=True)
                        try:
                            data = json.loads(line)
                        except ValueError:
                            yield line
                            continue
                        privacy = data.get("privacy")
                        if isinstance(privacy, dict):
                            notice = privacy.get("notice_md", "")
                            report_token = privacy.get("report_token")
                            if report_token:
                                url = self._report_url(__request__, report_token)
                                notice = (
                                    notice.rstrip("\n") + f" [Fehltreffer melden]({url})\n\n"
                                )
                            yield notice
                            continue
                        text = data.get("response", "")
                        if text:
                            yield text
        except httpx.ConnectError:
            yield "⚠️ API-Gateway nicht erreichbar. Bitte Administrator informieren."
        finally:
            if status_open:
                await status("🔒 Datenschutzprüfung abgeschlossen", done=True)
