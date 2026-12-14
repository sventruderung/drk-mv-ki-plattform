import json

from src.notice import build_notice, count_categories, meta_line

FINDINGS = [
    {"placeholder": "[PERSON_1]", "category": "PERSON"},
    {"placeholder": "[GESUNDHEIT_1]", "category": "GESUNDHEIT"},
    {"placeholder": "[PERSON_2]", "category": "PERSON"},
]
MAPPING = {
    "[PERSON_1]": "Jana Wiesenthal",
    "[GESUNDHEIT_1]": "Bandscheibenvorfall",
    "[PERSON_2]": "Dr. Simone Haack",
}


def test_notice_with_findings():
    notice = build_notice("anthropic", FINDINGS, MAPPING)
    assert notice == (
        "> 🔒 **Vor dem Versand an Anthropic (Claude) wurden 3 Angaben ersetzt:** "
        "2 × Person, 1 × Gesundheit\n\n"
        "<details><summary>Details anzeigen</summary>\n\n"
        "Jana Wiesenthal → `[PERSON_1]` · Bandscheibenvorfall → `[GESUNDHEIT_1]` · "
        "Dr. Simone Haack → `[PERSON_2]`\n\n"
        "</details>\n\n"
        "*Die Antwort unten ist bereits zurückübersetzt.*\n\n"
    )


def test_notice_singular():
    notice = build_notice("openai", FINDINGS[:1], MAPPING)
    assert notice.startswith(
        "> 🔒 **Vor dem Versand an OpenAI (ChatGPT) wurde 1 Angabe ersetzt:** 1 × Person\n\n"
    )


def test_notice_without_findings():
    assert build_notice("openai", [], {}) == (
        "> 🔒 Keine personenbezogenen Daten erkannt – an OpenAI (ChatGPT) gesendet.\n\n"
    )


def test_notice_escapes_html_in_original_values():
    notice = build_notice(
        "openai",
        [{"placeholder": "[ADRESSE_1]", "category": "ADRESSE"}],
        {"[ADRESSE_1]": "Hauptstr. 1\n<b>12345 Rostock</b>"},
    )
    assert "Hauptstr. 1 &lt;b&gt;12345 Rostock&lt;/b&gt; → `[ADRESSE_1]`" in notice
    assert "1 × Anschrift" in notice


def test_count_categories_order():
    assert count_categories(FINDINGS) == {"PERSON": 2, "GESUNDHEIT": 1}


def test_meta_line_format():
    result = {"text": "…", "mapping": MAPPING, "findings": FINDINGS, "report_token": "tok"}
    raw = meta_line("anthropic", result)
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    data = json.loads(raw)
    assert data["response"] == "" and data["done"] is False
    assert data["privacy"] == {
        "provider": "anthropic",
        "count": 3,
        "categories": {"PERSON": 2, "GESUNDHEIT": 1},
        "report_token": "tok",
        "notice_md": build_notice("anthropic", FINDINGS, MAPPING),
    }


def test_meta_line_without_findings_has_null_token():
    data = json.loads(meta_line("openai", {"text": "x", "mapping": {}, "findings": []}))
    assert data["privacy"]["count"] == 0
    assert data["privacy"]["categories"] == {}
    assert data["privacy"]["report_token"] is None
