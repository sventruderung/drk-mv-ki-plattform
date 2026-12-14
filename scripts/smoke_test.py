#!/usr/bin/env python3
"""Smoke-Test nach dem Deployment: Sind alle Dienste erreichbar und gesund?

Auf dem DGX Spark ausführen:  python3 scripts/smoke_test.py
Abhängigkeit: sudo apt install python3-httpx (oder pip install httpx im venv)
"""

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
    ("Ollama",           "http://localhost:11434/api/tags"),
    ("Keycloak (Realm)", "http://localhost:8080/auth/realms/drk-kv/.well-known/openid-configuration"),
    ("Open WebUI",       "http://localhost:3000/health"),
    ("MinIO",            "http://localhost:9000/minio/health/live"),
]

REQUIRED_MODELS = {"qwen3:32b", "nomic-embed-text"}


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


def privacy_service_state() -> str:
    """Container-Zustand laut docker compose (running, restarting, exited …); "" = fehlt."""
    try:
        proc = subprocess.run(
            ["docker", "compose", "ps", "-a", "--format", "{{.State}}", "privacy-service"],
            cwd=REPO_DIR, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip()


def main() -> None:
    failures = 0
    for name, url in CHECKS:
        try:
            resp = httpx.get(url, timeout=10)
            if resp.status_code == 200:
                print(f"✅ {name}")
            else:
                print(f"❌ {name}: HTTP {resp.status_code}")
                failures += 1
        except httpx.HTTPError as e:
            print(f"❌ {name}: {type(e).__name__}")
            failures += 1

    if check_privacy_service():
        print("✅ Privacy-Service (Datenschutzfilter, Modell geladen)")
    else:
        print("❌ Privacy-Service: nicht gesund — externe Modelle sind gesperrt "
              "(docker compose logs privacy-service)")
        if privacy_service_state() != "running":
            print("   Hinweis: Der Container läuft nicht oder startet ständig neu. Häufigste "
                  "Ursache: PRIVACY_HMAC_KEY fehlt in .env oder ist zu kurz (mind. 32 Zeichen, "
                  "erzeugen mit: openssl rand -hex 32).")
        failures += 1

    # Modelle vorhanden?
    try:
        tags = httpx.get("http://localhost:11434/api/tags", timeout=10).json()
        present = {m["name"].split(":latest")[0] for m in tags.get("models", [])}
        for model in REQUIRED_MODELS:
            base = model.split(":")[0]
            if any(p.startswith(base) for p in present):
                print(f"✅ Modell: {model}")
            else:
                print(f"❌ Modell fehlt: {model}  →  docker compose exec ollama ollama pull {model}")
                failures += 1
    except httpx.HTTPError:
        print("❌ Modell-Check: Ollama nicht erreichbar")
        failures += 1

    if failures:
        print(f"\n{failures} Problem(e) gefunden.")
        sys.exit(1)
    print("\nAlle Checks bestanden — System bereit. 🚀")


if __name__ == "__main__":
    main()
