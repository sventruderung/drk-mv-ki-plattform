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


def test_partly_overlapping_detected_and_repeat_span_leaves_no_cleartext():
    text = "Anna Schmidt-Lange kam. Dann ging Maria Anna Schmidt-Lange."
    spans = [span_of(text, "Anna Schmidt-Lange", "PERSON"),
             span_of(text, "Maria Anna", "PERSON")]
    r = pseudonymize(text, merge_spans(spans), never)
    assert "Maria" not in r.text and "Schmidt" not in r.text
    for ph in r.mapping:
        assert ph in r.text
    assert [f["placeholder"] for f in r.findings] == list(r.mapping)


def test_two_partly_overlapping_repeats_are_unified():
    text = "Ab Cd und Cd Ef, dann Ab Cd Ef."
    spans = [span_of(text, "Ab Cd", "PERSON"), span_of(text, "Cd Ef", "PERSON")]
    r = pseudonymize(text, spans, never)
    assert "Ab" not in r.text and "Ef" not in r.text and "Cd" not in r.text
    assert set(r.mapping) == {ph for ph in r.mapping if ph in r.text}


def test_unused_placeholders_are_dropped_from_mapping_and_findings():
    text = "Anna Schmidt-Lange kam. Dann ging Maria Anna Schmidt-Lange."
    spans = [span_of(text, "Anna Schmidt-Lange", "PERSON"),
             span_of(text, "Maria Anna", "PERSON")]
    r = pseudonymize(text, merge_spans(spans), never)
    assert all(f["placeholder"] in r.text for f in r.findings)


def test_safety_check_raises_if_original_survives(monkeypatch):
    import src.pseudonymize as mod

    monkeypatch.setattr(mod, "union_spans", lambda spans: spans[:0] + spans[:1])
    text = "Anna Berg und Anna Berg"
    # zweites Vorkommen wird nicht ersetzt → Fail-closed
    import pytest
    with pytest.raises(mod.PseudonymizationError):
        pseudonymize(text, [span_of(text, "Anna Berg", "PERSON")], never)


def test_repeat_is_whitespace_tolerant():
    text = "Kevin Strauß kommt. Kevin  Strauß\nsagt ab."
    r = pseudonymize(text, [span_of(text, "Kevin Strauß", "PERSON")], never)
    assert r.text == "[PERSON_1] kommt. [PERSON_1]\nsagt ab."


def test_genitive_forms_are_replaced():
    text = "Anna kommt. Annas Tasche und Anna's Hut und Anna’s Schal."
    r = pseudonymize(text, [span_of(text, "Anna", "PERSON")], never)
    assert "Anna" not in r.text
    assert r.text == (
        "[PERSON_1] kommt. [PERSON_1]s Tasche und [PERSON_1]'s Hut und [PERSON_1]’s Schal."
    )
    assert list(r.mapping) == ["[PERSON_1]"]


def _per_term_union(text, terms):
    """Referenz: alte Semantik (eine Suche je Begriff, danach vereinigen)."""
    from src.pseudonymize import _term_regex
    from src.spans import union_spans

    spans = [Span(m.start(), m.end(), cat, "repeat")
             for term, cat in terms.items() for m in _term_regex(term).finditer(text)]
    return [(s.start, s.end) for s in union_spans(spans)]


def test_combined_matcher_equals_per_term_search():
    import random

    from src.pseudonymize import _TermMatcher
    from src.spans import union_spans

    rnd = random.Random(7)
    words = ["Anna", "anna", "Berg", "Anna-Lena", "Lena", "Bergs", "Ann", "ß", "Maß",
             "a.b@x.de", "0381", "1234", "Straße", "Ö", "Annas", "berg's"]
    seps = [" ", "  ", "\n", ", ", "-", "’s ", "'s ", ". ", ""]
    for _ in range(300):
        text = "".join(rnd.choice(words) + rnd.choice(seps) for _ in range(rnd.randint(1, 25)))
        terms = {}
        for _ in range(rnd.randint(1, 5)):
            term = " ".join(rnd.choice(words) for _ in range(rnd.randint(1, 3)))
            terms.setdefault(" ".join(term.split()).lower(), rnd.choice(["PERSON", "ADRESSE"]))
        got = [(s.start, s.end) for s in union_spans(_TermMatcher(terms).spans(text))]
        assert got == _per_term_union(text, terms), (text, terms)


def test_combined_matcher_longest_term_wins_at_same_start():
    from src.pseudonymize import _TermMatcher

    m = _TermMatcher({"anna": "PERSON", "anna berg": "PERSON", "anna-lena": "PERSON"})
    text = "Anna  Berg, Anna-Lena, Annas, Annabell"
    assert [text[s.start:s.end] for s in m.spans(text)] == [
        "Anna  Berg", "Anna-Lena", "Anna"
    ]
    assert m.search("x Anna's y") and not m.search("Annabell")


def _contact_list(n):
    syl = ["ba", "ke", "li", "mo", "nu", "ra", "se", "ti", "vo", "wa", "ze", "po"]

    def word(i):
        s, k = "", i + 12
        while k:
            s, k = s + syl[k % 12], k // 12
        return s.capitalize()

    parts, spans, pos = [], [], 0
    for i in range(n):
        name = f"{word(i)} {word(i + 50_000)}"
        mail = f"{word(i).lower()}.{word(i + 50_000).lower()}@tog.de"
        line = f"{name}, {mail}, Probe.\n"
        spans.append(Span(pos, pos + len(name), "PERSON", "ner"))
        ms = pos + line.index(mail)
        spans.append(Span(ms, ms + len(mail), "EMAIL", "pattern"))
        parts.append(line)
        pos += len(line)
    return "".join(parts), spans


def test_many_distinct_findings_are_fast():
    import time

    text, spans = _contact_list(1_000)
    assert 50_000 <= len(text) <= 70_000
    t0 = time.perf_counter()
    r = pseudonymize(text, spans, never)
    elapsed = time.perf_counter() - t0
    assert len(r.findings) == 2_000
    assert "@tog.de" not in r.text
    assert elapsed < 1.5, f"{elapsed:.2f} s"
