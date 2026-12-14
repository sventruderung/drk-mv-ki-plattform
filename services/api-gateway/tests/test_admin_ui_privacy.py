"""Strukturprüfung der Verwaltungs-UI (Datenschutzfilter + Meldeseite), ohne Browser."""

import re
from pathlib import Path

HTML = (
    Path(__file__).resolve().parents[1] / "src" / "static" / "admin" / "index.html"
).read_text(encoding="utf-8")

STATIC_IDS = [
    "tab-privacy", "view-privacy", "view-report", "pv-off-warning", "pv-suggestions",
    "pv-term", "pv-cat", "pv-allow", "pv-csv", "pv-learned", "pv-enabled", "pv-cats",
    "pv-max", "pv-stats-head", "pv-stats", "report-body",
]
FUNCTIONS = [
    "loadPrivacy", "decideSuggestion", "addAllow", "removeAllow", "importAllow",
    "revokeLearned", "pvToggleEnabled", "savePrivacySettings", "loadReport", "sendReport",
]


def test_static_ids_exist_exactly_once():
    for element_id in STATIC_IDS:
        assert HTML.count(f'id="{element_id}"') == 1, element_id


def test_new_ids_used_in_js_exist():
    used = set(re.findall(r'getElementById\("((?:pv-|report-)[^"]+)"\)', HTML))
    assert used, "keine neuen IDs im Skript gefunden"
    for element_id in used:
        assert f'id="{element_id}"' in HTML, element_id


def test_show_knows_new_views_and_tolerates_missing_tab():
    m = re.search(r"function show\(view\) \{\s*for \(const v of (\[[^\]]*\])", HTML)
    assert m, "show() nicht gefunden"
    assert '"privacy"' in m.group(1) and '"report"' in m.group(1)
    assert "if (tab) tab.classList.toggle" in HTML


def test_functions_defined():
    for fn in FUNCTIONS:
        assert re.search(rf"(async )?function {fn}\(", HTML), fn


def test_privacy_tab_hidden_for_non_admin_and_loaded_for_admin():
    assert 'document.getElementById("tab-privacy").style.display = "none";' in HTML
    assert "loadPrivacy();" in HTML


def test_report_mode_texts():
    assert "#meldung=" in HTML
    assert "Danke – der Vorschlag wurde an die Administration übermittelt." in HTML
    assert (
        "Die Meldung ist abgelaufen (15 Minuten). "
        "Bitte die Anfrage erneut senden und direkt melden." in HTML
    )


def test_disable_warning():
    assert "Externe Modelle werden dann gesperrt" in HTML


def test_save_rejects_empty_category_list():
    # Leere Liste würde serverseitig als „alle Kategorien“ gelesen → UI verhindert sie
    body = HTML[HTML.index("async function savePrivacySettings"):]
    body = body[:body.index("\n}\n")]
    assert "if (!categories.length)" in body
    assert "mindestens eine Kategorie" in body
