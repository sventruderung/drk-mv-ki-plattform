from src.reports import ReportStore


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_put_get_same_user_only():
    rs = ReportStore(ttl=900, clock=Clock())
    token = rs.put("u1", [{"term": "Brahms", "category": "PERSON"}])
    assert len(token) >= 20
    assert rs.get(token, "u1") == [{"term": "Brahms", "category": "PERSON"}]
    assert rs.get(token, "u2") is None
    assert rs.get("unbekannt", "u1") is None


def test_expiry():
    clock = Clock()
    rs = ReportStore(ttl=900, clock=clock)
    token = rs.put("u1", [{"term": "X", "category": "PERSON"}])
    clock.t = 901
    assert rs.get(token, "u1") is None
    assert rs._entries == {}  # abgelaufene Einträge werden entfernt
