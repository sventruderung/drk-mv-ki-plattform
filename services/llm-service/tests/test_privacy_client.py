import json

import httpx
import pytest
import respx

from src.privacy_client import PrivacyTooLarge, PrivacyUnavailable, pseudonymize

BASE = "http://privacy-service:8010"
OK_BODY = {
    "text": "[PERSON_1] ist krank.",
    "mapping": {"[PERSON_1]": "Jana Wiesenthal"},
    "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
    "report_token": "tok123",
}


@respx.mock
async def test_returns_json_on_200():
    route = respx.post(f"{BASE}/pseudonymize").mock(return_value=httpx.Response(200, json=OK_BODY))
    result = await pseudonymize(BASE, "Jana Wiesenthal ist krank.", "u1", "t1")
    assert result == OK_BODY
    sent = json.loads(route.calls.last.request.content)
    assert sent == {"text": "Jana Wiesenthal ist krank.", "user_id": "u1", "tenant_id": "t1"}


@respx.mock
async def test_413_raises_too_large_with_max_chars():
    respx.post(f"{BASE}/pseudonymize").mock(
        return_value=httpx.Response(413, json={"detail": "too_large", "max_chars": 200000})
    )
    with pytest.raises(PrivacyTooLarge) as exc_info:
        await pseudonymize(BASE, "x", "u1", "t1")
    assert exc_info.value.max_chars == 200000


@pytest.mark.parametrize("detail", ["disabled", "not_ready"])
@respx.mock
async def test_503_raises_unavailable(detail):
    respx.post(f"{BASE}/pseudonymize").mock(
        return_value=httpx.Response(503, json={"detail": detail})
    )
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_timeout_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(side_effect=httpx.ReadTimeout("timeout"))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_connection_error_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_incomplete_200_body_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(return_value=httpx.Response(200, json={"text": "x"}))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")
