"""Mehrere Basis-DNs: ein Keycloak-LDAP-Provider je OU."""

import asyncio
from types import SimpleNamespace

import pytest

from src.keycloak_admin import KeycloakAdmin, KeycloakAdminError


class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.content = b"x" if body is not None else b""
        self.text = ""

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeKeycloak(KeycloakAdmin):
    def __init__(self, components=None):
        super().__init__(SimpleNamespace(
            keycloak_url="http://kc", keycloak_realm="r",
            keycloak_client_id="c", keycloak_client_secret="s"))
        self._realm_uuid = "realm-uuid"
        self.comps = {c["id"]: c for c in (components or [])}
        self.calls = []
        self.n = 0

    async def _request(self, method, path, **kw):
        self.calls.append((method, path, kw.get("json")))
        if method == "GET" and path.startswith("/components"):
            return FakeResp(body=list(self.comps.values()))
        if method == "POST" and path == "/components":
            self.n += 1
            cid = f"new{self.n}"
            self.comps[cid] = dict(kw["json"], id=cid)
            return FakeResp(201, headers={"Location": f"/components/{cid}"})
        if method == "PUT" and path.startswith("/components/"):
            self.comps[path.rsplit("/", 1)[-1]] = kw["json"]
            return FakeResp(204)
        if method == "DELETE" and path.startswith("/components/"):
            self.comps.pop(path.rsplit("/", 1)[-1])
            return FakeResp(204)
        if method == "POST" and "/sync" in path:
            return FakeResp(body={"added": 2, "updated": 1, "removed": 0, "failed": 0})
        if method == "POST" and path == "/testLDAPConnection":
            return FakeResp(204)
        raise AssertionError((method, path))


def comp(cid, name, dn, provider="ldap"):
    return {"id": cid, "name": name, "providerId": provider,
            "config": {"usersDn": [dn], "bindCredential": ["**********"],
                       "connectionUrl": ["ldaps://dc:636"], "bindDn": ["CN=svc"]}}


def save(kc, users_dn, pw="geheim"):
    return asyncio.run(kc.save_ldap_federation(
        enabled=True, connection_url="ldaps://dc:636", bind_dn="CN=svc",
        bind_credential=pw, users_dn=users_dn, username_attr="sAMAccountName",
        user_object_classes="", user_search_filter=""))


def test_split_users_dns():
    assert KeycloakAdmin.split_users_dns(" OU=A,DC=x \n\nOU=B,DC=x;ou=a,dc=x\r\n") == [
        "OU=A,DC=x", "OU=B,DC=x"]


def test_wrapped_line_is_joined_and_bad_dn_rejected():
    assert KeycloakAdmin.split_users_dns("OU=NZ,DC=THEATER,\nDC=lan\nOU=M, DC=lan") == [
        "OU=NZ,DC=THEATER,DC=lan", "OU=M,DC=lan"]
    with pytest.raises(KeycloakAdminError):
        KeycloakAdmin.split_users_dns("OU=NZ,DC=THEATER,")
    with pytest.raises(KeycloakAdminError):
        KeycloakAdmin.split_users_dns("THEATER.lan")


def test_three_ous_create_three_providers():
    kc = FakeKeycloak()
    first = save(kc, "OU=NB,DC=t\nOU=NZ,DC=t\nOU=Mail,DC=t")
    names = sorted((c["name"], c["config"]["usersDn"][0], c["config"]["priority"][0])
                   for c in kc.comps.values())
    assert names == [("ad-federation", "OU=NB,DC=t", "0"),
                     ("ad-federation-2", "OU=NZ,DC=t", "1"),
                     ("ad-federation-3", "OU=Mail,DC=t", "2")]
    assert first == "new1"
    assert all(c["config"]["fullSyncPeriod"] == ["86400"] for c in kc.comps.values())
    cfg = asyncio.run(kc.get_ldap_federation())
    assert cfg["usersDn"] == "OU=NB,DC=t\nOU=NZ,DC=t\nOU=Mail,DC=t"
    assert cfg["bindCredentialSet"] is True


def test_update_keeps_password_mask_and_removes_extra():
    kc = FakeKeycloak([comp("a", "ad-federation", "OU=NB,DC=t"),
                       comp("b", "ad-federation-2", "OU=NZ,DC=t"),
                       comp("x", "fremder-provider", "OU=Z,DC=t")])
    save(kc, "OU=NB,DC=t", pw=None)
    assert set(kc.comps) == {"a", "x"}          # fremde Provider bleiben unangetastet
    assert kc.comps["a"]["config"]["bindCredential"] == ["**********"]


def test_new_base_without_password_is_rejected():
    kc = FakeKeycloak([comp("a", "ad-federation", "OU=NB,DC=t")])
    with pytest.raises(KeycloakAdminError) as e:
        save(kc, "OU=NB,DC=t\nOU=NZ,DC=t", pw=None)
    assert e.value.status_code == 422
    assert not any(m in ("PUT", "POST", "DELETE") for m, _, _ in kc.calls)


def test_sync_sums_all_providers():
    kc = FakeKeycloak([comp("a", "ad-federation", "OU=NB,DC=t"),
                       comp("b", "ad-federation-2", "OU=NZ,DC=t")])
    r = asyncio.run(kc.sync_ldap_federation())
    assert (r["added"], r["updated"]) == (4, 2)


def test_delete_removes_all_own_providers():
    kc = FakeKeycloak([comp("a", "ad-federation", "OU=NB,DC=t"),
                       comp("b", "ad-federation-2", "OU=NZ,DC=t"),
                       comp("x", "fremder-provider", "OU=Z,DC=t")])
    assert asyncio.run(kc.delete_ldap_federation()) is True
    assert set(kc.comps) == {"x"}


def test_connection_test_without_password_uses_stored_one():
    kc = FakeKeycloak([comp("a", "ad-federation", "OU=NB,DC=t")])
    asyncio.run(kc.test_ldap_connection(connection_url="ldaps://dc:636", bind_dn="CN=svc",
                                        bind_credential=None, authenticate=True))
    payload = [j for m, p, j in kc.calls if p == "/testLDAPConnection"][0]
    assert payload["componentId"] == "a" and payload["bindCredential"] == "**********"
