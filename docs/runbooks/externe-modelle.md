# Runbook: Externe KI-Modelle (OpenAI / Anthropic)

Die Plattform kann optional externe Modelle anbinden. **Standardzustand:
alles deaktiviert** — ohne bewusste Admin-Aktion verlässt kein Byte das System
(Zero-Data-Leak bleibt der Default).

## Datenschutz-Grundsätze (nicht verhandelbar)

| | Lokal (Qwen3) | Extern (GPT/Claude) |
|---|---|---|
| Chat-Eingaben | bleiben auf dem Server | **gehen pseudonymisiert an den Drittanbieter** (personenbezogene Daten werden vorher lokal ersetzt) |
| Wissensbasis (RAG) | ✅ immer lokal | ❌ technisch ausgeschlossen |
| Social-Media-Texte | ✅ immer lokal | ❌ technisch ausgeschlossen |
| Voraussetzung | — | **Freigabe durch DSB** (AVV mit Anbieter!) |

Die RAG-Suche und der content-service rufen den llm-service ohne
Modell-Parameter auf — sie können externe Modelle architektonisch nicht
erreichen. Nur der direkte Chat kann (nach Freigabe) extern.

## Aktivierung (Verwaltungs-UI → ⚙️ Einstellungen)

1. **Vorher**: DSB-Freigabe einholen, AVV mit OpenAI/Anthropic abschließen
2. API-Key des Anbieters unter „API-Keys externer Anbieter" hinterlegen
   (wird nie wieder angezeigt; Änderung wird auditiert)
3. Gewünschte Modelle in der Tabelle „KI-Modelle" aktivieren:
   - **Aktiv** = Modell ist nutzbar
   - **Für alle Nutzer** = jeder darf es nutzen; sonst individuelle Freigabe
4. Individuelle Freigabe: Tab 👥 Nutzer → „Modelle" → Häkchen setzen
5. Open-WebUI-Pipe `drk_models_pipe.py` installieren bzw. nach Updates neu
   einspielen: `python3 scripts/setup_openwebui.py` — freigegebene Modelle
   erscheinen als „🌐 EXTERN (Anthropic): …" bzw. „🌐 EXTERN (OpenAI): …"
   in der Modellauswahl

## Durchsetzung (Defense in Depth)

- **Gateway** prüft pro Anfrage: Modell aktiviert UND (für alle ODER
  Nutzer-Freigabe) — sonst HTTP 403 mit klarem Hinweis
- **llm-service** lehnt deaktivierte Modelle ab (zweite Schicht)
- **Audit**: Modell-Aktivierungen (`model.config`, mit Vermerk EXTERNER
  PROVIDER), Nutzer-Freigaben (`user.models`) und Key-Änderungen
  (`settings.apikeys`, nie der Key selbst) sind revisionssicher protokolliert
- Bei jeder Anfrage an ein externes Modell wird der Provider in den
  Metadaten geloggt (nie der Inhalt)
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

## Upgrade einer bestehenden Installation

Für Server, die schon ohne Datenschutzfilter laufen. Vorher sichern
(`scripts/backup.sh`, `.env` kopieren).

1. Code holen: `git pull` bzw. `git checkout <branch>`
2. Datenbank migrieren: `bash scripts/migrate.sh` (legt die `privacy_*`-Tabellen an)
3. `PRIVACY_HMAC_KEY` in die `.env` eintragen:
   ```bash
   echo "PRIVACY_HMAC_KEY=$(openssl rand -hex 32)" >> .env
   ```
   Den Schlüssel **nie mehr ändern** und mit der `.env` sichern. Er bildet die
   Prüfsummen der als privat erkannten Namen; mit einem neuen Schlüssel passt
   keine gespeicherte Prüfsumme mehr, das Gedächtnis „privater Name“ ist dann
   wertlos und jeder Name wird erneut eingestuft. Fehlt der Schlüssel oder ist er
   kürzer als 32 Zeichen, startet der `privacy-service` nicht (externe Modelle
   bleiben gesperrt, der Smoke-Test weist darauf hin).
4. Dienste bauen und starten:
   ```bash
   docker compose up -d --build privacy-service llm-service api-gateway open-webui
   ```
   Warten, bis `docker compose ps privacy-service` „healthy“ zeigt (10–60 s).
5. Pipes neu einspielen: `python scripts/setup_openwebui.py`. Dabei werden die
   Valves der Pipes zurückgesetzt – danach in Open WebUI (Admin → Funktionen →
   Pipe der externen Modelle → Valves) `admin_url` wieder setzen.
6. Open WebUI → Admin-Bereich → Einstellungen → Verbindungen: „OpenAI API“
   **ausschalten** und speichern. Die Einstellung ist in Open WebUI gespeichert;
   `ENABLE_OPENAI_API=false` aus der Compose-Datei wirkt nur bei Neuinstallationen.
7. `python3 scripts/smoke_test.py` – alle Zeilen ✅, auch „Privacy-Service“.

**Hinweise für den Betrieb:**
- **`admin_url` der Pipe setzen** (z. B. `https://ki.tog.de`). Ohne diesen Wert
  fehlt im Hinweis an den Nutzer der Link „Fehltreffer melden“.
- **Liste „Automatisch gelernt“ regelmäßig durchsehen.** Ein Nutzertext kann das
  lokale Sprachmodell dazu bringen, einen privaten Namen als „öffentlich“
  einzustufen (Prompt-Injection), dann bliebe dieser Name künftig für alle im
  Klartext. Falsche Einträge mit „Zurücknehmen“ widerrufen.
- **Einstufungsmodell:** Ob ein Name öffentlich ist, entscheidet das lokale Modell
  aus `OLLAMA_DEFAULT_MODEL` (`.env`). Es muss in Ollama installiert sein
  (`docker compose exec ollama ollama list`). Fehlt es, wartet jede Anfrage mit
  unbekannten Namen bis zu 5 s, und alle Namen werden ersetzt (auch Brahms,
  Goethe). Der Eintrag `privacy_model` in `system_settings` ist dagegen das
  Erkennungsmodell (GLiNER); ändert er sich, löscht der Dienst beim Start das
  Gelernte.
- **Modellversion:** Das Erkennungsmodell ist auf einen festen Commit gepinnt.
  Das zugrunde liegende Sprachmodell (Backbone `microsoft/mdeberta-v3-base`) lädt
  der Build in der aktuellen Version. Nach jedem Neubau des `privacy-service`
  daher die Recall-Auswertung laufen lassen:
  `docker run --rm --gpus all --network none drk-mv-ki-plattform-privacy-service python -m eval.run_eval`
  (Exit-Code 0 = Erkennung ≥ 95 % und 60.000 Zeichen < 3 s).

## Modell-Katalog erweitern

Neue Modelle per SQL (oder künftig No-Code-Admin):

```sql
INSERT INTO ai_models (id, provider, display_name) VALUES
  ('claude-haiku-4-5', 'anthropic', 'Claude Haiku 4.5 (extern!)');
```
