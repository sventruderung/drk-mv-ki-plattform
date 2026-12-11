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
