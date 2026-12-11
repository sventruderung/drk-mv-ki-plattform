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
