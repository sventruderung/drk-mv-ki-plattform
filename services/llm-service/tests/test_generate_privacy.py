import json

import httpx
import pytest

from src import db, main, privacy_client, providers
from src.notice import MSG_TOO_LARGE, MSG_UNAVAILABLE

ORIGINAL = "Bitte schreibe Jana Wiesenthal gute Besserung."
PSEUDO = {
    "text": "Bitte schreibe [PERSON_1] gute Besserung.",
    "mapping": {"[PERSON_1]": "Jana Wiesenthal"},
    "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
    "report_token": "tok123",
}


def _line(text: str, done: bool = False) -> bytes:
    return (json.dumps({"response": text, "done": done}) + "\n").encode()


@pytest.fixture
def calls(monkeypatch):
    """Patcht DB und Provider; protokolliert, was beim Anbieter ankommt."""
    recorded: dict = {"provider_prompts": [], "privacy_args": []}

    async def fake_get_model(model_id):
        return {"id": model_id, "provider": "anthropic", "enabled": True}

    async def fake_get_api_key(provider):
        return "sk-test"

    async def fake_stream_anthropic(prompt, model, api_key):
        recorded["provider_prompts"].append(prompt)
        yield _line("Liebe [PER")
        yield _line("SON_1], gute Besserung!")
        yield _line("", done=True)

    monkeypatch.setattr(db, "get_model", fake_get_model)
    monkeypatch.setattr(db, "get_api_key", fake_get_api_key)
    monkeypatch.setattr(providers, "stream_anthropic", fake_stream_anthropic)
    return recorded


async def post_generate() -> httpx.Response:
    # ASGITransport startet die Lifespan nicht → kein DB-Pool nötig
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/v1/generate",
            json={
                "message": ORIGINAL,
                "tenant_id": "t1",
                "model": "claude-sonnet",
                "user_id": "u1",
            },
        )


@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (privacy_client.PrivacyUnavailable("HTTP 503"), MSG_UNAVAILABLE),
        (privacy_client.PrivacyTooLarge(200000), MSG_TOO_LARGE),
    ],
)
async def test_privacy_failure_never_calls_provider(calls, monkeypatch, exc, message):
    async def failing_pseudonymize(*args, **kwargs):
        raise exc

    monkeypatch.setattr(privacy_client, "pseudonymize", failing_pseudonymize)
    resp = await post_generate()
    assert resp.status_code == 200
    lines = [json.loads(x) for x in resp.text.splitlines() if x.strip()]
    assert lines == [{"response": message, "done": True}]
    assert calls["provider_prompts"] == []


async def test_provider_gets_only_pseudonymized_text(calls, monkeypatch):
    async def fake_pseudonymize(base_url, text, user_id, tenant_id, timeout=10.0):
        calls["privacy_args"].append((base_url, text, user_id, tenant_id))
        return PSEUDO

    monkeypatch.setattr(privacy_client, "pseudonymize", fake_pseudonymize)
    resp = await post_generate()
    assert resp.status_code == 200

    assert calls["privacy_args"] == [("http://privacy-service:8010", ORIGINAL, "u1", "t1")]
    assert calls["provider_prompts"] == [PSEUDO["text"]]
    assert "Jana" not in calls["provider_prompts"][0]

    lines = [json.loads(x) for x in resp.text.splitlines() if x.strip()]
    assert lines[0]["privacy"]["count"] == 1
    assert lines[0]["privacy"]["report_token"] == "tok123"
    answer = "".join(line["response"] for line in lines[1:])
    assert answer == "Liebe Jana Wiesenthal, gute Besserung!"
    assert lines[-1]["done"] is True
