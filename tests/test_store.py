from skyfold.store import Store


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_update_expire_and_frames():
    c = Clock()
    s = Store(clock=c, frame_every_s=10, history_s=100)
    s.update("aircraft", "a1", 1.0, 2.0, label="X", course=90)
    s.update("ship", "s1", 3.0, 4.0)
    s.tick()
    assert s.counts() == {"aircraft": 1, "ship": 1, "aprs": 0, "satellite": 0}
    c.t += 61  # aircraft TTL 60 s
    s.tick()
    assert s.counts()["aircraft"] == 0 and s.counts()["ship"] == 1
    f = s.frame_at(1005)
    assert {o["key"] for o in f["objects"]} == {"aircraft:a1", "ship:s1"}
    c.t += 120
    s.tick()
    rng = s.history_range()
    assert rng[0] >= c.t - 100
    assert len(s.activity()) == 1


def test_trail_and_invalid_positions():
    c = Clock()
    s = Store(clock=c)
    for i in range(5):
        s.update("aprs", "N0CALL", 1.0 + i / 100, 2.0)
        c.t += 5
    assert len(s.get("aprs:N0CALL")["trail"]) == 5
    assert s.update("aprs", "BAD", 95.0, 0.0) is None
    assert s.get("aprs:BAD") is None


def test_unknown_kind():
    import pytest

    with pytest.raises(ValueError):
        Store().update("balloon", "x", 0, 0)
