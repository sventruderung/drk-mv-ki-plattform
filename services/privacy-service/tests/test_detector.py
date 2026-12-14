from src.detector import LABELS, GlinerDetector, split_chunks
from src.spans import Span


def test_split_is_lossless_and_bounded():
    text = ("Satz eins ist hier. " * 200) + "Ende ohne Punkt"
    parts = split_chunks(text, 100)
    assert "".join(p for _, p in parts) == text
    assert all(len(p) <= 100 for _, p in parts)
    assert all(text[off:off + len(p)] == p for off, p in parts)


def test_split_prefers_sentence_end():
    text = "Erster Satz. Zweiter Satz ist etwas länger."
    parts = split_chunks(text, 20)
    assert parts[0][1] == "Erster Satz. "


def test_split_long_word_hard_cut():
    text = "x" * 250
    parts = split_chunks(text, 100)
    assert [len(p) for _, p in parts] == [100, 100, 50]


class FakeModel:
    def __init__(self):
        self.calls = []

    def inference(self, texts, labels, threshold, batch_size):
        self.calls.append((texts, labels, threshold))
        out = []
        for t in texts:
            ents = []
            if "Jana" in t:
                i = t.index("Jana")
                ents.append({"start": i, "end": i + 4, "label": "person", "text": "Jana"})
            out.append(ents)
        return out


def test_detect_maps_offsets_and_labels():
    model = FakeModel()
    det = GlinerDetector("x", threshold=0.4, chunk_chars=20, model=model)
    text = "Erster Satz hier. Dann kommt Jana."
    spans = det.detect(text, {"PERSON"})
    assert spans == [Span(text.index("Jana"), text.index("Jana") + 4, "PERSON", "ner")]
    texts, labels, thr = model.calls[0]
    assert labels == ["person"] and thr == 0.4


def test_detect_respects_categories_and_empty_text():
    det = GlinerDetector("x", model=FakeModel())
    assert det.detect("Jana", set()) == []
    assert det.detect("   ", {"PERSON"}) == []


def test_labels_cover_spec_categories():
    assert set(LABELS.values()) == {
        "PERSON", "ADRESSE", "GESUNDHEIT", "SENSIBEL", "DATUM", "KENNUNG"
    }


def test_concurrent_detect_calls_do_not_overlap():
    import threading
    import time

    class SlowModel:
        def __init__(self):
            self.active = 0
            self.max_active = 0
            self.guard = threading.Lock()

        def inference(self, texts, labels, threshold, batch_size):
            with self.guard:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            time.sleep(0.05)
            with self.guard:
                self.active -= 1
            return [[] for _ in texts]

    model = SlowModel()
    det = GlinerDetector("x", model=model)
    threads = [threading.Thread(target=det.detect, args=("Jana kommt.", {"PERSON"}))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert model.max_active == 1
