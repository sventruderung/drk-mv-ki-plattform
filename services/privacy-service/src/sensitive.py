"""Lexikon-Muster für besondere Kategorien (DSGVO Art. 9): GESUNDHEIT und SENSIBEL.

Der Fund ist die sensible Phrase selbst. Bewusst präzise: Wortanfang-Treffer
(\\b ... \\w*) erlauben Flexion und Komposita ("Chemotherapien", "Krankschreibung"),
verhindern aber Fehltreffer wie "Rechenoperation" oder "Kurve".
"""

import re

from .spans import Span

_F = re.IGNORECASE
_CAP = r"(?-i:[A-ZÄÖÜ])[\wäöüß-]*"
_BODY = (
    r"(?:Knie|Hüft|Herz|Rücken|Schulter|Bandscheiben|Augen|Blinddarm|Gallen|Magen|Ohr|Fuß|"
    r"Hand|Wirbelsäulen|Gelenk|Brust|Darm|Nieren|Leber|Lungen|Schilddrüsen|Mandel)"
)
_PARTIES = (
    r"(?:CDU|CSU|SPD|FDP|AfD|BSW|Bündnis\s?90/Die\s+Grünen|Die\s+Grünen|Grünen|Die\s+Linke|"
    r"Linkspartei|Freien?\s+Wählern?|Volt|Piraten)"
)
_UNIONS = r"(?:ver\.di|Verdi|GEW|IG\s+Metall|IG\s+BAU|DOV|unisono|GDBA|VdO|GdP|DGB|EVG|NGG)"
_MEMBER_OF = r"Mitglied(?:er)?\s+(?:der|in\s+der|bei\s+der|von|bei)\s+"

_GESUNDHEIT = [
    r"\bSchwerbehinder\w*", r"\bBehinderung\w*", r"\bGdB\s?\d{1,3}\b",
    r"\bChemotherap\w*", r"\bBestrahlung\w*", r"\bDialyse\w*", r"\bRehabilitation\w*",
    r"\bReha\b\w*", r"\bKuraufenthalt\w*", r"\bzur\s+Kur\b",
    r"\bKrankschreibung\w*", r"\bkrankgeschrieben\w*", r"\bAU-Bescheinigung\w*",
    r"\bArbeitsunfähigkeits\w*", r"\b(?:ärztliche|medizinische)\s+Diagnose\w*",
    r"\b(?:Operation|OP)\s+(?:am|an|im|an\s+der|in\s+der|am\s+(?:linken|rechten))\s+" + _CAP,
    r"\b" + _BODY + r"\w*operation\w*",
    r"\bDepression\w*", r"\bdepressiv\w*", r"\bBurnout\w*(?:-\w+)?", r"\bPanikattacke\w*",
    r"\bAngststörung\w*", r"\bPTBS\b", r"\bTraumatisierung\w*",
    r"\bpsychische[nr]?\s+Erkrankung\w*", r"\bpsychische[nr]?\s+Belastung\w*",
    r"\bSuchterkrank\w*", r"\bAlkoholabhängigkeit\w*", r"\bDrogenabhängigkeit\w*",
    r"\bTherapie\w*", r"\bPsychotherap\w*",
    r"\bKlinikaufenthalt\w*", r"\bKrankenhausaufenthalt\w*", r"\bArztbesuch\w*",
    r"\b(?:an|wegen|mit)\s+Krebs\b", r"\b\w+krebs\b",
    r"\bhat(?:te)?\s+Krebs\b(?!\s+(?:\w+\s+)?(?:gesagt|gemeint|geschrieben|angerufen|erklärt))",
    r"\b(?:der|sein|ihr|dein|mein)\s+Krebs\s+hat(?:te)?\b",
    r"\bKrebs(?:diagnose|erkrank|therapie|leiden)\w*",
    r"\bTumor\w*", r"\bDiabetes\w*", r"\bEpilepsie\w*", r"\bMultiple\s+Sklerose\b",
    r"\bAsthma\w*", r"\bHerzinfarkt\w*", r"\bSchlaganfall\w*", r"\bRheuma\w*",
    r"\bMigräne\w*", r"\bBandscheibenvorfall\w*", r"\bHIV\b", r"\bHepatitis\w*",
    r"\bSchwangerschaft\w*", r"\bschwanger\b", r"\bMutterschutz\w*", r"\bFehlgeburt\w*",
    r"\bAllergie\w*", r"\bchronisch\w*\s+(?:Erkrankung|Krankheit|Schmerz)\w*",
]

_SENSIBEL = [
    # Religion
    r"\bpraktizierend\w*\s+(?:Muslim\w*|Christ\w*|Jude\b|Juden\b|Jüdin\w*|Katholik\w*|Hindu\w*"
    r"|Buddhist\w*)",
    r"\b(?:ist|sind|war|waren|bin|bist|als)\s+(?:(?:ein|eine|der|die)\s+)?"
    r"(?:Muslim\w*|Moslem\w*|Jude\b|Juden\b|Jüdin\w*)",
    r"\b(?:muslimisch|jüdisch|christlich|katholisch|evangelisch|orthodox|buddhistisch|"
    r"hinduistisch)\w*\s+(?:Glaubens|Religion|Konfession)\w*",
    r"\b(?:katholisch|evangelisch|muslimisch|jüdisch|atheistisch)\b",
    r"\bKonfession\w*", r"\bKirchenaustritt\w*", r"\bKircheneintritt\w*",
    r"\bMoscheebesuch\w*", r"\bGottesdienstbesuch\w*", r"\bRamadan\b",
    # Politik
    r"\b" + _MEMBER_OF + r"(?:Partei\s+)?" + _PARTIES + r"\b",
    r"\b" + _MEMBER_OF + r"Partei\s+" + _CAP + r"(?:\s+" + _CAP + r")?",
    r"\bParteimitglied\w*(?:\s+(?:der|bei|von)\s+(?:den\s+)?" + _PARTIES + r")?",
    r"\bin\s+der\s+(?:Partei\s+)?" + _PARTIES + r"\s+Mitglied\b",
    r"\bParteibuch\b", r"\bParteizugehörigkeit\w*",
    # Gewerkschaft
    r"\b(?:" + _MEMBER_OF + r")?Gewerkschaft\s+" + _UNIONS + r"(?!\w)",
    r"\b" + _MEMBER_OF + r"Gewerkschaft\b",
    r"\b" + _MEMBER_OF + _UNIONS + r"(?!\w)",
    r"\bGewerkschaftsmitglied\w*", r"\bGewerkschafter(?:in(?:nen)?|n)?\b",
    # sexuelle Orientierung
    r"\bhomosexuell\w*", r"\bHomosexualität\b", r"\bschwul\w*", r"\blesbisch\w*",
    r"\bbisexuell\w*", r"\btranssexuell\w*", r"\bTransgender\b",
    # ethnische Herkunft (nur mit Personenbezug)
    r"\bMigrationshintergrund\w*", r"\bethnische[rn]?\s+Herkunft\b",
    r"\b(?:ist|sind|war)\s+(?:Sinti|Roma|Sinto|Rom)\b",
]

_GESUNDHEIT_RX = re.compile("|".join(f"(?:{p})" for p in _GESUNDHEIT), _F)
_SENSIBEL_RX = re.compile("|".join(f"(?:{p})" for p in _SENSIBEL), _F)


def find_sensitive(text: str, categories: set[str]) -> list[Span]:
    out: list[Span] = []
    if "GESUNDHEIT" in categories:
        out += [Span(m.start(), m.end(), "GESUNDHEIT", "pattern")
                for m in _GESUNDHEIT_RX.finditer(text)]
    if "SENSIBEL" in categories:
        out += [Span(m.start(), m.end(), "SENSIBEL", "pattern")
                for m in _SENSIBEL_RX.finditer(text)]
    return out
