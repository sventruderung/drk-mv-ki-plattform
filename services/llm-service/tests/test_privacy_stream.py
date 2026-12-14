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
