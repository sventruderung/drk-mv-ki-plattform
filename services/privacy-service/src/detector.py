"""Stufe 2: GLiNER (urchade/gliner_multi_pii-v1) auf der GPU.

torch/gliner werden erst in load() importiert, damit Tests ohne GPU laufen.
"""

import threading

from .spans import Span

LABELS: dict[str, str] = {
    "person": "PERSON",
    "street address": "ADRESSE",
    "postal code and city": "ADRESSE",
    "medical condition": "GESUNDHEIT",
    "disability": "GESUNDHEIT",
    "pregnancy": "GESUNDHEIT",
    "religion": "SENSIBEL",
    "trade union membership": "SENSIBEL",
    "date of birth": "DATUM",
    "personnel number": "KENNUNG",
    "social security number": "KENNUNG",
    "tax identification number": "KENNUNG",
}


def split_chunks(text: str, size: int = 1200) -> list[tuple[int, str]]:
    parts: list[tuple[int, str]] = []
    start, n = 0, len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            cut = max(text.rfind(sep, start, end) for sep in (". ", "! ", "? ", "\n"))
            if cut > start:
                end = cut + 1 if text[cut] == "\n" else cut + 2
            else:
                space = text.rfind(" ", start, end)
                if space > start:
                    end = space + 1
        parts.append((start, text[start:end]))
        start = end
    return parts


# Fester Commit des Modells (Lieferkette: kein stilles Update beim Neubau)
MODEL_REVISION = "1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d"


class GlinerDetector:
    def __init__(self, model_name: str, threshold: float = 0.4, chunk_chars: int = 1200,
                 model=None):
        self.model_name = model_name
        self.threshold = threshold
        self.chunk_chars = chunk_chars
        self._model = model
        self.device = "fake" if model is not None else None
        # GLiNER/torch ist nicht für parallele Inferenz auf demselben Modell gedacht;
        # detect() läuft per asyncio.to_thread in mehreren Threads → serialisieren.
        self._lock = threading.Lock()

    def load(self) -> None:
        import torch
        from gliner import GLiNER

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        model = GLiNER.from_pretrained(self.model_name, revision=MODEL_REVISION)
        self._model = model.to(self.device)
        # Aufwärmen, damit die erste echte Anfrage nicht die Initialisierung bezahlt
        self._predict(["Aufwärmen mit Max Mustermann."], ["person"])

    def _predict(self, texts: list[str], labels: list[str]) -> list[list[dict]]:
        with self._lock:
            return self._predict_unlocked(texts, labels)

    def _predict_unlocked(self, texts: list[str], labels: list[str]) -> list[list[dict]]:
        if hasattr(self._model, "inference"):
            return self._model.inference(texts, labels, threshold=self.threshold, batch_size=16)
        return self._model.batch_predict_entities(texts, labels, threshold=self.threshold)

    def detect(self, text: str, categories: set[str]) -> list[Span]:
        labels = [label for label, cat in LABELS.items() if cat in categories]
        if not labels or not text.strip():
            return []
        parts = split_chunks(text, self.chunk_chars)
        results = self._predict([p for _, p in parts], labels)
        spans = []
        for (offset, _), entities in zip(parts, results, strict=True):
            for e in entities:
                spans.append(
                    Span(offset + e["start"], offset + e["end"], LABELS[e["label"]], "ner")
                )
        return spans
