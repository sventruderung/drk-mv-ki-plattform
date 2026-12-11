from src.pseudonymize import pseudonymize
from src.spans import Span, merge_spans


def never(term, cat):
    return False


def span_of(text, term, cat, source="ner", nth=0):
    start = -1
    for _ in range(nth + 1):
        start = text.index(term, start + 1)
    return Span(start, start + len(term), cat, source)


def test_basic_replacement_and_mapping():
    text = "Jana Wiesenthal hat einen Bandscheibenvorfall."
    spans = [span_of(text, "Jana Wiesenthal", "PERSON"),
             span_of(text, "Bandscheibenvorfall", "GESUNDHEIT")]
    r = pseudonymize(text, merge_spans(spans), never)
    assert r.text == "[PERSON_1] hat einen [GESUNDHEIT_1]."
    assert r.mapping == {"[PERSON_1]": "Jana Wiesenthal",
                         "[GESUNDHEIT_1]": "Bandscheibenvorfall"}
    assert r.findings == [{"placeholder": "[PERSON_1]", "category": "PERSON"},
                          {"placeholder": "[GESUNDHEIT_1]", "category": "GESUNDHEIT"}]


def test_same_term_same_placeholder_and_undetected_repeats_replaced():
    text = "Kevin Strauß kommt. Später sagt Kevin Strauß ab."
    # NER hat nur das erste Vorkommen gefunden – das zweite muss trotzdem ersetzt werden
    r = pseudonymize(text, [span_of(text, "Kevin Strauß", "PERSON")], never)
    assert r.text == "[PERSON_1] kommt. Später sagt [PERSON_1] ab."


def test_surname_and_first_name_reuse_full_name_placeholder():
    text = "Dr. Simone Haack berichtet. Frau Haack bittet Finn Albrecht, Finn kommt."
    spans = [span_of(text, "Simone Haack", "PERSON"), span_of(text, "Haack", "PERSON", nth=1),
             span_of(text, "Finn Albrecht", "PERSON"), span_of(text, "Finn", "PERSON", nth=1)]
    r = pseudonymize(text, merge_spans(spans), never)
    assert r.text == (
        "Dr. [PERSON_1] berichtet. Frau [PERSON_1] bittet [PERSON_2], [PERSON_2] kommt."
    )
    assert r.mapping["[PERSON_1]"] == "Simone Haack"


def test_allowed_terms_stay():
    text = "Brahms und Yuki Hartmann-Sato"
    spans = [span_of(text, "Brahms", "PERSON"), span_of(text, "Yuki Hartmann-Sato", "PERSON")]
    r = pseudonymize(text, merge_spans(spans), lambda t, c: t == "Brahms")
    assert r.text == "Brahms und [PERSON_1]"


def test_case_insensitive_repeat_and_word_boundary():
    text = "lisa meier und Lisa Meier, aber nicht Lisameierhof"
    r = pseudonymize(text, [span_of(text, "lisa meier", "PERSON")], never)
    assert r.text == "[PERSON_1] und [PERSON_1], aber nicht Lisameierhof"


def test_counters_per_category():
    text = "a@b.de c@d.de Anna"
    spans = [span_of(text, "a@b.de", "EMAIL", "pattern"),
             span_of(text, "c@d.de", "EMAIL", "pattern"),
             span_of(text, "Anna", "PERSON")]
    r = pseudonymize(text, merge_spans(spans), never)
    assert r.text == "[EMAIL_1] [EMAIL_2] [PERSON_1]"


def test_no_spans_returns_text_unchanged():
    r = pseudonymize("Lichtaufbau im Großen Haus", [], never)
    assert r.text == "Lichtaufbau im Großen Haus"
    assert r.mapping == {} and r.findings == []
