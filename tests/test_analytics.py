"""The Analytics tab: OI, PCR and max pain, futures buildup, IVs, and the history behind them."""
import datetime as dt
import json
import math
import time

import pytest
from conftest import DATA, IST, NOW, real_wait

from backend import analytics as an
from backend import greeks as g


def at(h, m, d=28):
    return int(dt.datetime(2026, 12, d, h, m, tzinfo=IST).timestamp())


class Hist:
    """History as a test sets it: rows[(token, interval)] = [(time, close, oi)]."""
    error = None

    def __init__(self):
        self.rows, self.asked = {}, []

    def get(self, token, interval, ttl):
        self.asked.append((token, interval))
        return self.rows.get((token, interval))


@pytest.fixture
def a(w):
    x = an.Analytics(w.feed, w.hub, lambda toks: w.quote(*[w.store.get(t) for t in toks]))
    x.hist = Hist()
    return x


@pytest.fixture
def exp(w):
    return w.store.expiries("NIFTY")[0]


def fill(a, w, strikes, rows):
    """rows(option) for every option of these strikes, and the spot's."""
    for k in strikes:
        for kind in ("CE", "PE"):
            o = w.opt(k, kind)
            a.hist.rows[(o.token, "5m")] = rows(o)
    a.hist.rows[(w.nifty().token, "5m")] = [(at(9, 15), 26000, None), (at(9, 20), 26010, None)]


def oi_of(w, **oi):
    """Live OI: c26000=..., p26000=..."""
    for k, v in oi.items():
        o = w.opt(int(k[1:]), "CE" if k[0] == "c" else "PE")
        w.price(o, 100, oi=v)


# ------------------------------------------------------------------ OI
def test_oi_by_strike(w, a, exp):
    w.price(w.nifty(), 26020)
    fill(a, w, (25950, 26000, 26050), lambda o: [(at(15, 25, 25), 90, 500), (at(9, 15), 100, 900), (at(9, 20), 100, 1000)])
    oi_of(w, c25950=1000, p25950=1000, c26000=2000, p26000=3000, c26050=1000, p26050=1000)
    r = a.oi("NIFTY", exp, 1, [])
    assert r["atm"] == 26000 and [x["strike"] for x in r["rows"]] == [25950, 26000, 26050] and r["session"] == "2026-12-28" and not r["loading"] and r["total"] == 7
    assert r["rows"][1]["ce"]["oi"] == 2000 and r["rows"][1]["pe"]["oi"] == 3000 and r["rows"][1]["ce"]["prev_oi"] == 500
    i = r["intraday"]
    assert i["times"][:2] == [at(9, 15), at(9, 20)] and i["pcr"][0] == 1 and i["pcr"][-1] == round(5000 / 4000, 3) and i["max_pain"][-1] == 26000
    assert i["spot"][:2] == [[at(9, 15), 26000], [at(9, 20), 26010]]


def test_max_pain_is_where_writers_lose_least(w, a, exp):
    w.price(w.nifty(), 26000)
    ks = [25900, 25950, 26000, 26050, 26100]
    import random
    r = random.Random(3)
    for _ in range(25):
        oi = {(k, s): r.choice([0, 0, r.randint(1, 10 ** 6)]) for k in ks for s in ("CE", "PE")}
        if not any(oi.values()):
            continue
        fill(a, w, ks, lambda o: [(at(9, 15), 1, oi[(int(o.strike), o.kind)])])
        for (k, s), v in oi.items():
            w.price(w.opt(k, s), 100, oi=v)
        loss = {t: sum(v * max(t - k, 0) if s == "CE" else v * max(k - t, 0) for (k, s), v in oi.items()) for t in ks}
        got = a.oi("NIFTY", exp, 2, [])["intraday"]
        assert loss[got["max_pain"][0]] == min(loss.values()) and got["max_pain"][0] == min(loss, key=loss.get)
        ce, pe = (sum(v for (k, s), v in oi.items() if s == x) for x in ("CE", "PE"))
        assert got["pcr"][0] == (round(pe / ce, 3) if ce else None)


def test_oi_while_it_loads(w, a, exp):
    w.price(w.nifty(), 26000)
    r = a.oi("NIFTY", exp, 1, [])
    assert r["loading"] == 7 and r["session"] is None and r["intraday"] is None and r["rows"][0]["ce"]["prev_oi"] is None
    fill(a, w, (25950, 26000, 26050), lambda o: [])  # fetched, but nothing traded
    r = a.oi("NIFTY", exp, 1, [])
    assert not r["loading"] and r["intraday"] is None


def test_a_contract_without_a_candle_keeps_its_last_oi(w, a, exp):
    w.price(w.nifty(), 26000)
    w.clock.to(NOW + dt.timedelta(hours=6))  # closed: no live point
    fill(a, w, (25950, 26000, 26050), lambda o: [(at(15, 25, 25), 1, 100), (at(9, 15), 1, None), (at(9, 25), 1, 300)] if o.kind == "PE" else [(at(9, 15), 1, 100), (at(9, 20), 1, 100), (at(9, 25), 1, 100)])
    i = a.oi("NIFTY", exp, 1, [])["intraday"]
    assert i["pcr"][:3] == [1, 1, 3] and i["times"][:3] == [at(9, 15), at(9, 20), at(9, 25)]


def test_tracked_contracts(w, a, exp):
    w.price(w.nifty(), 26000)
    far, fut, near = w.opt(27000), w.fut(), w.opt(26000)
    fill(a, w, (25950, 26000, 26050), lambda o: [(at(15, 25, 25), 1, 500), (at(9, 15), 1, 900)])
    a.hist.rows[(far.token, "5m")] = [(at(15, 25, 25), 1, 7), (at(9, 15), 1, 9), (at(9, 20), 1, None)]
    r = a.oi("NIFTY", exp, 1, [far.token, fut.token, near.token, w.stock().token, 10 ** 9])
    t = r["track"]
    assert set(t) == {far.token, fut.token, near.token} and t[far.token]["prev_oi"] == 7 and t[far.token]["points"][0] == [at(9, 15), 9]
    assert t[fut.token]["points"] == [] and r["loading"] == 1


def test_the_window_at_the_end_of_the_chain(w, a, exp):
    ks = sorted(w.store.chain("NIFTY", exp))
    w.price(w.nifty(), ks[-1] + 5000)
    r = a.oi("NIFTY", exp, 3, [])
    assert r["atm"] == ks[-1] and [x["strike"] for x in r["rows"]] == ks[-4:]
    with pytest.raises(LookupError):
        a.oi("NIFTY", dt.date(2030, 1, 1), 3, [])


# ------------------------------------------------------------------ the current candle
def test_the_live_point(w, a):
    o = w.opt(26000)
    rows = [(at(10, 50), 90, 500), (at(10, 55), 95, 600)]
    w.price(o, 100, oi=700)
    assert a._live(o, rows) == rows + [(at(11, 0), 100, 700)]
    assert a._live(o, rows + [(at(11, 0), 99, 650)]) == rows + [(at(11, 0), 100, 700)]
    assert a._live(o, rows + [(at(11, 5), 99, 650)])[-1] == (at(11, 5), 99, 650)  # already past it
    assert a._live(o, None) is None and a._live(o, []) == [] and a._live(None, rows) == rows
    w.hub.latest[o.token]["oi"] = None
    assert a._live(o, rows)[-1] == (at(11, 0), 100, 600)
    w.clock.go(121)
    assert a._live(o, rows) == rows  # an old tick


@pytest.mark.parametrize("when,exchange,live", [
    ("2026-12-28T09:14", "NFO", False), ("2026-12-28T09:15", "NFO", True), ("2026-12-28T15:44", "NFO", True), ("2026-12-28T15:45", "NFO", False),
    ("2026-12-28T15:29", "NSE", True), ("2026-12-28T15:30", "NSE", False), ("2026-12-29T15:29", "NFO", True), ("2026-12-29T15:44", "NFO", False),
    ("2026-12-28T09:00", "MCX", True), ("2026-12-28T23:29", "MCX", True), ("2026-12-28T23:30", "MCX", False), ("2026-12-26T12:00", "NFO", False),
])
def test_the_live_point_only_in_the_session(w, a, when, exchange, live):
    i = w.fut("GOLD") if exchange == "MCX" else w.stock() if exchange == "NSE" else w.opt(26000)  # expires on the 29th
    w.clock.to(dt.datetime.fromisoformat(when).replace(tzinfo=IST))
    w.price(i, 100)
    rows = [(at(8, 0, 25), 90, 500)]
    assert (len(a._live(i, rows)) == 2) == live


# ------------------------------------------------------------------ buildup
@pytest.mark.parametrize("px,oi,want", [(1, 1, "Long buildup"), (-1, 1, "Short buildup"), (1, -1, "Short covering"), (-1, -1, "Long unwinding"), (0, 1, None), (1, 0, None)])
def test_buildup(w, a, monkeypatch, px, oi, want):
    f = w.fut("TCS")
    monkeypatch.setattr(w.feed, "quotes", lambda toks: {t: {"ltp": 100, "change": px, "change_pct": px, "oi": 1000 + 100 * oi} for t in toks})
    a.hist.rows[(f.token, "1D")] = [(at(9, 15, 24), 1, 5), (at(9, 15, 25), 1, 1000), (at(9, 15), 1, 1200)]
    r = a.buildup("stocks")
    row = next(x for x in r["rows"] if x["name"] == "TCS")
    assert row["buildup"] == want and row["oi_change"] == 100 * oi and row["oi_change_pct"] == 10 * oi and r["loading"] == r["total"] - 1


def test_buildup_without_history_or_quotes(w, a, monkeypatch):
    monkeypatch.setattr(w.feed, "quotes", lambda toks: {})
    f = w.fut("TCS")
    a.hist.rows[(f.token, "1D")] = [(at(9, 15), 1, 1200)]  # listed today
    assert all(x["buildup"] is None and x["oi_change"] is None for x in a.buildup("all")["rows"])
    names = lambda s: {x["name"] for x in a.buildup(s)["rows"]}
    assert "NIFTY" in names("indices") and "SENSEX" in names("indices") and "TCS" not in names("indices")
    assert "TCS" in names("stocks") and "NIFTY" not in names("stocks") and "GOLD" not in names("all") and names("all") == names("stocks") | names("indices")


# ------------------------------------------------------------------ volatility
def priced(w, monkeypatch, fwd=26100.0, iv=0.14, name="NIFTY", keep=lambda o: True):
    """Every option at one IV off one forward."""
    from backend.forward import current_rate
    r = current_rate()

    def quotes(toks):
        out = {}
        for t in toks:
            i = w.store.get(t)
            if i.kind not in ("CE", "PE"):
                out[t] = {"ltp": fwd}
            elif keep(i):
                y = g.years_to_expiry(i.expiry, exchange=i.exchange)
                p = g.bs_price(fwd * math.exp(-r * y), i.strike, y, r, iv, i.kind == "CE")
                out[t] = {"ltp": p, "bid": p, "ask": p}
        return out
    monkeypatch.setattr(w.feed, "quotes", quotes)


def test_the_smile_and_the_term_structure(w, a, exp, monkeypatch):
    priced(w, monkeypatch)
    r = a.vol("NIFTY", [exp], 5)
    assert len(r["term"]) == len(w.store.expiries("NIFTY")) and all(t["iv"] == pytest.approx(14, abs=0.05) and abs(t["atm"] - 26100) <= 100 and t["forward"] == pytest.approx(26100, abs=0.1) for t in r["term"])
    s, = r["smile"]
    assert s["expiry"] == exp.isoformat() and len(s["points"]) >= 8 and all(p["iv"] == pytest.approx(14, abs=0.05) and p["side"] == ("PE" if p["strike"] < s["forward"] else "CE") for p in s["points"])


def test_mcx_options_are_priced_off_their_future(w, a, monkeypatch):
    priced(w, monkeypatch, 5450.0, 0.35)
    r = a.vol("CRUDEOIL", [], 5)
    assert r["term"] and all(t["forward_source"] == "future" and t["iv"] == pytest.approx(35, abs=0.1) for t in r["term"]) and r["smile"] == []


def test_vol_with_nothing_to_price(w, a, exp, monkeypatch):
    with pytest.raises(LookupError):
        a.vol("NOPE", [], 5)
    monkeypatch.setattr(w.feed, "quotes", lambda toks: {})
    r = a.vol("NIFTY", [exp], 5)
    assert r["term"] == [] and r["spot"] is None
    a._quotes.clear()
    priced(w, monkeypatch, keep=lambda o: o.expiry != exp)  # no quotes on one expiry
    r = a.vol("NIFTY", [exp], 5)
    assert r["smile"] == [] and exp.isoformat() not in {t["expiry"] for t in r["term"]}


def test_after_todays_close_the_expiring_one_is_left_out(w, a, exp, monkeypatch):
    priced(w, monkeypatch)
    w.clock.to(dt.datetime(exp.year, exp.month, exp.day, 15, 31, tzinfo=IST))
    assert exp.isoformat() not in {t["expiry"] for t in a.vol("NIFTY", [exp], 5)["term"]}


def test_quotes_are_reused_for_a_few_seconds(w, a, monkeypatch):
    calls = []
    monkeypatch.setattr(w.feed, "quotes", lambda toks: calls.append(sorted(toks)) or {t: {"ltp": len(calls)} for t in toks if t != 3})
    assert a._rest_quotes([1, 2, 2, 3]) == {1: {"ltp": 1}, 2: {"ltp": 1}} and calls == [[1, 2, 3]]
    a._rest_quotes([1, 3])
    assert calls[1:] == [[3]]
    w.clock.go(9)
    assert a._rest_quotes([1])[1]["ltp"] == 3 and a._rest_quotes([]) == {}


# ------------------------------------------------------------------ the history fetcher
@pytest.fixture
def h(w, monkeypatch):
    monkeypatch.setattr(w.feed, "candles", lambda i, iv, s, e: w.asked.append((i.token, iv)) or [{"time": at(9, 15), "close": 5.0, "oi": 7}, {"time": at(9, 15) - 86400 * 40, "close": 1.0}])
    w.asked = []
    return an.History(w.feed, DATA / "h.json")


def test_history_is_fetched_once_then_when_due(w, h):
    t = w.nifty().token
    assert h.get(t, "5m", 300) is None and real_wait(lambda: h.get(t, "5m", 300)) and h.get(t, "5m", 300) == [(at(9, 15), 5.0, 7)]
    assert w.asked == [(t, "5m")] and h.pending() == 0
    w.clock.go(301)
    assert h.get(t, "5m", 300) and real_wait(lambda: len(w.asked) == 2)  # shown meanwhile


def test_history_survives_a_restart_while_fresh(w, h):
    t = w.nifty().token
    h.get(t, "5m", 300), h.get(t, "1D", 9999)
    assert real_wait(lambda: h.path.exists() and len(json.loads(h.path.read_text() or "[]")) == 2)
    new = an.History(w.feed, h.path)
    assert set(new._cache) == {(t, "5m"), (t, "1D")} and new._cache[(t, "5m")][1] == [(at(9, 15), 5.0, 7)]
    w.clock.go(600)
    assert set(an.History(w.feed, h.path)._cache) == {(t, "1D")}
    w.clock.to(NOW.replace(hour=23, minute=59)), h._save()
    w.clock.go(120)  # the next day
    assert not an.History(w.feed, h.path)._cache
    h.path.write_text("{")
    assert not an.History(w.feed, h.path)._cache


def test_history_that_cannot_be_read(w, h, monkeypatch):
    good = w.feed.candles
    monkeypatch.setattr(w.feed, "candles", lambda *a: (_ for _ in ()).throw(OSError("429")))
    t = w.nifty().token
    assert h.get(10 ** 9, "5m", 300) is None and h.get(t, "5m", 300) is None and real_wait(lambda: h.error and "429" in h.error)
    monkeypatch.setattr(w.feed, "candles", good)
    assert real_wait(lambda: h.get(t, "5m", 300)) and h.error is None


def test_a_history_file_that_cannot_be_saved(w, h):
    h.path = DATA / "no" / "folder.json"
    t = w.nifty().token
    h.get(t, "5m", 300)
    assert real_wait(lambda: h._cache.get((t, "5m")))
    h.get(w.stock().token, "5m", 300)
    assert real_wait(lambda: h._cache.get((w.stock().token, "5m")))


def test_the_oldest_requests_are_dropped(w, h, monkeypatch):
    monkeypatch.setattr(an, "MAX_WANTED", 3)
    with h._cv:  # the fetcher waits
        for t in range(1, 6):
            h.get(t, "5m", 300)
        h.get(3, "5m", 300)
        assert [k[0] for k in h._want] == [4, 5, 3]
