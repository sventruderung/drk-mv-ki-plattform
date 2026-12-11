from src.restore import StreamRestorer

MAPPING = {
    "[PERSON_1]": "Jana Wiesenthal",
    "[GESUNDHEIT_1]": "Bandscheibenvorfall",
    "[EMAIL_2]": "jana@example.org",
}


def run(chunks: list[str], mapping: dict[str, str] = MAPPING) -> str:
    restorer = StreamRestorer(mapping)
    return "".join(restorer.feed(c) for c in chunks) + restorer.flush()


def test_complete_placeholder_in_one_chunk():
    assert run(["Hallo [PERSON_1], gute Besserung."]) == "Hallo Jana Wiesenthal, gute Besserung."


def test_placeholder_split_across_two_chunks():
    assert run(["Hallo [PER", "SON_1]!"]) == "Hallo Jana Wiesenthal!"


def test_placeholder_split_across_three_chunks():
    assert run(["Diagnose: [GES", "UNDHEIT", "_1]."]) == "Diagnose: Bandscheibenvorfall."


def test_split_chunk_does_not_emit_partial_placeholder():
    restorer = StreamRestorer(MAPPING)
    assert restorer.feed("Hallo [PER") == "Hallo "
    assert restorer.feed("SON_1] ist hier.") == "Jana Wiesenthal ist hier."
    assert restorer.flush() == ""


def test_variants_are_recognised():
    text = "PERSON_1 / [Person_1] / [PERSON 1] / [ PERSON_1 ] / [email_2]"
    expected = (
        "Jana Wiesenthal / Jana Wiesenthal / Jana Wiesenthal / Jana Wiesenthal / jana@example.org"
    )
    assert run([text]) == expected


def test_surrounding_spaces_are_kept():
    assert run(["Liebe PERSON_1 und Kollegen"]) == "Liebe Jana Wiesenthal und Kollegen"


def test_bare_placeholder_at_chunk_end_waits_for_more_digits():
    restorer = StreamRestorer({"[PERSON_1]": "A", "[PERSON_12]": "B"})
    assert restorer.feed("Hallo PERSON_1") == "Hallo "
    assert restorer.feed("2 ist hier.") == "B ist hier."


def test_unknown_placeholder_stays():
    assert run(["Hallo [PERSON_9]."]) == "Hallo [PERSON_9]."


def test_text_ending_in_category_prefix_is_held_and_released():
    restorer = StreamRestorer(MAPPING)
    assert restorer.feed("Die Pers") == "Die "
    assert restorer.feed("on kam.") == "Person kam."
    assert restorer.flush() == ""


def test_held_prefix_is_released_by_flush():
    restorer = StreamRestorer(MAPPING)
    assert restorer.feed("Zur Gesundheit") == "Zur "
    assert restorer.flush() == "Gesundheit"


def test_hold_is_limited_to_32_chars():
    restorer = StreamRestorer(MAPPING)
    out = restorer.feed("x" * 100 + "[" + " " * 40)
    assert len(out) >= 100 - 32 + 1
    assert out + restorer.flush() == "x" * 100 + "[" + " " * 40


def test_text_without_placeholders_passes_through_unchanged():
    text = (
        "Die Personalabteilung meldet: Telefonate zur Gesundheit am Datum X, "
        "Adressen [siehe Anlage], IBAN-Prüfung ok. Personen: 12. Ende."
    )
    for size in (1, 2, 3, 5, 7, 50):
        chunks = [text[i : i + size] for i in range(0, len(text), size)]
        assert run(chunks) == text
