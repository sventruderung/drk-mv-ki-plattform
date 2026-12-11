import httpx
import pytest

from src.main import app
from src.reports import ReportStore
from src.service import Deps
from tests.test_service import FakeDetector, FakeStore


@pytest.fixture
def client():
    async def ask(items):
        return {}

    app.state.deps = Deps(store=FakeStore(max_chars=50), detector=FakeDetector(["Anna Berg"]),
                          ask_llm=ask, reports=ReportStore())
    app.state.ready = True
    # ASGITransport startet die lifespan NICHT → keine DB, kein GLiNER
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_pseudonymize_and_report(client):
    r = await client.post("/pseudonymize", json={"text": "Anna Berg fehlt", "user_id": "u1",
                                                  "tenant_id": "kv-tog"})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "[PERSON_1] fehlt"
    rep = await client.get(f"/report/{body['report_token']}", params={"user_id": "u1"})
    assert rep.json() == {"items": [{"term": "Anna Berg", "category": "PERSON"}]}
    other = await client.get(f"/report/{body['report_token']}", params={"user_id": "u2"})
    assert other.status_code == 404


async def test_too_large_and_disabled(client):
    r = await client.post("/pseudonymize", json={"text": "x" * 51, "user_id": "u1",
                                                  "tenant_id": "t"})
    assert r.status_code == 413
    assert r.json() == {"detail": "too_large", "max_chars": 50}
    app.state.deps.store.settings = app.state.deps.store.settings.__class__(
        False, app.state.deps.store.settings.categories, 50)
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "u1", "tenant_id": "t"})
    assert r.status_code == 503 and r.json() == {"detail": "disabled"}


async def test_not_ready(client):
    app.state.ready = False
    assert (await client.get("/health")).status_code == 503
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "u", "tenant_id": "t"})
    assert r.status_code == 503 and r.json() == {"detail": "not_ready"}
    app.state.ready = True
    assert (await client.get("/health")).json() == {"status": "ok"}


async def test_empty_user_id_is_rejected(client):
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "", "tenant_id": "t"})
    assert r.status_code == 422
    r = await client.post("/pseudonymize", json={"text": "x", "tenant_id": "t"})
    assert r.status_code == 422
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "  ", "tenant_id": "t"})
    assert r.status_code == 422
    r = await client.get("/report/abc", params={"user_id": "  "})
    assert r.status_code == 422
    r = await client.get("/report/abc", params={"user_id": ""})
    assert r.status_code == 422
