"""Tests für die Open-WebUI-Pipe „Externe Modelle“.

Ausführen vom Repo-Root: python -m pytest infra/openwebui/pipes/tests -v
"""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
import respx

PIPE_PATH = Path(__file__).resolve().parents[1] / "drk_models_pipe.py"
GATEWAY_CHAT = "http://api-gateway:8000/api/v1/chat/"


def load_pipe_module():
    spec = importlib.util.spec_from_file_location("drk_models_pipe", PIPE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeRequest:
    def __init__(self, host: str = "192.168.168.12:3000", token: str | None = "id-token"):
        self.headers = {"host": host}
        self.cookies = {"oauth_id_token": token} if token else {}


def make_pipe(admin_url: str = ""):
    pipe = load_pipe_module().Pipe()
    pipe.valves.admin_url = admin_url
    return pipe


def ndjson(*objs: dict) -> bytes:
    return b"".join((json.dumps(o) + "\n").encode() for o in objs)


async def run_pipe(pipe, body: dict, request=None, task=None, events=None) -> str:
    async def emitter(event):
        if events is not None:
            events.append(event)

    out = []
    async for part in pipe.pipe(
        body,
        {"id": "u1"},
        request or FakeRequest(),
        __event_emitter__=emitter,
        __task__=task,
    ):
        out.append(part)
    return "".join(out)


BODY = {
    "model": "drk-models.drk-ext-claude-sonnet",
    "messages": [{"role": "user", "content": "Bitte schreibe Jana Wiesenthal."}],
}


def test_report_url_uses_admin_url_valve():
    pipe = make_pipe(admin_url="https://ki.tog.de/admin/")
    assert pipe._report_url(FakeRequest(), "tok") == "https://ki.tog.de/admin/#meldung=tok"


def test_report_url_from_host_with_port():
    pipe = make_pipe()
    url = pipe._report_url(FakeRequest(host="192.168.168.12:3000"), "tok")
    assert url == "http://192.168.168.12:8000/admin/#meldung=tok"


def test_report_url_from_host_without_port_is_relative():
    pipe = make_pipe()
    assert pipe._report_url(FakeRequest(host="ki.tog.de"), "tok") == "/admin/#meldung=tok"


@pytest.mark.asyncio
@respx.mock
async def test_privacy_line_becomes_notice_with_report_link():
    notice = "> 🔒 **Vor dem Versand …** 1 × Person\n\n*Die Antwort unten ist bereits zurückübersetzt.*\n\n"
    respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {
                    "response": "",
                    "done": False,
                    "privacy": {
                        "provider": "anthropic",
                        "count": 1,
                        "categories": {"PERSON": 1},
                        "report_token": "tok123",
                        "notice_md": notice,
                    },
                },
                {"response": "Liebe Jana ", "done": False},
                {"response": "Wiesenthal!", "done": True},
            ),
        )
    )
    events: list[dict] = []
    out = await run_pipe(make_pipe(), BODY, events=events)

    assert out.startswith(notice.rstrip("\n"))
    assert "[Fehltreffer melden](http://192.168.168.12:8000/admin/#meldung=tok123)\n\n" in out
    assert out.endswith("Liebe Jana Wiesenthal!")
    assert "Externes Modell" not in out
    assert events[0]["data"] == {
        "description": "🔒 Prüfe auf personenbezogene Daten …",
        "done": False,
    }
    assert events[-1]["data"]["done"] is True


@pytest.mark.asyncio
@respx.mock
async def test_notice_without_report_token_has_no_link():
    notice = "> 🔒 Keine personenbezogenen Daten erkannt – an OpenAI (ChatGPT) gesendet.\n\n"
    respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {
                    "response": "",
                    "done": False,
                    "privacy": {
                        "provider": "openai",
                        "count": 0,
                        "categories": {},
                        "report_token": None,
                        "notice_md": notice,
                    },
                },
                {"response": "Antwort", "done": True},
            ),
        )
    )
    out = await run_pipe(make_pipe(), BODY)
    assert out == notice + "Antwort"


@pytest.mark.asyncio
@respx.mock
async def test_gateway_error_closes_status():
    respx.post(GATEWAY_CHAT).mock(return_value=httpx.Response(403))
    events: list[dict] = []
    out = await run_pipe(make_pipe(), BODY, events=events)
    assert "nicht freigegeben" in out
    assert events[-1]["data"]["done"] is True


@pytest.mark.asyncio
@respx.mock
async def test_task_goes_to_local_default_model():
    route = respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {"response": "Gute ", "done": False}, {"response": "Besserung", "done": True}
            ),
        )
    )
    body = dict(BODY, messages=[{"role": "user", "content": "Erzeuge einen Titel für: …"}])
    events: list[dict] = []
    out = await run_pipe(make_pipe(), body, task="title_generation", events=events)

    assert out == "Gute Besserung"
    sent = json.loads(route.calls.last.request.content)
    assert sent == {"message": "Erzeuge einen Titel für: …"}
    assert "model" not in sent
    assert route.calls.last.request.headers["authorization"] == "Bearer id-token"
    assert events == []


@pytest.mark.asyncio
async def test_missing_login_cookie():
    out = await run_pipe(make_pipe(), BODY, request=FakeRequest(token=None))
    assert out == "⚠️ Bitte über den Login anmelden."
