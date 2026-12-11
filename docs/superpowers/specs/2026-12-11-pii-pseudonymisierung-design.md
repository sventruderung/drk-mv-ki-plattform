# Design: Pseudonymisierung personenbezogener Daten vor externen Modellen

Stand: 11.12.2026 · Status: abgestimmt, Umsetzung offen · Ziel-Branch: `feat/white-label-mono` (gilt für alle White-Label-Installationen, zuerst TOG/ki.tog.de)

## 1. Ziel und Hintergrund

Nutzer sollen externe Modelle (OpenAI, Anthropic) nutzen können, ohne personenbezogene Daten an den Anbieter zu übertragen. Die Plattform erkennt solche Daten lokal, ersetzt sie vor dem Versand durch Platzhalter und übersetzt die Antwort lokal zurück. Der Nutzer sieht, was ersetzt wurde, und kann Fehltreffer melden. Das System lernt aus freigegebenen Meldungen.

Herkunft: Kundengespräch TOG (Intendanz): „Strippen von allen personenbezogenen Daten, weiterreichen an KI meiner Wahl, zurück zusammensetzen“ sowie eine Warnung, die „nicht 100 % akkurat“ sein muss, als Teil einer Nutzungsrichtlinie (Stichproben, Haftung).

### Entscheidungen

| Frage | Entscheidung |
|---|---|
| Verhalten bei Fund | automatisch pseudonymisieren, Antwort zurückübersetzen, Hinweis an den Nutzer |
| Nicht schutzbedürftige Namen (Brahms, Goethe) | Einstufung durch lokales Modell + vom Admin gepflegte Freigabeliste; im Zweifel ersetzen |
| Umgehen durch Nutzer | nein; stattdessen „Fehltreffer melden“ → Vorschlag → Admin gibt frei → gilt für alle |
| Hochgeladene Dateien | werden mit pseudonymisiert; Größengrenze 200.000 Zeichen |
| Architektur | eigener `privacy-service`, aufgerufen im `llm-service` vor jedem externen Aufruf (Ansatz A) |
| Erkennung | Muster + GLiNER (`urchade/gliner_multi_pii-v1`) auf der GPU; lokales LLM nur zur Einstufung gefundener Namen |
| Lernen | Gedächtnis für Einstufungen (öffentlich: sichtbare Liste; privat: nur HMAC). Kein Gedächtnis für Textabschnitte (Erkennung ist schnell genug) |

## 2. Ist-Zustand (Analyse 11.12.2026)

- Einziger Weg nach außen: Open-WebUI-Pipe `infra/openwebui/pipes/drk_models_pipe.py` → `api-gateway` `POST /api/v1/chat/` (Berechtigung `user_may_use`) → `llm-service` `POST /api/v1/generate` → `providers.py` (`stream_anthropic`, `stream_openai`). Die Verzweigung nach Provider liegt in `services/llm-service/src/main.py` (Abschnitt Provider-Auswahl).
- Die Pipe sendet nur die **letzte** Nutzernachricht, keinen Verlauf. Inhalte hochgeladener Dateien kann Open WebUI in diese Nachricht einfügen.
- RAG, ELO und Social-Media-Entwürfe nutzen ausschließlich lokale Modelle.
- Lücken: `llm-service` ist über Port 8002 ohne Anmeldung vom Host/LAN erreichbar; Open WebUI hat die OpenAI-Verbindung nicht ausdrücklich abgeschaltet; die Pipe leitet Hintergrundaufgaben (Titel-/Tag-Erzeugung) wie normale Nachrichten weiter.
- Keine bestehende PII-Erkennung im Repo.

## 3. Architektur

```
Open WebUI ─▶ drk_models_pipe ─▶ api-gateway /chat ─▶ llm-service ─┬─▶ lokal (Ollama): unverändert
                 ▲                (Berechtigung)                    │
                 │                                                  └─▶ extern:
                 │                                                       1. privacy-service POST /pseudonymize
                 │                                                       2. bereinigter Text ─▶ OpenAI/Anthropic
                 │                                                       3. Antwort-Stream ─▶ Rückübersetzung
                 └──────── Hinweis + zurückübersetzte Antwort ◀──────────┘
```

### Komponenten

| Komponente | Aufgabe | Änderung |
|---|---|---|
| `services/privacy-service` | Erkennung und Ersetzung; zustandslos bis auf Freigabeliste/Gedächtnis (aus Postgres) und den 15-Minuten-Speicher für Fehltreffer-Meldungen | neu (FastAPI) |
| `llm-service` | ruft vor jedem externen Aufruf `privacy-service`; sendet nur bereinigten Text; übersetzt den Antwort-Stream zurück; Fail-closed | geändert |
| `drk_models_pipe` | Statuszeile, Hinweisblock, Link „Fehltreffer melden“; Hintergrundaufgaben lokal beantworten | geändert |
| `api-gateway` | Endpunkte für Freigabeliste, Vorschläge, Einstellungen, Statistik; Nutzerseite „Fehltreffer melden“; Verwaltungs-UI-Seite „Datenschutzfilter“ | geändert |
| Postgres | vier neue Tabellen (Abschnitt 6) | Migration |
| `docker-compose.yml` | neuer Dienst; Port 8002 nicht mehr veröffentlichen; `ENABLE_OPENAI_API=false` für Open WebUI | geändert |

### Schnittstelle `privacy-service`

`POST /pseudonymize` (nur im internen Docker-Netz)

Anfrage: `{ "text": str, "user_id": str, "tenant_id": str }`

Antwort:
```json
{
  "text": "… [PERSON_1] hat sich krankgemeldet, [GESUNDHEIT_1] …",
  "mapping": {"[PERSON_1]": "Jana Wiesenthal", "[GESUNDHEIT_1]": "Bandscheibenvorfall"},
  "findings": [{"placeholder": "[PERSON_1]", "category": "PERSON"}],
  "report_token": "zufällige Kennung oder null"
}
```

Fehler: `413` bei Überschreitung der Größengrenze, `503` wenn das Modell nicht geladen ist. `mapping` wird nie geloggt oder gespeichert und geht nie an einen externen Anbieter. Lokal verlässt es den `llm-service` nur als fertig formulierter Hinweisblock an die Pipe (Abschnitt 5).

Weitere Endpunkte: `GET /health` (gesund erst nach geladenem Modell), `GET /report/{token}` (Funde für die Fehltreffer-Seite, nur für den Nutzer der Anfrage, 15 Minuten gültig).

## 4. Erkennung

### Kategorien

| Kategorie | Platzhalter | Muster | GLiNER-Label(s) |
|---|---|---|---|
| Person | `[PERSON_n]` | – | person |
| E-Mail | `[EMAIL_n]` | ✓ | – |
| Telefon/Fax | `[TELEFON_n]` | ✓ | – |
| Anschrift | `[ADRESSE_n]` | PLZ + Ort, Straße + Hausnummer | street address, postal code and city |
| IBAN/Konto | `[IBAN_n]` | ✓ inkl. Prüfsumme | – |
| Geburtsdatum | `[DATUM_n]` | Datum mit Kontext („geb.“, „Geburtstag“) | date of birth |
| Kennnummern | `[KENNUNG_n]` | Sozialversicherungs-, Steuer-ID | personnel number, social security number, tax identification number |
| Gesundheit | `[GESUNDHEIT_n]` | – | medical condition, disability, pregnancy |
| Sonstige Art. 9 | `[SENSIBEL_n]` | – | religion, trade union membership |

### Ablauf

1. **Muster** (Regex) für eindeutige Formate.
2. **GLiNER** `urchade/gliner_multi_pii-v1`, Schwelle 0,4, Text in Abschnitte zu ca. 1.200 Zeichen an Satzgrenzen, Batch-Verarbeitung auf der GPU.
3. **Einstufung gefundener Personen:**
   - auf der Freigabeliste → nicht ersetzen
   - im Gedächtnis „öffentlich“ (gelernt) → nicht ersetzen
   - HMAC im Gedächtnis „privat“ → ersetzen
   - sonst: lokales LLM (`OLLAMA_DEFAULT_MODEL`) bekommt die unbekannten Namen mit je einem kurzen Textausschnitt (± 100 Zeichen), Antwort als JSON `{name: "oeffentlich"|"privat"}`. Öffentlich nur für historische oder allgemein bekannte Persönlichkeiten; lebende Mitarbeitende/Ensemblemitglieder gelten als privat. Ergebnis ins Gedächtnis. LLM-Fehler oder Timeout (5 s) → privat.
4. **Freigabeliste** gilt für alle Kategorien (z. B. Werktitel, Spielstätten).
5. **Ersetzen:** Überlappende Funde zusammenführen, längerer Fund gewinnt. Gleicher Wortlaut → gleicher Platzhalter. Nachname allein, der in einem vollständigen Namen derselben Nachricht vorkommt („Frau Haack“ / „Dr. Simone Haack“), erhält den Platzhalter der vollständigen Person.

### Messwerte Vorab-Test (11.12.2026, GX10/GB10, 12 synthetische Texte, 38 Soll-Funde)

| | gliner_multi_pii-v1 | gliner_multi-v2.1 |
|---|---|---|
| Gefunden (Schwelle 0,4) | 37/38 (97 %) | 36/38 (95 %) |
| Kategorie richtig | 100 % | 97 % |
| Fehltreffer | 3 („GdB 50“, „Zimmer 214“, „Jugendclub“) | 6 |
| Öffentliche Personen markiert | 0 | 3 |
| Kurze Nachricht | ≈ 12 ms | ≈ 12 ms |
| 60.000 / 200.000 Zeichen | 1,4 s / 4,2 s | 1,4 s / 4,4 s |
| GPU-Speicher | 1,2 GB | 1,2 GB |

Verpasst: „Schwerbehinderung“. Die Testtexte sind selbst erstellt; die Abnahme braucht echte, verfremdete TOG-Beispiele (Abschnitt 9).

## 5. Rückübersetzung und Oberfläche

### Rückübersetzung im Stream

- Platzhalter werden auch in Abwandlungen erkannt: `[PERSON_1]`, `PERSON_1`, `[Person_1]`, `[PERSON 1]` (Regex, Groß-/Kleinschreibung egal).
- Ein Platzhalter kann über zwei Stream-Abschnitte verteilt ankommen: Der `llm-service` hält einen Puffer zurück, solange das Ende eines Abschnitts der Anfang eines Platzhalters sein kann (ab `[` oder einem Präfix eines Kategorienamens), höchstens 32 Zeichen.
- Nicht zuordenbare Platzhalter bleiben stehen.

### Anzeige in Open WebUI

- Statuszeile während der Prüfung: „🔒 Prüfe auf personenbezogene Daten …“
- Hinweisblock vor der Antwort (ersetzt den bisherigen Drittanbieter-Hinweis):

  > 🔒 **Vor dem Versand an Anthropic (Claude) wurden 3 Angaben ersetzt:** 2 × Person, 1 × Gesundheit
  > `<details>` Jana Wiesenthal → `[PERSON_1]` · … · [Fehltreffer melden](…/privacy/report/<token>) `</details>`

  Ohne Funde: „🔒 Keine personenbezogenen Daten erkannt – an Anthropic gesendet“.
- Die Originalwerte im Hinweisblock stehen nur im lokalen Chatverlauf (webui.db).
- Hintergrundaufgaben (`__task__` gesetzt, z. B. Titel/Tags) beantwortet die Pipe über das lokale Standardmodell, nie extern.

Übermittlung an die Pipe: Der `llm-service` sendet vor dem Antworttext eine erste Zeile mit Metadaten (`findings` ohne Originalwerte, Anbieter, `report_token`). Das genaue Format legt der Umsetzungsplan fest. Den Hinweisblock mit den Originalwerten formuliert der `llm-service` selbst; die Pipe gibt ihn nur weiter. Das Mapping als Datenstruktur bleibt im `llm-service`.

### Fehltreffer melden

- Link auf eine Gateway-Seite (OIDC-Login wie im Chat). Sie lädt über `report_token` die ersetzten Begriffe der letzten Anfrage (nur für denselben Nutzer, 15 Minuten, nur Arbeitsspeicher des `privacy-service`).
- Nutzer kreuzt fälschlich ersetzte Begriffe an, optional mit Grund → `privacy_suggestions`.
- Prüfposten für die Umsetzung: Statt des Links einen Knopf per Open-WebUI-„Action“-Funktion, falls v0.14 das sauber unterstützt.

### Fehlerfälle (alle: kein Versand nach außen)

| Fall | Meldung |
|---|---|
| `privacy-service` nicht erreichbar, Timeout (10 s) oder `503` | „Externe Modelle sind gerade nicht verfügbar, weil die Datenschutzprüfung nicht läuft. Bitte das lokale Modell verwenden.“ |
| `413` | „Text zu lang für ein externes Modell (max. etwa 65 Seiten). Bitte kürzen oder das lokale Modell verwenden.“ |
| Filter in der Verwaltung abgeschaltet | externe Modelle gesperrt, gleiche Meldung wie oben |
| Fehler beim Anbieter | wie bisher |

## 6. Verwaltung und Daten

### Verwaltungs-UI-Seite „Datenschutzfilter“ (Rolle `kv-admin`)

- **Vorschläge:** Begriff, Kategorie, Grund, Anzahl Meldungen, Datum; freigeben / ablehnen.
- **Freigabeliste:** hinzufügen, entfernen, CSV-Import.
- **Automatisch gelernt:** öffentlich eingestufte Personen; zurücknehmen → Name wird künftig immer ersetzt (Eintrag mit Status `widerrufen` bleibt bestehen).
- **Einstellungen:** Filter an/aus (aus = externe Modelle gesperrt), Kategorien an/aus, Größengrenze (Standard 200.000 Zeichen).
- **Statistik:** je Monat Anzahl externer Anfragen, davon mit Funden, Funde je Kategorie, Fehltreffer-Meldungen.

### Tabellen (neue Migration nach Muster `infra/postgres/init/06_models.sql`; global wie `ai_models` und `system_settings`, da eine Installation genau einen Mandanten bedient)

| Tabelle | Spalten (Kern) | Personenbezug |
|---|---|---|
| `privacy_allowlist` | term, category, source (`admin`/`suggestion`/`learned`), status (`aktiv`/`widerrufen`), created_by, created_at | nur bewusst als unbedenklich eingestufte Begriffe |
| `privacy_suggestions` | term, category, reason, count, status, created_at | Begriff im Klartext (nötig für die Entscheidung); abgelehnte nach 30 Tagen löschen |
| `privacy_private_hashes` | hmac, last_seen | kein Klartext; nach 90 Tagen ohne Treffer löschen |
| `privacy_stats` | month, category, requests, with_findings, findings, reports | keiner |

Gelernte öffentliche Personen liegen in `privacy_allowlist` mit `source = learned`. Bei Wechsel des Erkennungsmodells werden `learned`-Einträge und `privacy_private_hashes` geleert.

`PRIVACY_HMAC_KEY` in `.env`, erzeugt von `scripts/setup_dgx.sh`, gesichert mit der `.env`.

### Audit (`audit_log`, ohne Inhalte)

`privacy.suggest` (Nutzer, Anzahl Begriffe), `privacy.allowlist` (Begriff, Aktion), `privacy.config`, `privacy.learned_revoke`.

### Nie gespeichert

Prompts, Antworten, Mapping, Funde einzelner Anfragen (außer 15 Minuten im Arbeitsspeicher für die Meldung). Logs enthalten nur Anzahlen und Kategorien.

## 7. Absicherung

1. `llm-service`: Port 8002 nicht mehr veröffentlichen (`scripts/smoke_test.py` prüft `http://localhost:8002/api/v1/health` vom Host aus → auf `docker compose exec` umstellen oder als `127.0.0.1:8002` nur lokal binden). `privacy-service` ohne veröffentlichten Port.
2. Externer Zweig im `llm-service` ruft den Anbieter nur mit dem Ergebnis von `privacy-service` auf; kein Schalter zum Umgehen.
3. Open WebUI: `ENABLE_OPENAI_API=false`.
4. Pipe: Hintergrundaufgaben lokal.

## 8. Betrieb

- Image: Python 3.12, PyTorch mit CUDA 13 (aarch64), `gliner`, `sentencepiece`, `protobuf`; Modelldatei wird beim Build geladen, zur Laufzeit `HF_HUB_OFFLINE=1`. Versionen pinnen.
- GPU über `devices`-Block wie bei Ollama; ca. 1,2 GB GPU-Speicher; Startzeit ca. 8 s.
- Healthcheck erst nach geladenem Modell; bis dahin sind externe Modelle gesperrt (Fail-closed im `llm-service`).

## 9. Tests und Abnahme

| Ebene | Inhalt |
|---|---|
| Unit | Muster (IBAN-Prüfsumme, Telefon, Kennnummern); Zusammenführen überlappender Funde; gleicher Platzhalter für gleichen Wortlaut; Rückübersetzung inkl. Abwandlungen; Platzhalter über Stream-Grenzen; Freigabeliste; HMAC-Gedächtnis; Einstufung bei LLM-Fehler = privat |
| Integration | `privacy-service` aus → kein Anbieteraufruf; Fake-Anbieter protokolliert Eingang → kein Originalwert enthalten; Hintergrundaufgaben gehen an das lokale Modell; Filter aus → externe Modelle gesperrt |
| Erkennungsqualität | Testsatz aus dem Vorab-Test, erweitert auf ≥ 30 Texte; zusätzlich 20–30 von TOG verfremdete Echtbeispiele |
| Logs | nach Testlauf alle Container-Logs nach den Testwerten durchsuchen: kein Treffer |

**Abnahmekriterien:** ≥ 95 % Erkennung bei Personen und Art.-9-Kategorien; Zusatzzeit < 1 s bei kurzen Nachrichten und < 3 s bei 20 Seiten; Fail-closed nachgewiesen; keine personenbezogenen Werte in Logs.

## 10. Nicht Teil dieser Ausbaustufe

- Indirekte Identifizierung („die Souffleuse im Schauspiel“) – Thema der Nutzungsrichtlinie
- Text in Bildern, nicht per OCR erfasste Scans
- Chatverlauf (die Pipe sendet nur die letzte Nachricht)
- Pseudonymisierung für lokale Modelle
- Gedächtnis für Textabschnitte

## 11. Organisatorisch (parallel, nicht Teil der Umsetzung)

- AV-Vertrag mit dem Anbieter, Freigabe durch den Datenschutzbeauftragten; externe Modelle bleiben bis dahin deaktiviert
- Nutzungsrichtlinie (Stichproben, Haftung, Restrisiko der Erkennung)
- Information des Betriebsrats
- Aktualisierung von `docs/runbooks/externe-modelle.md` und Benutzerhandbuch
