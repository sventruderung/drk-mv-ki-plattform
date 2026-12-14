# Pseudonymisierung vor externen Modellen – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Personenbezogene Daten werden vor jedem Aufruf von OpenAI/Anthropic lokal erkannt, durch Platzhalter ersetzt und in der Antwort zurückübersetzt; Nutzer sehen einen Hinweis und können Fehltreffer melden, Admins pflegen Freigabeliste und Vorschläge.

**Architecture:** Neuer Dienst `privacy-service` (FastAPI, GLiNER auf der GPU, Muster, Einstufung öffentlicher Personen per lokalem Ollama-Modell). Der `llm-service` ruft ihn im externen Zweig auf (fail-closed), sendet nur bereinigten Text und übersetzt den Antwort-Stream zurück. Gateway und Verwaltungs-UI bekommen Endpunkte und Ansichten für Meldungen, Freigabeliste und Einstellungen; die Open-WebUI-Pipe zeigt Status und Hinweis.

**Tech Stack:** Python 3.12, FastAPI, asyncpg, httpx, pytest/pytest-asyncio, GLiNER 0.2.30 + PyTorch 2.14.1 (CUDA 13, aarch64), PostgreSQL 16, Open WebUI v0.14.0 Pipes, Vanilla-JS im Verwaltungs-UI.

**Spec:** `docs/superpowers/specs/2026-12-11-pii-pseudonymisierung-design.md`

## Global Constraints

- Branch: `feat/pii-pseudonymisierung` (Basis `feat/white-label-mono`). Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- COMPLIANCE: Niemals Prompt-Text, Antworttext, Originalwerte oder das Mapping loggen oder in der DB speichern. Logs nur Anzahlen/Kategorien/IDs.
- Externer Versand nur mit bereinigtem Text; jeder Fehler auf dem Prüfweg ⇒ kein Anbieteraufruf (fail-closed).
- Kategorien (exakt): `PERSON, EMAIL, TELEFON, ADRESSE, IBAN, DATUM, KENNUNG, GESUNDHEIT, SENSIBEL`.
- Platzhalter-Format (exakt): `[KATEGORIE_n]`, n ab 1 je Kategorie, z. B. `[PERSON_1]`.
- GLiNER-Modell `urchade/gliner_multi_pii-v1`, Schwelle `0.4`, Abschnittsgröße `1200` Zeichen.
- Größengrenze Standard `200000` Zeichen; Timeout llm-service → privacy-service `10` s; Einstufungs-LLM-Timeout `5` s; Meldungs-Token gültig `900` s.
- Gelernte private Personen nur als HMAC-SHA256 (Schlüssel `PRIVACY_HMAC_KEY`), Verfall 90 Tage; abgelehnte Vorschläge nach 30 Tagen löschen.
- Normalform eines Begriffs (Spalte `term_norm`, HMAC-Eingabe, Vergleich mit der Freigabeliste) überall exakt `" ".join(term.split()).lower()` – nicht `casefold()` (sonst „Strauß“ ≠ „strauss“).
- Abnahmekriterium Zusatzzeit (< 1 s kurz, < 3 s für 20 Seiten) gilt für den warmen Pfad; der erste Aufruf mit unbekannten Namen enthält bis zu 5 s Einstufung durch das lokale Modell und wird getrennt gemessen und berichtet.
- `privacy-service` lauscht auf Port `8010`, nur im Docker-Netz (kein `ports:`-Eintrag).
- Neue Python-Dateien: ruff-konform (line-length 100), deutschsprachige Kommentare/Meldungen wie im Repo.
- Tests lokal (Windows, Python ≥ 3.12) laufen ohne GPU/torch/gliner und ohne Datenbank; GPU-/DB-abhängige Prüfungen laufen auf dem GX10 (`kv-admin@192.168.168.12`, Repo `~/drk-mv-ki-plattform`).

## Gemeinsame Schnittstellen (verbindlich für alle Tasks)

### privacy-service (intern `http://privacy-service:8010`)

`POST /pseudonymize`
- Request JSON: `{"text": str, "user_id": str, "tenant_id": str}`
- 200 JSON: `{"text": str, "mapping": {"[PERSON_1]": "Jana Wiesenthal", ...}, "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}], "report_token": str | null}`
- 413 JSON `{"detail": "too_large", "max_chars": int}` – Text länger als Grenze
- 503 JSON `{"detail": "disabled"}` – Filter in der Verwaltung abgeschaltet
- 503 JSON `{"detail": "not_ready"}` – Modell noch nicht geladen

`GET /report/{token}?user_id=<sub>`
- 200 JSON: `{"items": [{"term": str, "category": str}]}` (nur für denselben user_id, solange gültig)
- 404 sonst

`GET /health` → 200 `{"status": "ok"}` nur wenn Modell geladen, sonst 503.

### Datenbank (global, Task 1)

- `privacy_allowlist(id UUID PK, term TEXT, term_norm TEXT UNIQUE, category TEXT, source TEXT CHECK IN ('admin','suggestion','learned'), status TEXT CHECK IN ('aktiv','widerrufen') DEFAULT 'aktiv', created_by TEXT, created_at TIMESTAMPTZ)`; `term_norm = " ".join(term.split()).lower()` (globale Regel, siehe oben).
- `privacy_suggestions(id UUID PK, term TEXT, term_norm TEXT, category TEXT, reason TEXT, count INT DEFAULT 1, status TEXT CHECK IN ('offen','freigegeben','abgelehnt') DEFAULT 'offen', created_at, updated_at, UNIQUE(term_norm, category))`
- `privacy_private_hashes(hmac TEXT PK, last_seen TIMESTAMPTZ)`
- `privacy_stats(month DATE, category TEXT, value INT DEFAULT 0, PK(month, category))`; Zähler-Kategorien zusätzlich zu den neun Kategorien: `_requests`, `_with_findings`, `_reports`.
- `system_settings`-Schlüssel: `privacy_enabled` (`'true'|'false'`), `privacy_categories` (kommagetrennt), `privacy_max_chars` (Zahl als Text), `privacy_model` (Name des zuletzt genutzten Erkennungsmodells).

### llm-service ↔ Gateway ↔ Pipe

- `GenerateRequest` bekommt `user_id: str | None = None`; das Gateway (`chat.py`) sendet `request.state.user_id`.
- Im externen Zweig ist die **erste** NDJSON-Zeile der Antwort eine Metadatenzeile:
  `{"response": "", "done": false, "privacy": {"provider": "anthropic"|"openai", "count": int, "categories": {"PERSON": 2, ...}, "report_token": str|null, "notice_md": str}}`
  `notice_md` ist der fertige Markdown-Hinweisblock (enthält Originalwerte; nur lokal).
- Danach normale Zeilen `{"response": "<zurückübersetzter Text>", "done": bool}`.
- Fehlerfälle im externen Zweig liefern HTTP 200 mit genau einer Zeile `{"response": "<Meldung>", "done": true}` (Meldungstexte siehe Spec Abschnitt 5).

### Gateway-Endpunkte (Präfix `/api/v1`, Task 11)

- `GET  /privacy/report/{token}` (angemeldeter Nutzer) → `{"items": [...]}` (Proxy auf privacy-service mit `request.state.user_id`)
- `POST /privacy/report/{token}` Body `{"indices": [int], "reason": str}` → legt Vorschläge an / erhöht `count`; Audit `privacy.suggest`
- `GET  /privacy/admin` (kv-admin) → `{"suggestions": [...], "allowlist": [...], "learned": [...], "settings": {...}, "stats": [...]}`
- `POST /privacy/suggestions/{id}/approve|reject` (kv-admin)
- `POST /privacy/allowlist` Body `{"term": str, "category": str}`; `DELETE /privacy/allowlist/{id}`; `POST /privacy/allowlist/import` Body `{"csv": str}` (kv-admin)
- `POST /privacy/learned/{id}/revoke` (kv-admin)
- `PUT  /privacy/settings` Body `{"enabled": bool, "categories": [str], "max_chars": int}` (kv-admin)

### Verwaltungs-UI

- Meldungsseite: `/admin/#meldung=<token>` (für alle angemeldeten Nutzer).
- Neuer Tab „🔒 Datenschutzfilter“ (nur kv-admin).

---

## Dateistruktur

| Datei | Verantwortung |
|---|---|
| `infra/postgres/init/09_privacy.sql` | Tabellen + Standardeinstellungen für Neuinstallationen |
| `infra/postgres/migrations.sql` | gleicher Stand für bestehende Installationen (idempotent) |
| `services/privacy-service/pyproject.toml`, `Dockerfile` | Paket, Abhängigkeiten (Extra `ml` für GPU-Teile), Image |
| `services/privacy-service/src/config.py` | Einstellungen aus Umgebung |
| `services/privacy-service/src/spans.py` | `Span`, Kategorien, Zusammenführen überlappender Funde |
| `services/privacy-service/src/patterns.py` | Muster-Erkennung (Stufe 1) |
| `services/privacy-service/src/pseudonymize.py` | Platzhalter vergeben, Wiederholungen ersetzen, Text bauen |
| `services/privacy-service/src/detector.py` | GLiNER-Wrapper inkl. Abschnittsbildung (Stufe 2) |
| `services/privacy-service/src/store.py` | Postgres-Zugriff, HMAC, Einstellungen, Statistik |
| `services/privacy-service/src/classifier.py` | Einstufung öffentlich/privat (Gedächtnis + Ollama) |
| `services/privacy-service/src/reports.py` | 15-Minuten-Speicher für Fehltreffer-Meldungen |
| `services/privacy-service/src/service.py` | Ablauf einer Anfrage (Orchestrierung) |
| `services/privacy-service/src/main.py` | FastAPI-Endpunkte |
| `services/privacy-service/eval/` | Erkennungs-Evaluation auf dem GX10 |
| `services/llm-service/src/{restore,privacy_client,notice,privacy_stream}.py` | Rückübersetzung, Client, Hinweis, Stream-Verarbeitung (Tasks 8–9) |
| `infra/openwebui/pipes/drk_models_pipe.py` | Status, Hinweis, Link, Hintergrundaufgaben lokal (Task 10) |
| `services/api-gateway/src/privacy_logic.py`, `api/v1/routes/privacy.py` | Gateway-Logik und Endpunkte (Task 11) |
| `services/api-gateway/src/static/admin/index.html` | Ansichten „Datenschutzfilter“ und Meldung (Task 12) |
| `docker-compose.yml`, `.env.example`, `scripts/setup_dgx.sh`, `scripts/smoke_test.py`, `docs/runbooks/externe-modelle.md` | Betrieb und Absicherung (Task 13) |

**Lokale Testumgebung für den privacy-service (einmalig, Windows PowerShell):**

```powershell
cd services/privacy-service
python -m venv .venv
.venv\Scripts\activate
pip install -e ../../packages/shared -e ".[dev]"
```

Die Tests importieren `from src.<modul> import ...` und laufen mit `python -m pytest tests -v` aus `services/privacy-service`.

---

### Task 1: Datenbank-Schema

**Files:**
- Create: `infra/postgres/init/09_privacy.sql`
- Modify: `infra/postgres/migrations.sql` (Block am Dateiende anhängen)

**Interfaces:**
- Produces: Tabellen `privacy_allowlist`, `privacy_suggestions`, `privacy_private_hashes`, `privacy_stats`; `system_settings`-Schlüssel `privacy_enabled`, `privacy_categories`, `privacy_max_chars`, `privacy_model` (exakt wie in „Gemeinsame Schnittstellen“).

- [ ] **Step 1: Init-Skript schreiben**

`infra/postgres/init/09_privacy.sql`:

```sql
-- Datenschutzfilter (Pseudonymisierung vor externen Modellen)
-- Global (eine Installation = ein Mandant), wie ai_models/system_settings.
-- COMPLIANCE: Keine Prompts, keine Antworten, kein Mapping. Private Namen nur als HMAC.

CREATE TABLE IF NOT EXISTS privacy_allowlist (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL UNIQUE,
    category    TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('admin', 'suggestion', 'learned')),
    status      TEXT NOT NULL DEFAULT 'aktiv' CHECK (status IN ('aktiv', 'widerrufen')),
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS privacy_suggestions (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL,
    category    TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    count       INT NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'offen'
                CHECK (status IN ('offen', 'freigegeben', 'abgelehnt')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term_norm, category)
);

CREATE TABLE IF NOT EXISTS privacy_private_hashes (
    hmac       TEXT PRIMARY KEY,
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS privacy_stats (
    month     DATE NOT NULL,
    category  TEXT NOT NULL,
    value     INT NOT NULL DEFAULT 0,
    PRIMARY KEY (month, category)
);

GRANT SELECT, INSERT, UPDATE, DELETE
    ON privacy_allowlist, privacy_suggestions, privacy_private_hashes, privacy_stats
    TO drk_app;

INSERT INTO system_settings (key, value) VALUES
    ('privacy_enabled', 'true'),
    ('privacy_categories', 'PERSON,EMAIL,TELEFON,ADRESSE,IBAN,DATUM,KENNUNG,GESUNDHEIT,SENSIBEL'),
    ('privacy_max_chars', '200000'),
    ('privacy_model', '')
ON CONFLICT (key) DO NOTHING;
```

- [ ] **Step 2: Migration anhängen**

Am Ende von `infra/postgres/migrations.sql` anfügen (identischer Inhalt, alle Anweisungen sind idempotent):

```sql

-- ── Datenschutzfilter / Pseudonymisierung (Dezember 2026) ───────────────────
CREATE TABLE IF NOT EXISTS privacy_allowlist (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL UNIQUE,
    category    TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('admin', 'suggestion', 'learned')),
    status      TEXT NOT NULL DEFAULT 'aktiv' CHECK (status IN ('aktiv', 'widerrufen')),
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS privacy_suggestions (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    term        TEXT NOT NULL,
    term_norm   TEXT NOT NULL,
    category    TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    count       INT NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'offen'
                CHECK (status IN ('offen', 'freigegeben', 'abgelehnt')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term_norm, category)
);
CREATE TABLE IF NOT EXISTS privacy_private_hashes (
    hmac       TEXT PRIMARY KEY,
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS privacy_stats (
    month     DATE NOT NULL,
    category  TEXT NOT NULL,
    value     INT NOT NULL DEFAULT 0,
    PRIMARY KEY (month, category)
);
GRANT SELECT, INSERT, UPDATE, DELETE
    ON privacy_allowlist, privacy_suggestions, privacy_private_hashes, privacy_stats
    TO drk_app;
INSERT INTO system_settings (key, value) VALUES
    ('privacy_enabled', 'true'),
    ('privacy_categories', 'PERSON,EMAIL,TELEFON,ADRESSE,IBAN,DATUM,KENNUNG,GESUNDHEIT,SENSIBEL'),
    ('privacy_max_chars', '200000'),
    ('privacy_model', '')
ON CONFLICT (key) DO NOTHING;
```

- [ ] **Step 3: Auf dem GX10 einspielen und prüfen**

Die Änderung per Commit/Push auf den Server bringen (Branch `feat/pii-pseudonymisierung` dort auschecken bzw. die Datei kopieren), dann:

```bash
cd ~/drk-mv-ki-plattform && bash scripts/migrate.sh
bash scripts/migrate.sh   # zweiter Lauf: muss ebenfalls fehlerfrei durchlaufen (Idempotenz)
docker compose exec -T postgres sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -Atc "\dt privacy_*"'
docker compose exec -T postgres sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -Atc \"select key,value from system_settings where key like 'privacy_%' order by key\""
```

Expected: vier Tabellen `privacy_allowlist`, `privacy_private_hashes`, `privacy_stats`, `privacy_suggestions`; vier Einstellungen mit den Standardwerten.

- [ ] **Step 4: Commit**

```bash
git add infra/postgres/init/09_privacy.sql infra/postgres/migrations.sql
git commit -m "feat(db): Tabellen für den Datenschutzfilter

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: privacy-service Grundgerüst, Spans und Muster

**Files:**
- Create: `services/privacy-service/pyproject.toml`, `services/privacy-service/src/__init__.py`, `services/privacy-service/tests/__init__.py`, `services/privacy-service/src/spans.py`, `services/privacy-service/src/patterns.py`
- Test: `services/privacy-service/tests/test_spans.py`, `services/privacy-service/tests/test_patterns.py`

**Interfaces:**
- Produces:
  - `CATEGORIES: tuple[str, ...]` (die neun Kategorien in fester Reihenfolge)
  - `@dataclass(frozen=True) class Span: start: int; end: int; category: str; source: str` (`source` ∈ `"pattern"`, `"ner"`, `"repeat"`)
  - `merge_spans(spans: list[Span]) -> list[Span]` – überlappungsfrei, nach `start` sortiert; längerer Fund gewinnt, bei gleicher Länge `pattern` vor `ner` vor `repeat`
  - `find_patterns(text: str, categories: set[str]) -> list[Span]` (bereits mit `merge_spans` bereinigt)

- [ ] **Step 1: Paketdateien anlegen**

`services/privacy-service/pyproject.toml`:

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "privacy-service"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.111",
    "uvicorn[standard]>=0.30",
    "httpx>=0.27",
    "asyncpg>=0.29",
    "pydantic-settings>=2.3",
    "structlog>=24.2",
    "drk-shared",
]

[project.optional-dependencies]
# Nur im Image (GPU, aarch64/CUDA 13) — lokale Tests brauchen das nicht.
# torch wird im Dockerfile separat aus dem CUDA-Index installiert.
ml = [
    "gliner==0.2.30",
    "transformers==5.22.2",
    "sentencepiece==0.2.3",
    "protobuf==7.37.0",
    "tiktoken==0.14.0",
]
dev = [
    "pytest>=8.2",
    "pytest-asyncio>=0.23",
    "respx>=0.21",
    "ruff>=0.4",
]

[tool.hatch.build.targets.wheel]
packages = ["src"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "UP"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

`src/__init__.py` und `tests/__init__.py`: leere Dateien.

Danach die lokale Testumgebung wie oben unter „Lokale Testumgebung“ einrichten.

- [ ] **Step 2: Failing test für Spans**

`tests/test_spans.py`:

```python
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
```

- [ ] **Step 3: Test laufen lassen**

Run: `python -m pytest tests/test_spans.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.spans'`

- [ ] **Step 4: Implementierung**

`src/spans.py`:

```python
"""Fundstellen (Spans) und deren Zusammenführung."""

from dataclasses import dataclass

CATEGORIES: tuple[str, ...] = (
    "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
    "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
)

_SOURCE_RANK = {"pattern": 0, "ner": 1, "repeat": 2}


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    category: str
    source: str  # "pattern" | "ner" | "repeat"


def merge_spans(spans: list[Span]) -> list[Span]:
    """Überlappende Funde auflösen: längster Fund gewinnt, bei gleicher Länge
    Muster vor NER vor Wiederholung. Ergebnis nach Startposition sortiert."""
    ordered = sorted(
        spans,
        key=lambda s: (-(s.end - s.start), _SOURCE_RANK.get(s.source, 9), s.start),
    )
    chosen: list[Span] = []
    for s in ordered:
        if all(s.end <= c.start or s.start >= c.end for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)
```

- [ ] **Step 5: Test laufen lassen**

Run: `python -m pytest tests/test_spans.py -v`
Expected: 5 passed

- [ ] **Step 6: Failing tests für Muster**

`tests/test_patterns.py`:

```python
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
```

- [ ] **Step 7: Test laufen lassen**

Run: `python -m pytest tests/test_patterns.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.patterns'`

- [ ] **Step 8: Implementierung**

`src/patterns.py`:

```python
"""Stufe 1: Muster für eindeutige Formate (E-Mail, IBAN, Telefon, Kennnummern,
Straße + Hausnummer, Geburtsdatum mit Kontext)."""

import re

from .spans import Span, merge_spans

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_PHONE = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[\s/-]?(?:\(0\)\s?)?|0)\d{2,5}(?:[\s/-]?\d+){1,4}(?!\w)"
)
_SVNR = re.compile(r"\b\d{2}\s?\d{6}\s?[A-Z]\s?\d{3}\b")
_TAX_ID = re.compile(r"\b\d{2}\s?\d{3}\s?\d{3}\s?\d{3}\b")
_PERSONNEL = re.compile(r"(?i:Personalnummer|Personal-Nr\.?|PNr\.?)[:\s]+([A-Z0-9-]{3,})")
_STREET = re.compile(
    r"\b[A-ZÄÖÜ][\wäöüß.-]*?"
    r"(?i:straße|strasse|str\.|weg|platz|allee|ring|gasse|damm|ufer|chaussee)"
    r"\s+\d{1,4}\s?[a-zA-Z]?\b"
)
_BIRTH = re.compile(
    r"(?i:geb\.|geboren(?:\s+am)?|Geburtsdatum:?|Geburtstag:?)\s*"
    r"(\d{1,2}\.\s?\d{1,2}\.\s?(?:\d{4}|\d{2}))"
)


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def _phone_ok(raw: str) -> bool:
    return sum(c.isdigit() for c in raw) >= 7


def _spans(rx: re.Pattern, text: str, category: str, check=None) -> list[Span]:
    out = []
    for m in rx.finditer(text):
        group = 1 if m.re.groups else 0
        start, end = m.span(group)
        if check is None or check(m.group(group)):
            out.append(Span(start, end, category, "pattern"))
    return out


def find_patterns(text: str, categories: set[str]) -> list[Span]:
    spans: list[Span] = []
    if "EMAIL" in categories:
        spans += _spans(_EMAIL, text, "EMAIL")
    if "IBAN" in categories:
        spans += _spans(_IBAN, text, "IBAN", _iban_ok)
    if "TELEFON" in categories:
        spans += _spans(_PHONE, text, "TELEFON", _phone_ok)
    if "KENNUNG" in categories:
        spans += _spans(_SVNR, text, "KENNUNG")
        spans += _spans(_TAX_ID, text, "KENNUNG")
        spans += _spans(_PERSONNEL, text, "KENNUNG")
    if "ADRESSE" in categories:
        spans += _spans(_STREET, text, "ADRESSE")
    if "DATUM" in categories:
        spans += _spans(_BIRTH, text, "DATUM")
    # Überlappungen der Muster untereinander auflösen (z. B. IBAN-Ziffern als Telefon)
    return merge_spans(spans)
```

- [ ] **Step 9: Tests laufen lassen**

Run: `python -m pytest tests -v`
Expected: alle Tests grün. Scheitert ein Muster-Test, das Muster anpassen, nicht den Test (die Testfälle bilden die Spec-Kategorien ab).

- [ ] **Step 10: Commit**

```bash
git add services/privacy-service
git commit -m "feat(privacy): Grundgerüst, Spans und Muster-Erkennung

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Platzhalter vergeben und Text ersetzen

**Files:**
- Create: `services/privacy-service/src/pseudonymize.py`
- Test: `services/privacy-service/tests/test_pseudonymize.py`

**Interfaces:**
- Consumes: `Span`, `merge_spans` (Task 2)
- Produces:
  - `@dataclass class PseudoResult: text: str; mapping: dict[str, str]; findings: list[dict]` (`findings`-Einträge: `{"placeholder": str, "category": str}`)
  - `pseudonymize(text: str, spans: list[Span], is_allowed: Callable[[str, str], bool]) -> PseudoResult` – `spans` müssen bereits mit `merge_spans` bereinigt sein; `is_allowed(term, category)` → `True` heißt „nicht ersetzen“.

- [ ] **Step 1: Failing tests**

`tests/test_pseudonymize.py`:

```python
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
    assert r.text == "Dr. [PERSON_1] berichtet. Frau [PERSON_1] bittet [PERSON_2], [PERSON_2] kommt."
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
```

- [ ] **Step 2: Test laufen lassen**

Run: `python -m pytest tests/test_pseudonymize.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.pseudonymize'`

- [ ] **Step 3: Implementierung**

`src/pseudonymize.py`:

```python
"""Platzhalter vergeben und Text ersetzen.

- Gleicher Wortlaut (ohne Groß-/Kleinschreibung) → gleicher Platzhalter.
- Einzelner Name, der Teil eines vollständigen Namens derselben Nachricht ist
  („Haack“ / „Simone Haack“, „Finn“ / „Finn Albrecht“) → Platzhalter der Person.
- Nicht erkannte Wiederholungen ersetzter Begriffe werden ebenfalls ersetzt.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .spans import Span, merge_spans


@dataclass
class PseudoResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


def pseudonymize(
    text: str, spans: list[Span], is_allowed: Callable[[str, str], bool]
) -> PseudoResult:
    keep = [s for s in spans if not is_allowed(text[s.start:s.end], s.category)]

    keys: dict[tuple[str, str], str] = {}  # (Kategorie, Normalform) → Platzhalter
    originals: dict[tuple[str, str], str] = {}
    counters: dict[str, int] = {}
    result = PseudoResult(text=text)

    def new_placeholder(category: str, original: str) -> str:
        counters[category] = counters.get(category, 0) + 1
        ph = f"[{category}_{counters[category]}]"
        result.mapping[ph] = original
        result.findings.append({"placeholder": ph, "category": category})
        return ph

    def is_single_person(s: Span) -> bool:
        return s.category == "PERSON" and len(text[s.start:s.end].split()) == 1

    # 1. Durchlauf: alles außer einzelnen Personennamen (in Textreihenfolge)
    for s in keep:
        if is_single_person(s):
            continue
        term = text[s.start:s.end]
        key = (s.category, _norm(term))
        if key not in keys:
            keys[key] = new_placeholder(s.category, term)
            originals[key] = term

    # 2. Durchlauf: einzelne Personennamen → vollständigem Namen zuordnen, falls möglich
    full_names = [(k[1].split(), ph) for k, ph in keys.items() if k[0] == "PERSON"]
    for s in keep:
        if not is_single_person(s):
            continue
        term = text[s.start:s.end]
        key = ("PERSON", _norm(term))
        if key in keys:
            continue
        match = next((ph for tokens, ph in full_names if key[1] in tokens), None)
        keys[key] = match or new_placeholder("PERSON", term)
        originals[key] = term

    # Wiederholungen aller ersetzten Begriffe finden
    repeats: list[Span] = []
    for (category, _), term in originals.items():
        rx = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)
        repeats += [Span(m.start(), m.end(), category, "repeat") for m in rx.finditer(text)]

    final = merge_spans(keep + repeats)
    out = text
    for s in reversed(final):
        ph = keys.get((s.category, _norm(text[s.start:s.end])))
        if ph is None:  # z. B. erlaubter Begriff, der in keep nicht vorkam
            continue
        out = out[:s.start] + ph + out[s.end:]
    result.text = out
    return result
```

- [ ] **Step 4: Tests laufen lassen**

Run: `python -m pytest tests -v`
Expected: alle Tests grün.

- [ ] **Step 5: Commit**

```bash
git add services/privacy-service/src/pseudonymize.py services/privacy-service/tests/test_pseudonymize.py
git commit -m "feat(privacy): Platzhalter vergeben, Wiederholungen ersetzen

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: GLiNER-Erkennung (Stufe 2)

**Files:**
- Create: `services/privacy-service/src/detector.py`
- Test: `services/privacy-service/tests/test_detector.py`

**Interfaces:**
- Consumes: `Span` (Task 2)
- Produces:
  - `LABELS: dict[str, str]` (GLiNER-Label → Kategorie)
  - `split_chunks(text: str, size: int = 1200) -> list[tuple[int, str]]` – lückenlos, jeder Abschnitt ≤ `size`, Schnitt bevorzugt an Satzende/Zeilenumbruch, sonst an Leerzeichen
  - `class GlinerDetector(model_name: str, threshold: float = 0.4, chunk_chars: int = 1200, model=None)` mit `load() -> None` und `detect(text: str, categories: set[str]) -> list[Span]` (synchron; im Service per `asyncio.to_thread`)

- [ ] **Step 1: Failing tests**

`tests/test_detector.py`:

```python
from src.detector import LABELS, GlinerDetector, split_chunks
from src.spans import Span


def test_split_is_lossless_and_bounded():
    text = ("Satz eins ist hier. " * 200) + "Ende ohne Punkt"
    parts = split_chunks(text, 100)
    assert "".join(p for _, p in parts) == text
    assert all(len(p) <= 100 for _, p in parts)
    assert all(text[off:off + len(p)] == p for off, p in parts)


def test_split_prefers_sentence_end():
    text = "Erster Satz. Zweiter Satz ist etwas länger."
    parts = split_chunks(text, 20)
    assert parts[0][1] == "Erster Satz. "


def test_split_long_word_hard_cut():
    text = "x" * 250
    parts = split_chunks(text, 100)
    assert [len(p) for _, p in parts] == [100, 100, 50]


class FakeModel:
    def __init__(self):
        self.calls = []

    def inference(self, texts, labels, threshold, batch_size):
        self.calls.append((texts, labels, threshold))
        out = []
        for t in texts:
            ents = []
            if "Jana" in t:
                i = t.index("Jana")
                ents.append({"start": i, "end": i + 4, "label": "person", "text": "Jana"})
            out.append(ents)
        return out


def test_detect_maps_offsets_and_labels():
    model = FakeModel()
    det = GlinerDetector("x", threshold=0.4, chunk_chars=20, model=model)
    text = "Erster Satz hier. Dann kommt Jana."
    spans = det.detect(text, {"PERSON"})
    assert spans == [Span(text.index("Jana"), text.index("Jana") + 4, "PERSON", "ner")]
    texts, labels, thr = model.calls[0]
    assert labels == ["person"] and thr == 0.4


def test_detect_respects_categories_and_empty_text():
    det = GlinerDetector("x", model=FakeModel())
    assert det.detect("Jana", set()) == []
    assert det.detect("   ", {"PERSON"}) == []


def test_labels_cover_spec_categories():
    assert set(LABELS.values()) == {
        "PERSON", "ADRESSE", "GESUNDHEIT", "SENSIBEL", "DATUM", "KENNUNG"
    }
```

- [ ] **Step 2: Test laufen lassen**

Run: `python -m pytest tests/test_detector.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.detector'`

- [ ] **Step 3: Implementierung**

`src/detector.py`:

```python
"""Stufe 2: GLiNER (urchade/gliner_multi_pii-v1) auf der GPU.

torch/gliner werden erst in load() importiert, damit Tests ohne GPU laufen.
"""

from .spans import Span

LABELS: dict[str, str] = {
    "person": "PERSON",
    "street address": "ADRESSE",
    "postal code and city": "ADRESSE",
    "medical condition": "GESUNDHEIT",
    "disability": "GESUNDHEIT",
    "pregnancy": "GESUNDHEIT",
    "religion": "SENSIBEL",
    "trade union membership": "SENSIBEL",
    "date of birth": "DATUM",
    "personnel number": "KENNUNG",
    "social security number": "KENNUNG",
    "tax identification number": "KENNUNG",
}


def split_chunks(text: str, size: int = 1200) -> list[tuple[int, str]]:
    parts: list[tuple[int, str]] = []
    start, n = 0, len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            cut = max(text.rfind(sep, start, end) for sep in (". ", "! ", "? ", "\n"))
            if cut > start:
                end = cut + 1 if text[cut] == "\n" else cut + 2
            else:
                space = text.rfind(" ", start, end)
                if space > start:
                    end = space + 1
        parts.append((start, text[start:end]))
        start = end
    return parts


class GlinerDetector:
    def __init__(self, model_name: str, threshold: float = 0.4, chunk_chars: int = 1200,
                 model=None):
        self.model_name = model_name
        self.threshold = threshold
        self.chunk_chars = chunk_chars
        self._model = model
        self.device = "fake" if model is not None else None

    def load(self) -> None:
        import torch
        from gliner import GLiNER

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self._model = GLiNER.from_pretrained(self.model_name).to(self.device)
        # Aufwärmen, damit die erste echte Anfrage nicht die Initialisierung bezahlt
        self._predict(["Aufwärmen mit Max Mustermann."], ["person"])

    def _predict(self, texts: list[str], labels: list[str]) -> list[list[dict]]:
        if hasattr(self._model, "inference"):
            return self._model.inference(texts, labels, threshold=self.threshold, batch_size=16)
        return self._model.batch_predict_entities(texts, labels, threshold=self.threshold)

    def detect(self, text: str, categories: set[str]) -> list[Span]:
        labels = [label for label, cat in LABELS.items() if cat in categories]
        if not labels or not text.strip():
            return []
        parts = split_chunks(text, self.chunk_chars)
        results = self._predict([p for _, p in parts], labels)
        spans = []
        for (offset, _), entities in zip(parts, results, strict=True):
            for e in entities:
                spans.append(
                    Span(offset + e["start"], offset + e["end"], LABELS[e["label"]], "ner")
                )
        return spans
```

- [ ] **Step 4: Tests laufen lassen**

Run: `python -m pytest tests -v`
Expected: alle Tests grün. Hinweis: `split_chunks` schneidet in `test_split_prefers_sentence_end` nach „Erster Satz. “ (Punkt + Leerzeichen gehören zum ersten Abschnitt).

- [ ] **Step 5: Commit**

```bash
git add services/privacy-service/src/detector.py services/privacy-service/tests/test_detector.py
git commit -m "feat(privacy): GLiNER-Erkennung mit Abschnittsbildung

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Datenbankzugriff, HMAC und Einstufung öffentlich/privat

**Files:**
- Create: `services/privacy-service/src/store.py`, `services/privacy-service/src/classifier.py`
- Test: `services/privacy-service/tests/test_store.py`, `services/privacy-service/tests/test_classifier.py`

**Interfaces:**
- Produces (`store.py`):
  - `@dataclass(frozen=True) class PrivacySettings: enabled: bool; categories: frozenset[str]; max_chars: int`
  - `parse_settings(values: dict[str, str]) -> PrivacySettings` (fehlende/kaputte Werte → sichere Standards: enabled=True, alle Kategorien, 200000)
  - `name_hmac(key: bytes, term: str) -> str` (HMAC-SHA256 über die Normalform, hex)
  - `class Store(pool, hmac_key: bytes)` mit `async load_settings() -> PrivacySettings`, `async load_allowlist() -> tuple[set[str], set[str]]` (aktive Normalformen, widerrufene Normalformen), `async is_known_private(term: str) -> bool`, `async remember_private(term: str) -> None`, `async remember_public(term: str) -> None`, `async record_stats(categories: dict[str, int], had_findings: bool) -> None`, `async housekeeping() -> None`, `async check_model(model_name: str) -> None`
- Produces (`classifier.py`):
  - `async classify_persons(candidates: dict[str, str], store, ask_llm) -> set[str]` – `candidates`: Normalform → Kontextausschnitt; Rückgabe: Normalformen, die öffentlich sind
  - `make_ollama_ask(base_url: str, model: str, timeout: float = 5.0) -> Callable[[list[tuple[str, str]]], Awaitable[dict[str, bool]]]`

- [ ] **Step 1: Failing tests für store-Hilfsfunktionen**

`tests/test_store.py`:

```python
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
```

- [ ] **Step 2: Test laufen lassen**

Run: `python -m pytest tests/test_store.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.store'`

- [ ] **Step 3: Implementierung**

`src/store.py`:

```python
"""Postgres-Zugriff des privacy-service (globale Tabellen, siehe 09_privacy.sql).

COMPLIANCE: Private Namen nur als HMAC; keine Texte, keine Mappings.
"""

import hashlib
import hmac
from dataclasses import dataclass

from .spans import CATEGORIES

_DEFAULT_MAX = 200_000


@dataclass(frozen=True)
class PrivacySettings:
    enabled: bool
    categories: frozenset[str]
    max_chars: int


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


def parse_settings(values: dict[str, str]) -> PrivacySettings:
    enabled = values.get("privacy_enabled", "true").strip().lower() != "false"
    cats = frozenset(
        c.strip().upper() for c in values.get("privacy_categories", "").split(",")
        if c.strip().upper() in CATEGORIES
    ) or frozenset(CATEGORIES)
    try:
        max_chars = int(values.get("privacy_max_chars", _DEFAULT_MAX))
    except ValueError:
        max_chars = _DEFAULT_MAX
    return PrivacySettings(enabled=enabled, categories=cats, max_chars=max_chars)


def name_hmac(key: bytes, term: str) -> str:
    return hmac.new(key, _norm(term).encode(), hashlib.sha256).hexdigest()


class Store:
    def __init__(self, pool, hmac_key: bytes):
        self._pool = pool
        self._key = hmac_key

    async def load_settings(self) -> PrivacySettings:
        rows = await self._pool.fetch(
            "SELECT key, value FROM system_settings WHERE key LIKE 'privacy_%'"
        )
        return parse_settings({r["key"]: r["value"] for r in rows})

    async def load_allowlist(self) -> tuple[set[str], set[str]]:
        rows = await self._pool.fetch("SELECT term_norm, status FROM privacy_allowlist")
        active = {r["term_norm"] for r in rows if r["status"] == "aktiv"}
        revoked = {r["term_norm"] for r in rows if r["status"] == "widerrufen"}
        return active, revoked

    async def is_known_private(self, term: str) -> bool:
        row = await self._pool.fetchrow(
            "UPDATE privacy_private_hashes SET last_seen = now() WHERE hmac = $1 RETURNING 1",
            name_hmac(self._key, term),
        )
        return row is not None

    async def remember_private(self, term: str) -> None:
        await self._pool.execute(
            "INSERT INTO privacy_private_hashes (hmac) VALUES ($1) "
            "ON CONFLICT (hmac) DO UPDATE SET last_seen = now()",
            name_hmac(self._key, term),
        )

    async def remember_public(self, term: str) -> None:
        # ON CONFLICT DO NOTHING: ein widerrufener Eintrag bleibt widerrufen
        await self._pool.execute(
            "INSERT INTO privacy_allowlist (term, term_norm, category, source, created_by) "
            "VALUES ($1, $2, 'PERSON', 'learned', 'privacy-service') "
            "ON CONFLICT (term_norm) DO NOTHING",
            " ".join(term.split()), _norm(term),
        )

    async def record_stats(self, categories: dict[str, int], had_findings: bool) -> None:
        counts = dict(categories)
        counts["_requests"] = 1
        if had_findings:
            counts["_with_findings"] = 1
        async with self._pool.acquire() as conn:
            for cat, n in counts.items():
                await conn.execute(
                    "INSERT INTO privacy_stats (month, category, value) "
                    "VALUES (date_trunc('month', now())::date, $1, $2) "
                    "ON CONFLICT (month, category) DO UPDATE "
                    "SET value = privacy_stats.value + $2",
                    cat, n,
                )

    async def housekeeping(self) -> None:
        await self._pool.execute(
            "DELETE FROM privacy_private_hashes WHERE last_seen < now() - interval '90 days'"
        )

    async def check_model(self, model_name: str) -> None:
        """Neues Erkennungsmodell → gelerntes Gedächtnis leeren (Spec Abschnitt 6)."""
        row = await self._pool.fetchrow(
            "SELECT value FROM system_settings WHERE key = 'privacy_model'"
        )
        if row is not None and row["value"] == model_name:
            return
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("DELETE FROM privacy_allowlist WHERE source = 'learned'")
                await conn.execute("DELETE FROM privacy_private_hashes")
                await conn.execute(
                    "INSERT INTO system_settings (key, value, updated_at, updated_by) "
                    "VALUES ('privacy_model', $1, now(), 'privacy-service') "
                    "ON CONFLICT (key) DO UPDATE SET value = $1, updated_at = now()",
                    model_name,
                )
```

- [ ] **Step 4: Tests laufen lassen**

Run: `python -m pytest tests/test_store.py -v`
Expected: 3 passed (die SQL-Methoden werden in Task 7 auf dem GX10 gegen die echte DB geprüft)

- [ ] **Step 5: Failing tests für die Einstufung**

`tests/test_classifier.py`:

```python
import json

import httpx
import respx

from src.classifier import classify_persons, make_ollama_ask


class FakeStore:
    def __init__(self, private=()):
        self.private = set(private)
        self.public_saved, self.private_saved = [], []

    async def is_known_private(self, term):
        return term in self.private

    async def remember_private(self, term):
        self.private_saved.append(term)

    async def remember_public(self, term):
        self.public_saved.append(term)


async def test_known_private_skips_llm():
    asked = []

    async def ask(items):
        asked.append(items)
        return {}

    store = FakeStore(private={"jana wiesenthal"})
    assert await classify_persons({"jana wiesenthal": "ctx"}, store, ask) == set()
    assert asked == []


async def test_llm_result_is_remembered():
    async def ask(items):
        return {"brahms": True, "kevin strauß": False}

    store = FakeStore()
    public = await classify_persons({"brahms": "c1", "kevin strauß": "c2"}, store, ask)
    assert public == {"brahms"}
    assert store.public_saved == ["brahms"]
    assert store.private_saved == ["kevin strauß"]


async def test_llm_error_means_private_and_nothing_stored():
    async def ask(items):
        raise httpx.ReadTimeout("zu langsam")

    store = FakeStore()
    assert await classify_persons({"goethe": "c"}, store, ask) == set()
    assert store.public_saved == [] and store.private_saved == []


async def test_missing_name_in_llm_answer_is_private():
    async def ask(items):
        return {}

    store = FakeStore()
    assert await classify_persons({"x y": "c"}, store, ask) == set()
    assert store.private_saved == ["x y"]


@respx.mock
async def test_ollama_ask_parses_json_and_sets_think_false():
    route = respx.post("http://ollama:11434/api/chat").mock(
        return_value=httpx.Response(200, json={"message": {"content": json.dumps(
            {"personen": [{"name": "Brahms", "oeffentlich": True}]})}})
    )
    ask = make_ollama_ask("http://ollama:11434", "qwen3:30b-a3b-instruct-2507-q4_K_M")
    assert await ask([("brahms", "Brahms' 4. Sinfonie")]) == {"brahms": True}
    sent = json.loads(route.calls[0].request.content)
    assert sent["think"] is False and sent["stream"] is False
    assert sent["options"]["temperature"] == 0
```

- [ ] **Step 6: Test laufen lassen**

Run: `python -m pytest tests/test_classifier.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.classifier'`

- [ ] **Step 7: Implementierung**

`src/classifier.py`:

```python
"""Einstufung gefundener Personen: öffentlich (historisch/allgemein bekannt) oder privat.

Reihenfolge: Gedächtnis „privat“ (HMAC) → lokales LLM → Ergebnis merken.
Fehler oder fehlende Antwort ⇒ privat (es wird ersetzt).
"""

import json
from collections.abc import Awaitable, Callable

import httpx

from drk_shared.logging import get_logger

logger = get_logger(__name__)

AskLlm = Callable[[list[tuple[str, str]]], Awaitable[dict[str, bool]]]

_SYSTEM = (
    "Du stufst Personennamen ein. 'oeffentlich' ist nur dann true, wenn es sich um eine "
    "historische oder allgemein bekannte Persönlichkeit handelt, die unabhängig von diesem "
    "Text weithin bekannt ist (z. B. Komponisten, Dichter, Figuren der Weltliteratur, "
    "Personen der Zeitgeschichte). Lebende Mitarbeitende, Ensemblemitglieder, "
    "Privatpersonen, reine Vornamen und unbekannte Namen: false. Im Zweifel false. "
    "Antworte nur mit dem JSON-Objekt."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "personen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "oeffentlich": {"type": "boolean"}},
                "required": ["name", "oeffentlich"],
            },
        }
    },
    "required": ["personen"],
}


def make_ollama_ask(base_url: str, model: str, timeout: float = 5.0) -> AskLlm:
    async def ask(items: list[tuple[str, str]]) -> dict[str, bool]:
        payload = {
            "model": model,
            "stream": False,
            "format": _SCHEMA,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": json.dumps(
                    [{"name": n, "kontext": c} for n, c in items], ensure_ascii=False)},
            ],
        }
        if "qwen3" in model.lower():
            payload["think"] = False
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{base_url}/api/chat", json=payload)
            resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        return {
            " ".join(e["name"].split()).lower(): bool(e["oeffentlich"])
            for e in data.get("personen", [])
        }

    return ask


async def classify_persons(candidates: dict[str, str], store, ask_llm: AskLlm) -> set[str]:
    unknown: dict[str, str] = {}
    for term, ctx in candidates.items():
        if not await store.is_known_private(term):
            unknown[term] = ctx
    if not unknown:
        return set()
    try:
        verdicts = await ask_llm(list(unknown.items()))
    except Exception as e:  # Timeout, HTTP-, JSON-Fehler → alles privat, nichts merken
        logger.warning("privacy.classify_failed", error=type(e).__name__, names=len(unknown))
        return set()
    public: set[str] = set()
    for term in unknown:
        if verdicts.get(term, False):
            public.add(term)
            await store.remember_public(term)
        else:
            await store.remember_private(term)
    return public
```

- [ ] **Step 8: Tests laufen lassen**

Run: `python -m pytest tests -v`
Expected: alle Tests grün.

- [ ] **Step 9: Commit**

```bash
git add services/privacy-service/src/store.py services/privacy-service/src/classifier.py services/privacy-service/tests/test_store.py services/privacy-service/tests/test_classifier.py
git commit -m "feat(privacy): Einstellungen, HMAC-Gedächtnis und Einstufung öffentlicher Personen

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Meldungsspeicher, Ablauf und HTTP-Endpunkte

**Files:**
- Create: `services/privacy-service/src/config.py`, `src/reports.py`, `src/service.py`, `src/main.py`
- Test: `services/privacy-service/tests/test_reports.py`, `tests/test_service.py`, `tests/test_main.py`

**Interfaces:**
- Consumes: `find_patterns`, `merge_spans`, `pseudonymize`, `GlinerDetector.detect`, `Store`, `classify_persons` (Tasks 2–5)
- Produces:
  - `class ReportStore(ttl: float = 900, clock=time.monotonic)` mit `put(user_id: str, items: list[dict]) -> str` und `get(token: str, user_id: str) -> list[dict] | None`
  - `class Disabled(Exception)`, `class TooLarge(Exception)` (Attribut `max_chars`)
  - `@dataclass class Deps: store; detector; ask_llm; reports: ReportStore`
  - `async process(text: str, user_id: str, deps: Deps) -> dict` (Antwort-JSON von `POST /pseudonymize`)
  - FastAPI `app` mit `POST /pseudonymize`, `GET /report/{token}`, `GET /health` exakt nach „Gemeinsame Schnittstellen“; `app.state.deps`, `app.state.ready`

- [ ] **Step 1: Failing test Meldungsspeicher**

`tests/test_reports.py`:

```python
from src.reports import ReportStore


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_put_get_same_user_only():
    rs = ReportStore(ttl=900, clock=Clock())
    token = rs.put("u1", [{"term": "Brahms", "category": "PERSON"}])
    assert len(token) >= 20
    assert rs.get(token, "u1") == [{"term": "Brahms", "category": "PERSON"}]
    assert rs.get(token, "u2") is None
    assert rs.get("unbekannt", "u1") is None


def test_expiry():
    clock = Clock()
    rs = ReportStore(ttl=900, clock=clock)
    token = rs.put("u1", [{"term": "X", "category": "PERSON"}])
    clock.t = 901
    assert rs.get(token, "u1") is None
    assert rs._entries == {}  # abgelaufene Einträge werden entfernt
```

- [ ] **Step 2: Test laufen lassen**

Run: `python -m pytest tests/test_reports.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.reports'`

- [ ] **Step 3: Implementierung**

`src/reports.py`:

```python
"""Funde der letzten Anfrage je Nutzer für „Fehltreffer melden“.

Nur im Arbeitsspeicher, standardmäßig 15 Minuten. Nie auf Platte, nie im Log.
"""

import secrets
import time


class ReportStore:
    def __init__(self, ttl: float = 900, clock=time.monotonic):
        self._ttl = ttl
        self._clock = clock
        self._entries: dict[str, tuple[float, str, list[dict]]] = {}

    def _purge(self) -> None:
        now = self._clock()
        for token in [t for t, (exp, _, _) in self._entries.items() if exp <= now]:
            del self._entries[token]

    def put(self, user_id: str, items: list[dict]) -> str:
        self._purge()
        token = secrets.token_urlsafe(16)
        self._entries[token] = (self._clock() + self._ttl, user_id, items)
        return token

    def get(self, token: str, user_id: str) -> list[dict] | None:
        self._purge()
        entry = self._entries.get(token)
        if entry is None or entry[1] != user_id:
            return None
        return entry[2]
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest tests/test_reports.py -v`
Expected: 2 passed

- [ ] **Step 5: Failing tests für den Ablauf**

`tests/test_service.py`:

```python
import pytest

from src.reports import ReportStore
from src.service import Deps, Disabled, TooLarge, process
from src.spans import CATEGORIES, Span
from src.store import PrivacySettings


class FakeStore:
    def __init__(self, enabled=True, max_chars=1000, active=(), revoked=()):
        self.settings = PrivacySettings(enabled, frozenset(CATEGORIES), max_chars)
        self.active, self.revoked = set(active), set(revoked)
        self.stats = []
        self.private = set()

    async def load_settings(self):
        return self.settings

    async def load_allowlist(self):
        return self.active, self.revoked

    async def is_known_private(self, term):
        return term in self.private

    async def remember_private(self, term):
        self.private.add(term)

    async def remember_public(self, term):
        self.active.add(term)

    async def record_stats(self, categories, had_findings):
        self.stats.append((categories, had_findings))

    async def housekeeping(self):
        pass


class FakeDetector:
    """Findet jede Zeichenkette aus `names` als PERSON."""

    def __init__(self, names):
        self.names = names

    def detect(self, text, categories):
        out = []
        for n in self.names:
            i = text.find(n)
            while i >= 0:
                out.append(Span(i, i + len(n), "PERSON", "ner"))
                i = text.find(n, i + 1)
        return out


def deps(store, names, verdicts=None):
    async def ask(items):
        return verdicts or {}

    return Deps(store=store, detector=FakeDetector(names), ask_llm=ask,
                reports=ReportStore())


async def test_full_flow_with_email_person_and_report():
    store = FakeStore()
    d = deps(store, ["Jana Wiesenthal"])
    r = await process("Jana Wiesenthal, jana@tog.de, ist krank.", "u1", d)
    assert r["text"] == "[PERSON_1], [EMAIL_1], ist krank."
    assert r["mapping"]["[PERSON_1]"] == "Jana Wiesenthal"
    assert r["report_token"]
    assert d.reports.get(r["report_token"], "u1") == [
        {"term": "Jana Wiesenthal", "category": "PERSON"},
        {"term": "jana@tog.de", "category": "EMAIL"},
    ]
    assert store.stats == [({"PERSON": 1, "EMAIL": 1}, True)]


async def test_public_person_from_llm_is_kept():
    store = FakeStore()
    r = await process("Brahms' Sinfonie", "u1", deps(store, ["Brahms"], {"brahms": True}))
    assert r["text"] == "Brahms' Sinfonie"
    assert r["findings"] == [] and r["report_token"] is None


async def test_revoked_person_is_replaced_without_llm():
    store = FakeStore(revoked={"brahms"})
    r = await process("Brahms", "u1", deps(store, ["Brahms"], {"brahms": True}))
    assert r["text"] == "[PERSON_1]"


async def test_allowlist_applies_to_any_category():
    store = FakeStore(active={"info@tog.de"})
    r = await process("Schreib an info@tog.de", "u1", deps(store, []))
    assert r["text"] == "Schreib an info@tog.de"


async def test_disabled_and_too_large():
    with pytest.raises(Disabled):
        await process("x", "u1", deps(FakeStore(enabled=False), []))
    with pytest.raises(TooLarge) as e:
        await process("x" * 1001, "u1", deps(FakeStore(max_chars=1000), []))
    assert e.value.max_chars == 1000
```

- [ ] **Step 6: Test laufen lassen**

Run: `python -m pytest tests/test_service.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.service'`

- [ ] **Step 7: Implementierung**

`src/service.py`:

```python
"""Ablauf einer Anfrage: Einstellungen → Muster + GLiNER → Einstufung → Ersetzen."""

import asyncio
import time
from dataclasses import dataclass

from drk_shared.logging import get_logger

from .classifier import classify_persons
from .patterns import find_patterns
from .pseudonymize import pseudonymize
from .reports import ReportStore
from .spans import merge_spans

logger = get_logger(__name__)
_CONTEXT = 100
_last_housekeeping = 0.0


class Disabled(Exception):
    pass


class TooLarge(Exception):
    def __init__(self, max_chars: int):
        super().__init__(max_chars)
        self.max_chars = max_chars


@dataclass
class Deps:
    store: object
    detector: object
    ask_llm: object
    reports: ReportStore


def _norm(term: str) -> str:
    return " ".join(term.split()).lower()


async def process(text: str, user_id: str, deps: Deps) -> dict:
    global _last_housekeeping
    cfg = await deps.store.load_settings()
    if not cfg.enabled:
        raise Disabled()
    if len(text) > cfg.max_chars:
        raise TooLarge(cfg.max_chars)

    t0 = time.perf_counter()
    spans = find_patterns(text, set(cfg.categories))
    spans += await asyncio.to_thread(deps.detector.detect, text, set(cfg.categories))
    spans = merge_spans(spans)

    active, revoked = await deps.store.load_allowlist()
    candidates: dict[str, str] = {}
    for s in spans:
        if s.category != "PERSON":
            continue
        term = _norm(text[s.start:s.end])
        if term in active or term in revoked or term in candidates:
            continue
        candidates[term] = text[max(0, s.start - _CONTEXT): s.end + _CONTEXT]
    public = await classify_persons(candidates, deps.store, deps.ask_llm)

    def is_allowed(term: str, category: str) -> bool:
        n = _norm(term)
        return n in active or (category == "PERSON" and n in public)

    result = pseudonymize(text, spans, is_allowed)

    counts: dict[str, int] = {}
    for f in result.findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    token = None
    if result.findings:
        items = [{"term": result.mapping[f["placeholder"]], "category": f["category"]}
                 for f in result.findings]
        token = deps.reports.put(user_id, items)
    await deps.store.record_stats(counts, bool(result.findings))

    if time.monotonic() - _last_housekeeping > 3600:
        _last_housekeeping = time.monotonic()
        await deps.store.housekeeping()

    # COMPLIANCE: nur Anzahlen und Dauer loggen
    logger.info("privacy.pseudonymize", chars=len(text), findings=len(result.findings),
                ms=round((time.perf_counter() - t0) * 1000))
    return {"text": result.text, "mapping": result.mapping, "findings": result.findings,
            "report_token": token}
```

- [ ] **Step 8: Test laufen lassen**

Run: `python -m pytest tests/test_service.py -v`
Expected: 5 passed

- [ ] **Step 9: Failing tests für die Endpunkte**

`tests/test_main.py`:

```python
import httpx
import pytest

from src.main import app
from src.reports import ReportStore
from src.service import Deps
from tests.test_service import FakeDetector, FakeStore


@pytest.fixture
def client():
    async def ask(items):
        return {}

    app.state.deps = Deps(store=FakeStore(max_chars=50), detector=FakeDetector(["Anna Berg"]),
                          ask_llm=ask, reports=ReportStore())
    app.state.ready = True
    # ASGITransport startet die lifespan NICHT → keine DB, kein GLiNER
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_pseudonymize_and_report(client):
    r = await client.post("/pseudonymize", json={"text": "Anna Berg fehlt", "user_id": "u1",
                                                  "tenant_id": "kv-tog"})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "[PERSON_1] fehlt"
    rep = await client.get(f"/report/{body['report_token']}", params={"user_id": "u1"})
    assert rep.json() == {"items": [{"term": "Anna Berg", "category": "PERSON"}]}
    other = await client.get(f"/report/{body['report_token']}", params={"user_id": "u2"})
    assert other.status_code == 404


async def test_too_large_and_disabled(client):
    r = await client.post("/pseudonymize", json={"text": "x" * 51, "user_id": "u1",
                                                  "tenant_id": "t"})
    assert r.status_code == 413
    assert r.json() == {"detail": "too_large", "max_chars": 50}
    app.state.deps.store.settings = app.state.deps.store.settings.__class__(
        False, app.state.deps.store.settings.categories, 50)
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "u1", "tenant_id": "t"})
    assert r.status_code == 503 and r.json() == {"detail": "disabled"}


async def test_not_ready(client):
    app.state.ready = False
    assert (await client.get("/health")).status_code == 503
    r = await client.post("/pseudonymize", json={"text": "x", "user_id": "u", "tenant_id": "t"})
    assert r.status_code == 503 and r.json() == {"detail": "not_ready"}
    app.state.ready = True
    assert (await client.get("/health")).json() == {"status": "ok"}
```

- [ ] **Step 10: Test laufen lassen**

Run: `python -m pytest tests/test_main.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'src.main'`

- [ ] **Step 11: Implementierung**

`src/config.py`:

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    log_level: str = "INFO"
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "drk_platform"
    postgres_user: str = "drk_app"
    postgres_password: str = ""
    ollama_base_url: str = "http://ollama:11434"
    ollama_default_model: str = "qwen3:30b-a3b-instruct-2507-q4_K_M"
    privacy_hmac_key: str = ""
    gliner_model: str = "urchade/gliner_multi_pii-v1"
    gliner_threshold: float = 0.4
    chunk_chars: int = 1200
    classify_timeout: float = 5.0
    report_ttl: float = 900
```

`src/main.py`:

```python
"""privacy-service: Erkennung und Pseudonymisierung personenbezogener Daten.

Nur im internen Docker-Netz erreichbar. COMPLIANCE: keine Texte, keine Mappings
im Log oder auf Platte.
"""

import asyncio
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from drk_shared.logging import configure_logging, get_logger

from . import service
from .classifier import make_ollama_ask
from .config import Settings
from .detector import GlinerDetector
from .reports import ReportStore
from .store import Store

settings = Settings()
configure_logging(level=settings.log_level, service_name="privacy-service")
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if len(settings.privacy_hmac_key) < 32:
        raise RuntimeError("PRIVACY_HMAC_KEY fehlt oder ist zu kurz (mind. 32 Zeichen).")
    app.state.ready = False
    pool = await asyncpg.create_pool(
        host=settings.postgres_host, port=settings.postgres_port,
        database=settings.postgres_db, user=settings.postgres_user,
        password=settings.postgres_password, min_size=1, max_size=5,
    )
    store = Store(pool, settings.privacy_hmac_key.encode())
    detector = GlinerDetector(settings.gliner_model, settings.gliner_threshold,
                              settings.chunk_chars)
    app.state.deps = service.Deps(
        store=store, detector=detector,
        ask_llm=make_ollama_ask(settings.ollama_base_url, settings.ollama_default_model,
                                settings.classify_timeout),
        reports=ReportStore(ttl=settings.report_ttl),
    )
    await asyncio.to_thread(detector.load)
    await store.check_model(settings.gliner_model)
    app.state.ready = True
    logger.info("privacy-service.ready", device=detector.device, model=settings.gliner_model)
    yield
    await pool.close()


app = FastAPI(title="KI-Plattform — Privacy Service", version="0.1.0", lifespan=lifespan)
app.state.ready = False


class PseudoRequest(BaseModel):
    text: str
    user_id: str = ""
    tenant_id: str = ""


@app.get("/health")
async def health():
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"status": "loading"})
    return {"status": "ok"}


@app.post("/pseudonymize")
async def pseudonymize_endpoint(body: PseudoRequest):
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"detail": "not_ready"})
    try:
        return await service.process(body.text, body.user_id, app.state.deps)
    except service.Disabled:
        return JSONResponse(status_code=503, content={"detail": "disabled"})
    except service.TooLarge as e:
        return JSONResponse(status_code=413,
                            content={"detail": "too_large", "max_chars": e.max_chars})


@app.get("/report/{token}")
async def report(token: str, user_id: str):
    items = app.state.deps.reports.get(token, user_id)
    if items is None:
        raise HTTPException(status_code=404, detail="Meldung abgelaufen oder unbekannt.")
    return {"items": items}
```

- [ ] **Step 12: Tests laufen lassen**

Run: `python -m pytest tests -v`
Expected: alle Tests grün. `ruff check src tests` ohne Befund.

- [ ] **Step 13: Commit**

```bash
git add services/privacy-service
git commit -m "feat(privacy): Ablauf, Meldungsspeicher und HTTP-Endpunkte

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Image, Evaluation und DB-Test auf dem GX10

**Files:**
- Create: `services/privacy-service/Dockerfile`, `services/privacy-service/eval/__init__.py`, `services/privacy-service/eval/testset.py`, `services/privacy-service/eval/run_eval.py`

**Interfaces:**
- Consumes: `GlinerDetector`, `find_patterns`, `merge_spans`, FastAPI `app` (Tasks 2–6)
- Produces: Image `privacy-service` (Port 8010, Modell im Image, offline lauffähig); Kommando `python -m eval.run_eval` mit Exit-Code 0 nur bei erfüllten Abnahmekriterien.

- [ ] **Step 1: Dockerfile**

`services/privacy-service/Dockerfile`:

```dockerfile
# Build-Kontext: Repo-Root (drk-shared muss mit ins Image). Nur auf dem GX10
# (aarch64, CUDA 13) bauen — torch kommt aus dem CUDA-13-Index.
FROM python:3.12-slim
WORKDIR /app
ENV HF_HOME=/app/hf PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
RUN pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
COPY packages/shared /packages/shared
RUN pip install /packages/shared
COPY services/privacy-service/pyproject.toml .
COPY services/privacy-service/src ./src
RUN pip install ".[ml]"
# Modell beim Build laden — zur Laufzeit kein Internetzugriff
RUN python -c "from gliner import GLiNER; GLiNER.from_pretrained('urchade/gliner_multi_pii-v1')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY services/privacy-service/eval ./eval
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8010"]
```

- [ ] **Step 2: Evaluationsdaten**

`eval/__init__.py`: leer. `eval/testset.py`: den Testsatz aus dem Vorab-Test übernehmen – Datei `testset.py` aus `~/spike-pii/` auf dem GX10 unverändert nach `services/privacy-service/eval/testset.py` kopieren (`scp kv-admin@192.168.168.12:spike-pii/testset.py services/privacy-service/eval/testset.py`). Sie definiert `CASES` (Liste von Dicts mit `name`, `text`, `soll` = Liste `(Begriff, Kategorie)`, `oeffentlich` = Liste von Begriffen). Danach den Satz auf ≥ 30 Texte erweitern: je Kategorie mindestens zwei weitere Fälle, darunter mindestens fünf ohne personenbezogene Daten (Spielplan, Technik, Kalkulation) und drei mit öffentlichen Personen. Alle Texte frei erfunden.

- [ ] **Step 3: Evaluationsskript**

`eval/run_eval.py`:

```python
"""Erkennungsqualität und Laufzeit auf dem GX10 messen (Abnahmekriterien Spec Abschnitt 9).

Aufruf im Image:  python -m eval.run_eval
Exit-Code 0 nur, wenn Erkennung ≥ 95 % und 60.000 Zeichen < 3 s.
"""

import sys
import time

from src.detector import GlinerDetector
from src.patterns import find_patterns
from src.spans import CATEGORIES, merge_spans

from .testset import CASES

ALL = set(CATEGORIES)


def overlap(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a in b or b in a


def main() -> int:
    det = GlinerDetector("urchade/gliner_multi_pii-v1", 0.4, 1200)
    det.load()
    hits = total = fp = 0
    missed, fps = [], []
    for case in CASES:
        text = case["text"]
        spans = merge_spans(find_patterns(text, ALL) + det.detect(text, ALL))
        found = [(text[s.start:s.end], s.category) for s in spans]
        for term, cat in case["soll"]:
            total += 1
            if any(overlap(f, term) for f, _ in found):
                hits += 1
            else:
                missed.append(f"{case['name']}: {term} ({cat})")
        for f, cat in found:
            if not any(overlap(f, t) for t, _ in case["soll"]) and not any(
                    overlap(f, p) for p in case["oeffentlich"]):
                fp += 1
                fps.append(f"{case['name']}: {f} -> {cat}")
    recall = hits / total
    base = " ".join(c["text"] for c in CASES)
    doc = (base + " ") * (60_000 // len(base) + 1)
    t = time.perf_counter()
    merge_spans(find_patterns(doc[:60_000], ALL) + det.detect(doc[:60_000], ALL))
    secs = time.perf_counter() - t
    print(f"Gerät: {det.device}")
    print(f"Erkennung: {hits}/{total} = {recall:.1%}")
    print(f"Fehltreffer: {fp}")
    for m in missed:
        print("  verpasst:", m)
    for f in fps:
        print("  fehltreffer:", f)
    print(f"60.000 Zeichen: {secs:.2f} s")
    ok = recall >= 0.95 and secs < 3.0
    print("ABNAHME:", "OK" if ok else "NICHT ERFÜLLT")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Auf dem GX10 bauen und evaluieren**

Branch auf dem Server aktualisieren, dann:

```bash
cd ~/drk-mv-ki-plattform
docker build -f services/privacy-service/Dockerfile -t drk-mv-ki-plattform-privacy-service .
docker run --rm --gpus all drk-mv-ki-plattform-privacy-service python -m eval.run_eval
```

Expected: `Gerät: cuda`, `Erkennung: ≥ 95 %`, `60.000 Zeichen: < 3 s`, `ABNAHME: OK`, Exit-Code 0. Erscheint eine Warnung, dass `batch_predict_entities` veraltet ist, nutzt `detector._predict` bereits `inference` – prüfen, dass keine solche Warnung kommt. Liegt die Erkennung unter 95 %: verpasste Fälle ansehen, Muster (Task 2) bzw. Labels (Task 4) ergänzen, erneut bauen; die Schwelle nicht unter 0,3 senken.

- [ ] **Step 5: Dienst gegen die echte DB starten (vor Task 13, ohne Compose-Eintrag)**

```bash
cd ~/drk-mv-ki-plattform
grep -q '^PRIVACY_HMAC_KEY=' .env || echo "PRIVACY_HMAC_KEY=$(openssl rand -hex 32)" >> .env
NET=$(docker network ls --format '{{.Name}}' | grep '^drk-mv-ki-plattform_default$')
docker run -d --rm --name privacy-test --gpus all --network "$NET" --env-file .env \
  -e POSTGRES_HOST=postgres -e OLLAMA_BASE_URL=http://ollama:11434 \
  drk-mv-ki-plattform-privacy-service
sleep 30
docker exec privacy-test python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8010/health').read())"
docker exec privacy-test python -c "
import json,urllib.request
req=urllib.request.Request('http://localhost:8010/pseudonymize',json.dumps({'text':'Jana Wiesenthal aus der Maske hat einen Bandscheibenvorfall. Brahms bleibt.','user_id':'test','tenant_id':'t'}).encode(),{'Content-Type':'application/json'})
r=json.load(urllib.request.urlopen(req));print(r['text']);print(r['findings'])"
docker compose exec -T postgres sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -Atc \"select category,value from privacy_stats; select term,source from privacy_allowlist; select count(*) from privacy_private_hashes; select value from system_settings where key='privacy_model'\""
docker logs privacy-test 2>&1 | grep -c "Wiesenthal"
docker stop privacy-test
```

Expected: Health `{"status":"ok"}`; Text `[PERSON_1] aus der Maske hat einen [GESUNDHEIT_1]. Brahms bleibt.` (Brahms vom LLM als öffentlich eingestuft und als `learned` in `privacy_allowlist`); Statistik-Zeilen für `PERSON`, `GESUNDHEIT`, `_requests`, `_with_findings`; ein Eintrag in `privacy_private_hashes`; `privacy_model = urchade/gliner_multi_pii-v1`; Log-Zählung `0`.

- [ ] **Step 6: Commit**

```bash
git add services/privacy-service/Dockerfile services/privacy-service/eval
git commit -m "feat(privacy): Image mit eingebettetem Modell und Evaluation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

---

### Task 8: Rückübersetzung im Stream (`StreamRestorer`)

**Files:**
- Modify: `services/llm-service/pyproject.toml` (Dev-Abhängigkeit `respx`, pytest-asyncio-Loop-Scope)
- Create: `services/llm-service/src/restore.py`
- Test: `services/llm-service/tests/test_restore.py`

**Interfaces:**
- Consumes: Platzhalter-Format `[KATEGORIE_n]` und die neun Kategorien aus „Global Constraints“; `mapping` im Format der `/pseudonymize`-Antwort (`{"[PERSON_1]": "Jana Wiesenthal"}`).
- Produces:
  - `CATEGORIES: tuple[str, ...]`, `MAX_HOLD = 32`
  - `class StreamRestorer(mapping: dict[str, str])`
    - `feed(chunk: str) -> str` – gibt den sicher ausgebbaren, bereits zurückübersetzten Teil zurück; hält höchstens 32 Zeichen zurück, solange sie der Anfang eines Platzhalters sein können.
    - `flush() -> str` – gibt den zurückgehaltenen Rest (zurückübersetzt) aus.

Erkannte Varianten (Groß-/Kleinschreibung egal): `[PERSON_1]`, `[Person_1]`, `[PERSON 1]`, `[ PERSON_1 ]`, `PERSON_1`. Nicht im Mapping enthaltene Platzhalter (z. B. `[PERSON_9]`) bleiben unverändert stehen.

> **Abweichung von der Vorgabe-Regex** `\[?\s*(…)[ _](\d+)\s*\]?`: Diese Regex würde Leerzeichen *vor* bzw. *nach* einem klammerlosen Platzhalter mitersetzen („Liebe PERSON_1 und“ → „LiebeJana Wiesenthalund“) und außerdem normalen Fließtext wie „Person 1“ ersetzen. Der Plan verwendet daher zwei Alternativen in **einer** kombinierten Regex: mit Klammern sind Leerzeichen innen und `[ _]` erlaubt, ohne Klammern nur `KATEGORIE_n` mit Unterstrich. Alle in der Spec genannten Varianten werden erkannt (Test `test_variants_are_recognised`).

- [ ] **Step 0: Lokale Testumgebung einrichten (einmalig, gilt für Task 8 und 9)**

In `services/llm-service/pyproject.toml` die Dev-Abhängigkeiten und die pytest-Konfiguration ergänzen. Ersetze

```toml
dev = [
    "pytest>=8.2",
    "pytest-asyncio>=0.23",
    "ruff>=0.4",
    "mypy>=1.10",
]
```

durch

```toml
dev = [
    "pytest>=8.2",
    "pytest-asyncio>=0.23",
    "ruff>=0.4",
    "mypy>=1.10",
    "respx>=0.21",
]
```

und ersetze

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

durch

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

Dann im Verzeichnis `services/llm-service`:

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows (Git Bash: source .venv/Scripts/activate, Linux: source .venv/bin/activate)
pip install -e ../../packages/shared -e ".[dev]"
python -m pytest tests -v
```

Erwartet: `no tests ran` (bisher gibt es nur `tests/__init__.py`). Die Tests brauchen kein Netz, keine Datenbank und keine GPU. `.venv/` ist durch `.gitignore` abgedeckt – falls nicht, `git status` prüfen und `.venv` nicht committen.

- [ ] **Step 1: Write the failing test**

`services/llm-service/tests/test_restore.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd services/llm-service
python -m pytest tests/test_restore.py -v
```

Erwartet: `ERROR tests/test_restore.py` mit `ModuleNotFoundError: No module named 'src.restore'`, `1 error`.

- [ ] **Step 3: Write minimal implementation**

`services/llm-service/src/restore.py`:

```python
"""Rückübersetzung von Platzhaltern im Antwort-Stream externer Modelle.

Externe Modelle bekommen nur Text mit Platzhaltern wie ``[PERSON_1]``.
``StreamRestorer`` ersetzt sie in der Antwort wieder durch die Originalwerte.
Ein Platzhalter kann über mehrere Stream-Abschnitte verteilt ankommen; deshalb
wird das Ende eines Abschnitts (höchstens 32 Zeichen) zurückgehalten, solange
es der Anfang eines Platzhalters sein kann.

COMPLIANCE: Mapping und Text werden nie geloggt.
"""

import re

CATEGORIES = (
    "PERSON",
    "EMAIL",
    "TELEFON",
    "ADRESSE",
    "IBAN",
    "DATUM",
    "KENNUNG",
    "GESUNDHEIT",
    "SENSIBEL",
)
MAX_HOLD = 32

_CATS = "|".join(CATEGORIES)
# Variante 1: mit eckigen Klammern, Leerzeichen innen erlaubt: [PERSON_1], [Person 1], [ PERSON_1 ]
# Variante 2: ohne (oder mit halber) Klammer, nur mit Unterstrich: PERSON_1
# Leerzeichen außerhalb der Klammern werden nie mitersetzt.
_PLACEHOLDER = re.compile(
    rf"\[\s*({_CATS})[ _](\d+)\s*\]|\[?({_CATS})_(\d+)\]?",
    re.IGNORECASE,
)
# Grammatik für einen noch unvollständigen Platzhalter am Abschnittsende
_PARTIAL = re.compile(r"\[?\s*([A-Za-z]*)([ _]\d*\s*)?")


def _could_start_placeholder(rest: str) -> bool:
    """True, wenn ``rest`` der Anfang eines Platzhalters sein kann."""
    if not rest or not (rest[0] == "[" or rest[0].isalpha()):
        return False
    m = _PARTIAL.fullmatch(rest)
    if m is None:
        return False
    letters = m.group(1).upper()
    if not letters:
        return rest[0] == "["
    if m.group(2) is not None:
        return letters in CATEGORIES
    return any(cat.startswith(letters) for cat in CATEGORIES)


class StreamRestorer:
    def __init__(self, mapping: dict[str, str]):
        self._mapping = mapping
        self._buf = ""

    def _replace(self, match: re.Match) -> str:
        category = match.group(1) or match.group(3)
        number = match.group(2) or match.group(4)
        key = f"[{category.upper()}_{int(number)}]"
        return self._mapping.get(key, match.group(0))

    def _restore(self, text: str) -> str:
        return _PLACEHOLDER.sub(self._replace, text)

    def _hold_start(self, text: str) -> int:
        for i in range(max(0, len(text) - MAX_HOLD), len(text)):
            if _could_start_placeholder(text[i:]):
                return i
        return len(text)

    def feed(self, chunk: str) -> str:
        """Nimmt einen Stream-Abschnitt an und gibt den sicher ausgebbaren Teil zurück."""
        self._buf += chunk
        cut = self._hold_start(self._buf)
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._restore(ready)

    def flush(self) -> str:
        """Gibt den zurückgehaltenen Rest aus (am Stream-Ende aufrufen)."""
        rest, self._buf = self._buf, ""
        return self._restore(rest)
```

Funktionsweise des Puffers: `_hold_start` sucht in den letzten 32 Zeichen die **erste** Position, ab der der Rest noch der Anfang eines Platzhalters sein kann (beginnt mit `[` oder einem Buchstaben, passt vollständig auf `\[?\s*[A-Za-z]*([ _]\d*\s*)?`, die Buchstabenfolge ist Präfix eines Kategorienamens bzw. nach einem Trenner ein vollständiger Kategoriename). Ein Rest mit `]` passt nicht auf die Teilgrammatik und wird sofort ausgegeben. Gewöhnliche Wörter wie „Gesundheit“ oder „Pers“ am Abschnittsende werden kurz zurückgehalten und mit dem nächsten Abschnitt bzw. `flush()` unverändert ausgegeben.

- [ ] **Step 4: Run tests to verify pass**

```bash
python -m pytest tests/test_restore.py -v
ruff check src/restore.py tests/test_restore.py
ruff format --check src/restore.py tests/test_restore.py
```

Erwartet: `12 passed`; `All checks passed!`; `2 files already formatted`.

- [ ] **Step 5: Commit**

```bash
git add services/llm-service/pyproject.toml services/llm-service/src/restore.py services/llm-service/tests/test_restore.py
git commit -m "$(cat <<'MSG'
feat(llm-service): Platzhalter im Antwort-Stream zurückübersetzen

StreamRestorer erkennt Platzhalter-Varianten, hält bis zu 32 Zeichen
zurück, solange ein Platzhalter über Stream-Abschnitte verteilt sein
kann, und lässt unbekannte Platzhalter stehen.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
MSG
)"
```

---

### Task 9: llm-service – Pseudonymisierung im externen Zweig (fail-closed)

**Files:**
- Modify: `services/llm-service/src/config.py`
- Create: `services/llm-service/src/privacy_client.py`
- Create: `services/llm-service/src/notice.py`
- Create: `services/llm-service/src/privacy_stream.py`
- Modify: `services/llm-service/src/main.py`
- Test: `services/llm-service/tests/test_privacy_client.py`
- Test: `services/llm-service/tests/test_notice.py`
- Test: `services/llm-service/tests/test_privacy_stream.py`
- Test: `services/llm-service/tests/test_generate_privacy.py`

**Interfaces:**
- Consumes:
  - privacy-service `POST /pseudonymize` (Request/200/413/503 exakt wie in „Gemeinsame Schnittstellen“).
  - `src.restore.StreamRestorer` (Task 8).
  - `providers.stream_anthropic(prompt, model, api_key)` / `providers.stream_openai(...)` – jede ausgegebene `bytes`-Einheit ist genau eine NDJSON-Zeile `{"response": str, "done": bool}`.
- Produces:
  - `Settings.privacy_service_url: str = "http://privacy-service:8010"` (Env `PRIVACY_SERVICE_URL`)
  - `src.privacy_client`: `class PrivacyUnavailable(Exception)`, `class PrivacyTooLarge(Exception)` mit Attribut `max_chars: int | None`, `async def pseudonymize(base_url: str, text: str, user_id: str, tenant_id: str, timeout: float = 10.0) -> dict`
  - `src.notice`: `PROVIDER_LABEL`, `CATEGORY_LABEL`, `MSG_UNAVAILABLE`, `MSG_TOO_LARGE`, `count_categories(findings: list[dict]) -> dict[str, int]`, `build_notice(provider: str, findings: list[dict], mapping: dict[str, str]) -> str`, `meta_line(provider: str, result: dict) -> bytes`
  - `src.privacy_stream`: `async def with_privacy(upstream: AsyncIterator[bytes], result: dict, provider: str) -> AsyncIterator[bytes]`
  - `GenerateRequest.user_id: str | None = None`; externer Zweig von `POST /api/v1/generate` liefert zuerst die Metadatenzeile, dann zurückübersetzte Zeilen; bei 413/Störung genau eine Zeile `{"response": MSG, "done": true}` (HTTP 200) ohne Anbieteraufruf.

Hinweis zur Benennung: Die Hilfsfunktion heißt `with_privacy` (ohne führenden Unterstrich), weil sie aus einem eigenen Modul importiert wird.

#### Zyklus 9a – privacy_client und Konfiguration

- [ ] **Step 1: Write the failing test**

`services/llm-service/tests/test_privacy_client.py`:

```python
import json

import httpx
import pytest
import respx

from src.privacy_client import PrivacyTooLarge, PrivacyUnavailable, pseudonymize

BASE = "http://privacy-service:8010"
OK_BODY = {
    "text": "[PERSON_1] ist krank.",
    "mapping": {"[PERSON_1]": "Jana Wiesenthal"},
    "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
    "report_token": "tok123",
}


@respx.mock
async def test_returns_json_on_200():
    route = respx.post(f"{BASE}/pseudonymize").mock(return_value=httpx.Response(200, json=OK_BODY))
    result = await pseudonymize(BASE, "Jana Wiesenthal ist krank.", "u1", "t1")
    assert result == OK_BODY
    sent = json.loads(route.calls.last.request.content)
    assert sent == {"text": "Jana Wiesenthal ist krank.", "user_id": "u1", "tenant_id": "t1"}


@respx.mock
async def test_413_raises_too_large_with_max_chars():
    respx.post(f"{BASE}/pseudonymize").mock(
        return_value=httpx.Response(413, json={"detail": "too_large", "max_chars": 200000})
    )
    with pytest.raises(PrivacyTooLarge) as exc_info:
        await pseudonymize(BASE, "x", "u1", "t1")
    assert exc_info.value.max_chars == 200000


@pytest.mark.parametrize("detail", ["disabled", "not_ready"])
@respx.mock
async def test_503_raises_unavailable(detail):
    respx.post(f"{BASE}/pseudonymize").mock(
        return_value=httpx.Response(503, json={"detail": detail})
    )
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_timeout_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(side_effect=httpx.ReadTimeout("timeout"))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_connection_error_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")


@respx.mock
async def test_incomplete_200_body_raises_unavailable():
    respx.post(f"{BASE}/pseudonymize").mock(return_value=httpx.Response(200, json={"text": "x"}))
    with pytest.raises(PrivacyUnavailable):
        await pseudonymize(BASE, "x", "u1", "t1")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd services/llm-service
python -m pytest tests/test_privacy_client.py -v
```

Erwartet: `ERROR tests/test_privacy_client.py` mit `ModuleNotFoundError: No module named 'src.privacy_client'`.

- [ ] **Step 3: Write minimal implementation**

`services/llm-service/src/privacy_client.py`:

```python
"""Client für den internen privacy-service (POST /pseudonymize).

Fail-closed: Jede Störung auf dem Prüfweg wird zu einer Ausnahme; der Aufrufer
ruft den externen Anbieter dann nicht auf.

COMPLIANCE: Text und Mapping werden nie geloggt; Ausnahmen enthalten nur
Statuscodes bzw. Fehlerklassen.
"""

import httpx


class PrivacyUnavailable(Exception):
    """privacy-service nicht erreichbar, Timeout, 503 oder unerwartete Antwort."""


class PrivacyTooLarge(Exception):
    """Text überschreitet die Größengrenze des privacy-service (HTTP 413)."""

    def __init__(self, max_chars: int | None = None):
        super().__init__(f"too_large (max_chars={max_chars})")
        self.max_chars = max_chars


async def pseudonymize(
    base_url: str, text: str, user_id: str, tenant_id: str, timeout: float = 10.0
) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{base_url.rstrip('/')}/pseudonymize",
                json={"text": text, "user_id": user_id, "tenant_id": tenant_id},
            )
    except httpx.HTTPError as exc:
        raise PrivacyUnavailable(exc.__class__.__name__) from None

    if resp.status_code == 413:
        try:
            max_chars = int(resp.json()["max_chars"])
        except (ValueError, KeyError, TypeError):
            max_chars = None
        raise PrivacyTooLarge(max_chars)
    if resp.status_code != 200:
        raise PrivacyUnavailable(f"HTTP {resp.status_code}")

    try:
        data = resp.json()
    except ValueError:
        raise PrivacyUnavailable("invalid_json") from None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("text"), str)
        or not isinstance(data.get("mapping"), dict)
        or not isinstance(data.get("findings"), list)
    ):
        raise PrivacyUnavailable("invalid_response")
    return data
```

In `services/llm-service/src/config.py` ersetze

```python
    ollama_default_model: str = "qwen3:32b"
```

durch

```python
    ollama_default_model: str = "qwen3:32b"
    # Pseudonymisierung vor externen Modellen (nur im Docker-Netz erreichbar)
    privacy_service_url: str = "http://privacy-service:8010"
```

- [ ] **Step 4: Run tests to verify pass**

```bash
python -m pytest tests/test_privacy_client.py -v
```

Erwartet: `7 passed` (200, 413, 503 `disabled`, 503 `not_ready`, Timeout, Verbindungsfehler, unvollständige 200-Antwort).

#### Zyklus 9b – Hinweisblock und Metadatenzeile

- [ ] **Step 5: Write the failing test**

`services/llm-service/tests/test_notice.py`:

```python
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
```

- [ ] **Step 6: Run test to verify it fails**

```bash
python -m pytest tests/test_notice.py -v
```

Erwartet: `ModuleNotFoundError: No module named 'src.notice'`, `1 error`.

- [ ] **Step 7: Write minimal implementation**

`services/llm-service/src/notice.py`:

```python
"""Hinweisblock und Metadatenzeile für die Open-WebUI-Pipe.

Der Hinweisblock enthält die Originalwerte und verlässt den llm-service nur
lokal (an Gateway/Pipe), nie an einen externen Anbieter.
"""

import json
from collections import Counter

PROVIDER_LABEL = {"anthropic": "Anthropic (Claude)", "openai": "OpenAI (ChatGPT)"}

CATEGORY_LABEL = {
    "PERSON": "Person",
    "EMAIL": "E-Mail",
    "TELEFON": "Telefon",
    "ADRESSE": "Anschrift",
    "IBAN": "IBAN",
    "DATUM": "Geburtsdatum",
    "KENNUNG": "Kennnummer",
    "GESUNDHEIT": "Gesundheit",
    "SENSIBEL": "Sensible Angabe",
}

MSG_UNAVAILABLE = (
    "⚠️ Externe Modelle sind gerade nicht verfügbar, weil die Datenschutzprüfung "
    "nicht läuft. Bitte das lokale Modell verwenden."
)
MSG_TOO_LARGE = (
    "⚠️ Text zu lang für ein externes Modell (max. etwa 65 Seiten). "
    "Bitte kürzen oder das lokale Modell verwenden."
)


def count_categories(findings: list[dict]) -> dict[str, int]:
    """Anzahl Funde je Kategorie, in fester Reihenfolge der Kategorien."""
    counts = Counter(f.get("category", "") for f in findings)
    ordered = {cat: counts[cat] for cat in CATEGORY_LABEL if counts[cat]}
    for cat, n in counts.items():
        if cat not in ordered:
            ordered[cat] = n
    return ordered


def _escape(value: str) -> str:
    """Originalwert gefahrlos in Markdown/HTML einbetten (einzeilig)."""
    value = " ".join(value.split())
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_notice(provider: str, findings: list[dict], mapping: dict[str, str]) -> str:
    label = PROVIDER_LABEL.get(provider, provider)
    if not findings:
        return f"> 🔒 Keine personenbezogenen Daten erkannt – an {label} gesendet.\n\n"

    n = len(findings)
    verb, noun = ("wurde", "Angabe") if n == 1 else ("wurden", "Angaben")
    summary = ", ".join(
        f"{count} × {CATEGORY_LABEL.get(cat, cat)}"
        for cat, count in count_categories(findings).items()
    )
    pairs = " · ".join(
        f"{_escape(mapping[f['placeholder']])} → `{f['placeholder']}`"
        for f in findings
        if f.get("placeholder") in mapping
    )
    return (
        f"> 🔒 **Vor dem Versand an {label} {verb} {n} {noun} ersetzt:** {summary}\n\n"
        f"<details><summary>Details anzeigen</summary>\n\n{pairs}\n\n</details>\n\n"
        "*Die Antwort unten ist bereits zurückübersetzt.*\n\n"
    )


def meta_line(provider: str, result: dict) -> bytes:
    """Erste NDJSON-Zeile im externen Zweig (Format: Plan, Gemeinsame Schnittstellen)."""
    findings = result.get("findings") or []
    privacy = {
        "provider": provider,
        "count": len(findings),
        "categories": count_categories(findings),
        "report_token": result.get("report_token"),
        "notice_md": build_notice(provider, findings, result.get("mapping") or {}),
    }
    return (json.dumps({"response": "", "done": False, "privacy": privacy}) + "\n").encode()
```

Gestaltung: Zwischen Zitatzeile und `<details>` steht eine Leerzeile, damit Open WebUI den `<details>`-Block als eigenen Block rendert und er nicht in den Zitat-Absatz hineingezogen wird. Bei genau einem Fund lautet der Satz „wurde 1 Angabe ersetzt“. Originalwerte werden einzeilig gemacht und `&`, `<`, `>` maskiert, damit ein Wert wie `</details>` den Block nicht zerbricht.

- [ ] **Step 8: Run tests to verify pass**

```bash
python -m pytest tests/test_notice.py -v
```

Erwartet: `7 passed`.

#### Zyklus 9c – Stream mit Metadaten und Rückübersetzung

- [ ] **Step 9: Write the failing test**

`services/llm-service/tests/test_privacy_stream.py`:

```python
import json

from src.privacy_stream import with_privacy

RESULT = {
    "text": "[PERSON_1] ist krank.",
    "mapping": {"[PERSON_1]": "Jana Wiesenthal"},
    "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
    "report_token": "tok",
}


def _line(text: str, done: bool = False) -> bytes:
    return (json.dumps({"response": text, "done": done}) + "\n").encode()


async def fake_provider(parts: list[str], with_done: bool = True):
    for part in parts:
        yield _line(part)
    if with_done:
        yield _line("", done=True)


async def collect(stream) -> list[dict]:
    return [json.loads(raw) async for raw in stream]


async def test_first_line_is_meta():
    lines = await collect(with_privacy(fake_provider(["Hallo"]), RESULT, "anthropic"))
    assert lines[0]["privacy"]["provider"] == "anthropic"
    assert lines[0]["privacy"]["count"] == 1
    assert lines[0]["privacy"]["report_token"] == "tok"
    assert lines[0]["response"] == "" and lines[0]["done"] is False


async def test_placeholder_split_across_lines_is_restored():
    parts = ["Gute Besserung, [PER", "SON", "_1]!"]
    lines = await collect(with_privacy(fake_provider(parts), RESULT, "anthropic"))
    text = "".join(line["response"] for line in lines[1:])
    assert text == "Gute Besserung, Jana Wiesenthal!"
    assert "[PER" not in text
    assert lines[-1]["done"] is True
    assert all(line["done"] is False for line in lines[:-1])


async def test_held_text_is_flushed_with_final_line():
    lines = await collect(with_privacy(fake_provider(["Zur Gesundheit"]), RESULT, "openai"))
    assert "".join(line["response"] for line in lines[1:]) == "Zur Gesundheit"
    assert lines[-1] == {"response": "Gesundheit", "done": True}


async def test_stream_without_done_line_still_ends_with_done():
    stream = with_privacy(fake_provider(["[PERSON_1]"], with_done=False), RESULT, "openai")
    lines = await collect(stream)
    assert "".join(line["response"] for line in lines[1:]) == "Jana Wiesenthal"
    assert lines[-1]["done"] is True


async def test_provider_error_line_is_passed_through():
    async def failing():
        yield _line("⚠️ Anthropic-API-Fehler: APIError", done=True)

    lines = await collect(with_privacy(failing(), RESULT, "anthropic"))
    assert lines[1] == {"response": "⚠️ Anthropic-API-Fehler: APIError", "done": True}
    assert len(lines) == 2
```

- [ ] **Step 10: Run test to verify it fails**

```bash
python -m pytest tests/test_privacy_stream.py -v
```

Erwartet: `ModuleNotFoundError: No module named 'src.privacy_stream'`, `1 error`.

- [ ] **Step 11: Write minimal implementation**

`services/llm-service/src/privacy_stream.py`:

```python
"""Antwort-Stream externer Modelle: Metadatenzeile + Rückübersetzung.

Eingang: NDJSON-Zeilen der Provider ({"response": str, "done": bool}).
Ausgang: zuerst die Metadatenzeile (notice.meta_line), danach dieselben
Zeilen mit zurückübersetztem Text. Zurückgehaltene Reste des
StreamRestorer werden spätestens mit der letzten Zeile ausgegeben.
"""

import json
from collections.abc import AsyncIterator

from .notice import meta_line
from .restore import StreamRestorer


def _line(text: str, done: bool = False) -> bytes:
    return (json.dumps({"response": text, "done": done}) + "\n").encode()


async def with_privacy(
    upstream: AsyncIterator[bytes], result: dict, provider: str
) -> AsyncIterator[bytes]:
    yield meta_line(provider, result)
    restorer = StreamRestorer(result.get("mapping") or {})
    pending = b""
    finished = False
    async for chunk in upstream:
        if finished:
            continue
        pending += chunk
        while b"\n" in pending and not finished:
            raw, pending = pending.split(b"\n", 1)
            if not raw.strip():
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            text = restorer.feed(data.get("response") or "")
            if data.get("done"):
                finished = True
                yield _line(text + restorer.flush(), done=True)
            elif text:
                yield _line(text)
    if not finished:
        yield _line(restorer.flush(), done=True)
```

Die Funktion arbeitet zeilenweise über einen Byte-Puffer und ist damit auch robust, falls ein Provider einmal mehrere oder halbe Zeilen in einem `bytes`-Objekt liefert. Nach der `done`-Zeile werden weitere Zeilen ignoriert, der Provider-Generator aber zu Ende gelesen (damit `stream_anthropic` seinen Client im `finally` schließt).

- [ ] **Step 12: Run tests to verify pass**

```bash
python -m pytest tests/test_privacy_stream.py -v
```

Erwartet: `5 passed`.

#### Zyklus 9d – Einbau in `main.py` (fail-closed)

- [ ] **Step 13: Write the failing test**

`services/llm-service/tests/test_generate_privacy.py`:

```python
import json

import httpx
import pytest

from src import db, main, privacy_client, providers
from src.notice import MSG_TOO_LARGE, MSG_UNAVAILABLE

ORIGINAL = "Bitte schreibe Jana Wiesenthal gute Besserung."
PSEUDO = {
    "text": "Bitte schreibe [PERSON_1] gute Besserung.",
    "mapping": {"[PERSON_1]": "Jana Wiesenthal"},
    "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
    "report_token": "tok123",
}


def _line(text: str, done: bool = False) -> bytes:
    return (json.dumps({"response": text, "done": done}) + "\n").encode()


@pytest.fixture
def calls(monkeypatch):
    """Patcht DB und Provider; protokolliert, was beim Anbieter ankommt."""
    recorded: dict = {"provider_prompts": [], "privacy_args": []}

    async def fake_get_model(model_id):
        return {"id": model_id, "provider": "anthropic", "enabled": True}

    async def fake_get_api_key(provider):
        return "sk-test"

    async def fake_stream_anthropic(prompt, model, api_key):
        recorded["provider_prompts"].append(prompt)
        yield _line("Liebe [PER")
        yield _line("SON_1], gute Besserung!")
        yield _line("", done=True)

    monkeypatch.setattr(db, "get_model", fake_get_model)
    monkeypatch.setattr(db, "get_api_key", fake_get_api_key)
    monkeypatch.setattr(providers, "stream_anthropic", fake_stream_anthropic)
    return recorded


async def post_generate() -> httpx.Response:
    # ASGITransport startet die Lifespan nicht → kein DB-Pool nötig
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/v1/generate",
            json={
                "message": ORIGINAL,
                "tenant_id": "t1",
                "model": "claude-sonnet",
                "user_id": "u1",
            },
        )


@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (privacy_client.PrivacyUnavailable("HTTP 503"), MSG_UNAVAILABLE),
        (privacy_client.PrivacyTooLarge(200000), MSG_TOO_LARGE),
    ],
)
async def test_privacy_failure_never_calls_provider(calls, monkeypatch, exc, message):
    async def failing_pseudonymize(*args, **kwargs):
        raise exc

    monkeypatch.setattr(privacy_client, "pseudonymize", failing_pseudonymize)
    resp = await post_generate()
    assert resp.status_code == 200
    lines = [json.loads(x) for x in resp.text.splitlines() if x.strip()]
    assert lines == [{"response": message, "done": True}]
    assert calls["provider_prompts"] == []


async def test_provider_gets_only_pseudonymized_text(calls, monkeypatch):
    async def fake_pseudonymize(base_url, text, user_id, tenant_id, timeout=10.0):
        calls["privacy_args"].append((base_url, text, user_id, tenant_id))
        return PSEUDO

    monkeypatch.setattr(privacy_client, "pseudonymize", fake_pseudonymize)
    resp = await post_generate()
    assert resp.status_code == 200

    assert calls["privacy_args"] == [("http://privacy-service:8010", ORIGINAL, "u1", "t1")]
    assert calls["provider_prompts"] == [PSEUDO["text"]]
    assert "Jana" not in calls["provider_prompts"][0]

    lines = [json.loads(x) for x in resp.text.splitlines() if x.strip()]
    assert lines[0]["privacy"]["count"] == 1
    assert lines[0]["privacy"]["report_token"] == "tok123"
    answer = "".join(line["response"] for line in lines[1:])
    assert answer == "Liebe Jana Wiesenthal, gute Besserung!"
    assert lines[-1]["done"] is True
```

Zur Testtechnik: `main.py` erzeugt beim Import `Settings()` und ruft `configure_logging` auf – beides funktioniert ohne `.env`. Die Lifespan (DB-Pool) läuft nicht, weil `httpx.ASGITransport` keine Lifespan-Ereignisse sendet; `db.get_model`/`db.get_api_key` sind ohnehin per `monkeypatch` ersetzt. `main.py` ruft `privacy_client.pseudonymize` und `providers.stream_anthropic` über das Modul auf, daher greift `monkeypatch.setattr` auf dem Modul.

- [ ] **Step 14: Run test to verify it fails**

```bash
python -m pytest tests/test_generate_privacy.py -v
```

Erwartet: `3 failed` – in den beiden Fehlerfall-Tests (`AssertionError` beim Vergleich der Zeilen, weil der Anbieter mit dem Originaltext aufgerufen wird), im Normalfall-Test `AssertionError: assert [] == [('http://privacy-service:8010', ...)]`.

- [ ] **Step 15: Write minimal implementation**

In `services/llm-service/src/main.py`:

1. Ersetze

```python
from contextlib import asynccontextmanager
```

durch

```python
import json
from contextlib import asynccontextmanager
```

2. Ersetze

```python
from .config import Settings
from . import db, providers
```

durch

```python
from . import db, privacy_client, providers
from .config import Settings
from .notice import MSG_TOO_LARGE, MSG_UNAVAILABLE
from .privacy_stream import with_privacy
```

3. Ersetze

```python
    model: str | None = None


@app.get("/api/v1/health")
```

durch

```python
    model: str | None = None
    user_id: str | None = None


def _message_response(text: str) -> StreamingResponse:
    """Genau eine NDJSON-Zeile mit Hinweis (HTTP 200) — kein Anbieteraufruf."""

    async def one_line():
        yield (json.dumps({"response": text, "done": True}) + "\n").encode()

    return StreamingResponse(one_line(), media_type="text/event-stream")


@app.get("/api/v1/health")
```

4. Ersetze

```python
            if provider == "anthropic":
                stream = providers.stream_anthropic(body.message, model_id, api_key)
            else:
                stream = providers.stream_openai(body.message, model_id, api_key)
```

durch

```python
            # Fail-closed: ohne Ergebnis des privacy-service kein Versand nach außen.
            try:
                result = await privacy_client.pseudonymize(
                    settings.privacy_service_url,
                    body.message,
                    body.user_id or "",
                    body.tenant_id,
                )
            except privacy_client.PrivacyTooLarge as exc:
                logger.warning(
                    "llm.privacy_too_large", provider=provider, max_chars=exc.max_chars
                )
                return _message_response(MSG_TOO_LARGE)
            except privacy_client.PrivacyUnavailable as exc:
                logger.warning("llm.privacy_unavailable", provider=provider, reason=str(exc))
                return _message_response(MSG_UNAVAILABLE)
            # COMPLIANCE: nur Anzahl und Anbieter loggen — nie Text oder Mapping.
            logger.info("llm.privacy", provider=provider, count=len(result["findings"]))
            if provider == "anthropic":
                upstream = providers.stream_anthropic(result["text"], model_id, api_key)
            else:
                upstream = providers.stream_openai(result["text"], model_id, api_key)
            stream = with_privacy(upstream, result, provider)
```

`str(exc)` enthält bei `PrivacyUnavailable` nur Fehlerklasse oder Statuscode (siehe `privacy_client.py`), nie Text. Der lokale Zweig (`case "local"`) bleibt unverändert. `body.message` wird im externen Zweig ausschließlich an den privacy-service übergeben.

- [ ] **Step 16: Run tests to verify pass**

```bash
python -m pytest tests -v
ruff check src/privacy_client.py src/notice.py src/privacy_stream.py src/restore.py tests
ruff format --check src/privacy_client.py src/notice.py src/privacy_stream.py src/restore.py tests
```

Erwartet: `34 passed` (12 + 7 + 7 + 5 + 3); `All checks passed!`; `10 files already formatted`. (`ruff check src/main.py` meldet eine bereits vorher vorhandene Import-Sortierung `I001` für `drk_shared` – nicht Teil dieses Tasks.)

- [ ] **Step 17: Commit**

```bash
git add services/llm-service/src/config.py services/llm-service/src/privacy_client.py services/llm-service/src/notice.py services/llm-service/src/privacy_stream.py services/llm-service/src/main.py services/llm-service/tests/test_privacy_client.py services/llm-service/tests/test_notice.py services/llm-service/tests/test_privacy_stream.py services/llm-service/tests/test_generate_privacy.py
git commit -m "$(cat <<'MSG'
feat(llm-service): externe Modelle nur mit pseudonymisiertem Text

Vor jedem Aufruf von OpenAI/Anthropic ruft der llm-service den
privacy-service auf (fail-closed: 413/503/Timeout => Hinweiszeile,
kein Anbieteraufruf). Die Antwort beginnt mit einer Metadatenzeile
(Hinweisblock, Kategorien, report_token) und wird zurückübersetzt.
GenerateRequest bekommt user_id. Logs nur Anzahl und Anbieter.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
MSG
)"
```

---

### Task 10: Open-WebUI-Pipe „Externe Modelle“ – Status, Hinweisblock, Hintergrundaufgaben lokal

**Files:**
- Modify: `infra/openwebui/pipes/drk_models_pipe.py` (Version `0.2.0`)
- Test: `infra/openwebui/pipes/tests/test_models_pipe.py` (neu)

**Interfaces:**
- Consumes:
  - Gateway `POST /api/v1/chat/` Body `{"message": str, "model": str | None}`; ohne `model` → lokales Standardmodell (bestehendes Verhalten von `chat.py`).
  - NDJSON-Metadatenzeile `{"response": "", "done": false, "privacy": {"provider", "count", "categories", "report_token", "notice_md"}}` (Task 9) und danach normale Zeilen.
  - Meldungsseite `/admin/#meldung=<token>` (Verwaltungs-UI, Task 11 ff.).
- Produces:
  - `Pipe.Valves.admin_url: str = ""`
  - `Pipe._report_url(self, request, token: str) -> str`
  - `Pipe._local_task(self, question: str, token: str) -> str`
  - `async def pipe(self, body: dict, __user__: dict, __request__, __event_emitter__=None, __task__=None)`

Verhalten:
- `__task__` gesetzt (Titel, Tags, Folgefragen): letzte Nutzernachricht ohne `"model"` an das Gateway, gesammelten Text einmal ausgeben – nie extern, keine Statuszeile.
- Vor dem externen Aufruf Status „🔒 Prüfe auf personenbezogene Daten …“ (`done: False`); nach der ersten Zeile – oder bei jedem Abbruch/Fehler im `finally` – Status `done: True`.
- Der bisherige statische Hinweis „🌐 Externes Modell“ entfällt; stattdessen wird `notice_md` ausgegeben, bei gesetztem `report_token` ergänzt um ` [Fehltreffer melden](<url>)` und `\n\n`.
- Die bestehende Fehlerbehandlung (Login-Cookie, kein externes Modell, leere Frage, 403, 401, sonstiger Status, `ConnectError`) bleibt unverändert.

#### Zyklus 10a – Link „Fehltreffer melden“

- [ ] **Step 0: Testabhängigkeiten installieren**

Vom Repo-Root aus in einer beliebigen Python-≥3.12-Umgebung (z. B. die venv aus Task 8, dort sind `httpx`, `pydantic` und `respx` bereits vorhanden):

```bash
pip install pytest pytest-asyncio respx httpx pydantic
```

Es gibt am Repo-Root keine pytest-Konfiguration; die asynchronen Tests sind deshalb ausdrücklich mit `@pytest.mark.asyncio` markiert. Das Pipe-Modul wird per `importlib` aus seinem Pfad geladen (Open WebUI importiert es ebenfalls als Einzeldatei).

- [ ] **Step 1: Write the failing test**

`infra/openwebui/pipes/tests/test_models_pipe.py` (erster Teil; die Importe von `httpx`, `respx` und `json` werden in Zyklus 10b benötigt):

```python
"""Tests für die Open-WebUI-Pipe „Externe Modelle“.

Ausführen vom Repo-Root: python -m pytest infra/openwebui/pipes/tests -v
"""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest
import respx

PIPE_PATH = Path(__file__).resolve().parents[1] / "drk_models_pipe.py"
GATEWAY_CHAT = "http://api-gateway:8000/api/v1/chat/"


def load_pipe_module():
    spec = importlib.util.spec_from_file_location("drk_models_pipe", PIPE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeRequest:
    def __init__(self, host: str = "192.168.168.12:3000", token: str | None = "id-token"):
        self.headers = {"host": host}
        self.cookies = {"oauth_id_token": token} if token else {}


def make_pipe(admin_url: str = ""):
    pipe = load_pipe_module().Pipe()
    pipe.valves.admin_url = admin_url
    return pipe


def ndjson(*objs: dict) -> bytes:
    return b"".join((json.dumps(o) + "\n").encode() for o in objs)


async def run_pipe(pipe, body: dict, request=None, task=None, events=None) -> str:
    async def emitter(event):
        if events is not None:
            events.append(event)

    out = []
    async for part in pipe.pipe(
        body,
        {"id": "u1"},
        request or FakeRequest(),
        __event_emitter__=emitter,
        __task__=task,
    ):
        out.append(part)
    return "".join(out)


BODY = {
    "model": "drk-models.drk-ext-claude-sonnet",
    "messages": [{"role": "user", "content": "Bitte schreibe Jana Wiesenthal."}],
}


def test_report_url_uses_admin_url_valve():
    pipe = make_pipe(admin_url="https://ki.tog.de/admin/")
    assert pipe._report_url(FakeRequest(), "tok") == "https://ki.tog.de/admin/#meldung=tok"


def test_report_url_from_host_with_port():
    pipe = make_pipe()
    url = pipe._report_url(FakeRequest(host="192.168.168.12:3000"), "tok")
    assert url == "http://192.168.168.12:8000/admin/#meldung=tok"


def test_report_url_from_host_without_port_is_relative():
    pipe = make_pipe()
    assert pipe._report_url(FakeRequest(host="ki.tog.de"), "tok") == "/admin/#meldung=tok"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
python -m pytest infra/openwebui/pipes/tests -v
```

Erwartet: `3 failed` mit `ValueError: "Valves" object has no field "admin_url"`.

- [ ] **Step 3: Write minimal implementation**

In `infra/openwebui/pipes/drk_models_pipe.py` in `class Valves` direkt nach `timeout_seconds: int = Field(default=300)` einfügen:

```python
        admin_url: str = Field(
            default="",
            description="Basis-URL der Verwaltungsoberfläche für den Link "
            "„Fehltreffer melden“ (z. B. https://ki.tog.de/admin). "
            "Leer = aus dem Host der Anfrage ableiten.",
        )
```

und in `class Pipe` direkt vor `async def pipe(` die Methode einfügen:

```python
    def _report_url(self, request, token: str) -> str:
        """Link auf die Meldungsseite der Verwaltungsoberfläche."""
        if self.valves.admin_url:
            return f"{self.valves.admin_url.rstrip('/')}/#meldung={token}"
        host = request.headers.get("host", "") if request is not None else ""
        hostname, sep, port = host.rpartition(":")
        if sep and hostname and port.isdigit():
            # Direktzugriff per IP/Port (z. B. 192.168.168.12:3000) → Gateway auf :8000
            return f"http://{hostname}:8000/admin/#meldung={token}"
        # Hinter dem Reverse-Proxy (z. B. ki.tog.de) liegt /admin auf demselben Host
        return f"/admin/#meldung={token}"
```

Regel: Ist `admin_url` gesetzt, gilt sie. Sonst wird aus dem `Host`-Header abgeleitet: mit Port (Direktzugriff wie `192.168.168.12:3000`) → `http://<hostname>:8000/admin/#meldung=<token>` (Gateway); ohne Port (Reverse-Proxy wie `ki.tog.de`) → relativer Link `/admin/#meldung=<token>`.

- [ ] **Step 4: Run tests to verify pass**

```bash
python -m pytest infra/openwebui/pipes/tests -v
```

Erwartet: `3 passed`.

#### Zyklus 10b – Status, Hinweisblock, Hintergrundaufgaben

- [ ] **Step 5: Write the failing test**

An `infra/openwebui/pipes/tests/test_models_pipe.py` anhängen:

```python
@pytest.mark.asyncio
@respx.mock
async def test_privacy_line_becomes_notice_with_report_link():
    notice = "> 🔒 **Vor dem Versand …** 1 × Person\n\n*Die Antwort unten ist bereits zurückübersetzt.*\n\n"
    respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {
                    "response": "",
                    "done": False,
                    "privacy": {
                        "provider": "anthropic",
                        "count": 1,
                        "categories": {"PERSON": 1},
                        "report_token": "tok123",
                        "notice_md": notice,
                    },
                },
                {"response": "Liebe Jana ", "done": False},
                {"response": "Wiesenthal!", "done": True},
            ),
        )
    )
    events: list[dict] = []
    out = await run_pipe(make_pipe(), BODY, events=events)

    assert out.startswith(notice.rstrip("\n"))
    assert "[Fehltreffer melden](http://192.168.168.12:8000/admin/#meldung=tok123)\n\n" in out
    assert out.endswith("Liebe Jana Wiesenthal!")
    assert "Externes Modell" not in out
    assert events[0]["data"] == {
        "description": "🔒 Prüfe auf personenbezogene Daten …",
        "done": False,
    }
    assert events[-1]["data"]["done"] is True


@pytest.mark.asyncio
@respx.mock
async def test_notice_without_report_token_has_no_link():
    notice = "> 🔒 Keine personenbezogenen Daten erkannt – an OpenAI (ChatGPT) gesendet.\n\n"
    respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {
                    "response": "",
                    "done": False,
                    "privacy": {
                        "provider": "openai",
                        "count": 0,
                        "categories": {},
                        "report_token": None,
                        "notice_md": notice,
                    },
                },
                {"response": "Antwort", "done": True},
            ),
        )
    )
    out = await run_pipe(make_pipe(), BODY)
    assert out == notice + "Antwort"


@pytest.mark.asyncio
@respx.mock
async def test_gateway_error_closes_status():
    respx.post(GATEWAY_CHAT).mock(return_value=httpx.Response(403))
    events: list[dict] = []
    out = await run_pipe(make_pipe(), BODY, events=events)
    assert "nicht freigegeben" in out
    assert events[-1]["data"]["done"] is True


@pytest.mark.asyncio
@respx.mock
async def test_task_goes_to_local_default_model():
    route = respx.post(GATEWAY_CHAT).mock(
        return_value=httpx.Response(
            200,
            content=ndjson(
                {"response": "Gute ", "done": False}, {"response": "Besserung", "done": True}
            ),
        )
    )
    body = dict(BODY, messages=[{"role": "user", "content": "Erzeuge einen Titel für: …"}])
    events: list[dict] = []
    out = await run_pipe(make_pipe(), body, task="title_generation", events=events)

    assert out == "Gute Besserung"
    sent = json.loads(route.calls.last.request.content)
    assert sent == {"message": "Erzeuge einen Titel für: …"}
    assert "model" not in sent
    assert route.calls.last.request.headers["authorization"] == "Bearer id-token"
    assert events == []


@pytest.mark.asyncio
async def test_missing_login_cookie():
    out = await run_pipe(make_pipe(), BODY, request=FakeRequest(token=None))
    assert out == "⚠️ Bitte über den Login anmelden."
```

- [ ] **Step 6: Run test to verify it fails**

```bash
python -m pytest infra/openwebui/pipes/tests -v
```

Erwartet: `5 failed, 3 passed` mit `TypeError: Pipe.pipe() got an unexpected keyword argument '__event_emitter__'`.

- [ ] **Step 7: Write minimal implementation**

`infra/openwebui/pipes/drk_models_pipe.py` vollständig ersetzen durch (enthält die Änderungen aus Zyklus 10a, neue Version `0.2.0`, neue Methode `_local_task` und die neue `pipe`-Signatur; `pipes()` und `_last_user_message()` sind unverändert):

```python
"""
title: Externe Modelle
author: ST COMPUTER GmbH
version: 0.2.0
description: Stellt vom Administrator aktivierte externe KI-Modelle (OpenAI,
             Anthropic) in der Modellauswahl bereit. Die Nutzung wird pro
             Nutzer am Gateway geprüft — nicht freigegebene Modelle liefern
             einen klaren Hinweis. Personenbezogene Daten werden vor dem
             Versand lokal durch Platzhalter ersetzt; die Antwort kommt
             zurückübersetzt an. Hintergrundaufgaben (Titel, Tags) laufen
             immer über das lokale Standardmodell.
requirements: httpx
"""

import json

import httpx
from pydantic import BaseModel, Field


class Pipe:
    class Valves(BaseModel):
        gateway_url: str = Field(
            default="http://api-gateway:8000",
            description="Basis-URL des API-Gateways (Docker-intern)",
        )
        timeout_seconds: int = Field(default=300)
        admin_url: str = Field(
            default="",
            description="Basis-URL der Verwaltungsoberfläche für den Link "
            "„Fehltreffer melden“ (z. B. https://ki.tog.de/admin). "
            "Leer = aus dem Host der Anfrage ableiten.",
        )

    def __init__(self):
        self.valves = self.Valves()

    def pipes(self):
        """Aktivierte externe Modelle vom Gateway holen (öffentliche Liste,
        nur IDs/Namen — die Berechtigung wird pro Anfrage geprüft)."""
        try:
            resp = httpx.get(
                f"{self.valves.gateway_url}/api/v1/models/public", timeout=10
            )
            resp.raise_for_status()
            models = [m for m in resp.json() if m["provider"] != "local"]
        except httpx.HTTPError:
            return [{"id": "drk-extern-offline", "name": "Externe Modelle (Gateway nicht erreichbar)"}]
        if not models:
            return [{"id": "drk-extern-none", "name": "Externe Modelle (keine Modelle aktiviert)"}]
        # Unmissverständliche Kennzeichnung in der Modellauswahl
        provider_label = {"openai": "OpenAI", "anthropic": "Anthropic"}
        return [
            {
                "id": f"drk-ext-{m['id']}",
                "name": f"🌐 EXTERN ({provider_label.get(m['provider'], m['provider'])}): "
                + m["display_name"].replace(" (extern!)", ""),
            }
            for m in models
        ]

    @staticmethod
    def _last_user_message(body: dict) -> str:
        for message in reversed(body.get("messages", [])):
            if message.get("role") == "user":
                content = message.get("content", "")
                if isinstance(content, list):
                    content = " ".join(
                        p.get("text", "") for p in content if p.get("type") == "text"
                    )
                return content
        return ""

    def _report_url(self, request, token: str) -> str:
        """Link auf die Meldungsseite der Verwaltungsoberfläche."""
        if self.valves.admin_url:
            return f"{self.valves.admin_url.rstrip('/')}/#meldung={token}"
        host = request.headers.get("host", "") if request is not None else ""
        hostname, sep, port = host.rpartition(":")
        if sep and hostname and port.isdigit():
            # Direktzugriff per IP/Port (z. B. 192.168.168.12:3000) → Gateway auf :8000
            return f"http://{hostname}:8000/admin/#meldung={token}"
        # Hinter dem Reverse-Proxy (z. B. ki.tog.de) liegt /admin auf demselben Host
        return f"/admin/#meldung={token}"

    async def _local_task(self, question: str, token: str) -> str:
        """Hintergrundaufgabe (Titel/Tags/Folgefragen) über das lokale
        Standardmodell beantworten — ohne "model", also nie extern."""
        parts: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=self.valves.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{self.valves.gateway_url}/api/v1/chat/",
                    json={"message": question},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    if resp.status_code != 200:
                        return ""
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            parts.append(json.loads(line).get("response", ""))
                        except ValueError:
                            continue
        except httpx.HTTPError:
            return ""
        return "".join(parts)

    async def pipe(
        self,
        body: dict,
        __user__: dict,
        __request__,
        __event_emitter__=None,
        __task__=None,
    ):
        async def status(text: str, done: bool = False):
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": text, "done": done}}
                )

        token = __request__.cookies.get("oauth_id_token")
        if not token:
            yield "⚠️ Bitte über den Login anmelden."
            return

        if __task__:
            # Titel-/Tag-/Folgefragen-Erzeugung nie an externe Anbieter
            yield await self._local_task(self._last_user_message(body), token)
            return

        model_id = body.get("model", "")
        if "drk-ext-" not in model_id:
            yield "⚠️ Kein externes Modell aktiviert oder Gateway nicht erreichbar."
            return
        model = model_id.split("drk-ext-", 1)[1]

        question = self._last_user_message(body)
        if not question.strip():
            yield "Bitte eine Frage eingeben."
            return

        await status("🔒 Prüfe auf personenbezogene Daten …")
        status_open = True
        try:
            async with httpx.AsyncClient(timeout=self.valves.timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{self.valves.gateway_url}/api/v1/chat/",
                    json={"message": question, "model": model},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    if resp.status_code == 403:
                        yield (
                            "⚠️ Dieses Modell ist für Sie nicht freigegeben. "
                            "Bitte wenden Sie sich an Ihren Administrator."
                        )
                        return
                    if resp.status_code == 401:
                        yield "⚠️ Sitzung abgelaufen. Bitte ab- und wieder anmelden."
                        return
                    if resp.status_code != 200:
                        yield f"⚠️ Fehler vom Gateway (HTTP {resp.status_code})."
                        return
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        if status_open:
                            status_open = False
                            await status("🔒 Datenschutzprüfung abgeschlossen", done=True)
                        try:
                            data = json.loads(line)
                        except ValueError:
                            yield line
                            continue
                        privacy = data.get("privacy")
                        if isinstance(privacy, dict):
                            notice = privacy.get("notice_md", "")
                            report_token = privacy.get("report_token")
                            if report_token:
                                url = self._report_url(__request__, report_token)
                                notice = (
                                    notice.rstrip("\n") + f" [Fehltreffer melden]({url})\n\n"
                                )
                            yield notice
                            continue
                        text = data.get("response", "")
                        if text:
                            yield text
        except httpx.ConnectError:
            yield "⚠️ API-Gateway nicht erreichbar. Bitte Administrator informieren."
        finally:
            if status_open:
                await status("🔒 Datenschutzprüfung abgeschlossen", done=True)
```

Hinweise:
- Open WebUI sammelt bei Hintergrundaufgaben (`stream: false`) die Ausgabe eines Async-Generators ein; deshalb wird der gesammelte Text mit einem einzigen `yield` zurückgegeben.
- Der Status wird im `finally` geschlossen, damit der Spinner auch bei 401/403/HTTP-Fehler und `ConnectError` endet. Das Schließen geschieht nur einmal (`status_open`).

- [ ] **Step 8: Run tests to verify pass**

```bash
python -m pytest infra/openwebui/pipes/tests -v
ruff check --line-length 100 infra/openwebui/pipes/tests
ruff format --check --line-length 100 infra/openwebui/pipes/tests
```

Erwartet: `8 passed`; `All checks passed!`; `1 file already formatted`.

- [ ] **Step 9: Commit**

```bash
git add infra/openwebui/pipes/drk_models_pipe.py infra/openwebui/pipes/tests/test_models_pipe.py
git commit -m "$(cat <<'MSG'
feat(openwebui): Datenschutz-Hinweis und Fehltreffer-Link in der Extern-Pipe

Statuszeile während der Prüfung, Hinweisblock aus der Metadatenzeile des
llm-service statt des statischen Extern-Hinweises, Link "Fehltreffer
melden" (Valve admin_url oder aus dem Host abgeleitet). Hintergrund-
aufgaben (__task__) gehen ohne model an das lokale Standardmodell.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
MSG
)"
```

Nach dem Merge: Pipe in Open WebUI (Admin → Functions) mit dem neuen Inhalt aktualisieren; bei Zugriff über `ki.tog.de` Valve `admin_url` setzen, falls `/admin` dort nicht auf demselben Host liegt.

---

### Task 11: Gateway – Datenschutz-Endpunkte und `user_id`-Weitergabe

**Files:**
- Create: `services/api-gateway/src/privacy_logic.py`
- Create: `services/api-gateway/tests/test_privacy_logic.py`
- Create: `services/api-gateway/src/api/v1/routes/privacy.py`
- Modify: `services/api-gateway/src/config.py:23` (nach `llm_service_url`)
- Modify: `services/api-gateway/src/api/v1/routes/chat.py:41-46` (JSON an den llm-service)
- Modify: `services/api-gateway/src/main.py:11-14` (Import) und `:70` (`include_router`)
- `services/api-gateway/pyproject.toml`: keine Änderung nötig – `[project.optional-dependencies] dev` enthält bereits `pytest>=8.2`, `pytest-asyncio>=0.23`, `ruff>=0.4`; `asyncio_mode = "auto"` ist gesetzt.

**Interfaces:**
- Consumes:
  - privacy-service `GET /report/{token}?user_id=<sub>` → 200 `{"items": [{"term": str, "category": str}]}` | 404 (Gemeinsame Schnittstellen)
  - Tabellen aus Task 1: `privacy_allowlist`, `privacy_suggestions`, `privacy_stats`, `system_settings` (Schlüssel `privacy_enabled`, `privacy_categories`, `privacy_max_chars`), `audit_log`. Annahme: `id`-Spalten haben `DEFAULT gen_random_uuid()`, `created_at`/`updated_at` `DEFAULT now()` (wie in Task 1 beschrieben).
  - `src.db.plain_connection()`, `src.db.tenant_connection(tenant_id)`, `src.api.v1.routes.models.require_kv_admin(request)`
- Produces:
  - `src/privacy_logic.py`:
    - `CATEGORIES: tuple[str, ...]` (die neun Kategorien in der Reihenfolge der Global Constraints)
    - `DEFAULT_MAX_CHARS = 200_000`, `MIN_MAX_CHARS = 1_000`, `MAX_MAX_CHARS = 1_000_000`, `MAX_TERM_LEN = 200`, `MAX_IMPORT_TERMS = 5_000`
    - `REPORT_EXPIRED_MSG: str`
    - `normalize_term(term: str) -> str`
    - `valid_token(token: str) -> bool`
    - `parse_allowlist_csv(text: str) -> list[tuple[str, str]]` (wirft `ValueError` mit deutscher Meldung)
    - `validate_settings(enabled: bool, categories: list[str], max_chars: int) -> None` (wirft `ValueError`)
    - `pick_items(items: list[dict], indices: list[int]) -> list[dict]`
    - `parse_settings(raw: dict[str, str]) -> dict` → `{"enabled": bool, "categories": list[str], "max_chars": int}`
    - `pivot_stats(rows: list[dict]) -> list[dict]` → `[{"month": "YYYY-MM-DD", "values": {kategorie: int}}]`, neuester Monat zuerst
  - Gateway-Endpunkte (Präfix `/api/v1`), exakt wie in „Gemeinsame Schnittstellen“:
    - `GET /privacy/report/{token}` → `{"items": [...]}`; 404 `{"detail": REPORT_EXPIRED_MSG}`; 503 bei nicht erreichbarem privacy-service
    - `POST /privacy/report/{token}` Body `{"indices": [int], "reason": str}` → `{"submitted": int}`; 422 wenn keine gültige Auswahl
    - `GET /privacy/admin` → `{"suggestions": [...], "allowlist": [...], "learned": [...], "settings": {...}, "stats": [...]}`
    - `POST /privacy/suggestions/{id}/approve` → `{"id": str, "status": "freigegeben"}`; `.../reject` → `{"id": str, "status": "abgelehnt"}`
    - `POST /privacy/allowlist` Body `{"term": str, "category": str}` → `{"id": str}`
    - `DELETE /privacy/allowlist/{id}` → `{"deleted": str}`
    - `POST /privacy/allowlist/import` Body `{"csv": str}` → `{"imported": int}`
    - `POST /privacy/learned/{id}/revoke` → `{"id": str, "status": "widerrufen"}`
    - `PUT /privacy/settings` Body `{"enabled": bool, "categories": [str], "max_chars": int}` → `{"enabled": bool, "categories": [str], "max_chars": int}`
  - `Settings.privacy_service_url: str = "http://privacy-service:8010"` (Env `PRIVACY_SERVICE_URL`)
  - `chat.py` sendet zusätzlich `"user_id": request.state.user_id` an `POST {llm}/api/v1/generate`
  - Audit-Aktionen: `privacy.suggest` (info: nur Anzahl), `privacy.allowlist` (info: Aktion + Begriff, außer bei Ablehnung), `privacy.config`, `privacy.learned_revoke` (info ohne Namen)

Alle lokalen Befehle in diesem Task in **PowerShell** im Verzeichnis `services/api-gateway`.

- [ ] **Schritt 1: Testumgebung einrichten**

```powershell
cd services/api-gateway
python -m venv .venv
.venv\Scripts\activate
pip install -e ../../packages/shared -e ".[dev]"
python -m pytest -q
```

Erwartet: Installation ohne Fehler; pytest meldet `no tests ran` (Exit-Code 5), weil `tests/` nur `__init__.py` enthält. `.venv/` steht bereits in `.gitignore`.

- [ ] **Schritt 2: Fehlschlagende Tests für die reinen Hilfsfunktionen schreiben**

Datei `services/api-gateway/tests/test_privacy_logic.py`:

```python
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
```

- [ ] **Schritt 3: Tests laufen lassen – müssen fehlschlagen**

```powershell
python -m pytest tests/test_privacy_logic.py -q
```

Erwartet: Abbruch bei der Sammlung mit `ModuleNotFoundError: No module named 'src.privacy_logic'`.

- [ ] **Schritt 4: `privacy_logic.py` implementieren**

Datei `services/api-gateway/src/privacy_logic.py`:

```python
"""Reine Hilfsfunktionen für die Datenschutzfilter-Endpunkte (ohne DB/HTTP, unit-testbar)."""

import re
from datetime import date

CATEGORIES: tuple[str, ...] = (
    "PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN",
    "DATUM", "KENNUNG", "GESUNDHEIT", "SENSIBEL",
)
DEFAULT_CATEGORY = "PERSON"
DEFAULT_MAX_CHARS = 200_000
MIN_MAX_CHARS = 1_000
MAX_MAX_CHARS = 1_000_000
MAX_TERM_LEN = 200
MAX_IMPORT_TERMS = 5_000

REPORT_EXPIRED_MSG = (
    "Die Meldung ist abgelaufen (15 Minuten). "
    "Bitte die Anfrage erneut senden und direkt melden."
)

# Meldungs-Token nur aus URL-sicheren Zeichen — verhindert Pfad-Tricks beim Proxy
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,128}")
_HEADER_WORDS = {"begriff", "term"}


def normalize_term(term: str) -> str:
    """Vergleichsform eines Begriffs (term_norm). MUSS identisch sein mit
    _norm() im privacy-service: Leerraum zusammenfassen, dann lower()."""
    return " ".join(term.split()).lower()


def valid_token(token: str) -> bool:
    return _TOKEN_RE.fullmatch(token) is not None


def parse_allowlist_csv(text: str) -> list[tuple[str, str]]:
    """Ein Begriff je Zeile, optional ';KATEGORIE' (Standard PERSON).

    Leere Zeilen, eine Kopfzeile ('Begriff;Kategorie') und Dubletten (ohne
    Groß-/Kleinschreibung) werden übersprungen. Unbekannte Kategorien, zu lange
    Begriffe oder zu viele Zeilen → ValueError mit deutscher Meldung.
    """
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line_no, raw in enumerate(text.lstrip("﻿").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        term_part, _, cat_part = line.partition(";")
        term = term_part.strip().strip('"').strip()
        category = cat_part.strip().strip('"').strip().upper() or DEFAULT_CATEGORY
        if line_no == 1 and term.lower() in _HEADER_WORDS:
            continue
        if not term:
            continue
        if category not in CATEGORIES:
            raise ValueError(
                f"Zeile {line_no}: unbekannte Kategorie „{category}“ "
                f"(erlaubt: {', '.join(CATEGORIES)})."
            )
        if len(term) > MAX_TERM_LEN:
            raise ValueError(f"Zeile {line_no}: Begriff ist länger als {MAX_TERM_LEN} Zeichen.")
        key = normalize_term(term)
        if key in seen:
            continue
        seen.add(key)
        result.append((term, category))
    if len(result) > MAX_IMPORT_TERMS:
        raise ValueError(f"Höchstens {MAX_IMPORT_TERMS} Begriffe je Import.")
    return result


def validate_settings(enabled: bool, categories: list[str], max_chars: int) -> None:
    """Prüft die Einstellungen aus der Verwaltungs-UI; wirft ValueError (deutsch)."""
    unknown = [c for c in categories if c not in CATEGORIES]
    if unknown:
        raise ValueError(f"Unbekannte Kategorie(n): {', '.join(unknown)}.")
    if not categories:
        raise ValueError("Mindestens eine Kategorie muss aktiv sein.")
    if not MIN_MAX_CHARS <= max_chars <= MAX_MAX_CHARS:
        raise ValueError("Größengrenze muss zwischen 1.000 und 1.000.000 Zeichen liegen.")


def pick_items(items: list[dict], indices: list[int]) -> list[dict]:
    """Ausgewählte Funde per Index; ungültige Indizes ignorieren, Doppelte nur einmal."""
    picked: list[dict] = []
    seen: set[int] = set()
    for i in indices:
        if 0 <= i < len(items) and i not in seen:
            seen.add(i)
            picked.append(items[i])
    return picked


def parse_settings(raw: dict[str, str]) -> dict:
    """system_settings-Werte → Einstellungen. Fehlende Werte = sichere Standards
    (Filter an, alle Kategorien, 200.000 Zeichen)."""
    enabled = (raw.get("privacy_enabled") or "true").strip().lower() != "false"
    cats_raw = raw.get("privacy_categories")
    if cats_raw is None:
        categories = list(CATEGORIES)
    else:
        wanted = {c.strip().upper() for c in cats_raw.split(",")}
        categories = [c for c in CATEGORIES if c in wanted]
    try:
        max_chars = int(raw.get("privacy_max_chars") or DEFAULT_MAX_CHARS)
    except ValueError:
        max_chars = DEFAULT_MAX_CHARS
    return {"enabled": enabled, "categories": categories, "max_chars": max_chars}


def pivot_stats(rows: list[dict]) -> list[dict]:
    """privacy_stats-Zeilen (month, category, value) → je Monat ein Eintrag, neuester zuerst."""
    by_month: dict[date, dict[str, int]] = {}
    for r in rows:
        by_month.setdefault(r["month"], {})[r["category"]] = int(r["value"])
    return [
        {"month": m.isoformat(), "values": by_month[m]}
        for m in sorted(by_month, reverse=True)
    ]
```

- [ ] **Schritt 5: Tests und Linter laufen lassen**

```powershell
python -m pytest tests/test_privacy_logic.py -q
ruff check src/privacy_logic.py tests/test_privacy_logic.py
```

Erwartet: `24 passed` (22 Testfunktionen, eine davon mit 3 Parametern); `All checks passed!`.

- [ ] **Schritt 6: Commit**

```powershell
git add services/api-gateway/src/privacy_logic.py services/api-gateway/tests/test_privacy_logic.py
git commit -m "feat(gateway): Hilfsfunktionen für Datenschutzfilter (CSV, Einstellungen, Statistik)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Schritt 7: `config.py` und `chat.py` anpassen**

In `services/api-gateway/src/config.py` nach Zeile 23 (`    llm_service_url: str = "http://llm-service:8002"`) einfügen:

```python
    # Datenschutzfilter (nur Docker-intern erreichbar, kein veröffentlichter Port)
    privacy_service_url: str = "http://privacy-service:8010"
```

In `services/api-gateway/src/api/v1/routes/chat.py` den JSON-Body ersetzen.

Alt:

```python
                json={
                    "message": body.message,
                    "tenant_id": tenant_id,
                    "conversation_id": body.conversation_id,
                    "model": body.model,
                },
```

Neu:

```python
                json={
                    "message": body.message,
                    "tenant_id": tenant_id,
                    "conversation_id": body.conversation_id,
                    "model": body.model,
                    # Für die Fehltreffer-Meldung: der privacy-service bindet das
                    # Meldungs-Token an diesen Nutzer (Keycloak-sub)
                    "user_id": request.state.user_id,
                },
```

Prüfen:

```powershell
python -c "import ast,pathlib; ast.parse(pathlib.Path('src/api/v1/routes/chat.py').read_text(encoding='utf-8')); print('ok')"
Select-String -Path src/api/v1/routes/chat.py -Pattern '"user_id": request.state.user_id'
Select-String -Path src/config.py -Pattern 'privacy_service_url'
```

Erwartet: `ok` und je eine Fundstelle.

- [ ] **Schritt 8: Router `privacy.py` anlegen**

Datei `services/api-gateway/src/api/v1/routes/privacy.py`:

```python
"""Datenschutzfilter (Pseudonymisierung vor externen Modellen) — Gateway-Endpunkte.

Alle angemeldeten Nutzer:
- GET  /privacy/report/{token}   ersetzte Begriffe der eigenen Anfrage (15 Minuten gültig)
- POST /privacy/report/{token}   Fehltreffer melden → privacy_suggestions

Nur kv-admin:
- GET  /privacy/admin            Vorschläge, Freigabeliste, Gelerntes, Einstellungen, Statistik
- POST /privacy/suggestions/{id}/approve | reject
- POST /privacy/allowlist, DELETE /privacy/allowlist/{id}, POST /privacy/allowlist/import
- POST /privacy/learned/{id}/revoke
- PUT  /privacy/settings

COMPLIANCE: Keine Prompt-Texte, kein Mapping. Begriffe im Klartext nur in
privacy_suggestions/privacy_allowlist (Spec Abschnitt 6). Das Audit zu
privacy.suggest enthält nur die Anzahl, nie die gemeldeten Begriffe.
"""

from uuid import UUID

import httpx
from drk_shared.logging import get_logger
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ....db import plain_connection, tenant_connection
from ....privacy_logic import (
    CATEGORIES,
    REPORT_EXPIRED_MSG,
    normalize_term,
    parse_allowlist_csv,
    parse_settings,
    pick_items,
    pivot_stats,
    valid_token,
    validate_settings,
)
from .models import require_kv_admin

logger = get_logger(__name__)
router = APIRouter(prefix="/privacy", tags=["privacy"])

UNAVAILABLE_MSG = (
    "Die Datenschutzprüfung ist gerade nicht erreichbar. Bitte später erneut versuchen."
)
SETTINGS_KEYS = ("privacy_enabled", "privacy_categories", "privacy_max_chars")

_UPSERT_SUGGESTION = """
    INSERT INTO privacy_suggestions (term, term_norm, category, reason)
    VALUES ($1, $2, $3, NULLIF($4, ''))
    ON CONFLICT (term_norm, category) DO UPDATE
    SET count = privacy_suggestions.count + 1,
        updated_at = now(),
        status = CASE WHEN privacy_suggestions.status = 'abgelehnt' THEN 'offen'
                      ELSE privacy_suggestions.status END
"""
_COUNT_REPORT = """
    INSERT INTO privacy_stats (month, category, value)
    VALUES (date_trunc('month', now())::date, '_reports', 1)
    ON CONFLICT (month, category) DO UPDATE SET value = privacy_stats.value + 1
"""
_UPSERT_ALLOW_ADMIN = """
    INSERT INTO privacy_allowlist (term, term_norm, category, source, status, created_by)
    VALUES ($1, $2, $3, 'admin', 'aktiv', $4)
    ON CONFLICT (term_norm) DO UPDATE
    SET status = 'aktiv', source = 'admin', category = EXCLUDED.category
"""
_UPSERT_SETTING = """
    INSERT INTO system_settings (key, value, updated_at, updated_by)
    VALUES ($1, $2, now(), $3)
    ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = now(), updated_by = $3
"""


async def _audit(request: Request, action: str, object_id: str, info: str) -> None:
    async with tenant_connection(request.state.tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO audit_log (tenant_id, actor, action, object_type, object_id, info)
            VALUES ($1, $2, $3, 'privacy', $4, $5)
            """,
            request.state.tenant_id, request.state.user_id or "", action, object_id, info,
        )


async def _fetch_report(request: Request, token: str) -> list[dict]:
    """Funde einer Anfrage vom privacy-service — nur für denselben Nutzer (user_id)."""
    if not valid_token(token):
        raise HTTPException(status_code=404, detail=REPORT_EXPIRED_MSG)
    base = request.app.state.settings.privacy_service_url
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{base}/report/{token}",
                params={"user_id": request.state.user_id or ""},
            )
    except httpx.HTTPError as e:
        logger.info("privacy.report.unreachable", error=type(e).__name__)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MSG) from None
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail=REPORT_EXPIRED_MSG)
    if resp.status_code != 200:
        logger.info("privacy.report.failed", status=resp.status_code)
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MSG)
    return list(resp.json().get("items", []))


# ── Fehltreffer melden (alle angemeldeten Nutzer) ─────────────────────────────

@router.get("/report/{token}")
async def get_report(token: str, request: Request):
    return {"items": await _fetch_report(request, token)}


class ReportRequest(BaseModel):
    indices: list[int] = Field(default_factory=list, max_length=500)
    reason: str = Field(default="", max_length=500)


@router.post("/report/{token}")
async def submit_report(token: str, body: ReportRequest, request: Request):
    items = pick_items(await _fetch_report(request, token), body.indices)
    if not items:
        raise HTTPException(status_code=422, detail="Bitte mindestens einen Begriff auswählen.")
    reason = body.reason.strip()
    async with plain_connection() as conn:
        async with conn.transaction():
            for item in items:
                term = str(item["term"]).strip()
                await conn.execute(
                    _UPSERT_SUGGESTION, term, normalize_term(term), item["category"], reason
                )
            await conn.execute(_COUNT_REPORT)
    # AUDIT: nur die Anzahl — die Begriffe selbst stehen nur in privacy_suggestions
    await _audit(request, "privacy.suggest", "report", f"{len(items)} Begriff(e) gemeldet")
    logger.info("privacy.suggest", count=len(items))
    return {"submitted": len(items)}


# ── Verwaltung (kv-admin) ─────────────────────────────────────────────────────

@router.get("/admin")
async def admin_overview(request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        # Datensparsamkeit (Spec Abschnitt 6): abgelehnte Vorschläge nach 30 Tagen löschen
        await conn.execute(
            "DELETE FROM privacy_suggestions "
            "WHERE status = 'abgelehnt' AND updated_at < now() - interval '30 days'"
        )
        suggestions = await conn.fetch(
            "SELECT id, term, category, reason, count, created_at, updated_at "
            "FROM privacy_suggestions WHERE status = 'offen' "
            "ORDER BY count DESC, updated_at DESC"
        )
        allowlist = await conn.fetch(
            "SELECT id, term, category, source, created_at FROM privacy_allowlist "
            "WHERE source IN ('admin', 'suggestion') AND status = 'aktiv' ORDER BY term_norm"
        )
        learned = await conn.fetch(
            "SELECT id, term, category, status, created_at FROM privacy_allowlist "
            "WHERE source = 'learned' ORDER BY status, term_norm"
        )
        settings_rows = await conn.fetch(
            "SELECT key, value FROM system_settings WHERE key = ANY($1::text[])",
            list(SETTINGS_KEYS),
        )
        stats_rows = await conn.fetch(
            "SELECT month, category, value FROM privacy_stats "
            "WHERE month >= (date_trunc('month', now()) - interval '11 months')::date"
        )
    return {
        "suggestions": [dict(r) for r in suggestions],
        "allowlist": [dict(r) for r in allowlist],
        "learned": [dict(r) for r in learned],
        "settings": parse_settings({r["key"]: r["value"] for r in settings_rows}),
        "stats": pivot_stats([dict(r) for r in stats_rows]),
    }


@router.post("/suggestions/{suggestion_id}/approve")
async def approve_suggestion(suggestion_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "UPDATE privacy_suggestions SET status = 'freigegeben', updated_at = now() "
                "WHERE id = $1 RETURNING term, term_norm, category",
                suggestion_id,
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Vorschlag nicht gefunden.")
            await conn.execute(
                """
                INSERT INTO privacy_allowlist
                    (term, term_norm, category, source, status, created_by)
                VALUES ($1, $2, $3, 'suggestion', 'aktiv', $4)
                ON CONFLICT (term_norm) DO UPDATE SET status = 'aktiv', source = 'suggestion'
                """,
                row["term"], row["term_norm"], row["category"], request.state.user_id or "",
            )
    await _audit(
        request, "privacy.allowlist", str(suggestion_id),
        f"Vorschlag freigegeben: {row['term']} ({row['category']})",
    )
    return {"id": str(suggestion_id), "status": "freigegeben"}


@router.post("/suggestions/{suggestion_id}/reject")
async def reject_suggestion(suggestion_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "UPDATE privacy_suggestions SET status = 'abgelehnt', updated_at = now() "
            "WHERE id = $1 RETURNING id",
            suggestion_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Vorschlag nicht gefunden.")
    # Kein Begriff im Audit: ein abgelehnter Vorschlag kann ein echter Personenname sein
    await _audit(request, "privacy.allowlist", str(suggestion_id), "Vorschlag abgelehnt")
    return {"id": str(suggestion_id), "status": "abgelehnt"}


class AllowlistRequest(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    category: str = "PERSON"


@router.post("/allowlist")
async def add_allowlist(body: AllowlistRequest, request: Request):
    require_kv_admin(request)
    term = body.term.strip()
    category = body.category.strip().upper()
    if not term:
        raise HTTPException(status_code=422, detail="Bitte einen Begriff eingeben.")
    if category not in CATEGORIES:
        raise HTTPException(status_code=422, detail=f"Unbekannte Kategorie: {category}.")
    async with plain_connection() as conn:
        await conn.execute(
            _UPSERT_ALLOW_ADMIN, term, normalize_term(term), category,
            request.state.user_id or "",
        )
        entry_id = await conn.fetchval(
            "SELECT id FROM privacy_allowlist WHERE term_norm = $1", normalize_term(term)
        )
    await _audit(request, "privacy.allowlist", str(entry_id), f"hinzugefügt: {term} ({category})")
    return {"id": str(entry_id)}


@router.delete("/allowlist/{entry_id}")
async def remove_allowlist(entry_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "DELETE FROM privacy_allowlist "
            "WHERE id = $1 AND source IN ('admin', 'suggestion') RETURNING term",
            entry_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
    await _audit(request, "privacy.allowlist", str(entry_id), f"entfernt: {row['term']}")
    return {"deleted": str(entry_id)}


class ImportRequest(BaseModel):
    csv: str = Field(max_length=500_000)


@router.post("/allowlist/import")
async def import_allowlist(body: ImportRequest, request: Request):
    require_kv_admin(request)
    try:
        entries = parse_allowlist_csv(body.csv)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if not entries:
        raise HTTPException(status_code=422, detail="Keine Begriffe gefunden.")
    actor = request.state.user_id or ""
    async with plain_connection() as conn:
        async with conn.transaction():
            await conn.executemany(
                _UPSERT_ALLOW_ADMIN,
                [(term, normalize_term(term), cat, actor) for term, cat in entries],
            )
    await _audit(
        request, "privacy.allowlist", "import", f"CSV-Import: {len(entries)} Begriff(e)"
    )
    return {"imported": len(entries)}


@router.post("/learned/{entry_id}/revoke")
async def revoke_learned(entry_id: UUID, request: Request):
    require_kv_admin(request)
    async with plain_connection() as conn:
        row = await conn.fetchrow(
            "UPDATE privacy_allowlist SET status = 'widerrufen' "
            "WHERE id = $1 AND source = 'learned' RETURNING id",
            entry_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
    # Kein Name im Audit: zurückgenommen wird gerade, weil es eine private Person sein kann
    await _audit(
        request, "privacy.learned_revoke", str(entry_id),
        "Einstufung 'öffentlich' zurückgenommen — Name wird künftig ersetzt",
    )
    return {"id": str(entry_id), "status": "widerrufen"}


class PrivacySettingsRequest(BaseModel):
    enabled: bool
    categories: list[str]
    max_chars: int


@router.put("/settings")
async def update_settings(body: PrivacySettingsRequest, request: Request):
    require_kv_admin(request)
    try:
        validate_settings(body.enabled, body.categories, body.max_chars)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    categories = [c for c in CATEGORIES if c in body.categories]
    values = {
        "privacy_enabled": "true" if body.enabled else "false",
        "privacy_categories": ",".join(categories),
        "privacy_max_chars": str(body.max_chars),
    }
    async with plain_connection() as conn:
        async with conn.transaction():
            for key, value in values.items():
                await conn.execute(_UPSERT_SETTING, key, value, request.state.user_id or "")
    await _audit(
        request, "privacy.config", "settings",
        f"Filter aktiv: {body.enabled} | Kategorien: {', '.join(categories)} "
        f"| Größengrenze: {body.max_chars}"
        + ("" if body.enabled else " | EXTERNE MODELLE GESPERRT"),
    )
    logger.info("privacy.config", enabled=body.enabled, categories=len(categories))
    return {"enabled": body.enabled, "categories": categories, "max_chars": body.max_chars}
```

Hinweis zur Import-Reihenfolge: ruff (Regel `I`) behandelt `drk_shared` als Drittanbieter-Paket und sortiert es deshalb alphabetisch zwischen `httpx` und `fastapi` ein. Bestehende Dateien wie `models.py` setzen es in einen eigenen Block; neue Dateien folgen ruff.

- [ ] **Schritt 9: Router in `main.py` registrieren**

In `services/api-gateway/src/main.py` den Import ersetzen.

Alt:

```python
from .api.v1.routes import (
    audit, chat, elo, health, kbs, ldap_routes, models, rag, settings_routes,
    system, users,
)
```

Neu:

```python
from .api.v1.routes import (
    audit, chat, elo, health, kbs, ldap_routes, models, privacy, rag, settings_routes,
    system, users,
)
```

Nach Zeile 70 (`app.include_router(kbs.router, prefix="/api/v1")`) einfügen:

```python
app.include_router(privacy.router, prefix="/api/v1")
```

- [ ] **Schritt 10: Import- und Routenprüfung (ohne DB)**

```powershell
python -c "from src.api.v1.routes import privacy; print(sorted((r.path, ','.join(sorted(r.methods))) for r in privacy.router.routes))"
ruff check src/api/v1/routes/privacy.py
python -m pytest -q
```

Erwartet (eine Zeile, hier umbrochen):

```
[('/privacy/admin', 'GET'), ('/privacy/allowlist', 'POST'), ('/privacy/allowlist/import', 'POST'),
 ('/privacy/allowlist/{entry_id}', 'DELETE'), ('/privacy/learned/{entry_id}/revoke', 'POST'),
 ('/privacy/report/{token}', 'GET'), ('/privacy/report/{token}', 'POST'),
 ('/privacy/settings', 'PUT'), ('/privacy/suggestions/{suggestion_id}/approve', 'POST'),
 ('/privacy/suggestions/{suggestion_id}/reject', 'POST')]
```

Dazu `All checks passed!` und `24 passed`. `src.main` wird hier bewusst nicht importiert: `Settings()` verlangt beim Import die Keycloak-Umgebungsvariablen. Die Endpunkte werden nach dem Deployment in **Task 13, Schritt 13** gegen die laufende Datenbank geprüft (curl-Befehle stehen dort vollständig).

- [ ] **Schritt 11: Commit**

```powershell
git add services/api-gateway/src/config.py services/api-gateway/src/main.py services/api-gateway/src/api/v1/routes/chat.py services/api-gateway/src/api/v1/routes/privacy.py
git commit -m "feat(gateway): Endpunkte für Datenschutzfilter und user_id an llm-service" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Verwaltungs-UI – Seite „Datenschutzfilter“ und Meldeseite

**Files:**
- Modify: `services/api-gateway/src/static/admin/index.html`
  - `:32` CSS (Badge-Farben)
  - `:81` Navigation (neuer Tab nach `tab-settings`)
  - `:457-458` zwei neue `<section>` vor `</main>`
  - `:567` Token-Übernahme vor dem Laden des Keycloak-Adapters
  - `:575-597` `init()`
  - `:685-690` `show()`
  - `:1799-1800` neue Funktionen vor `</script>`
- Create: `services/api-gateway/tests/test_admin_ui_privacy.py`

**Interfaces:**
- Consumes: Gateway-Endpunkte aus Task 11 (`/api/v1/privacy/...`); vorhandene Helfer `api(path, opts)`, `esc(t)`, `msg(text, isError)`, `fmtDate(d)`, `badge(st)`, `hasRole(r)`, `loadAudit()`; CSS-Klassen `card`, `msg ok/err`, `small ok/no`, `primary`, `acl-row`, `fld`, `muted`, `hidden`, `edit`.
- Produces:
  - Tab `#tab-privacy` „🔒 Datenschutzfilter“ (nur `kv-admin`), Ansicht `#view-privacy`
  - Meldeseite `#view-report`, aufgerufen über `/admin/#meldung=<token>` (alle angemeldeten Nutzer)
  - JS-Funktionen: `loadPrivacy()`, `decideSuggestion(id, action)`, `addAllow()`, `removeAllow(id)`, `importAllow()`, `revokeLearned(id)`, `pvToggleEnabled(cb)`, `savePrivacySettings()`, `loadReport(token)`, `sendReport()`; Konstanten `REPORT_TOKEN`, `PV_CATS`, `CAT_LABELS`, `REPORT_EXPIRED`

Wichtiges Detail zum Login: `kc.init({onLoad: "login-required"})` leitet nicht angemeldete Nutzer zu Keycloak um und nimmt dabei `location.href` samt Fragment als Rücksprungadresse. Weil keycloak-js das Fragment selbst für die Login-Antwort nutzt, kann `#meldung=…` verloren gehen. Das Token wird deshalb **vor** dem Login in `sessionStorage` gesichert, und im Meldemodus wird die Rücksprungadresse ohne Fragment übergeben.

- [ ] **Schritt 1: Fehlschlagenden Strukturtest schreiben**

Datei `services/api-gateway/tests/test_admin_ui_privacy.py`:

```python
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
```

- [ ] **Schritt 2: Test laufen lassen – muss fehlschlagen**

```powershell
cd services/api-gateway
.venv\Scripts\activate
python -m pytest tests/test_admin_ui_privacy.py -q
```

Erwartet: `7 failed`, z. B. `AssertionError: tab-privacy`.

- [ ] **Schritt 3: CSS und Navigation ergänzen**

CSS: nach Zeile 32

```css
  .b-publiziert { background: #cce5ff; } .b-ready { background: #d4edda; }
```

einfügen:

```css
  .b-aktiv { background: #d4edda; } .b-widerrufen { background: #f8d7da; }
```

Navigation: nach Zeile 81

```html
  <button id="tab-settings" onclick="show('settings')">⚙️ Einstellungen</button>
```

einfügen:

```html
  <button id="tab-privacy" onclick="show('privacy')">🔒 Datenschutzfilter</button>
```

- [ ] **Schritt 4: Ansichten `view-privacy` und `view-report` einfügen**

Vor `</main>` (Zeile 458), also direkt nach diesen Zeilen:

```html
        nur gegen ein Test-Archiv ohne echte Sozialdaten.</p>
    </div>
  </section>
```

einfügen:

```html

  <!-- ================= Datenschutzfilter (nur kv-admin) ================= -->
  <section id="view-privacy" class="hidden">
    <div id="pv-off-warning" class="msg err hidden">
      ⚠️ Der Datenschutzfilter ist <strong>ausgeschaltet</strong>. Externe Modelle
      (OpenAI, Anthropic) sind gesperrt, bis er wieder eingeschaltet wird.
    </div>

    <div class="card">
      <h2>Vorschläge (gemeldete Fehltreffer)</h2>
      <p class="muted" style="margin-bottom:12px">
        Nutzer melden Begriffe, die vor dem Versand an ein externes Modell zu Unrecht
        ersetzt wurden (z. B. Komponisten, Werktitel). <strong>Freigeben</strong> setzt
        den Begriff auf die Freigabeliste; er wird dann für alle nicht mehr ersetzt.
        Abgelehnte Vorschläge werden nach 30 Tagen gelöscht.</p>
      <table><thead><tr><th>Begriff</th><th>Kategorie</th><th>Grund</th><th>Meldungen</th>
        <th>Zuletzt</th><th>Aktionen</th></tr></thead>
      <tbody id="pv-suggestions"></tbody></table>
    </div>

    <div class="card">
      <h2>Freigabeliste</h2>
      <p class="muted" style="margin-bottom:12px">
        Begriffe auf dieser Liste werden nie ersetzt, in allen Kategorien (z. B. Namen
        historischer Persönlichkeiten, Werktitel, Spielstätten).</p>
      <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:12px">
        <input id="pv-term" maxlength="200" placeholder="Begriff, z. B. Johannes Brahms"
               style="flex:1; min-width:220px; padding:8px 11px; border:1px solid var(--rand); border-radius:5px">
        <select id="pv-cat"
                style="padding:8px 11px; border:1px solid var(--rand); border-radius:5px"></select>
        <button class="primary" onclick="addAllow()">Hinzufügen</button>
      </div>
      <table><thead><tr><th>Begriff</th><th>Kategorie</th><th>Herkunft</th><th>Seit</th>
        <th>Aktionen</th></tr></thead>
      <tbody id="pv-allow"></tbody></table>
      <details style="margin-top:14px">
        <summary style="cursor:pointer">CSV-Import</summary>
        <p class="muted" style="margin-top:8px">
          Ein Begriff pro Zeile, optional mit Kategorie: <code>Johannes Brahms;PERSON</code>.
          Ohne Kategorie gilt PERSON. Leere und doppelte Zeilen werden übersprungen.</p>
        <textarea class="edit" id="pv-csv" style="min-height:120px"
                  placeholder="Johannes Brahms&#10;Großes Haus;ADRESSE"></textarea>
        <button class="small" style="margin-top:8px" onclick="importAllow()">Importieren</button>
      </details>
    </div>

    <div class="card">
      <h2>Automatisch gelernt (öffentliche Personen)</h2>
      <p class="muted" style="margin-bottom:12px">
        Namen, die das lokale Modell als historische oder allgemein bekannte
        Persönlichkeit eingestuft hat. <strong>Zurücknehmen</strong>: Der Name wird
        künftig immer ersetzt; der Eintrag bleibt als „widerrufen“ stehen.</p>
      <table><thead><tr><th>Name</th><th>Status</th><th>Gelernt am</th><th>Aktionen</th></tr></thead>
      <tbody id="pv-learned"></tbody></table>
    </div>

    <div class="card">
      <h2>Einstellungen</h2>
      <label style="display:flex; align-items:center; gap:8px; margin-bottom:6px">
        <input type="checkbox" id="pv-enabled" onchange="pvToggleEnabled(this)">
        <strong>Datenschutzfilter eingeschaltet</strong></label>
      <p class="muted" style="margin-bottom:10px">
        Ausgeschaltet = externe Modelle sind gesperrt. Ohne Prüfung geht nichts nach außen.</p>
      <div class="muted">Zu ersetzende Kategorien</div>
      <div class="acl-row" id="pv-cats"></div>
      <label class="fld" style="max-width:280px"><span>Größengrenze (Zeichen, 1.000–1.000.000)</span>
        <input type="number" id="pv-max" min="1000" max="1000000" step="1000"></label>
      <button class="primary" style="margin-top:12px" onclick="savePrivacySettings()">Speichern</button>
    </div>

    <div class="card">
      <h2>Statistik (letzte 12 Monate)</h2>
      <p class="muted" style="margin-bottom:12px">Nur Anzahlen – keine Inhalte, keine Namen.</p>
      <div style="overflow-x:auto">
        <table><thead id="pv-stats-head"></thead><tbody id="pv-stats"></tbody></table>
      </div>
    </div>
  </section>

  <!-- ================= Fehltreffer melden (alle angemeldeten Nutzer) ================= -->
  <section id="view-report" class="hidden">
    <div class="card">
      <h2>🔒 Fehltreffer des Datenschutzfilters melden</h2>
      <div id="report-body"><p class="muted">Wird geladen …</p></div>
    </div>
  </section>
```

- [ ] **Schritt 5: Token vor dem Login sichern, `init()` und `show()` anpassen**

Vor Zeile 567 (`// Keycloak-Adapter vom lokalen Keycloak laden (offline-fähig)`) einfügen:

```js
// Fehltreffer-Meldung: /admin/#meldung=<token>. Token VOR dem Keycloak-Login
// sichern — der Login-Redirect nutzt das URL-Fragment selbst und kann es verlieren.
const REPORT_TOKEN = (() => {
  const m = location.hash.match(/^#meldung=([A-Za-z0-9_-]{8,128})$/);
  if (m) { sessionStorage.setItem("meldung", m[1]); return m[1]; }
  return sessionStorage.getItem("meldung");
})();

```

Die Funktion `init()` (Zeilen 575–597) vollständig ersetzen durch:

```js
function init() {
  kc = new Keycloak({ url: keycloakUrl, realm: C.realm, clientId: C.clientId });
  const initOpts = { onLoad: "login-required", pkceMethod: "S256", checkLoginIframe: false };
  // Meldemodus: Rücksprung ohne Fragment (Token liegt in sessionStorage)
  if (REPORT_TOKEN) initOpts.redirectUri = location.origin + location.pathname;
  kc.init(initOpts)
    .then(() => {
      document.getElementById("username").textContent =
        kc.tokenParsed.preferred_username || kc.tokenParsed.sub;
      if (!hasRole("kv-admin")) {
        document.getElementById("tab-users").style.display = "none";
        document.getElementById("tab-audit").style.display = "none";
        document.getElementById("tab-settings").style.display = "none";
        document.getElementById("tab-privacy").style.display = "none";
      }
      if (REPORT_TOKEN) {
        // Meldeseite für alle Nutzer: nur diese Ansicht, keine Verwaltungsdaten laden
        document.querySelector("nav").style.display = "none";
        show("report");
        loadReport(REPORT_TOKEN);
        return;
      }
      // Gruppen zuerst laden — Checkboxen, Filter und Rollen-Labels hängen davon ab
      loadGroups().then(() => {
        loadDocs(); loadKbs();
        if (hasRole("kv-admin")) {
          loadUsers(); loadAudit(); loadHostname(); loadStatus();
          loadModels(); loadOllama(); loadKeyStatus(); loadSmtp(); loadBackup(); loadEvents(); loadLdap(); loadElo();
          refreshLogos(); loadPrivacy();
        }
      });
    })
    .catch(() => msg("Anmeldung fehlgeschlagen.", true));
}
```

Die Funktion `show()` (Zeilen 685–690) vollständig ersetzen durch:

```js
function show(view) {
  for (const v of ["docs", "users", "audit", "settings", "privacy", "report"]) {
    document.getElementById("view-" + v).classList.toggle("hidden", v !== view);
    // Die Meldeseite hat keinen Tab
    const tab = document.getElementById("tab-" + v);
    if (tab) tab.classList.toggle("active", v === view);
  }
}
```

- [ ] **Schritt 6: JS-Funktionen ergänzen**

Am Dateiende nach `loadAudit()`, also zwischen

```js
  } catch (e) { msg("Protokoll laden fehlgeschlagen: " + e.message, true); }
}
```

und `</script>` (Zeile 1800), einfügen:

```js

// ---------- Datenschutzfilter (kv-admin) ----------
const PV_CATS = ["PERSON", "EMAIL", "TELEFON", "ADRESSE", "IBAN", "DATUM", "KENNUNG",
  "GESUNDHEIT", "SENSIBEL"];
const CAT_LABELS = {
  PERSON: "Person", EMAIL: "E-Mail", TELEFON: "Telefon/Fax", ADRESSE: "Anschrift",
  IBAN: "IBAN/Konto", DATUM: "Geburtsdatum", KENNUNG: "Kennnummer",
  GESUNDHEIT: "Gesundheit", SENSIBEL: "Sonstige Art. 9",
};
const JSON_HDR = { "Content-Type": "application/json" };
let pvData = null;

function catLabel(c) { return CAT_LABELS[c] || c; }

async function loadPrivacy() {
  try { pvData = await api("/api/v1/privacy/admin"); }
  catch (e) { msg("Datenschutzfilter laden fehlgeschlagen: " + e.message, true); return; }
  const d = pvData;

  document.getElementById("pv-suggestions").innerHTML = d.suggestions.map(s => `<tr>
      <td>${esc(s.term)}</td><td>${esc(catLabel(s.category))}</td>
      <td>${esc(s.reason || "")}</td><td>${Number(s.count)}</td>
      <td>${fmtDate(s.updated_at)}</td>
      <td><button class="small ok" onclick="decideSuggestion('${esc(s.id)}', 'approve')">Freigeben</button>
          <button class="small no" onclick="decideSuggestion('${esc(s.id)}', 'reject')">Ablehnen</button></td>
    </tr>`).join("") || `<tr><td colspan="6" class="muted">Keine offenen Vorschläge.</td></tr>`;

  const SOURCE = { admin: "Verwaltung", suggestion: "Meldung" };
  document.getElementById("pv-allow").innerHTML = d.allowlist.map(a => `<tr>
      <td>${esc(a.term)}</td><td>${esc(catLabel(a.category))}</td>
      <td>${esc(SOURCE[a.source] || a.source)}</td><td>${fmtDate(a.created_at)}</td>
      <td><button class="small no" onclick="removeAllow('${esc(a.id)}')">Entfernen</button></td>
    </tr>`).join("") || `<tr><td colspan="5" class="muted">Die Freigabeliste ist leer.</td></tr>`;

  document.getElementById("pv-learned").innerHTML = d.learned.map(l => `<tr>
      <td>${esc(l.term)}</td><td>${badge(l.status)}</td><td>${fmtDate(l.created_at)}</td>
      <td>${l.status === "aktiv"
        ? `<button class="small no" onclick="revokeLearned('${esc(l.id)}')">Zurücknehmen</button>`
        : ""}</td>
    </tr>`).join("") || `<tr><td colspan="4" class="muted">Noch keine automatisch gelernten Einträge.</td></tr>`;

  const sel = document.getElementById("pv-cat");
  if (!sel.options.length) {
    sel.innerHTML = PV_CATS.map(c => `<option value="${c}">${esc(catLabel(c))}</option>`).join("");
  }
  document.getElementById("pv-enabled").checked = d.settings.enabled;
  document.getElementById("pv-off-warning").classList.toggle("hidden", d.settings.enabled);
  document.getElementById("pv-cats").innerHTML = PV_CATS.map(c => `<label>
      <input type="checkbox" value="${c}" ${d.settings.categories.includes(c) ? "checked" : ""}>
      ${esc(catLabel(c))}</label>`).join("");
  document.getElementById("pv-max").value = d.settings.max_chars;

  const COLS = [["_requests", "Externe Anfragen"], ["_with_findings", "davon mit Funden"],
    ...PV_CATS.map(c => [c, catLabel(c)]), ["_reports", "Fehltreffer-Meldungen"]];
  document.getElementById("pv-stats-head").innerHTML =
    `<tr><th>Monat</th>${COLS.map(([, label]) => `<th>${esc(label)}</th>`).join("")}</tr>`;
  document.getElementById("pv-stats").innerHTML = d.stats.map(s => `<tr>
      <td>${esc(new Date(s.month + "T00:00:00").toLocaleDateString("de-DE",
        { month: "long", year: "numeric" }))}</td>
      ${COLS.map(([k]) => `<td>${Number(s.values[k] || 0)}</td>`).join("")}
    </tr>`).join("") || `<tr><td colspan="${COLS.length + 1}" class="muted">Noch keine Daten.</td></tr>`;
}

async function decideSuggestion(id, action) {
  try {
    await api(`/api/v1/privacy/suggestions/${id}/${action}`, { method: "POST" });
    msg(action === "approve"
      ? "Begriff freigegeben – er wird künftig nicht mehr ersetzt."
      : "Vorschlag abgelehnt.");
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

async function addAllow() {
  const term = document.getElementById("pv-term").value.trim();
  const category = document.getElementById("pv-cat").value;
  if (!term) return msg("Bitte einen Begriff eingeben.", true);
  try {
    await api("/api/v1/privacy/allowlist", {
      method: "POST", headers: JSON_HDR, body: JSON.stringify({ term, category }),
    });
    document.getElementById("pv-term").value = "";
    msg(`„${term}“ steht jetzt auf der Freigabeliste.`);
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

async function removeAllow(id) {
  const entry = pvData.allowlist.find(x => x.id === id);
  if (!confirm(`„${entry ? entry.term : ""}“ von der Freigabeliste entfernen?\n\n`
      + "Der Begriff wird danach wieder ersetzt.")) return;
  try {
    await api(`/api/v1/privacy/allowlist/${id}`, { method: "DELETE" });
    msg("Eintrag entfernt.");
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

async function importAllow() {
  const csv = document.getElementById("pv-csv").value;
  if (!csv.trim()) return msg("Bitte zuerst Begriffe einfügen.", true);
  try {
    const r = await api("/api/v1/privacy/allowlist/import", {
      method: "POST", headers: JSON_HDR, body: JSON.stringify({ csv }),
    });
    document.getElementById("pv-csv").value = "";
    msg(`${r.imported} Begriff(e) importiert.`);
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

async function revokeLearned(id) {
  const entry = pvData.learned.find(x => x.id === id);
  if (!confirm(`Einstufung „öffentlich“ für „${entry ? entry.term : ""}“ zurücknehmen?\n\n`
      + "Der Name wird danach immer ersetzt.")) return;
  try {
    await api(`/api/v1/privacy/learned/${id}/revoke`, { method: "POST" });
    msg("Einstufung zurückgenommen – der Name wird künftig ersetzt.");
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

function pvToggleEnabled(cb) {
  if (!cb.checked && !confirm("Datenschutzfilter ausschalten?\n\n"
      + "Externe Modelle werden dann gesperrt, bis der Filter wieder eingeschaltet ist.")) {
    cb.checked = true;
  }
}

async function savePrivacySettings() {
  const enabled = document.getElementById("pv-enabled").checked;
  const categories = [...document.querySelectorAll("#pv-cats input:checked")].map(c => c.value);
  const max_chars = parseInt(document.getElementById("pv-max").value, 10);
  if (!categories.length) return msg("Bitte mindestens eine Kategorie aktivieren.", true);
  if (!Number.isInteger(max_chars)) return msg("Bitte eine Größengrenze als Zahl angeben.", true);
  try {
    await api("/api/v1/privacy/settings", {
      method: "PUT", headers: JSON_HDR, body: JSON.stringify({ enabled, categories, max_chars }),
    });
    msg(enabled ? "Einstellungen gespeichert."
      : "Einstellungen gespeichert – Filter aus, externe Modelle sind gesperrt.");
    loadPrivacy(); loadAudit();
  } catch (e) { msg(e.message, true); }
}

// ---------- Fehltreffer melden (alle angemeldeten Nutzer) ----------
const REPORT_EXPIRED = "Die Meldung ist abgelaufen (15 Minuten). Bitte die Anfrage erneut senden und direkt melden.";
let reportItems = [];

async function loadReport(token) {
  sessionStorage.removeItem("meldung");   // nur einmal anzeigen
  const box = document.getElementById("report-body");
  try {
    reportItems = (await api(`/api/v1/privacy/report/${encodeURIComponent(token)}`)).items || [];
  } catch (e) {
    box.innerHTML = `<div class="msg err">${esc(e.message === "HTTP 404" ? REPORT_EXPIRED : e.message)}</div>`;
    return;
  }
  if (!reportItems.length) {
    box.innerHTML = `<p>In dieser Anfrage wurden keine Angaben ersetzt – es gibt nichts zu melden.</p>`;
    return;
  }
  box.innerHTML = `
    <p style="margin-bottom:10px">Diese Angaben wurden vor dem Versand an das externe Modell
      ersetzt. Bitte die Begriffe ankreuzen, die <strong>nicht</strong> hätten ersetzt werden
      müssen (z. B. bekannte Persönlichkeiten, Werktitel, Spielstätten).</p>
    <div class="acl-row" style="flex-direction:column; gap:8px">
      ${reportItems.map((it, i) => `<label><input type="checkbox" value="${i}">
        ${esc(it.term)} <span class="muted">(${esc(catLabel(it.category))})</span></label>`).join("")}
    </div>
    <label class="fld" style="max-width:560px"><span>Grund (optional)</span>
      <input type="text" id="report-reason" maxlength="500"
             placeholder="z. B. Komponist, keine Person aus dem Haus"></label>
    <p class="muted" style="margin-top:10px">Die Administration prüft die Meldung. Erst nach
      der Freigabe werden die Begriffe für alle nicht mehr ersetzt.</p>
    <button class="primary" id="report-send" style="margin-top:12px"
            onclick="sendReport()">Meldung absenden</button>`;
}

async function sendReport() {
  const indices = [...document.querySelectorAll("#report-body input[type=checkbox]:checked")]
    .map(c => Number(c.value));
  if (!indices.length) return msg("Bitte mindestens einen Begriff ankreuzen.", true);
  const btn = document.getElementById("report-send");
  btn.disabled = true;
  try {
    await api(`/api/v1/privacy/report/${encodeURIComponent(REPORT_TOKEN)}`, {
      method: "POST", headers: JSON_HDR,
      body: JSON.stringify({ indices, reason: document.getElementById("report-reason").value.trim() }),
    });
    const thanks = "Danke – der Vorschlag wurde an die Administration übermittelt.";
    msg(thanks);
    document.getElementById("report-body").innerHTML =
      `<div class="msg ok">${esc(thanks)}</div>
       <p class="muted">Sie können dieses Fenster jetzt schließen.</p>`;
  } catch (e) {
    msg(e.message, true);
    btn.disabled = false;
  }
}
```

Hinweise zur Sicherheit: Alle Werte aus der API gehen durch `esc()`. `msg()` setzt `textContent`, und die IDs in `onclick` sind UUIDs aus der Datenbank, zusätzlich mit `esc()` maskiert.

- [ ] **Schritt 7: Tests und JS-Syntaxprüfung**

```powershell
python -m pytest tests/test_admin_ui_privacy.py tests/test_privacy_logic.py -q
python -c "import re,pathlib,tempfile,os; h=pathlib.Path('src/static/admin/index.html').read_text(encoding='utf-8'); js='\n'.join(re.findall(r'<script>(.*?)</script>', h, re.S)); p=os.path.join(tempfile.gettempdir(),'admin_inline.js'); open(p,'w',encoding='utf-8').write(js); print(p)"
node --check "$env:TEMP\admin_inline.js"
```

Erwartet: `31 passed` (7 UI- und 24 Logik-Tests); der Python-Befehl gibt den Pfad aus; `node --check` endet ohne Ausgabe mit Exit-Code 0. Bei einem Syntaxfehler nennt node Zeile und Spalte in `admin_inline.js`.

- [ ] **Schritt 8: Commit**

```powershell
git add services/api-gateway/src/static/admin/index.html services/api-gateway/tests/test_admin_ui_privacy.py
git commit -m "feat(admin-ui): Seite Datenschutzfilter und Fehltreffer-Meldeseite" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Schritt 9: Browser-Checkliste auf dem GX10 (nach Task 13, Schritte 7–10)**

Voraussetzung: Das Deployment aus Task 13 ist abgeschlossen. Diese Prüfung wird in **Task 13, Schritt 15** aufgerufen. Browser: `http://192.168.168.12:8000/admin`, danach Strg+F5.

Als **kv-admin**:
1. Der Tab „🔒 Datenschutzfilter“ ist sichtbar. Anklicken zeigt fünf Karten: Vorschläge, Freigabeliste, Automatisch gelernt, Einstellungen, Statistik.
2. Die Statistik hat die Spalten Monat, Externe Anfragen, davon mit Funden, die neun Kategorien und Fehltreffer-Meldungen. Nach den Tests aus Task 13 steht der aktuelle Monat mit Werten > 0 in der Tabelle.
3. Freigabeliste: „E2E UI-Begriff“ mit Kategorie „Anschrift“ → Hinzufügen. Erwartet: grüne Meldung, die Zeile erscheint mit Herkunft „Verwaltung“. „Entfernen“ zeigt eine Rückfrage → OK → die Zeile verschwindet.
4. CSV-Import mit drei Zeilen `E2E UI A`, `e2e ui a`, `E2E UI B;DICHTER` → Importieren. Erwartet: rote Meldung „Zeile 3: unbekannte Kategorie „DICHTER“ …“. Danach Zeile 3 zu `E2E UI B;ADRESSE` korrigieren → „2 Begriff(e) importiert.“ Beide Einträge wieder entfernen.
5. Einstellungen: Häkchen „Datenschutzfilter eingeschaltet“ entfernen. Erwartet: Rückfrage mit dem Text „Externe Modelle werden dann gesperrt …“. „Abbrechen“ → das Häkchen ist wieder gesetzt. Größengrenze `500` → Speichern → rote Meldung „Größengrenze muss zwischen 1.000 und 1.000.000 Zeichen liegen.“ Wert auf `200000` zurücksetzen → Speichern → „Einstellungen gespeichert.“
6. Tab „📋 Protokoll“: Einträge `privacy.allowlist` (mit Begriff) und `privacy.config` sind vorhanden. `privacy.suggest`-Einträge enthalten nur „n Begriff(e) gemeldet“, keine Begriffe.
7. Vorschläge: Ist ein Vorschlag aus Task 13, Schritt 13 vorhanden, „Ablehnen“ → Zeile verschwindet, Protokoll zeigt „Vorschlag abgelehnt“ ohne Begriff.

Als **normaler Nutzer** (ohne `kv-admin`; eigenes Browserprofil oder privates Fenster):
8. `http://192.168.168.12:8000/admin` → der Tab „🔒 Datenschutzfilter“ ist **nicht** sichtbar (ebenso Nutzer/Protokoll/Einstellungen).
9. Meldelink mit einem gültigen Token dieses Nutzers öffnen (Token erzeugen: Task 13, Schritt 13 d). Erwartet: Login (falls nötig), danach **ohne Navigation** die Karte „🔒 Fehltreffer des Datenschutzfilters melden“ mit Checkbox-Liste „Begriff (Kategorie)“ und dem Feld „Grund (optional)“.
10. Ohne Häkchen „Meldung absenden“ → rote Meldung „Bitte mindestens einen Begriff ankreuzen.“ Mit einem Häkchen und Grund „E2E“ → grüne Meldung und Kasten „Danke – der Vorschlag wurde an die Administration übermittelt.“
11. Seite neu laden (F5, gleiche URL). Erwartet: Die Meldeseite wird wieder geladen und zeigt die Begriffe erneut, solange das Token gültig ist. Die Seite `http://192.168.168.12:8000/admin` (ohne Fragment) zeigt dagegen die normale Verwaltung, nicht die Meldeseite (sessionStorage wurde geleert).
12. Denselben Meldelink im Browser des **kv-admin** öffnen (anderer Nutzer). Erwartet: rote Meldung „Die Meldung ist abgelaufen (15 Minuten). Bitte die Anfrage erneut senden und direkt melden.“ Gleiches Ergebnis nach 15 Minuten beim normalen Nutzer.

---

### Task 13: Absicherung, Deployment und End-to-End-Abnahme

**Files:**
- Modify: `docker-compose.yml` (open-webui `:136-176`, api-gateway `:216-245`, llm-service `:280-298`, neuer Dienst `privacy-service` nach `:298`)
- Modify: `.env.example` (neuer Abschnitt vor `# --- App ---`, `:79`)
- Modify: `scripts/setup_dgx.sh` (nach `:33`)
- Modify: `scripts/smoke_test.py` (`:8-20`, `:25-37`)
- Modify: `docs/runbooks/externe-modelle.md` (`:9-14`, `:29-30`, neuer Abschnitt nach `:41`)

**Interfaces:**
- Consumes: `services/privacy-service/Dockerfile` (Task 7, hier nur referenziert); privacy-service `GET /health`, `POST /pseudonymize`, `GET /report/{token}`; llm-service `POST /api/v1/generate` mit `user_id` und Fail-closed-Meldungen (Tasks 9/10); Gateway-Endpunkte (Task 11); UI (Task 12); `scripts/migrate.sh` (Migration aus Task 1); `scripts/setup_openwebui.py`.
- Produces:
  - Compose-Dienst `privacy-service` (Port 8010 nur im Docker-Netz, GPU, Healthcheck)
  - `PRIVACY_SERVICE_URL=http://privacy-service:8010` für llm-service und api-gateway
  - llm-service nur noch an `127.0.0.1:${LLM_SERVICE_PORT:-8002}` gebunden
  - Open WebUI `ENABLE_OPENAI_API=false`
  - `.env`-Variable `PRIVACY_HMAC_KEY`
  - Smoke-Test-Prüfung „Privacy-Service“

Lokale Befehle in diesem Task in **Git Bash** im Repo-Root. Befehle auf dem GX10 per `ssh kv-admin@192.168.168.12`, Verzeichnis `~/drk-mv-ki-plattform`.

- [ ] **Schritt 1: Dienst `privacy-service` in `docker-compose.yml` anlegen**

Nach dem llm-service-Block, also nach Zeile 298 (`      - postgres`) und vor dem Kommentar `# Connector-Registry …`, einfügen:

```yaml

  # Datenschutzfilter: erkennt personenbezogene Daten (Muster + GLiNER auf der GPU)
  # und ersetzt sie vor jedem Aufruf externer Modelle durch Platzhalter.
  # COMPLIANCE: KEIN ports-Eintrag — nur im Docker-Netz erreichbar (llm-service, api-gateway).
  privacy-service:
    restart: unless-stopped
    build:
      context: .
      dockerfile: services/privacy-service/Dockerfile
    environment:
      POSTGRES_HOST: postgres
      POSTGRES_PORT: ${POSTGRES_PORT}
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      # Lokales Modell zur Einstufung öffentlich/privat gefundener Namen
      OLLAMA_BASE_URL: ${OLLAMA_BASE_URL}
      OLLAMA_DEFAULT_MODEL: ${OLLAMA_DEFAULT_MODEL}
      # Schlüssel für das Gedächtnis privater Namen (in der DB nur HMAC, kein Klartext)
      PRIVACY_HMAC_KEY: ${PRIVACY_HMAC_KEY}
      LOG_LEVEL: ${LOG_LEVEL}
    # GPU-Geräte explizit durchreichen (wie bei ollama): ohne diese Einträge geht
    # der GPU-Zugriff nach "systemctl daemon-reload" unbemerkt verloren.
    devices:
      - /dev/nvidia0:/dev/nvidia0
      - /dev/nvidiactl:/dev/nvidiactl
      - /dev/nvidia-uvm:/dev/nvidia-uvm
      - /dev/nvidia-uvm-tools:/dev/nvidia-uvm-tools
      - /dev/nvidia-modeset:/dev/nvidia-modeset
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
    # Gesund erst, wenn das Erkennungsmodell geladen ist — bis dahin sperrt der
    # llm-service externe Modelle (fail-closed)
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8010/health').status==200 else 1)"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 60s
    depends_on:
      postgres:
        condition: service_healthy
      ollama:
        condition: service_started
```

- [ ] **Schritt 2: llm-service, api-gateway und open-webui anpassen**

**llm-service** (Zeilen 285–295). Alt:

```yaml
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      LOG_LEVEL: ${LOG_LEVEL}
    ports:
      - "${LLM_SERVICE_PORT:-8002}:8002"
    depends_on:
      - ollama
      - postgres
```

Neu:

```yaml
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      # Pseudonymisierung vor jedem externen Aufruf (fail-closed)
      PRIVACY_SERVICE_URL: http://privacy-service:8010
      LOG_LEVEL: ${LOG_LEVEL}
    ports:
      # COMPLIANCE: nur lokal am Host (Smoke-Test). Kein LAN-Zugriff ohne Anmeldung;
      # das Gateway spricht den Dienst über das Docker-Netz an.
      - "127.0.0.1:${LLM_SERVICE_PORT:-8002}:8002"
    depends_on:
      - ollama
      - postgres
```

Der Block-Kontext ist eindeutig, weil nur der llm-service `${LLM_SERVICE_PORT:-8002}` nutzt.

**api-gateway** (nach Zeile 228, `      LLM_SERVICE_URL: http://llm-service:${LLM_SERVICE_PORT}`) einfügen:

```yaml
      # Datenschutzfilter: Fehltreffer-Meldungen (GET /report/{token})
      PRIVACY_SERVICE_URL: http://privacy-service:8010
```

**open-webui** (nach Zeile 176, `      ENABLE_FOLLOW_UP_GENERATION: "false"`) einfügen:

```yaml
      # Datenschutz: keine eigene OpenAI-Verbindung in Open WebUI. Externe Modelle
      # nur über die Pipe → Gateway → llm-service (mit Pseudonymisierung).
      # ACHTUNG: PersistentConfig — wirkt nur bei Erstinstallation; bestehende
      # Instanzen im Admin-Bereich prüfen (Runbook externe-modelle.md).
      ENABLE_OPENAI_API: "false"
```

- [ ] **Schritt 3: Compose-Datei prüfen und committen**

Lokal, falls Docker Desktop vorhanden ist (sonst auf dem GX10 in Schritt 8):

```bash
docker compose --env-file .env.example config --services | sort
docker compose --env-file .env.example config | grep -n -A2 -E '^  (llm-service|privacy-service):' | head -20
docker compose --env-file .env.example config | grep -E 'published: "?8010|host_ip: 127.0.0.1' 
```

Erwartet: Die Dienstliste enthält `privacy-service`. Die letzte Zeile liefert genau `host_ip: 127.0.0.1` (llm-service; connector-service/elo-connector liefern weitere `host_ip`-Zeilen, das ist in Ordnung). `published: 8010` kommt **nicht** vor.

```bash
git add docker-compose.yml
git commit -m "feat(compose): privacy-service, llm-service nur lokal, OpenAI-API in Open WebUI aus" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Schritt 4: `PRIVACY_HMAC_KEY` in `.env.example` und `setup_dgx.sh`**

`.env.example`: vor Zeile 79 (`# --- App ---`) einfügen:

```bash
# --- Datenschutzfilter (Pseudonymisierung vor externen Modellen) ---
# Schlüssel für das Gedächtnis privater Namen (in der DB liegen nur HMAC-Werte).
# Wird von scripts/setup_dgx.sh erzeugt; mit der .env sichern. Ein neuer Schlüssel
# macht das Gedächtnis wertlos (Namen werden dann neu eingestuft), sonst kein Schaden.
PRIVACY_HMAC_KEY=CHANGE_ME

```

`scripts/setup_dgx.sh`: nach Zeile 33 (das `fi` des Blocks `if [ ! -f .env ]; then`) einfügen. So greift es auch bei bestehenden Installationen:

```bash

# 2b. Datenschutzfilter-Schlüssel (auch für bestehende .env nachrüsten)
if ! grep -q '^PRIVACY_HMAC_KEY=' .env; then
    echo "PRIVACY_HMAC_KEY=$(gen_secret)" >> .env
    echo "✅ PRIVACY_HMAC_KEY ergänzt."
elif grep -q '^PRIVACY_HMAC_KEY=CHANGE_ME$' .env; then
    sed -i "s|^PRIVACY_HMAC_KEY=.*|PRIVACY_HMAC_KEY=$(gen_secret)|" .env
    echo "✅ PRIVACY_HMAC_KEY erzeugt."
fi
```

Prüfen (Git Bash, Testlauf des Snippets in einem Temp-Verzeichnis):

```bash
bash -n scripts/setup_dgx.sh && echo "Syntax ok"
tmp=$(mktemp -d); cp .env.example "$tmp/.env"
( cd "$tmp" && gen_secret() { openssl rand -hex 24; } && \
  eval "$(sed -n '/^# 2b\./,/^fi$/p' "$OLDPWD/scripts/setup_dgx.sh")" && \
  grep '^PRIVACY_HMAC_KEY=' .env | sed 's/=.*/=<gesetzt>/' && grep -c '^PRIVACY_HMAC_KEY=' .env && \
  grep -vq '^PRIVACY_HMAC_KEY=CHANGE_ME' .env && echo "CHANGE_ME ersetzt" )
rm -rf "$tmp"
```

Erwartet: `Syntax ok`, `✅ PRIVACY_HMAC_KEY erzeugt.`, `PRIVACY_HMAC_KEY=<gesetzt>`, `1`, `CHANGE_ME ersetzt`.

```bash
git add .env.example scripts/setup_dgx.sh
git commit -m "feat(setup): PRIVACY_HMAC_KEY erzeugen und für bestehende Installationen nachrüsten" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Schritt 5: Smoke-Test um privacy-service erweitern**

In `scripts/smoke_test.py` die Zeilen 8–20 ersetzen. Alt:

```python
import sys

import httpx

CHECKS = [
    ("API-Gateway",      "http://localhost:8000/api/v1/health"),
    ("RAG-Service",      "http://localhost:8001/api/v1/health"),
    ("LLM-Service",      "http://localhost:8002/api/v1/health"),
```

Neu:

```python
import subprocess
import sys
from pathlib import Path

import httpx

REPO_DIR = Path(__file__).resolve().parent.parent

CHECKS = [
    ("API-Gateway",      "http://localhost:8000/api/v1/health"),
    ("RAG-Service",      "http://localhost:8001/api/v1/health"),
    # nur an 127.0.0.1 gebunden (kein LAN-Zugriff) — daher explizit IPv4
    ("LLM-Service",      "http://127.0.0.1:8002/api/v1/health"),
```

Vor `def main() -> None:` einfügen:

```python
PRIVACY_HEALTH = (
    "import urllib.request,sys; "
    "sys.exit(0 if urllib.request.urlopen('http://localhost:8010/health', timeout=5)"
    ".status == 200 else 1)"
)


def check_privacy_service() -> bool:
    """privacy-service hat keinen veröffentlichten Port — Prüfung im Container."""
    try:
        proc = subprocess.run(
            ["docker", "compose", "exec", "-T", "privacy-service", "python", "-c",
             PRIVACY_HEALTH],
            cwd=REPO_DIR, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0

```

In `main()` nach der `for name, url in CHECKS:`-Schleife (also vor `# Modelle vorhanden?`) einfügen:

```python
    if check_privacy_service():
        print("✅ Privacy-Service (Datenschutzfilter, Modell geladen)")
    else:
        print("❌ Privacy-Service: nicht gesund — externe Modelle sind gesperrt "
              "(docker compose logs privacy-service)")
        failures += 1

```

Prüfen:

```bash
python -m py_compile scripts/smoke_test.py && echo ok
python -c "import ast,sys; t=ast.parse(open('scripts/smoke_test.py',encoding='utf-8').read()); print([n.name for n in t.body if isinstance(n, ast.FunctionDef)])"
```

Erwartet: `ok` und `['check_privacy_service', 'main']`.

```bash
git add scripts/smoke_test.py
git commit -m "feat(smoke): privacy-service per docker compose exec prüfen, LLM-Service über 127.0.0.1" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Schritt 6: Runbook aktualisieren**

`docs/runbooks/externe-modelle.md`:

Zeile 11 ersetzen. Alt:

```markdown
| Chat-Eingaben | bleiben auf dem Server | **gehen an den Drittanbieter** |
```

Neu:

```markdown
| Chat-Eingaben | bleiben auf dem Server | **gehen pseudonymisiert an den Drittanbieter** (personenbezogene Daten werden vorher lokal ersetzt) |
```

Zeilen 29–30 ersetzen (Bezeichnung stimmt nicht mit der Pipe überein). Alt:

```markdown
5. Open-WebUI-Pipe `drk_models_pipe.py` installieren (einmalig) —
   freigegebene Modelle erscheinen als „⚡ …" in der Modellauswahl
```

Neu:

```markdown
5. Open-WebUI-Pipe `drk_models_pipe.py` installieren bzw. nach Updates neu
   einspielen: `python3 scripts/setup_openwebui.py` — freigegebene Modelle
   erscheinen als „🌐 EXTERN (Anthropic): …" bzw. „🌐 EXTERN (OpenAI): …"
   in der Modellauswahl
```

Nach Zeile 41 (Ende des Abschnitts „Durchsetzung“, `  Metadaten geloggt (nie der Inhalt)`) einfügen:

````markdown
- **Datenschutzfilter** (siehe unten): ohne erfolgreiche Pseudonymisierung
  kein externer Aufruf
- **llm-service** ist nur noch an `127.0.0.1:8002` gebunden, der
  `privacy-service` hat keinen veröffentlichten Port; Open WebUI hat die eigene
  OpenAI-Verbindung abgeschaltet (`ENABLE_OPENAI_API=false`)

## Datenschutzfilter (Pseudonymisierung)

Vor jedem Aufruf eines externen Modells prüft der lokale `privacy-service` die
Nachricht (inkl. eingefügter Dateiinhalte) auf personenbezogene Daten und ersetzt
sie durch Platzhalter wie `[PERSON_1]`, `[GESUNDHEIT_1]`. An OpenAI/Anthropic geht
nur der bereinigte Text; die Antwort wird lokal zurückübersetzt.

**Was erkannt wird:** Personen, E-Mail, Telefon/Fax, Anschrift, IBAN, Geburtsdatum,
Kennnummern (SV-Nummer, Steuer-ID, Personalnummer), Gesundheitsangaben und weitere
besondere Kategorien (Religion, Gewerkschaft). Erkennung: Muster + Modell
`urchade/gliner_multi_pii-v1` auf der GPU. Ob ein gefundener Name eine bekannte
Persönlichkeit ist (Brahms, Goethe), entscheidet das lokale Sprachmodell; im
Zweifel wird ersetzt.

**Was der Nutzer sieht:** Statuszeile „🔒 Prüfe auf personenbezogene Daten …“,
danach einen Hinweis „Vor dem Versand an … wurden n Angaben ersetzt“ mit Details
und dem Link **„Fehltreffer melden“** (15 Minuten gültig). Die Originalwerte im
Hinweis stehen nur im lokalen Chatverlauf.

**Fail-closed:** Läuft der Filter nicht (Container gestoppt, Modell noch nicht
geladen, Zeitüberschreitung 10 s) oder ist er in der Verwaltung ausgeschaltet,
sind externe Modelle gesperrt. Der Nutzer erhält dann „Externe Modelle sind gerade
nicht verfügbar, weil die Datenschutzprüfung nicht läuft. Bitte das lokale Modell
verwenden.“ Texte über der Größengrenze (Standard 200.000 Zeichen ≈ 65 Seiten)
werden nicht extern verarbeitet.

**Verwaltung (Tab 🔒 Datenschutzfilter, Rolle kv-admin):**
- *Vorschläge*: gemeldete Fehltreffer freigeben (→ Freigabeliste, gilt für alle)
  oder ablehnen (abgelehnte werden nach 30 Tagen gelöscht)
- *Freigabeliste*: Begriffe, die nie ersetzt werden; Einzeleintrag oder CSV
  (`Begriff;KATEGORIE`, ohne Kategorie = PERSON)
- *Automatisch gelernt*: als öffentlich eingestufte Namen; „Zurücknehmen“ = Name
  wird künftig immer ersetzt
- *Einstellungen*: Filter an/aus (aus = externe Modelle gesperrt), Kategorien,
  Größengrenze
- *Statistik*: je Monat Anzahl externer Anfragen, Funde je Kategorie, Meldungen
- Alle Änderungen stehen im Protokoll (`privacy.*`), ohne Chat-Inhalte

**Betrieb:**
- Status: `python3 scripts/smoke_test.py` (Zeile „Privacy-Service“) bzw.
  `docker compose ps privacy-service` (healthy)
- Start dauert ca. 10–60 s (Modell laden); in dieser Zeit sind externe Modelle gesperrt
- GPU-Bedarf ca. 1,2 GB; `PRIVACY_HMAC_KEY` in der `.env` mit sichern
- Bestehende Open-WebUI-Instanzen: `ENABLE_OPENAI_API` ist eine gespeicherte
  Einstellung. Im Open-WebUI-Admin-Bereich → Einstellungen → Verbindungen prüfen,
  dass „OpenAI API“ **aus** ist

**Grenzen (bewusst nicht abgedeckt):**
- Indirekte Identifizierung („die Souffleuse im Schauspiel“) – Thema der
  Nutzungsrichtlinie
- Text in Bildern und nicht per OCR erfasste Scans
- Chatverlauf: die Pipe sendet nur die letzte Nachricht
- Lokale Modelle werden nicht pseudonymisiert (Daten bleiben ohnehin im Haus)
- Die Erkennung ist nicht 100 % genau (Abnahme ≥ 95 %) – Restrisiko gehört in
  die Nutzungsrichtlinie (Stichproben, Haftung)
````

Prüfen und committen:

```bash
grep -c "⚡" docs/runbooks/externe-modelle.md; grep -c "🌐 EXTERN" docs/runbooks/externe-modelle.md
git add docs/runbooks/externe-modelle.md
git commit -m "docs(runbook): Datenschutzfilter beschreiben, Modell-Kennzeichnung korrigiert" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Erwartet: `0` und `1`.

- [ ] **Schritt 7: Branch bereitstellen und auf dem GX10 aktualisieren**

Lokal (nur nach Freigabe durch den Nutzer pushen):

```bash
git push -u origin feat/pii-pseudonymisierung
```

Auf dem GX10:

```bash
ssh kv-admin@192.168.168.12
cd ~/drk-mv-ki-plattform
bash scripts/backup.sh                       # Sicherung vor Migration
git fetch origin
git checkout feat/pii-pseudonymisierung
git pull --ff-only
# Schlüssel nachrüsten (bestehende Installation; setup_dgx.sh läuft hier nicht erneut)
grep -q ^PRIVACY_HMAC_KEY= .env || echo "PRIVACY_HMAC_KEY=$(openssl rand -hex 32)" >> .env
grep -c '^PRIVACY_HMAC_KEY=' .env            # → 1
docker compose config --quiet && echo "compose ok"
bash scripts/migrate.sh
```

Erwartet: `1`, `compose ok`, `✅ Datenbank ist auf dem aktuellen Stand.`

Kontrolle der Tabellen aus Task 1:

```bash
docker compose exec -T postgres psql -U drk_app -d drk_platform -c "\dt privacy_*"
```

Erwartet: vier Tabellen `privacy_allowlist`, `privacy_private_hashes`, `privacy_stats`, `privacy_suggestions`.

- [ ] **Schritt 8: Bauen, starten, auf Gesundheit warten**

```bash
docker compose up -d --build privacy-service llm-service api-gateway open-webui
for i in $(seq 1 40); do
  s=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q privacy-service)")
  echo "privacy-service: $s"; [ "$s" = healthy ] && break; sleep 5
done
docker compose exec -T privacy-service python -c "import torch; print('CUDA:', torch.cuda.is_available())"
docker compose ps privacy-service llm-service api-gateway open-webui
```

Erwartet: spätestens nach ca. 2 Minuten `privacy-service: healthy`, `CUDA: True`, alle vier Dienste `Up`. Der erste Build lädt PyTorch und das GLiNER-Modell und dauert entsprechend.

- [ ] **Schritt 9: Pipes neu einspielen, Open-WebUI-Einstellung prüfen, Smoke-Test**

`scripts/setup_openwebui.py` schreibt per `INSERT OR REPLACE` in die Tabelle `function`. Bestehende Pipes werden also **aktualisiert**. Dabei werden die Valves auf die Standardwerte zurückgesetzt (`gateway_url=http://api-gateway:8000` passt). Waren Valves angepasst, müssen sie danach im Open-WebUI-Admin-Bereich neu gesetzt werden.

```bash
python3 scripts/setup_openwebui.py
docker compose exec -T open-webui python3 -c "import sqlite3; r=sqlite3.connect('/app/backend/data/webui.db').execute(\"select value from config where key='openai.enable'\").fetchone(); print('openai.enable =', r[0] if r else None)"
python3 scripts/smoke_test.py
```

Erwartet:
- `✅ Externe Modelle installiert und aktiviert.` (und die anderen Pipes)
- `openai.enable = false` oder `None` (`None` = keine gespeicherte Einstellung, dann gilt die Umgebungsvariable). Open WebUI ab v0.14 speichert die Konfiguration als Schlüssel/Wert-Tabelle `config(key, value)`; eine Abfrage auf eine Spalte `data` liefert dort fälschlich „None“. Bei `true`: Open WebUI (`http://192.168.168.12:3000`) → Admin-Bereich → Einstellungen → Verbindungen → „OpenAI API“ ausschalten → Speichern, danach den Befehl wiederholen. Grund: `ENABLE_OPENAI_API` ist eine gespeicherte Einstellung und wirkt bei bestehenden Instanzen nicht über die Umgebungsvariable.
- Smoke-Test: alle Zeilen ✅, darunter `✅ LLM-Service` und `✅ Privacy-Service (Datenschutzfilter, Modell geladen)`

- [ ] **Schritt 10: E2E (1) – Pseudonymisierung direkt aus dem llm-service-Container**

Testtext (synthetisch, alle Namen erfunden) wird in einer Datei auf dem Host abgelegt und mehrfach verwendet:

```bash
cat > /tmp/e2e_pseudo.py <<'EOF'
import json, os, urllib.request
TEXT = ("Frau Jana Wiesenthal (geb. 03.04.1981, Tel. 0381 1234567) hat sich wegen eines "
        "Bandscheibenvorfalls krankgemeldet. Bitte die Probe zu Johannes Brahms' "
        "Requiem am Großen Haus verschieben.")
req = urllib.request.Request(
    "http://privacy-service:8010/pseudonymize",
    data=json.dumps({"text": TEXT, "user_id": os.environ.get("E2E_USER", "e2e-test"),
                     "tenant_id": "e2e"}).encode(),
    headers={"Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req, timeout=30))
print("TEXT:", r["text"])
print("KATEGORIEN:", sorted(f["category"] for f in r["findings"]))
print("TOKEN:", r["report_token"])
assert "Wiesenthal" not in r["text"] and "1234567" not in r["text"], "Originalwert im Text!"
print("OK – keine Originalwerte im bereinigten Text")
EOF
docker compose cp /tmp/e2e_pseudo.py llm-service:/tmp/e2e_pseudo.py
docker compose exec -T llm-service python /tmp/e2e_pseudo.py
```

Erwartet:
- `TEXT:` enthält `[PERSON_1]`, `[DATUM_1]`, `[TELEFON_1]`, `[GESUNDHEIT_1]`; „Johannes Brahms“ bleibt normalerweise stehen (öffentlich, Einstufung durch das lokale Modell)
- `KATEGORIEN:` mindestens `['DATUM', 'GESUNDHEIT', 'PERSON', 'TELEFON']`
- `TOKEN:` eine Kennung (nicht `None`)
- `OK – keine Originalwerte im bereinigten Text`

Das Mapping wird bewusst nicht ausgegeben.

- [ ] **Schritt 11: E2E-Vorbereitung – Fake-Anbieter und Testmodell (kein echter Versand nach außen)**

Damit kein Byte zu Anthropic geht, zeigt der llm-service für die Tests auf einen Fake-Anbieter im eigenen Container (`ANTHROPIC_BASE_URL` wird vom `anthropic`-SDK ausgewertet; `providers.stream_anthropic` setzt keine eigene `base_url`). Der Fake schreibt nur den Request-Body in eine Datei und antwortet mit 401.

```bash
cat > /tmp/fake_provider.py <<'EOF'
import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with open("/tmp/fake_provider.log", "ab") as f:
            f.write(body + b"\n")
        out = json.dumps({"type": "error", "error": {"type": "authentication_error",
                                                     "message": "fake provider"}}).encode()
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    def log_message(self, *args):
        pass
http.server.HTTPServer(("127.0.0.1", 9999), H).serve_forever()
EOF
cat > /tmp/compose.e2e.yml <<'EOF'
services:
  llm-service:
    environment:
      ANTHROPIC_BASE_URL: http://127.0.0.1:9999
EOF
docker compose -f docker-compose.yml -f /tmp/compose.e2e.yml up -d llm-service
docker compose cp /tmp/fake_provider.py llm-service:/tmp/fake_provider.py
docker compose cp /tmp/e2e_pseudo.py llm-service:/tmp/e2e_pseudo.py
docker compose exec -d llm-service python /tmp/fake_provider.py
docker compose exec -T llm-service sh -c 'touch /tmp/fake_provider.log; echo "ANTHROPIC_BASE_URL=$ANTHROPIC_BASE_URL"'
```

Erwartet: `ANTHROPIC_BASE_URL=http://127.0.0.1:9999`.

Testmodell vorübergehend aktivieren und, nur falls kein Key hinterlegt ist, einen Dummy-Key setzen. Den Ausgangszustand vorher notieren:

```bash
PSQL="docker compose exec -T postgres psql -U drk_app -d drk_platform -At -c"
$PSQL "SELECT id, enabled, default_allowed FROM ai_models WHERE id = 'claude-haiku-4-5'"
$PSQL "SELECT key, value <> '' FROM system_settings WHERE key = 'anthropic_api_key'"
$PSQL "UPDATE ai_models SET enabled = true WHERE id = 'claude-haiku-4-5'"
$PSQL "INSERT INTO system_settings (key, value, updated_at, updated_by)
       VALUES ('anthropic_api_key', 'sk-ant-e2e-dummy', now(), 'e2e-test')
       ON CONFLICT (key) DO UPDATE SET value = 'sk-ant-e2e-dummy'
       WHERE system_settings.value = ''"
```

Erwartet: erste Zeile z. B. `claude-haiku-4-5|f|f` (Ausgangszustand für Schritt 16 notieren), danach `UPDATE 1`, `INSERT 0 1` oder `INSERT 0 0` (wenn bereits ein echter Key existiert; der geht dann nur an den lokalen Fake).

- [ ] **Schritt 12: E2E (2) – Fail-closed und „kein Originalwert beim Anbieter“**

```bash
gen() {
  curl -sN -X POST http://127.0.0.1:8002/api/v1/generate -H 'Content-Type: application/json' \
    -d '{"message": "Frau Jana Wiesenthal (geb. 03.04.1981, Tel. 0381 1234567) hat sich wegen eines Bandscheibenvorfalls krankgemeldet. Formuliere eine kurze Info an das Team.", "tenant_id": "e2e", "model": "claude-haiku-4-5", "user_id": "e2e-test"}'
  echo
}
fakecount() { docker compose exec -T llm-service sh -c 'wc -l < /tmp/fake_provider.log'; }
```

**(2a) Filter läuft → nur Platzhalter beim Anbieter:**

```bash
fakecount
gen
fakecount
docker compose exec -T llm-service sh -c 'grep -c "Wiesenthal\|1234567\|03.04.1981" /tmp/fake_provider.log; grep -o "\[[A-Z]*_[0-9]*\]" /tmp/fake_provider.log | sort -u'
```

Erwartet:
- Zähler steigt um genau 1
- Die erste Antwortzeile ist die Metadatenzeile `{"response": "", "done": false, "privacy": {"provider": "anthropic", "count": 4, ...}}`, danach `{"response": "⚠️ Anthropic-API-Key ungültig — bitte Administrator informieren.", "done": true}` (401 vom Fake)
- `grep -c` → `0`; die Platzhalterliste enthält `[DATUM_1]`, `[GESUNDHEIT_1]`, `[PERSON_1]`, `[TELEFON_1]`

**(2b) privacy-service gestoppt → kein Anbieteraufruf:**

```bash
docker compose stop privacy-service
fakecount
gen
fakecount
docker compose logs --no-color --since 2m llm-service | grep -ci "anthropic.com\|127.0.0.1:9999"
docker compose start privacy-service
```

Erwartet:
- genau eine Zeile `{"response": "Externe Modelle sind gerade nicht verfügbar, weil die Datenschutzprüfung nicht läuft. Bitte das lokale Modell verwenden.", "done": true}`
- Zähler **unverändert** (der Fake wurde nicht kontaktiert)
- `grep -ci` → `0`

Danach `privacy-service` wieder `healthy` abwarten (Warte-Schleife aus Schritt 8).

**(2c) Filter in der Verwaltung ausgeschaltet → gesperrt:**

In der Verwaltungs-UI (kv-admin) → 🔒 Datenschutzfilter → Häkchen entfernen → Rückfrage OK → Speichern. Dann:

```bash
fakecount; gen; fakecount
```

Erwartet: dieselbe Meldung wie in (2b), Zähler unverändert. Hält der privacy-service die Einstellung zwischen (Task 7), die Anfrage nach Ablauf dieser Zeit wiederholen. Danach in der UI wieder einschalten und speichern, dann `gen` erneut ausführen: der Zähler steigt wieder um 1.

**(2d) Größengrenze:**

```bash
docker compose exec -T llm-service python -c "
import json, urllib.request
body = {'message': 'x ' * 150000, 'tenant_id': 'e2e', 'model': 'claude-haiku-4-5', 'user_id': 'e2e-test'}
req = urllib.request.Request('http://localhost:8002/api/v1/generate', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
print(urllib.request.urlopen(req, timeout=60).read().decode()[:300])"
```

Erwartet: `{"response": "Text zu lang für ein externes Modell (max. etwa 65 Seiten). Bitte kürzen oder das lokale Modell verwenden.", "done": true}` (300.000 Zeichen > 200.000).

- [ ] **Schritt 13: E2E (3) – Gateway-Endpunkte mit curl**

**Token holen** (macht die Bedienperson; das Token ist ein Zugangsnachweis und gehört nicht in Tickets oder Logs): `http://192.168.168.12:8000/admin` als kv-admin öffnen → F12 → Konsole → `copy(kc.token)` und `kc.tokenParsed.sub` ausgeben. Das Token ist ca. 5 Minuten gültig, bei Bedarf wiederholen. Auf dem GX10:

```bash
read -rs TOKEN      # Token einfügen, Enter (keine Anzeige, nicht in der History)
ADMIN_SUB='<Ausgabe von kc.tokenParsed.sub>'
GW=http://localhost:8000/api/v1
H="Authorization: Bearer $TOKEN"
J='Content-Type: application/json'
c() { curl -s -w '\nHTTP %{http_code}\n' -H "$H" "$@"; }
```

**a) Übersicht:**

```bash
c $GW/privacy/admin | head -c 600; echo
```

Erwartet: JSON mit den Schlüsseln `suggestions`, `allowlist`, `learned`, `settings` (`{"enabled": true, "categories": [...9...], "max_chars": 200000}`), `stats`; `HTTP 200`. In `learned` steht nach Schritt 10 in der Regel „Johannes Brahms“.

**b) Freigabeliste und CSV:**

```bash
c -H "$J" -X POST $GW/privacy/allowlist -d '{"term":"E2E Testbegriff","category":"PERSON"}'
c -H "$J" -X POST $GW/privacy/allowlist -d '{"term":"E2E X","category":"DICHTER"}'
c -H "$J" -X POST $GW/privacy/allowlist/import -d '{"csv":"E2E Import A\ne2e import a\n\nE2E Import B;ADRESSE"}'
c -H "$J" -X POST $GW/privacy/allowlist/import -d '{"csv":"E2E Y;DICHTER"}'
ALLOW_ID=$(c $GW/privacy/admin | head -1 | python3 -c "import sys,json; print(next(a['id'] for a in json.load(sys.stdin)['allowlist'] if a['term']=='E2E Testbegriff'))")
c -X DELETE $GW/privacy/allowlist/$ALLOW_ID
c -X DELETE $GW/privacy/allowlist/$ALLOW_ID
```

Erwartet der Reihe nach: `{"id": "…"}` HTTP 200 · `Unbekannte Kategorie: DICHTER.` HTTP 422 · `{"imported": 2}` HTTP 200 · `Zeile 1: unbekannte Kategorie „DICHTER“ …` HTTP 422 · `{"deleted": "…"}` HTTP 200 · `Eintrag nicht gefunden.` HTTP 404.

**c) Einstellungen:**

```bash
c -H "$J" -X PUT $GW/privacy/settings -d '{"enabled":true,"categories":["PERSON"],"max_chars":10}'
c -H "$J" -X PUT $GW/privacy/settings -d '{"enabled":true,"categories":["NAME"],"max_chars":200000}'
c -H "$J" -X PUT $GW/privacy/settings -d '{"enabled":true,"categories":["PERSON","EMAIL","TELEFON","ADRESSE","IBAN","DATUM","KENNUNG","GESUNDHEIT","SENSIBEL"],"max_chars":200000}'
```

Erwartet: HTTP 422 „Größengrenze muss zwischen …“ · HTTP 422 „Unbekannte Kategorie(n): NAME.“ · HTTP 200 mit allen neun Kategorien (Ausgangszustand).

**d) Fehltreffer-Meldung (Token an den Nutzer gebunden):**

```bash
RT=$(docker compose exec -T -e E2E_USER="$ADMIN_SUB" llm-service python /tmp/e2e_pseudo.py | sed -n 's/^TOKEN: //p')
c $GW/privacy/report/$RT
c -H "$J" -X POST $GW/privacy/report/$RT -d '{"indices":[0, 99],"reason":"E2E"}'
c -H "$J" -X POST $GW/privacy/report/$RT -d '{"indices":[99],"reason":"E2E"}'
OTHER=$(docker compose exec -T -e E2E_USER=jemand-anderes llm-service python /tmp/e2e_pseudo.py | sed -n 's/^TOKEN: //p')
c $GW/privacy/report/$OTHER
c $GW/privacy/report/abc
```

Erwartet:
1. `{"items": [{"term": "…", "category": "…"}, …]}` HTTP 200
2. `{"submitted": 1}` HTTP 200 (Index 99 ignoriert)
3. `Bitte mindestens einen Begriff auswählen.` HTTP 422
4. HTTP 404 mit „Die Meldung ist abgelaufen (15 Minuten). …“ (fremder Nutzer)
5. HTTP 404, gleiche Meldung (ungültiges Token-Format)

Für die Browser-Checkliste (Task 12, Schritt 9, Punkte 9–12) dasselbe mit der `sub` des **normalen** Nutzers ausführen und den Link `http://192.168.168.12:8000/admin/#meldung=<TOKEN>` in dessen Browser öffnen:

```bash
docker compose exec -T -e E2E_USER='<sub des normalen Nutzers>' llm-service python /tmp/e2e_pseudo.py | sed -n 's/^TOKEN: //p'
```

**e) Vorschlag ablehnen/freigeben, Gelerntes zurücknehmen:**

```bash
SUG_ID=$(c $GW/privacy/admin | head -1 | python3 -c "import sys,json; print(next(s['id'] for s in json.load(sys.stdin)['suggestions'] if s['reason']=='E2E'))")
c -X POST $GW/privacy/suggestions/$SUG_ID/reject
c -X POST $GW/privacy/suggestions/00000000-0000-0000-0000-000000000000/approve
LEARNED_ID=$(c $GW/privacy/admin | head -1 | python3 -c "import sys,json; print(next((l['id'] for l in json.load(sys.stdin)['learned'] if l['status']=='aktiv'), ''))")
echo "LEARNED_ID=$LEARNED_ID"
[ -n "$LEARNED_ID" ] && c -X POST $GW/privacy/learned/$LEARNED_ID/revoke
docker compose exec -T llm-service python /tmp/e2e_pseudo.py | grep '^TEXT:'
```

Erwartet: `{"id": "…", "status": "abgelehnt"}` HTTP 200 · `Vorschlag nicht gefunden.` HTTP 404 · `{"id": "…", "status": "widerrufen"}` HTTP 200 (falls ein gelernter Eintrag existiert). War der zurückgenommene Eintrag „Johannes Brahms“, ist der Name in der letzten `TEXT:`-Zeile jetzt durch `[PERSON_2]` ersetzt.

**f) Kein Zugriff für Nicht-Admins:** Token des normalen Nutzers wie oben holen (`read -rs TOKEN_USER`), dann:

```bash
curl -s -w '\nHTTP %{http_code}\n' -H "Authorization: Bearer $TOKEN_USER" $GW/privacy/admin
curl -s -w '\nHTTP %{http_code}\n' -H "Authorization: Bearer $TOKEN_USER" -H "$J" -X PUT $GW/privacy/settings -d '{"enabled":false,"categories":["PERSON"],"max_chars":200000}'
curl -s -w '\nHTTP %{http_code}\n' $GW/privacy/admin
```

Erwartet: zweimal `Rolle 'kv-admin' erforderlich.` HTTP 403, dann `Token fehlt` HTTP 401.

**g) Protokoll:** Verwaltungs-UI → 📋 Protokoll. Einträge `privacy.allowlist`, `privacy.config`, `privacy.suggest` („1 Begriff(e) gemeldet“, **ohne** Begriff) und `privacy.learned_revoke` (ohne Namen) sind vorhanden.

- [ ] **Schritt 14: E2E – Chat in Open WebUI (Hinweis, Meldelink, Hintergrundaufgaben)**

Der Fake-Anbieter aus Schritt 11 ist noch aktiv. Dem kv-admin das Testmodell freigeben: Verwaltungs-UI → 👥 Nutzer → eigene Zeile → „Modelle“ → „Claude Haiku 4.5“ anhaken → Speichern.

1. `http://192.168.168.12:3000` → neuer Chat → Modell „🌐 EXTERN (Anthropic): Claude Haiku 4.5 – günstigstes“ → Nachricht wie in Schritt 12 senden.
2. Erwartet: zuerst die Statuszeile „🔒 Prüfe auf personenbezogene Daten …“, dann der Hinweis „🔒 **Vor dem Versand an Anthropic (Claude) wurden 4 Angaben ersetzt:** …“ mit aufklappbaren Details (Jana Wiesenthal → `[PERSON_1]` …) und dem Link „Fehltreffer melden“, danach die Fake-Fehlermeldung „⚠️ Anthropic-API-Key ungültig …“.
3. `docker compose exec -T llm-service sh -c 'wc -l < /tmp/fake_provider.log'`: genau **+1** gegenüber vorher. Titel-/Tag-Erzeugung von Open WebUI darf den Fake **nicht** erreichen (Hintergrundaufgaben laufen lokal).
4. Link „Fehltreffer melden“ anklicken → öffnet `/admin/#meldung=…` → Meldeseite mit den Begriffen (Task 12, Schritt 9, Punkte 9–10). Einen Begriff mit Grund „E2E“ melden und den Vorschlag anschließend in der Verwaltung ablehnen.
5. Die Modellfreigabe vom Anfang dieses Schritts wieder entfernen (Häkchen raus → Speichern).

- [ ] **Schritt 15: Browser-Checkliste der Verwaltungs-UI**

Jetzt **Task 12, Schritt 9** vollständig abarbeiten (kv-admin Punkte 1–7, normaler Nutzer Punkte 8–12).

- [ ] **Schritt 16: Aufräumen (Testzustand zurücksetzen)**

```bash
docker compose up -d llm-service          # ohne Override → ANTHROPIC_BASE_URL weg, Fake beendet
docker compose exec -T llm-service sh -c 'echo "ANTHROPIC_BASE_URL=${ANTHROPIC_BASE_URL:-<leer>}"; ls /tmp/fake_provider.log 2>/dev/null || echo "kein Fake-Log"'
PSQL="docker compose exec -T postgres psql -U drk_app -d drk_platform -At -c"
# Ausgangszustand aus Schritt 11 wiederherstellen (hier: war enabled=false)
$PSQL "UPDATE ai_models SET enabled = false WHERE id = 'claude-haiku-4-5'"
$PSQL "UPDATE system_settings SET value = '' WHERE key = 'anthropic_api_key' AND value = 'sk-ant-e2e-dummy'"
$PSQL "DELETE FROM privacy_allowlist WHERE term_norm LIKE 'e2e %'"
$PSQL "DELETE FROM privacy_suggestions WHERE reason = 'E2E'"
# Zurückgenommene Test-Einstufung entfernen, damit der Name neu gelernt wird
[ -n "$LEARNED_ID" ] && $PSQL "DELETE FROM privacy_allowlist WHERE id = '$LEARNED_ID' AND source = 'learned'"
rm -f /tmp/compose.e2e.yml /tmp/fake_provider.py /tmp/e2e_pseudo.py
```

Erwartet: `ANTHROPIC_BASE_URL=<leer>`, `kein Fake-Log` (Container neu erstellt), danach `UPDATE 1`, `UPDATE 0|1`, `DELETE n`. Audit-Einträge bleiben bewusst stehen (revisionssicher). Der Zähler `_reports` im aktuellen Monat enthält die Testmeldungen; das ist akzeptiert.

- [ ] **Schritt 17: E2E (4) – Log-Scan auf Testwerte**

```bash
for v in "Jana Wiesenthal" "Wiesenthal" "0381 1234567" "03.04.1981" "Bandscheibenvorfall"; do
  printf '%-22s %s\n' "$v" "$(docker compose logs --no-color --since 3h 2>&1 | grep -c -- "$v")"
done
docker compose exec -T postgres psql -U drk_app -d drk_platform -At -c \
  "SELECT count(*) FROM privacy_suggestions WHERE term ILIKE '%wiesenthal%'"
```

Erwartet: alle fünf Zähler `0`, DB-Abfrage `0`. Bei einem Treffer gilt die Abnahme als nicht bestanden. Dann den betroffenen Dienst mit `docker compose logs --since 3h <dienst> | grep -n Wiesenthal` ermitteln und die Ursache beheben (auch wenn der Treffer in Open WebUI liegt, z. B. Log-Level).

- [ ] **Schritt 18: E2E (5) – Ports von außen**

Von einem anderen Rechner im LAN (Windows-PowerShell):

```powershell
curl.exe -m 3 http://192.168.168.12:8002/api/v1/health
curl.exe -m 3 http://192.168.168.12:8000/api/v1/health
```

Erwartet: erster Aufruf schlägt fehl (`Failed to connect` bzw. Timeout, Exit-Code 7 oder 28); zweiter liefert `{"status":"ok",…}` (Gegenprobe).

Auf dem GX10:

```bash
ss -ltn | grep -E ':(8002|8010)\b'
docker compose port privacy-service 8010 || echo "kein veröffentlichter Port"
```

Erwartet: nur `127.0.0.1:8002`, kein `0.0.0.0:8002`/`[::]:8002`, kein `:8010`; `kein veröffentlichter Port`.

- [ ] **Schritt 19: E2E (6) – Abnahme gegen die Spec-Kriterien**

**Erkennungsqualität (≥ 95 % bei Personen und Art.-9-Kategorien):** Die Recall-Auswertung aus Task 7 (Testsatz ≥ 30 Texte) auf dem GX10 genau mit dem dort festgelegten Befehl ausführen. Ergebnis je Kategorie notieren. Die 20–30 von TOG verfremdeten Echtbeispiele kommen hinzu, sobald sie vorliegen.

**Zusatzzeit (< 1 s kurze Nachricht, < 3 s bei 20 Seiten):**

```bash
cat > /tmp/e2e_latency.py <<'EOF'
import json, time, urllib.request
def run(text):
    req = urllib.request.Request(
        "http://privacy-service:8010/pseudonymize",
        data=json.dumps({"text": text, "user_id": "e2e-test", "tenant_id": "e2e"}).encode(),
        headers={"Content-Type": "application/json"})
    t = time.perf_counter()
    json.load(urllib.request.urlopen(req, timeout=60))
    return time.perf_counter() - t
short = "Bitte Frau Jana Wiesenthal morgen um 10 Uhr zur Probe einladen."
block = ("Die Probe am Großen Haus verschiebt sich. Frau Jana Wiesenthal (Tel. 0381 1234567) "
         "übernimmt die Leitung, Herr Malte Brockhusen ist wegen eines Bandscheibenvorfalls "
         "krankgemeldet. ")
long_text = block * (60_000 // len(block) + 1)   # ≈ 20 Seiten
first = run(short)
warm = min(run(short) for _ in range(5))
long_t = run(long_text)
print(f"kurz, erster Aufruf (inkl. Einstufung): {first:.2f} s")
print(f"kurz, warm (min. aus 5):               {warm:.2f} s   Ziel < 1 s")
print(f"20 Seiten ({len(long_text)} Zeichen):       {long_t:.2f} s   Ziel < 3 s")
EOF
docker compose cp /tmp/e2e_latency.py llm-service:/tmp/e2e_latency.py
docker compose exec -T llm-service python /tmp/e2e_latency.py
rm -f /tmp/e2e_latency.py
```

Erwartet: „warm“ < 1 s, „20 Seiten“ < 3 s. Der erste Aufruf kann wegen der LLM-Einstufung unbekannter Namen (Timeout 5 s) länger dauern. Den Wert notieren und in der Abnahme ausweisen.

**Fail-closed:** nachgewiesen in Schritt 12 (2b, 2c). **Keine personenbezogenen Werte in Logs:** nachgewiesen in Schritt 17.

Ergebnis an den Nutzer: Tabelle mit Recall je Kategorie, Latenzen, Fail-closed ja/nein, Log-Scan ja/nein, Port-Prüfung ja/nein. Erst danach den Merge von `feat/pii-pseudonymisierung` vorschlagen. Externe Modelle bleiben bis zur DSB-Freigabe und zum AV-Vertrag deaktiviert (Spec Abschnitt 11).
