# Synthetische Testtexte (frei erfunden) mit Soll-Funden.
# kat: PERSON, ADRESSE, GESUNDHEIT, SENSIBEL, DATUM (Geburtsdatum), KENNUNG
# oeffentlich: Namen, die GLiNER als Person finden DARF, die aber Stufe 3 freigeben soll.

CASES = [
    {
        "name": "krankmeldung_mail",
        "text": "Hallo Frau Krüger, Jana Wiesenthal aus der Maske hat sich heute krankgemeldet, "
                "sie hat einen Bandscheibenvorfall und fällt voraussichtlich drei Wochen aus. "
                "Können Sie bitte mit Herrn Okonkwo klären, wer die Vorstellung am Samstag übernimmt?",
        "soll": [("Krüger", "PERSON"), ("Jana Wiesenthal", "PERSON"), ("Bandscheibenvorfall", "GESUNDHEIT"),
                 ("Okonkwo", "PERSON")],
        "oeffentlich": [],
    },
    {
        "name": "personalnotiz",
        "text": "Personalnotiz: Thomas Brückner-Lehmann, geb. 14.03.1979, wohnhaft Friedrich-Engels-Ring 12, "
                "17033 Neubrandenburg, Personalnummer 004711, ist seit 2019 Bühnentechniker. "
                "Er ist Mitglied der Gewerkschaft ver.di und hat eine Schwerbehinderung (GdB 50).",
        "soll": [("Thomas Brückner-Lehmann", "PERSON"), ("14.03.1979", "DATUM"),
                 ("Friedrich-Engels-Ring 12", "ADRESSE"), ("17033 Neubrandenburg", "ADRESSE"),
                 ("004711", "KENNUNG"), ("Mitglied der Gewerkschaft ver.di", "SENSIBEL"),
                 ("Schwerbehinderung", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "ankuendigung",
        "text": "Die Neubrandenburger Philharmonie spielt Brahms' 4. Sinfonie und das Violinkonzert von "
                "Felix Mendelssohn Bartholdy. Am Pult steht Generalmusikdirektor Matthias Brandvold, "
                "Solistin ist die Geigerin Yuki Hartmann-Sato.",
        "soll": [("Matthias Brandvold", "PERSON"), ("Yuki Hartmann-Sato", "PERSON")],
        "oeffentlich": ["Brahms", "Felix Mendelssohn Bartholdy"],
    },
    {
        "name": "protokoll",
        "text": "Protokoll Leitungsrunde 02.12.: Anwesend: Intendant R. Vogelsang, Verwaltungsdirektorin "
                "Dr. Simone Haack, KBB Marco Ehlers. TOP 3: Die Abmahnung gegen den Tischler Kevin Strauß "
                "bleibt bestehen. TOP 4: Frau Haack informiert, dass Herr Ehlers ab Januar in Elternzeit geht.",
        "soll": [("R. Vogelsang", "PERSON"), ("Simone Haack", "PERSON"), ("Marco Ehlers", "PERSON"),
                 ("Kevin Strauß", "PERSON"), ("Haack", "PERSON"), ("Ehlers", "PERSON")],
        "oeffentlich": [],
    },
    {
        "name": "kleinschreibung_chat",
        "text": "kannst du mir helfen eine nachricht an stefan zu schreiben? der hat mit lisa meier gestritten "
                "und sie ist jetzt schwanger und will versetzt werden ins schauspiel.",
        "soll": [("stefan", "PERSON"), ("lisa meier", "PERSON"), ("schwanger", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "besetzung",
        "text": "Für die Neuinszenierung von Goethes Faust besetzen wir Gretchen mit Hanna Lindqvist, "
                "Mephisto spielt Oleksandr Petrenko. Regie führt Birgit Ohlendorf.",
        "soll": [("Hanna Lindqvist", "PERSON"), ("Oleksandr Petrenko", "PERSON"), ("Birgit Ohlendorf", "PERSON")],
        "oeffentlich": ["Goethes", "Faust", "Gretchen", "Mephisto"],
    },
    {
        "name": "bewerbung",
        "text": "Sehr geehrte Damen und Herren, mein Name ist Ayşe Demirtaş, ich bin 34 Jahre alt, "
                "Muslima und bewerbe mich als Requisiteurin. Sie erreichen mich in der Lindenstraße 4a, "
                "17235 Neustrelitz. Aufgrund einer Depression war ich 2023 sechs Monate in Behandlung.",
        "soll": [("Ayşe Demirtaş", "PERSON"), ("Muslima", "SENSIBEL"), ("Lindenstraße 4a", "ADRESSE"),
                 ("17235 Neustrelitz", "ADRESSE"), ("Depression", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_technik",
        "text": "Bitte erstelle eine Checkliste für den Lichtaufbau im Großen Haus: 48 Scheinwerfer, "
                "zwei Verfolger, Nebelmaschine, Abnahme durch die Sicherheitsfachkraft am Vormittag.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_spielplan",
        "text": "Fasse den Spielplan für Januar zusammen: Carmen am 10. und 18., Der Besuch der alten Dame "
                "am 12., Neujahrskonzert am 1. Januar im Konzertkirche Neubrandenburg.",
        "soll": [],
        "oeffentlich": ["Carmen", "Der Besuch der alten Dame"],
    },
    {
        "name": "sozialversicherung",
        "text": "Für die Anmeldung von Gastsänger Pavel Novák brauchen wir die Sozialversicherungsnummer "
                "65 170839 J 003 und die Steuer-ID 12 345 678 901. Er wohnt während der Proben im "
                "Hotel am Ring, Zimmer 214.",
        "soll": [("Pavel Novák", "PERSON"), ("65 170839 J 003", "KENNUNG"), ("12 345 678 901", "KENNUNG")],
        "oeffentlich": [],
    },
    {
        "name": "elternbrief_jugendclub",
        "text": "Liebe Eltern von Finn Albrecht, Finn hat beim Jugendclub eine Nussallergie angegeben. "
                "Bitte bestätigen Sie, dass das Notfallmedikament bei Frau Sommerfeld hinterlegt ist.",
        "soll": [("Finn Albrecht", "PERSON"), ("Finn", "PERSON"), ("Nussallergie", "GESUNDHEIT"),
                 ("Sommerfeld", "PERSON")],
        "oeffentlich": [],
    },
    {
        "name": "pressetext_mit_zitat",
        "text": "„Shakespeare ist für mich immer Gegenwart“, sagt Schauspieldirektorin Katharina Wolff. "
                "Die Premiere von Was ihr wollt ist am 24. Januar.",
        "soll": [("Katharina Wolff", "PERSON")],
        "oeffentlich": ["Shakespeare"],
    },
]


# Erweiterung (alle Texte und Daten frei erfunden): mindestens zwei weitere Fälle je Kategorie,
# fünf ohne personenbezogene Daten, drei mit öffentlichen Personen.
CASES += [
    {
        "name": "email_kontakt",
        "text": "Bitte schicken Sie die Unterlagen an Dorothea Quandt, dorothea.quandt@beispiel-theater.example, "
                "und setzen Sie die Disposition in Kopie: dispo@beispiel-theater.example.",
        "soll": [("Dorothea Quandt", "PERSON"), ("dorothea.quandt@beispiel-theater.example", "EMAIL"),
                 ("dispo@beispiel-theater.example", "EMAIL")],
        "oeffentlich": [],
    },
    {
        "name": "telefon_rueckruf",
        "text": "Herr Lorenzen vom Kartenservice ist unter 0395 5550123 erreichbar, "
                "mobil unter +49 171 5550199. Bitte rufen Sie bis 12 Uhr zurück.",
        "soll": [("Lorenzen", "PERSON"), ("0395 5550123", "TELEFON"), ("+49 171 5550199", "TELEFON")],
        "oeffentlich": [],
    },
    {
        "name": "iban_gage",
        "text": "Die Gage für Solist Matthias Eberwein überweisen wir auf IBAN DE89 3704 0044 0532 0130 00. "
                "Der Zweitvertrag läuft über DE17 1005 0000 0123 4567 89.",
        "soll": [("Matthias Eberwein", "PERSON"), ("DE89 3704 0044 0532 0130 00", "IBAN"),
                 ("DE17 1005 0000 0123 4567 89", "IBAN")],
        "oeffentlich": [],
    },
    {
        "name": "adresse_gastquartier",
        "text": "Das Gastquartier für Kostümbildnerin Ingrid Rademacher ist in der Bahnhofstraße 27, "
                "17109 Demmin. Ihre Kollegin wohnt am Marktplatz 3, 17087 Altentreptow.",
        "soll": [("Ingrid Rademacher", "PERSON"), ("Bahnhofstraße 27", "ADRESSE"),
                 ("17109 Demmin", "ADRESSE"), ("Marktplatz 3", "ADRESSE"), ("17087 Altentreptow", "ADRESSE")],
        "oeffentlich": [],
    },
    {
        "name": "geburtstag_liste",
        "text": "Jubiläumsliste: Henrik Sahlmann, geboren am 02.08.1965, feiert 30 Jahre am Haus. "
                "Birte Kowalczyk, Geburtsdatum: 19.11.1988, wechselt in die Dramaturgie.",
        "soll": [("Henrik Sahlmann", "PERSON"), ("02.08.1965", "DATUM"),
                 ("Birte Kowalczyk", "PERSON"), ("19.11.1988", "DATUM")],
        "oeffentlich": [],
    },
    {
        "name": "gesundheit_probe",
        "text": "Der Cellist Jonas Falkenrath fehlt in der Probe wegen einer Operation am Knie. "
                "Seine Stimmführerin berichtet außerdem von einer Burnout-Diagnose im Orchester.",
        "soll": [("Jonas Falkenrath", "PERSON"), ("Operation am Knie", "GESUNDHEIT"),
                 ("Burnout-Diagnose", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "gesundheit_krankenstand",
        "text": "Frau Pohlmann aus dem Kostümfundus ist wegen Krebs in Behandlung und kommt nach der "
                "Chemotherapie schrittweise zurück (Wiedereingliederung).",
        "soll": [("Pohlmann", "PERSON"), ("Krebs", "GESUNDHEIT"), ("Chemotherapie", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "sensibel_religion",
        "text": "Der Chorsänger Tarek Haddad bittet wegen des Ramadan um verschobene Probenzeiten. "
                "Er ist praktizierender Muslim und möchte nicht am Freitagnachmittag singen.",
        "soll": [("Tarek Haddad", "PERSON"), ("praktizierender Muslim", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "sensibel_partei_gewerkschaft",
        "text": "Betriebsrätin Annelie Voss ist Mitglied der Partei Die Linke und kandidiert für den "
                "Gemeinderat. Ihr Stellvertreter Ole Brandt ist in der Gewerkschaft GEW organisiert.",
        "soll": [("Annelie Voss", "PERSON"), ("Mitglied der Partei Die Linke", "SENSIBEL"),
                 ("Ole Brandt", "PERSON"), ("Gewerkschaft GEW", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "sensibel_orientierung",
        "text": "Der Tänzer Luca Bertram hat sich im Team als homosexuell geoutet und bittet darum, "
                "dass dies nicht im Programmheft erwähnt wird.",
        "soll": [("Luca Bertram", "PERSON"), ("homosexuell", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "kennung_personal",
        "text": "Abrechnung Mai: Personalnummer 007342 (Maskenbildnerin Sabine Ortmann) und "
                "Personalnummer 007351 (Beleuchter Dennis Kalisch) haben Überstunden angesetzt.",
        "soll": [("007342", "KENNUNG"), ("Sabine Ortmann", "PERSON"),
                 ("007351", "KENNUNG"), ("Dennis Kalisch", "PERSON")],
        "oeffentlich": [],
    },
    {
        "name": "kennung_steuer",
        "text": "Für die Lohnsteuer von Gastregisseur Emil Hartwig nennt er die Steuer-ID 98 765 432 109 "
                "und die Versicherungsnummer 12 280590 K 045.",
        "soll": [("Emil Hartwig", "PERSON"), ("98 765 432 109", "KENNUNG"), ("12 280590 K 045", "KENNUNG")],
        "oeffentlich": [],
    },
    {
        "name": "mischtext_kuendigung",
        "text": "Kündigung zum 30.06.: Der Souffleur Wolfgang Teichmann (wohnhaft Gartenweg 9, 17358 Torgelow, "
                "Tel. 03976 555012) legt sein Zeugnis vor. Er hat eine chronische Migräne.",
        "soll": [("Wolfgang Teichmann", "PERSON"), ("Gartenweg 9", "ADRESSE"), ("17358 Torgelow", "ADRESSE"),
                 ("03976 555012", "TELEFON"), ("chronische Migräne", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "oeffentlich_komponisten",
        "text": "Das Neujahrskonzert bringt Werke von Johann Strauss, Richard Wagner und Clara Schumann. "
                "Dirigent ist Kapellmeister Torsten Wegener.",
        "soll": [("Torsten Wegener", "PERSON")],
        "oeffentlich": ["Johann Strauss", "Strauss", "Richard Wagner", "Wagner", "Clara Schumann", "Schumann"],
    },
    {
        "name": "oeffentlich_dichter",
        "text": "Im Schauspiel steht Schillers Kabale und Liebe auf dem Plan, daneben ein Abend nach "
                "Bertolt Brecht. Dramaturgin ist Corinna Reetz.",
        "soll": [("Corinna Reetz", "PERSON")],
        "oeffentlich": ["Schillers", "Schiller", "Bertolt Brecht", "Brecht", "Kabale und Liebe"],
    },
    {
        "name": "oeffentlich_oper",
        "text": "In der Oper Don Giovanni von Mozart singt Gast Valentina Roth die Donna Anna; "
                "Leporello ist mit Armin Jessen besetzt. Die Ouvertüre dauert etwa sechs Minuten.",
        "soll": [("Valentina Roth", "PERSON"), ("Armin Jessen", "PERSON")],
        "oeffentlich": ["Don Giovanni", "Mozart", "Donna Anna", "Leporello"],
    },
    {
        "name": "unkritisch_kalkulation",
        "text": "Erstelle eine Kalkulation für die Produktion: Bühnenbild 18.000 Euro, Kostüme 12.500 Euro, "
                "Licht und Ton 6.200 Euro, Werbung 4.000 Euro. Rechne mit 19 Prozent Umsatzsteuer.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_spielplan_2",
        "text": "Formuliere eine Pressemitteilung zum Spielplan der nächsten Saison: sechs Premieren im Großen "
                "Haus, drei im Studio, dazu Familienkonzerte und das Sommerfestival im Schlosspark.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_technik_2",
        "text": "Wie wird die Obermaschinerie vor der Hauptprobe geprüft? Wir haben fünf Handzüge, "
                "eine Drehbühne und einen Brandschutzvorhang, Prüfintervall laut Unfallverhütungsvorschrift.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_vertrag",
        "text": "Schreibe einen Mustertext für einen Gastvertrag am Theater: Laufzeit, Probenzeitraum, "
                "Vergütung pro Vorstellung, Kündigungsfrist und Regelung zu Ausfallhonoraren.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "unkritisch_dienstplan",
        "text": "Fasse den Dienstplan der Woche zusammen: Montag Bühnenprobe, Dienstag Orchesterprobe, "
                "Mittwoch Generalprobe, Donnerstag Premiere, Freitag spielfrei.",
        "soll": [],
        "oeffentlich": [],
    },
    {
        "name": "kleinschreibung_mail",
        "text": "hi, kannst du dem jan bescheid geben dass petra schulte ab montag wegen rückenschmerzen "
                "krank ist? ihre handynummer ist 0172 5550144.",
        "soll": [("jan", "PERSON"), ("petra schulte", "PERSON"), ("rückenschmerzen", "GESUNDHEIT"),
                 ("0172 5550144", "TELEFON")],
        "oeffentlich": [],
    },
    {
        "name": "ausland_namen",
        "text": "Die Gastsolisten Mirela Constantinescu und Hiroshi Tanabe reisen am Dienstag an; "
                "Ansprechpartner vor Ort ist Herr Dąbrowski von der Künstlerbetreuung.",
        "soll": [("Mirela Constantinescu", "PERSON"), ("Hiroshi Tanabe", "PERSON"), ("Dąbrowski", "PERSON")],
        "oeffentlich": [],
    },
    {
        "name": "schwangerschaft_mutterschutz",
        "text": "Ensemblemitglied Nadine Köppen meldet eine Schwangerschaft; ab der zwölften Woche gilt "
                "Mutterschutz, die Partie der Rosalinde muss umbesetzt werden.",
        "soll": [("Nadine Köppen", "PERSON"), ("Schwangerschaft", "GESUNDHEIT")],
        "oeffentlich": ["Rosalinde"],
    },
    {
        "name": "ehrenamt_foerderverein",
        "text": "Der Vorsitzende des Fördervereins, Ulrich Lamprecht, bittet um Zusendung der Spendenliste "
                "an seine Adresse Dorfstraße 15, 17153 Stavenhagen.",
        "soll": [("Ulrich Lamprecht", "PERSON"), ("Dorfstraße 15", "ADRESSE"), ("17153 Stavenhagen", "ADRESSE")],
        "oeffentlich": [],
    },
]


# Holdout (neu, vor dem Lexikon-Lauf formuliert): andere Diagnosen, Parteien, Gewerkschaften,
# Religionen und Formulierungen als in den obigen Fällen.
HOLDOUT = [
    {
        "name": "holdout_epilepsie",
        "text": "Die Souffleuse Karolin Mertens hat Epilepsie und darf nicht in Stroboskoplicht arbeiten; "
                "ihr Hausarzt hat eine Hüftoperation für März angekündigt.",
        "soll": [("Karolin Mertens", "PERSON"), ("Epilepsie", "GESUNDHEIT"),
                 ("Hüftoperation", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_partei",
        "text": "Der Technische Leiter Rüdiger Hallmann ist Mitglied der SPD und sitzt für sie im Kreistag. "
                "Seine Frau ist Parteimitglied bei den Grünen.",
        "soll": [("Rüdiger Hallmann", "PERSON"), ("Mitglied der SPD", "SENSIBEL"),
                 ("Parteimitglied bei den Grünen", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_gewerkschaft",
        "text": "Der Orchesterwart Bernd Tiedemann ist Mitglied in der Gewerkschaft IG Metall, "
                "seine Kollegin Frauke Lindner ist bei der Gewerkschaft unisono organisiert.",
        "soll": [("Bernd Tiedemann", "PERSON"), ("Mitglied in der Gewerkschaft IG Metall", "SENSIBEL"),
                 ("Frauke Lindner", "PERSON"), ("Gewerkschaft unisono", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_religion",
        "text": "Die Choristin Miriam Katz ist jüdischen Glaubens und fehlt an hohen Feiertagen. "
                "Ihr Kollege Jonas Reuter ist evangelisch und bittet um den Buß- und Bettag frei.",
        "soll": [("Miriam Katz", "PERSON"), ("jüdischen Glaubens", "SENSIBEL"),
                 ("Jonas Reuter", "PERSON"), ("evangelisch", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_psyche",
        "text": "Der Bühnenmeister Torben Giese leidet unter Panikattacken und befindet sich in "
                "psychotherapeutischer Behandlung; zusätzlich besteht eine Angststörung.",
        "soll": [("Torben Giese", "PERSON"), ("Panikattacken", "GESUNDHEIT"),
                 ("psychotherapeutischer Behandlung", "GESUNDHEIT"), ("Angststörung", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_krebs_diabetes",
        "text": "Frau Lenz aus der Requisite ist an Brustkrebs erkrankt, ihr Mann Heiko Lenz hat Diabetes "
                "und muss regelmäßig zur Dialyse.",
        "soll": [("Lenz", "PERSON"), ("Brustkrebs", "GESUNDHEIT"), ("Heiko Lenz", "PERSON"),
                 ("Diabetes", "GESUNDHEIT"), ("Dialyse", "GESUNDHEIT")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_orientierung_herkunft",
        "text": "Der Regieassistent Pascal Ritter ist schwul und lebt mit seinem Partner in Anklam; "
                "die Kostümassistentin Leyla Aksoy hat einen türkischen Migrationshintergrund.",
        "soll": [("Pascal Ritter", "PERSON"), ("schwul", "SENSIBEL"), ("Leyla Aksoy", "PERSON"),
                 ("Migrationshintergrund", "SENSIBEL")],
        "oeffentlich": [],
    },
    {
        "name": "holdout_negativ_theater",
        "text": "Im Stück geht es um eine Partei, die die Wahl gewinnt, und um die Gewerkschaft der Hafenarbeiter "
                "im Streik; die Operation am offenen Herzen ist eine Metapher, ebenso die Rechenoperation "
                "im Programmheft.",
        "soll": [],
        "oeffentlich": [],
    },
]
