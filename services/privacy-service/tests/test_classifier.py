import asyncio
import json

import httpx
import pytest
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
            {"oeffentlich": True})}})
    )
    ask = make_ollama_ask("http://ollama:11434", "qwen3:30b-a3b-instruct-2507-q4_K_M")
    assert await ask([("Brahms", "Brahms' 4. Sinfonie")]) == {"brahms": True}
    sent = json.loads(route.calls[0].request.content)
    assert sent["think"] is False and sent["stream"] is False
    assert sent["options"]["temperature"] == 0
    assert "Beurteile nur diesen einen Namen." in sent["messages"][0]["content"]
    assert json.loads(sent["messages"][1]["content"]) == {
        "name": "Brahms", "kontext": "Brahms' 4. Sinfonie"}


@respx.mock
@pytest.mark.parametrize("content", ["kein json", "{}", '{"oeffentlich": "ja"}'])
async def test_ollama_invalid_answer_raises_so_name_is_private(content):
    respx.post("http://ollama:11434/api/chat").mock(
        return_value=httpx.Response(200, json={"message": {"content": content}}))
    ask = make_ollama_ask("http://ollama:11434", "m")
    store = FakeStore()
    assert await classify_persons({"x y": "c"}, store, ask) == set()
    assert store.public_saved == [] and store.private_saved == []


@respx.mock
async def test_one_call_per_name_with_own_context():
    def answer(request):
        user = json.loads(json.loads(request.content)["messages"][1]["content"])
        return httpx.Response(200, json={"message": {"content": json.dumps(
            {"oeffentlich": user["name"] == "Brahms"})}})

    route = respx.post("http://ollama:11434/api/chat").mock(side_effect=answer)
    ask = make_ollama_ask("http://ollama:11434", "m")
    store = FakeStore()
    public = await classify_persons(
        {"brahms": "ctx b", "kevin strauß": "ctx k"}, store, ask,
        {"brahms": "Brahms", "kevin strauß": "Kevin Strauß"})
    assert route.call_count == 2
    assert public == {"brahms"}
    assert store.public_saved == ["Brahms"] and store.private_saved == ["kevin strauß"]


async def test_one_failing_name_does_not_affect_others():
    async def ask(items):
        name = items[0][0]
        if name == "boom":
            raise httpx.ReadTimeout("zu langsam")
        return {name: name == "brahms"}

    store = FakeStore()
    public = await classify_persons(
        {"brahms": "a", "boom": "b", "kevin strauß": "c"}, store, ask)
    assert public == {"brahms"}
    assert store.public_saved == ["brahms"]
    assert store.private_saved == ["kevin strauß"]


async def test_hanging_name_times_out_only_itself(monkeypatch):
    monkeypatch.setattr("src.classifier._BUDGET_S", 0.05)

    async def ask(items):
        if items[0][0] == "slow":
            await asyncio.sleep(5)
        return {items[0][0]: True}

    store = FakeStore()
    assert await classify_persons({"slow": "a", "goethe": "b"}, store, ask) == {"goethe"}
    assert store.private_saved == []


async def test_original_spelling_goes_to_llm_and_allowlist():
    seen = []

    async def ask(items):
        seen.append(items)
        return {"brahms": True}

    store = FakeStore()
    public = await classify_persons({"brahms": "ctx"}, store, ask, {"brahms": "Brahms"})
    assert public == {"brahms"}
    assert seen == [[("Brahms", "ctx")]]
    assert store.public_saved == ["Brahms"]


async def test_parallelism_is_capped_and_budget_is_overall(monkeypatch):
    monkeypatch.setattr("src.classifier._BUDGET_S", 0.3)
    running = peak = 0

    async def ask(items):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            await asyncio.sleep(0.2)
            return {items[0][0]: True}
        finally:
            running -= 1

    store = FakeStore()
    names = {f"p{i}": "c" for i in range(8)}
    public = await classify_persons(names, store, ask)
    assert peak <= 4
    # 4 passen in 0,2 s, die zweite Welle ist nach 0,4 s nicht mehr im 0,3-s-Budget
    assert public == {"p0", "p1", "p2", "p3"}
    assert store.private_saved == []
