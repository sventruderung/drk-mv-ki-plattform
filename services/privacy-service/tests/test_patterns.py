from src.patterns import find_patterns
from src.spans import CATEGORIES

ALL = set(CATEGORIES)


def found(text, cats=ALL):
    return [(text[s.start:s.end], s.category) for s in find_patterns(text, cats)]


def test_email():
    assert found("Bitte an j.wiesenthal@tog.de schreiben") == [
        ("j.wiesenthal@tog.de", "EMAIL")
    ]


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
