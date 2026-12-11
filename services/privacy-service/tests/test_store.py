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


def test_hmac_normalizes_and_hides_name():
    key = b"k" * 32
    a = name_hmac(key, "Jana  Wiesenthal")
    assert a == name_hmac(key, "jana wiesenthal")
    assert "jana" not in a.lower() and len(a) == 64
    assert a != name_hmac(b"x" * 32, "jana wiesenthal")
