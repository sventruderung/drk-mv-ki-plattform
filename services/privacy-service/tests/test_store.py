import pytest

from src.spans import CATEGORIES
from src.store import name_hmac, parse_settings


def test_parse_settings_values():
    s = parse_settings({"privacy_enabled": "false", "privacy_categories": "PERSON,EMAIL",
                        "privacy_max_chars": "5000"})
    assert s.enabled is False
    assert s.categories == frozenset({"PERSON", "EMAIL"})
    assert s.max_chars == 5000


def test_parse_settings_safe_defaults():
    s = parse_settings({"privacy_max_chars": "abc", "privacy_categories": "UNSINN"})
    assert s.enabled is True
    assert s.categories == frozenset(CATEGORIES)
    assert s.max_chars == 200000


@pytest.mark.parametrize("raw", ["", "  ", "UNSINN", " , ,"])
def test_parse_settings_empty_or_invalid_categories_mean_all(raw):
    # gleiche Regel wie api-gateway (privacy_logic.parse_settings): leer/ungültig = alle
    assert parse_settings({"privacy_categories": raw}).categories == frozenset(CATEGORIES)


def test_hmac_normalizes_and_hides_name():
    key = b"k" * 32
    a = name_hmac(key, "Jana  Wiesenthal")
    assert a == name_hmac(key, "jana wiesenthal")
    assert "jana" not in a.lower() and len(a) == 64
    assert a != name_hmac(b"x" * 32, "jana wiesenthal")


async def test_check_model_keeps_revoked_entries():
    from src.store import Store

    executed = []

    class Conn:
        async def execute(self, sql, *args):
            executed.append(sql)

        def transaction(self):
            class T:
                async def __aenter__(s):
                    return s

                async def __aexit__(s, *a):
                    return False
            return T()

    class Acquire:
        async def __aenter__(self):
            return Conn()

        async def __aexit__(self, *a):
            return False

    class Pool:
        async def fetchrow(self, sql, *args):
            return {"value": "altes-modell"}

        def acquire(self):
            return Acquire()

    await Store(Pool(), b"k" * 32).check_model("neues-modell")
    delete = next(q for q in executed if "privacy_allowlist" in q)
    assert "status = 'aktiv'" in delete and "learned" in delete
