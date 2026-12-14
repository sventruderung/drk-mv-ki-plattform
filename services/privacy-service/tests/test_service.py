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


async def test_original_spelling_is_stored_for_public_person():
    store = FakeStore()
    saved = []

    async def remember_public(term):
        saved.append(term)

    store.remember_public = remember_public
    await process("Johannes  Brahms schrieb", "u1",
                  deps(store, ["Johannes  Brahms"], {"johannes brahms": True}))
    assert saved == ["Johannes Brahms"]


async def test_partly_overlapping_detected_spans_leave_no_cleartext():
    class Overlap:
        def detect(self, text, categories):
            return [Span(0, 10, "PERSON", "ner"), Span(6, 24, "PERSON", "ner")]

    store = FakeStore()
    d = deps(store, [])
    d.detector = Overlap()
    r = await process("Maria Anna Schmidt-Lange kam.", "u1", d)
    assert "Maria" not in r["text"] and "Schmidt" not in r["text"]
    assert r["text"] == "[PERSON_1] kam."


async def test_cpu_heavy_steps_run_off_the_event_loop(monkeypatch):
    import threading

    import src.service as svc

    main_thread = threading.get_ident()
    threads = {}

    def wrap(name, fn):
        def inner(*a, **kw):
            threads[name] = threading.get_ident()
            return fn(*a, **kw)
        return inner

    monkeypatch.setattr(svc, "find_patterns", wrap("patterns", svc.find_patterns))
    monkeypatch.setattr(svc, "pseudonymize", wrap("pseudonymize", svc.pseudonymize))
    d = deps(FakeStore(), ["Jana Wiesenthal"])
    d.detector.detect = wrap("detect", d.detector.detect)
    await process("Jana Wiesenthal, jana@tog.de", "u1", d)
    assert set(threads) == {"patterns", "pseudonymize", "detect"}
    assert main_thread not in threads.values()
