from datetime import date

import pytest

from src.privacy_logic import (
    CATEGORIES,
    DEFAULT_MAX_CHARS,
    REPORT_EXPIRED_MSG,
    normalize_term,
    parse_allowlist_csv,
    parse_settings,
    pick_items,
    pivot_stats,
    valid_token,
    validate_settings,
)


def test_categories_exact():
    assert CATEGORIES == (
        "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
        "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
    )


# ── CSV-Import ─────────────────────────────────────────────────────────────

def test_csv_default_and_explicit_category():
    assert parse_allowlist_csv("Johannes Brahms\nGroßes Haus;ADRESSE\n") == [
        ("Johannes Brahms", "PERSON"),
        ("Großes Haus", "ADRESSE"),
    ]


def test_csv_category_case_insensitive_and_whitespace():
    assert parse_allowlist_csv("  Goethe ; person \n") == [("Goethe", "PERSON")]


def test_csv_skips_empty_and_duplicate_lines():
    text = "Brahms\n\n   \nbrahms\nBRAHMS;PERSON\nMozart\n"
    assert parse_allowlist_csv(text) == [("Brahms", "PERSON"), ("Mozart", "PERSON")]


def test_csv_skips_header_and_bom():
    assert parse_allowlist_csv("﻿Begriff;Kategorie\nBrahms\n") == [("Brahms", "PERSON")]


def test_csv_windows_line_endings():
    assert parse_allowlist_csv("Brahms\r\nMozart;PERSON\r\n") == [
        ("Brahms", "PERSON"),
        ("Mozart", "PERSON"),
    ]


def test_csv_unknown_category_raises_with_line_number():
    with pytest.raises(ValueError, match="Zeile 2"):
        parse_allowlist_csv("Brahms\nGoethe;DICHTER\n")


def test_csv_too_long_term_raises():
    with pytest.raises(ValueError, match="länger als 200"):
        parse_allowlist_csv("x" * 201)


def test_csv_too_many_terms_raises():
    text = "\n".join(f"Begriff {i}" for i in range(5001))
    with pytest.raises(ValueError, match="Höchstens 5000"):
        parse_allowlist_csv(text)


# ── Einstellungen ──────────────────────────────────────────────────────────

def test_validate_settings_ok():
    validate_settings(True, ["PERSON", "GESUNDHEIT"], 200_000)
    validate_settings(False, list(CATEGORIES), 1_000)
    validate_settings(True, ["PERSON"], 1_000_000)


def test_validate_settings_unknown_category():
    with pytest.raises(ValueError, match="Unbekannte Kategorie"):
        validate_settings(True, ["PERSON", "NAME"], 200_000)


def test_validate_settings_requires_category():
    with pytest.raises(ValueError, match="Mindestens eine Kategorie"):
        validate_settings(True, [], 200_000)


@pytest.mark.parametrize("value", [0, 999, 1_000_001])
def test_validate_settings_max_chars_bounds(value):
    with pytest.raises(ValueError, match="Größengrenze"):
        validate_settings(True, ["PERSON"], value)


def test_parse_settings_defaults_when_missing():
    assert parse_settings({}) == {
        "enabled": True,
        "categories": list(CATEGORIES),
        "max_chars": DEFAULT_MAX_CHARS,
    }


def test_parse_settings_values():
    raw = {
        "privacy_enabled": "false",
        "privacy_categories": "GESUNDHEIT, PERSON,UNBEKANNT",
        "privacy_max_chars": "50000",
    }
    assert parse_settings(raw) == {
        "enabled": False,
        "categories": ["PERSON", "GESUNDHEIT"],
        "max_chars": 50_000,
    }


def test_parse_settings_invalid_number_falls_back():
    assert parse_settings({"privacy_max_chars": "viel"})["max_chars"] == DEFAULT_MAX_CHARS


# ── Meldungen ──────────────────────────────────────────────────────────────

def test_pick_items_ignores_out_of_range_and_duplicates():
    items = [{"term": "A", "category": "PERSON"}, {"term": "B", "category": "EMAIL"}]
    assert pick_items(items, [1, 5, -1, 1, 0]) == [items[1], items[0]]


def test_pick_items_empty():
    assert pick_items([{"term": "A", "category": "PERSON"}], []) == []


def test_valid_token():
    assert valid_token("Abc_123-xyzABCDEF")
    assert not valid_token("kurz")
    assert not valid_token("../../etc/passwd")
    assert not valid_token("a" * 129)


def test_report_expired_message():
    assert REPORT_EXPIRED_MSG == (
        "Die Meldung ist abgelaufen (15 Minuten). "
        "Bitte die Anfrage erneut senden und direkt melden."
    )


def test_normalize_term():
    assert normalize_term("  Johannes BRAHMS ") == "johannes brahms"


# ── Statistik ──────────────────────────────────────────────────────────────

def test_pivot_stats_groups_by_month_newest_first():
    rows = [
        {"month": date(2026, 11, 1), "category": "_requests", "value": 10},
        {"month": date(2026, 12, 1), "category": "_requests", "value": 4},
        {"month": date(2026, 12, 1), "category": "PERSON", "value": 3},
    ]
    assert pivot_stats(rows) == [
        {"month": "2026-12-01", "values": {"_requests": 4, "PERSON": 3}},
        {"month": "2026-11-01", "values": {"_requests": 10}},
    ]


@pytest.mark.parametrize("raw", ["", "  ", "UNBEKANNT", " , ,"])
def test_parse_settings_empty_or_invalid_categories_mean_all(raw):
    # gleiche Regel wie privacy-service (store.parse_settings): leer/ungültig = alle
    assert parse_settings({"privacy_categories": raw})["categories"] == list(CATEGORIES)
