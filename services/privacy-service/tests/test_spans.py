from src.spans import CATEGORIES, Span, merge_spans


def test_categories_exact():
    assert CATEGORIES == (
        "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
        "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
    )


def test_merge_keeps_longer_overlapping_span():
    a = Span(0, 6, "PERSON", "ner")       # "Simone"
    b = Span(0, 12, "PERSON", "ner")      # "Simone Haack"
    assert merge_spans([a, b]) == [b]


def test_merge_prefers_pattern_on_equal_length():
    ner = Span(5, 10, "TELEFON", "ner")
    pat = Span(5, 10, "KENNUNG", "pattern")
    assert merge_spans([ner, pat]) == [pat]


def test_merge_keeps_disjoint_sorted():
    a = Span(20, 25, "EMAIL", "pattern")
    b = Span(0, 4, "PERSON", "ner")
    assert merge_spans([a, b]) == [b, a]


def test_merge_touching_spans_are_not_overlapping():
    a = Span(0, 5, "PERSON", "ner")
    b = Span(5, 9, "PERSON", "ner")
    assert merge_spans([a, b]) == [a, b]
