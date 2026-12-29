"""Several contracts as one price (Analytics, Strategy chart)."""
from types import SimpleNamespace

from backend.combo import Combo, combine

DAY = 20450 * 86400 - 19800  # midnight IST
OPEN = 33300                 # 09:15


def bar(m, o, h=None, low=None, c=None, day=0):
    """m minutes after 09:15."""
    c = o if c is None else c
    return {"time": DAY + day * 86400 + OPEN + m * 60, "open": o, "high": max(o, c) if h is None else h, "low": min(o, c) if low is None else low, "close": c}


def at(m, day=0):
    return DAY + day * 86400 + OPEN + m * 60


def test_a_high_is_the_sums_not_the_highs_summed():
    a = [bar(0, 10, 30, 10, 30), bar(1, 30, 30, 10, 10)]  # up while the other is down
    b = [bar(0, 30, 30, 10, 10), bar(1, 10, 30, 10, 30)]
    assert combine([a, b], [1, 1], 300, OPEN) == [[at(0), [40, 40, 40, 40], [10, 30, 10, 10], [30, 30, 10, 30]]]


def test_weights_and_one_leg():
    a, b = [bar(0, 10, 14, 9, 12)], [bar(0, 3, 5, 2, 4)]
    assert combine([a, b], [1, -2], 60, OPEN)[0][1] == [4, 4, 4, 4]
    assert combine([a, b], [2, -1], 60, OPEN)[0][1] == [17, 20, 17, 20]
    assert combine([a], [1], 60, OPEN)[0][1] == [10, 14, 9, 12]
    assert combine([a], [-1], 60, OPEN)[0][1] == [-10, -9, -14, -12]


def test_a_leg_that_did_not_trade():
    a = [bar(m, 10 + m) for m in range(4)] + [bar(0, 50, day=1)]
    b = [bar(1, 5), bar(3, 6)]
    # none before both traded that day; then its last price; nothing carried over the night
    assert combine([a, b], [1, 1], 60, OPEN) == [
        [at(0), None, [10] * 4, None], [at(1), [16] * 4, [11] * 4, [5] * 4], [at(2), [17] * 4, [12] * 4, [5] * 4],
        [at(3), [19] * 4, [13] * 4, [6] * 4], [at(0, 1), None, [50] * 4, None]]
    # its own candle opens at its own first trade, not at its last price
    assert combine([a, b], [1, 1], 120, OPEN)[1][3] == [6, 6, 6, 6]


def test_candles_start_at_the_open():
    rows = [bar(m, 1) for m in range(0, 375, 15)]
    hours = combine([rows], [1], 3600, OPEN)
    assert [r[0] for r in hours] == [at(m) for m in range(0, 375, 60)]
    days = combine([rows + [bar(0, 2, day=1)]], [1], None, OPEN)
    assert [r[0] for r in days] == [at(0), at(0, 1)] and days[0][1] == [1, 1, 1, 1]
    assert combine([[]], [1], 60, OPEN) == []


def test_what_is_asked_for():
    asked = []

    def candles(inst, interval, start, end):
        asked.append((inst.token, interval, (end - start).days))
        return [bar(m, 5, day=d) for d in range(8) for m in (0, 1)]
    c = Combo(SimpleNamespace(candles=candles, hist_wait=lambda: None))
    i, j = (SimpleNamespace(token=t, exchange="NFO") for t in (1, 2))
    assert len(c.series([(i, 1), (j, 1)], "1m")) == 10  # 5 sessions
    assert len(c.series([(i, 1), (j, -1)], "5m")) == 8 and asked == [(1, "1m", 20), (2, "1m", 20)]  # the same bars, kept
    c.series([(i, 1)], "1h"), c.series([(i, 1)], "1D")
    assert asked[2:] == [(1, "15m", 200)]
    assert c.series([(SimpleNamespace(token=3, exchange="MCX"), 1)], "1h")[0][0] == DAY + 9 * 3600
