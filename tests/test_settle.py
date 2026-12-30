"""What an expired contract was settled at (backend/settle.py), and with it an expired strategy's P&L; months of candles."""
import datetime as dt
import io
import re
import zipfile

import pytest
from conftest import IST, NOW

from backend import settle
from backend.settle import Settlements, value

D = dt.date.fromisoformat


def candle(day, c, **more):
    return {"time": int(dt.datetime.fromisoformat(f"{day}T09:15:00+05:30").timestamp()), "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1, **more}


@pytest.fixture
def hist(w, monkeypatch):
    """What the broker's daily candles say: {token: rows}; .asked: the calls."""
    class Hist(dict):
        asked: list = []
    h = Hist()
    h.asked = []
    monkeypatch.setattr(w.feed, "candles", lambda i, iv, s, e: h.asked.append((i.symbol, iv)) or [r for r in h.get(i.token, []) if s.timestamp() <= r["time"] <= e.timestamp()])
    return h


@pytest.fixture
def make(w, tmp_path):
    return lambda: Settlements(lambda: w.feed, tmp_path / "settled.json")


@pytest.fixture
def web(w, monkeypatch):
    """The exchanges' files: {(exchange, day): bytes}; .asked."""
    class Web(dict):
        asked: list = []
    x = Web()
    x.asked = []

    def get(url, headers, timeout):
        k = ("NFO" if "nseindia" in url else "BFO", re.search(r"_(\d{8})_", url)[1])
        x.asked.append(k)
        return type("R", (), {"status_code": 200 if k in x else 404, "content": x.get(k, b"")})()
    monkeypatch.setattr(settle.requests, "get", get)
    monkeypatch.setattr(w.feed, "daily_files", True, raising=False)
    return x


def fo(day, *rows, zipped=True, dated=None):
    """rows: (symbol, CE / PE / "", strike, lot, settlement price, expiry)."""
    text = "TradDt,TckrSymb,XpryDt,StrkPric,OptnTp,ClsPric,UndrlygPric,SttlmPric,NewBrdLotQty\n"
    text += "\n".join(f"{dated or day},{s},{x},{k},{o},1,99999,{p},{lot}" for s, o, k, lot, p, x in rows)
    if not zipped:
        return text.encode()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x.csv", text)
    return b.getvalue()


def leg(kind="CE", strike=26000, lot=65):
    return {"kind": kind, "strike": strike, "lot_size": lot}


def test_what_a_contract_was_worth():
    assert [value(k, 100, u) for k, u in (("CE", 110), ("CE", 90), ("PE", 90), ("PE", 110))] == [10, 0, 10, 0] and value("FUT", None, 105) == 105


def test_at_the_exchange_s_settlement_price(w, hist, web, make):
    """Not at the close of the index: they differ."""
    day = "2026-12-22"
    hist[w.nifty().token] = [candle("2026-12-21", 25900), candle(day, 26010), candle("2026-12-23", 26200)]
    web["NFO", "20261222"] = fo(day, ("NIFTY", "CE", "26000.00", 65, "26100.50", day), ("NIFTY", "PE", "26200.00", 65, "26100.50", day), ("NIFTY", "", "", 65, "26100.50", day),
                                ("NIFTY", "CE", "27000.00", 65, "26500", "2026-12-29"))
    s = make()
    assert s.leg("NIFTY", leg(), D(day)) == {"und": 26100.5, "price": 100.5, "lot_size": 65}
    assert s.leg("NIFTY", leg("PE", 26200), D(day))["price"] == 99.5 and s.leg("NIFTY", leg("FUT", None), D(day))["price"] == 26100.5
    assert s.leg("NIFTY", leg(lot=None), D(day))["lot_size"] == 65 and s.leg("NIFTY", leg(lot=75), D(day))["lot_size"] == 75  # as saved, or the file's
    assert s.leg("NIFTY", leg(strike=27000), D(day)) is None  # of another expiry
    assert make().leg("NIFTY", leg(), D(day))["price"] == 100.5 and len(web.asked) == len(hist.asked) == 1  # kept on disk
    assert s.leg("NIFTY", leg(), NOW.date()) is None and s.leg("NIFTY", leg(), D("2026-12-29")) is None and len(hist.asked) == 1  # not over


def test_a_bse_contract(w, hist, web, make):
    day = "2026-12-24"
    hist[w.store.spot("SENSEX").token] = [candle(day, 82179)]
    web["BFO", "20261224"] = fo(day, ("SENSEX", "CE", "82000.00", 20, "82141.19", day), zipped=False)
    assert make().leg("SENSEX", leg(strike=82000, lot=20), D(day))["price"] == 141.19


def test_a_contract_changed_by_a_bonus(w, hist, web, make):
    """1:1 since it was saved: the 3200 of lot 175 is the 1600 of lot 350."""
    day = "2026-11-24"
    hist[w.stock("TCS").token] = [candle(day, 1700)]
    web["NFO", "20261124"] = fo(day, ("TCS", "CE", "1600.00", 350, "1700", day), ("TCS", "CE", "3200.00", 350, "1700", day), ("INFY", "CE", "1500.00", 400, "1510", day))
    hist[w.stock("INFY").token] = [candle(day, 1500)]
    s = make()
    assert s.leg("TCS", leg(strike=3100, lot=175), D(day)) is None and s.leg("TCS", leg(strike=3200, lot=175), D(day)) is None
    assert s.leg("TCS", leg(strike=1600, lot=350), D(day))["price"] == 100
    assert s.leg("INFY", leg(strike=1500, lot=400), D(day))["price"] == 10 and len(web.asked) == 1  # the same file


def test_an_expiry_that_became_a_holiday(w, hist, web, make):
    hist[w.nifty().token] = [candle("2026-12-24", 26100), candle("2026-12-28", 26300)]
    web["NFO", "20261224"] = fo("2026-12-24", ("NIFTY", "CE", "26000", 65, "26090", "2026-12-24"))
    assert make().leg("NIFTY", leg(), D("2026-12-25"))["price"] == 90


@pytest.mark.parametrize("bad", [None, b"<!DOCTYPE html>", fo("2026-12-22", dated="2026-12-21")])
def test_a_file_that_is_not_there_yet(w, hist, web, make, bad):
    """The close isn't taken for it."""
    hist[w.nifty().token] = [candle("2026-12-22", 26010)]
    if bad:
        web["NFO", "20261222"] = bad
    s = make()
    assert s.leg("NIFTY", leg(), D("2026-12-22")) is None and s.leg("NIFTY", leg(), D("2026-12-22")) is None and len(web.asked) == 1
    web["NFO", "20261222"] = fo("2026-12-22", ("NIFTY", "CE", "26000", 65, "26090", "2026-12-22"))
    s._file = (None, {})
    w.clock.go(settle.RETRY + 1)
    assert s.leg("NIFTY", leg(), D("2026-12-22"))["price"] == 90


def test_a_day_whose_candle_is_not_there_yet(w, hist, make):
    hist[w.nifty().token] = [candle("2026-12-21", 25900)]
    s = make()
    assert s.leg("NIFTY", leg(), D("2026-12-22")) is None and s.leg("NIFTY", leg(), D("2026-12-22")) is None and len(hist.asked) == 1
    hist[w.nifty().token].append(candle("2026-12-22", 26010))
    w.clock.go(settle.RETRY + 1)
    assert s.leg("NIFTY", leg(), D("2026-12-22"))["price"] == 10  # the mock has no files: the close


def test_a_commodity(w, hist, web, make):
    f = w.fut("CRUDEOIL")
    near = f.expiry - dt.timedelta(days=3)
    w.clock.to(dt.datetime(near.year, near.month, near.day, 11, tzinfo=IST) + dt.timedelta(days=1))
    hist[f.token] = [candle(near, 5600)]
    assert make().leg("CRUDEOIL", leg(strike=5500, lot=None), near) == {"und": 5600, "price": 100, "lot_size": 1} and not web.asked
    assert make().leg("CRUDEOIL", leg("FUT", None, 1), near) is None         # settled at its own price
    assert make().leg("CRUDEOIL", leg(strike=5500), D("2026-10-15")) is None  # the future it was on is gone too


def test_nobody_knows(w, hist, make, monkeypatch):
    monkeypatch.setattr(w.feed, "candles", lambda *a: 1 / 0)
    assert make().leg("NIFTY", leg(), D("2026-12-22")) is None and make().leg("NOPE", leg(), D("2026-12-22")) is None


# ------------------------------------------------------------------ strategies
def test_an_expired_strategy(w, client, hist, make, monkeypatch):
    monkeypatch.setattr(w.main, "settlements", make())
    hist[w.nifty().token] = [candle("2026-12-22", 26010.5)]
    leg = {"side": "SELL", "kind": "CE", "expiry": "2026-12-22", "strike": 26000, "lots": 2, "entry": 100, "mark": 90, "lot_size": 65, "multiplier": 1}
    s = client.post("/api/strategies", json={"name": "s", "underlying": "NIFTY", "legs": [leg, {**leg, "kind": "PE"}, {**leg, "side": "BUY", "exit": 40}]}).json()
    assert [(x["over"], x["token"], x["settle"]) for x in s["legs"]] == [(True, None, {"und": 26010.5, "price": 10.5}), (True, None, {"und": 26010.5, "price": 0})] + [(True, None, {"und": 26010.5, "price": 10.5})]
    p = client.get("/api/strategies/pnl").json()[s["id"]]
    want = 130 * (100 - 10.5) + 130 * 100 + 130 * (40 - 100)  # an exit typed goes before the settlement
    assert p["pnl"] == p["booked"] == pytest.approx(want) and p["open"] == p["missing"] == 0
    assert p["moved"] == pytest.approx(130 * (90 - 10.5) + 130 * 90 + 130 * (40 - 90))


def test_an_expired_one_of_unknown_price(w, client, hist, make, monkeypatch):
    monkeypatch.setattr(w.main, "settlements", make())
    leg = {"side": "BUY", "kind": "FUT", "expiry": "2026-11-20", "lots": 1, "entry": 5000, "lot_size": 100}
    s = client.post("/api/strategies", json={"name": "s", "underlying": "CRUDEOIL", "legs": [leg]}).json()
    assert s["legs"][0]["over"] and s["legs"][0]["settle"] is None
    p = client.get("/api/strategies/pnl").json()[s["id"]]
    assert p["missing"] == 1 and p["pnl"] == 0


def test_one_saved_before_lots_were(w, client, hist, make, monkeypatch):
    monkeypatch.setattr(w.main, "settlements", make())
    hist[w.nifty().token] = [candle("2026-12-22", 26010)]
    old = {"side": "BUY", "kind": "CE", "expiry": "2026-12-22", "strike": 26000, "lots": 1, "entry": 5}
    s = client.post("/api/strategies", json={"name": "s", "underlying": "NIFTY", "legs": [old]}).json()
    assert s["legs"][0]["settle"] is None and "lot_size" not in s["legs"][0]  # its lot isn't known: no P&L is made up
    s = client.post("/api/strategies", json={"name": "s", "underlying": "CRUDEOIL", "legs": [{**old, "expiry": "2026-10-15"}]}).json()
    assert s["legs"][0]["multiplier"] == 100


# ------------------------------------------------------------------ a candle a month
def test_months(w, client, monkeypatch):
    calls, first = [], [D("2001-01-01")]

    def days(inst, iv, start, end):
        calls.append((iv, start.astimezone(IST).date(), end.astimezone(IST).date()))
        d, out = max(start.astimezone(IST).date(), first[0]), []
        while d <= end.astimezone(IST).date():
            if d.weekday() < 5:
                out.append(candle(d, d.month * 100 + d.day))
            d += dt.timedelta(1)
        return out
    monkeypatch.setattr(w.feed, "candles", days)
    get = lambda: client.get(f"/api/candles?token={w.nifty().token}&interval=1mo").json()["candles"]
    r = get()
    stamp = [dt.datetime.fromtimestamp(x["time"], IST) for x in r]
    assert len(r) == len(set((t.year, t.month) for t in stamp)) > 125 and all((t.day, t.hour, t.minute) == (1, 9, 15) for t in stamp) and stamp == sorted(stamp)
    assert r[-1] == {**r[-1], "open": 1201, "high": 1229, "low": 1200, "close": 1228} and r[0]["volume"] >= 20  # December so far; the first is a whole month
    assert len(calls) == 2 and all((b - a).days <= 2000 for _, a, b in calls) and (calls[0][1] - calls[1][2]).days in (0, 1)
    calls.clear()
    first[0] = D("2026-10-14")  # a contract listed since: nothing older to ask for
    assert [dt.datetime.fromtimestamp(x["time"], IST).month for x in get()] == [10, 11, 12] and len(calls) == 1
    first[0] = D("2027-01-01")
    assert get() == [] and client.get("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=1mo").status_code == 400


def test_candles_of_any_length(w, client, monkeypatch):
    """The Chart tab's: what the broker has no candles of is joined from shorter ones, from the session's open."""
    calls = []

    def rows(inst, iv, start, end):
        calls.append((iv, (end - start).days))
        first = 9 if inst.exchange == "MCX" else 9.25
        t0 = dt.datetime(2026, 12, 24, tzinfo=IST).timestamp() + first * 3600
        step = {"1m": 60, "3m": 180, "5m": 300, "10m": 600, "15m": 900, "30m": 1800, "1h": 3600}[iv]
        return [{"time": int(t0 + k * step), "open": k, "high": k + 5, "low": k - 5, "close": k + 1, "volume": 10} for k in range(int(6.25 * 3600 // step))]
    monkeypatch.setattr(w.feed, "candles", rows)
    nifty, gold = w.nifty().token, next(i for i in w.feed.instruments.by_token.values() if i.exchange == "MCX" and i.kind == "FUT").token
    get = lambda iv, tok=nifty: client.get(f"/api/candles?token={tok}&interval={iv}")
    at = lambda r: [dt.datetime.fromtimestamp(x["time"], IST).strftime("%H:%M") for x in r.json()["candles"]]
    assert at(get("2h")) == ["09:15", "11:15", "13:15"] and at(get("3h", gold)) == ["09:00", "12:00", "15:00"][:len(at(get("3h", gold)))]
    assert at(get("125m")) == ["09:15", "11:20", "13:25"] and at(get("75m"))[:2] == ["09:15", "10:30"] and at(get("4m"))[1] == "09:19"
    two = get("2m").json()["candles"][1]
    assert (two["open"], two["high"], two["low"], two["close"], two["volume"]) == (2, 8, -3, 4, 20)
    calls.clear()
    limit = {"1m": 60, "3m": 100, "5m": 100, "10m": 100, "15m": 200, "30m": 200, "1h": 400}    # days Kite gives in one request
    for iv in ("1m", "2m", "3m", "4m", "5m", "10m", "15m", "30m", "45m", "75m", "125m", "1h", "2h", "3h", "4h"):
        assert get(iv).status_code == 200, iv
    assert len(calls) == 15 and all(n <= limit[iv] for iv, n in calls)
    assert get("7m").status_code == 400 == client.get("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=2h").status_code
