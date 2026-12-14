import time

import pytest

from src.patterns import find_patterns
from src.spans import CATEGORIES

ALL = set(CATEGORIES)


def found(text, cats=ALL):
    return [(text[s.start:s.end], s.category) for s in find_patterns(text, cats)]


def test_email():
    assert found("Bitte an j.wiesenthal@tog.de schreiben") == [
        ("j.wiesenthal@tog.de", "EMAIL")
    ]


@pytest.mark.parametrize("addr", ["müller@example.org", "jürgen.weiß@firma.de"])
def test_email_with_umlauts_in_local_part(addr):
    assert found(f"Bitte an {addr} schreiben") == [(addr, "EMAIL")]


def test_valid_iban_with_spaces():
    assert found("IBAN: DE89 3704 0044 0532 0130 00 bitte") == [
        ("DE89 3704 0044 0532 0130 00", "IBAN")
    ]


def test_invalid_iban_checksum_is_ignored():
    # Ziffernfolge darf als TELEFON erkannt werden, aber nicht als IBAN
    assert all(cat != "IBAN" for _, cat in found("IBAN: DE00 3704 0044 0532 0130 00"))


def test_phone_formats():
    assert ("0171/1234567", "TELEFON") in found("Tel. 0171/1234567")
    assert ("+49 395 5699832", "TELEFON") in found("Ruf an: +49 395 5699832.")
    assert ("0395 5699832", "TELEFON") in found("Festnetz 0395 5699832")


def test_short_number_with_leading_zero_is_not_phone():
    assert found("Raum 0815 ist frei") == []


def test_svnr_and_tax_id():
    assert ("65 170839 J 003", "KENNUNG") in found("SV-Nr. 65 170839 J 003")
    assert ("12 345 678 901", "KENNUNG") in found("Steuer-ID 12 345 678 901")


def test_personnel_number_with_context():
    assert found("Personalnummer 004711, Bühnentechnik") == [("004711", "KENNUNG")]


def test_street_address():
    assert ("Friedrich-Engels-Ring 12", "ADRESSE") in found(
        "wohnhaft Friedrich-Engels-Ring 12, 17033 Neubrandenburg"
    )
    assert ("Lindenstraße 4a", "ADRESSE") in found("in der Lindenstraße 4a")
    assert ("Hauptstr. 7", "ADRESSE") in found("(Hauptstr. 7)")


def test_birth_date_only_with_context():
    assert found("geb. 14.03.1979") == [("14.03.1979", "DATUM")]
    assert found("Premiere am 24.01.2027") == []


def test_categories_filter():
    assert found("j.w@tog.de", {"PERSON"}) == []


def test_no_false_positive_in_technical_text():
    text = "48 Scheinwerfer, zwei Verfolger, Abnahme 2023 im Großen Haus"
    assert found(text) == []


def test_overlapping_pattern_spans_are_unified_not_dropped():
    from src.spans import Span, union_spans

    merged = union_spans([Span(0, 10, "TELEFON", "pattern"), Span(6, 20, "KENNUNG", "pattern")])
    assert [(s.start, s.end) for s in merged] == [(0, 20)]


def _cats(text, cat):
    return [t for t, c in found(text) if c == cat]


def test_gesundheit_positive():
    cases = {
        "Er hat eine Schwerbehinderung (GdB 50).": ["Schwerbehinderung", "GdB 50"],
        "Sie macht eine Chemotherapie.": ["Chemotherapie"],
        "Wegen der Operation am Knie fehlt er.": ["Operation am Knie"],
        "Nach der Hüftoperation folgt die Reha.": ["Hüftoperation", "Reha"],
        "Er ist seit Montag krankgeschrieben.": ["krankgeschrieben"],
        "Sie leidet an Burnout-Diagnose und Depressionen.": ["Burnout-Diagnose", "Depressionen"],
        "Er ist an Krebs erkrankt.": ["an Krebs"],
        "Die Schwangerschaft wird gemeldet.": ["Schwangerschaft"],
    }
    for text, expected in cases.items():
        assert _cats(text, "GESUNDHEIT") == expected, text


def test_sensibel_positive():
    cases = {
        "Er ist praktizierender Muslim.": ["praktizierender Muslim"],
        "Sie ist Mitglied der Partei Die Linke.": ["Mitglied der Partei Die Linke"],
        "Er ist Mitglied der CDU.": ["Mitglied der CDU"],
        "Sie ist in der Gewerkschaft GEW organisiert.": ["Gewerkschaft GEW"],
        "Er ist Mitglied der Gewerkschaft ver.di.": ["Mitglied der Gewerkschaft ver.di"],
        "Er ist homosexuell.": ["homosexuell"],
        "Sie ist katholisch und hat Kirchenaustritt erwogen.": ["katholisch", "Kirchenaustritt"],
    }
    for text, expected in cases.items():
        assert _cats(text, "SENSIBEL") == expected, text


def test_sensitive_negatives():
    for text in [
        "Die Rechenoperation im Programmheft ist falsch.",
        "Die Kurve im Bühnenbild ist zu eng.",
        "Das Gewerkschaftshaus am Markt ist saniert.",
        "Im Stück gewinnt eine Partei die Wahl.",
        "Die Operation am offenen Herzen ist nur eine Metapher.",
        "Herr Krebs vom Kartenservice ruft zurück.",
        "Die Gewerkschaft der Hafenarbeiter streikt im Stück.",
    ]:
        assert [c for _, c in found(text) if c in ("GESUNDHEIT", "SENSIBEL")] == [], text


def test_sensitive_respects_category_filter():
    assert found("Er ist homosexuell.", {"PERSON"}) == []


def test_sensibel_lexicon_gaps_positive():
    cases = {
        "Sie ist Muslima.": ["ist Muslima"],
        "Er ist Moslem.": ["ist Moslem"],
        "Die beiden sind Muslime.": ["sind Muslime"],
        "Er ist Jude.": ["ist Jude"],
        "Sie arbeitet als Jüdin im Chor.": ["als Jüdin"],
        "Er ist ein Gewerkschafter.": ["Gewerkschafter"],
        "Sie ist Gewerkschafterin.": ["Gewerkschafterin"],
        "Er ist in der SPD Mitglied.": ["in der SPD Mitglied"],
        "Sie ist Mitglied in der Partei Die Linke.": ["Mitglied in der Partei Die Linke"],
    }
    for text, expected in cases.items():
        assert _cats(text, "SENSIBEL") == expected, text


def test_gesundheit_krebs_context_positive():
    assert _cats("Er hat Krebs.", "GESUNDHEIT") == ["hat Krebs"]
    assert _cats("Der Krebs hat ihn geschwächt.", "GESUNDHEIT") == ["Der Krebs hat"]


def test_lexicon_gaps_negatives():
    for text in [
        "Wir treffen uns in der Judenstraße.",
        "Der Krebsgang des Stücks ist langsam.",
        "Die Muslime-Gasse ist ein Straßenname.",
        "Das Stück Der Jude von Malta läuft morgen.",
        "Herr Krebs hat angerufen.",
        "Gestern hat Krebs gesagt, es sei fertig.",
        "Der Gewerkschaftsvertreter kommt später.",
        "Er sitzt in der SPD-Zentrale.",
    ]:
        assert [c for _, c in found(text) if c in ("GESUNDHEIT", "SENSIBEL")] == [], text


_N = 200_000
_ADVERSARIAL = {
    "a": "a" * _N,
    "a.": "a." * (_N // 2),
    "mixed": "a.-%+_a" * (_N // 7),
    "a@": "a@" * (_N // 2),
    "ü": "ü" * _N,
    "ü@": "ü@" * (_N // 2),
    "a@a.": "a@a." * (_N // 4),
    "a@a-": "a@" + "a-" * (_N // 2),
    "digits": "1" * _N,
    "spaces": " " * _N,
    "digits_spaces": "1 " * (_N // 2),
    "Ab": "Ab" * (_N // 2),
    "weg": "Aweg " * (_N // 5),
    "DE": "DE12 " * (_N // 5),
    "words": "Mitglied der " * (_N // 13),
    # Straße: früher quadratisch (Lazy-Präfix ab jedem Großbuchstaben)
    "A.": "A." * 100_000,
    "A-": "A-" * 100_000,
    "Straße": "Straße " * 30_000,
    "Aweg.": "Aweg." * (_N // 5),
}


@pytest.mark.parametrize("name", list(_ADVERSARIAL))
def test_patterns_are_linear_on_adversarial_input(name):
    text = _ADVERSARIAL[name]
    t0 = time.perf_counter()
    find_patterns(text, ALL)
    assert time.perf_counter() - t0 < 1.0, name
