"""The functions a rule can use, on prices and candles the test sets."""
import datetime as dt
import math

import pytest
from conftest import IST, real_wait

from backend.expr.evaluator import CIRCUIT_MAX_S, as_display
from backend.expr.formula import SheetError
from backend.greeks import bs_price, years_to_expiry

S = "NIFTY 26000 CE"


@pytest.fixture
def ev(w):
    class E:
        def __call__(self, src, owner="t"):
            return w.ev.evaluate(src, owner)

        def err(self, src, owner="t"):
            with pytest.raises(SheetError) as e:
                w.ev.evaluate(src, owner)
            return e.value.code

        def ready(self, src, owner="t"):
            """Once its candles or quote have been read."""
            got = [None]

            def ok():
                got[0] = w.ev.test(src, owner)
                w.clock.go(0.1)
                return got[0].get("error") != "#LOADING"
            assert real_wait(ok), got[0]
            return got[0]["value"] if got[0]["ok"] else got[0]["error"]
    return E()


def bars(w, monkeypatch, closes, step=60, end=None, volume=10, **k):
    """The broker's candles: these closes, the last bar holding the present moment."""
    at = int((end or w.clock_now()).timestamp()) // step * step
    rows = [{"time": at - step * (len(closes) - 1 - i), "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": volume, **k} for i, c in enumerate(closes)]
    monkeypatch.setattr(w.feed, "candles", lambda inst, iv, a, b: [r for r in rows if a.timestamp() <= r["time"] <= b.timestamp()])
    return rows


@pytest.fixture(autouse=True)
def _now(w):
    w.clock_now = lambda: dt.datetime.now(IST)


# ------------------------------------------------------------------ the quote
def test_the_tick(w, ev):
    s = w.stock("RELIANCE")
    w.quote(s)
    w.price(s, 1500, open=1480.0, high=1510.0, low=1470.0, close=1600.0, volume=123, oi=None)
    assert [ev(f"{f}(RELIANCE)") for f in ("LTP", "OPEN", "HIGH", "LOW", "CLOSE", "VOLUME", "CHG", "CHGPCT", "INTRACHG")] == [1500, 1480, 1510, 1470, 1600, 123, -100, -6.25, 20]
    assert ev("INTRACHGPCT(RELIANCE)") == pytest.approx(20 / 1480 * 100)
    assert ev("LOTSIZE(NIFTY FUT)") == 65


def test_no_trade_yet_today_is_not_a_price_of_0(w, ev):
    s = w.stock("RELIANCE")
    w.quote(s)
    w.price(s, 1500, open=0, high=0, low=0)
    w.hub.push({"token": s.token, "ltp": 1500.0, "more": {"atp": 0, "ltt": 0, "oi_high": 0, "oi_low": 0, "bids": [(0, 0, 0)] * 5, "asks": [], "buy_qty": 0, "sell_qty": 0}})
    for f in ("OPEN", "HIGH", "LOW", "INTRACHG", "INTRACHGPCT", "ATP", "LTT", "OIHIGH", "OILOW", "BID", "ASK"):
        assert ev.err(f"{f}(RELIANCE)") == "#N/A", f
    assert ev("TOTALBUY(RELIANCE)") == 0 and ev("BIDQTY(RELIANCE)") == 0 and ev.err("TOTALBUY(RELIANCE)/TOTALSELL(RELIANCE)") == "#DIV/0!"


def test_market_depth(w, ev):
    o = w.opt(26000)
    w.quote(o)
    w.hub.push({"token": o.token, "ltp": 100.0, "more": {"bids": [(99.5, 65, 1), (99, 130, 2)], "asks": [(100.5, 195, 3)], "buy_qty": 5, "sell_qty": 7, "ltq": 65}})
    assert [ev(f"{f}({S})") for f in ("BID", "ASK", "BIDQTY", "ASKQTY", "BIDORDERS", "ASKORDERS", "TOTALBUY", "TOTALSELL", "LTQ")] == [99.5, 100.5, 65, 195, 1, 3, 5, 7, 65]
    assert ev(f"BID({S},2)") == 99 and ev(f"BIDQTY({S},3)") == 0 and ev.err(f"BID({S},3)") == "#N/A"
    assert ev.err(f"BID({S},0)") == ev.err(f"BID({S},6)") == "#VALUE!"
    assert not {"bids", "buy_qty", "more"} & set(w.hub.latest[o.token])  # not sent to the page


def test_an_index_has_no_orders(w, ev):
    w.quote(w.nifty())
    for f in ("TOTALBUY", "ATP", "BID", "UPPERCIRCUIT", "LTT"):
        assert ev.err(f"{f}(NIFTY)") == "#N/A"


def test_circuit_limits_come_by_quote_and_grow_old(w, ev):
    s = w.stock("TCS")
    w.quote(s)
    assert ev.err("UPPERCIRCUIT(TCS)") == "#LOADING"
    w.clock.go(3)
    close = ev("CLOSE(TCS)")
    assert ev.ready("UPPERCIRCUIT(TCS)") == pytest.approx(close * 1.2, abs=0.01) and ev("LOWERCIRCUIT(TCS)") == pytest.approx(close * 0.8, abs=0.01)
    w.feed.quotes = lambda t: {}  # the broker no longer answers
    try:
        w.clock.go(CIRCUIT_MAX_S + 1)
        assert ev.err("UPPERCIRCUIT(TCS)") == "#LOADING"
    finally:
        del w.feed.quotes


def test_the_time_of_the_last_trade(w, ev):
    s = w.stock("TCS")
    w.quote(s)
    assert ev("LTT(TCS)") == "11:00:00" and ev("LTT(TCS)>=10:59")
    w.hub.push({"token": s.token, "ltp": 1.0, "more": {"ltt": w.clock_now().timestamp() - 86400}})
    assert ev.err("LTT(TCS)") == "#N/A"


def test_a_price_not_there_yet_loads(w, ev):
    w.feed.ready = False
    assert ev.err("LTP(NIFTY)") == "#LOADING"
    w.feed.ready = True
    f, w.feed._do_subscribe = w.feed._do_subscribe, lambda t: None
    try:
        assert ev.err("LTP(NIFTY)") == "#LOADING"
        w.clock.go(3)
        assert ev.ready("LTP(NIFTY)") > 0  # the quote was asked for
    finally:
        w.feed._do_subscribe = f


# ------------------------------------------------------------------ options
def test_strikes_and_symbols(w, ev):
    w.quote(w.nifty())
    w.price(w.nifty(), 26024)
    assert [ev(s) for s in ("ATM(NIFTY)", "ATM(NIFTY,2)", "ATM(NIFTY,-1)", "ATM(nifty)")] == [26000, 26100, 25950, 26000]
    w.price(w.nifty(), 26026)
    assert ev("ATM(NIFTY)") == 26050
    assert ev("OPT(NIFTY,ATM(NIFTY),CE)") == "NFO:NIFTY26122926050CE" and ev("OPT(NIFTY,26000,pe,1)") == "NFO:NIFTY26010526000PE".replace("2601", "2701")
    assert ev("FUT(NIFTY)") == "NFO:NIFTY26DECFUT" and ev("FUT(NIFTY,1)") == "NFO:NIFTY27JANFUT"
    assert ev("EXPIRY(NIFTY)") == "2026-12-29" and ev("EXPIRY(NIFTY,1)") == "2027-01-05"
    assert ev("LTP(OPT(NIFTY,ATM(NIFTY),CE))") > 0
    assert ev.err("ATM(NIFTY,500)") == ev.err("ATM(NIFTY,0,99)") == ev.err("EXPIRY(NIFTY,-1)") == ev.err("ATM(RELIANCE)") == ev.err("OPT(NIFTY,26001,CE)") == "#N/A"
    assert ev.err("FUT(NIFTY,9)") == ev.err("FUT(NIFTY,-1)") == "#N/A" and ev.err("OPT(NIFTY,26000,XX)") == "#VALUE!"
    assert ev("ATM(CRUDEOIL)") > 0  # no spot: the near future


def test_days_to_expiry(w, ev):
    assert ev(f"DTE({S})") == pytest.approx(1 + 4.5 / 24)
    assert ev.err("DTE(RELIANCE)") == "#VALUE!"
    w.clock.to(dt.datetime(2026, 12, 29, 15, 31, tzinfo=IST))
    assert ev(f"DTE({S})") == 0


def test_greeks(w, ev):
    o, p = w.opt(26000), w.opt(26000, "PE")
    w.quote(w.nifty(), o, p)
    w.price(w.nifty(), 26000)
    t, r = years_to_expiry(o.expiry), 0.055
    for k in (25950, 26000, 26050):
        for kind in ("CE", "PE"):
            w.price(w.opt(k, kind), bs_price(26000 * math.exp(-r * t), k, t, r, 0.15, kind == "CE"), bid=None, ask=None)
    assert ev(f"IV({S})") == pytest.approx(15, abs=0.05) and ev("IV(NIFTY 26000 PE)") == pytest.approx(15, abs=0.05)
    assert ev(f"DELTA({S})") + -ev("DELTA(NIFTY 26000 PE)") == pytest.approx(1, abs=0.01)
    assert ev(f"GAMMA({S})") > 0 and ev(f"THETA({S})") < 0 and ev(f"VEGA({S})") > 0
    w.price(o, 0.0001, bid=None, ask=None)
    assert ev.err("IV(NIFTY)") == "#VALUE!"


# ------------------------------------------------------------------ indicators
def test_moving_averages(w, ev, monkeypatch):
    bars(w, monkeypatch, [float(i) for i in range(1, 101)])
    assert ev.ready("SMA(TCS,1m,10)") == 95.5 and ev("SMA(TCS,1m,100)") == 50.5 and ev.err("SMA(TCS,1m,101)") == "#N/A"
    k, e = 2 / 11, 5.5
    for v in range(11, 101):
        e = v * k + e * (1 - k)
    assert ev("EMA(TCS,1m,10)") == pytest.approx(e)
    assert ev("HHV(TCS,1m,5)") == 101 and ev("LLV(TCS,1m,5)") == 95 and ev("ROC(TCS,1m,50)") == pytest.approx(100)
    assert ev("RSI(TCS,1m)") == 100 and ev("ATR(TCS,1m)") == 2
    assert ev("CANDLE(TCS,1m,close)") == 100 and ev("CANDLE(TCS,1m,open,1)") == 99 and ev("CANDLE(TCS,1m,volume,2)") == 10
    assert ev.err("CANDLE(TCS,1m,close,100)") == ev.err("CANDLE(TCS,1m,close,-1)") == "#N/A" and ev.err("CANDLE(TCS,1m,mid)") == "#VALUE!"
    for bad in ("SMA(TCS,1m,0)", "SMA(TCS,1m,2001)", "SMA(TCS,5s,10)", "SMA(TCS,abc,10)"):
        assert ev.err(bad) == "#VALUE!"


def test_rsi_against_a_worked_example(w, ev, monkeypatch):
    # Wilder's own 14-period example
    c = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64]
    bars(w, monkeypatch, c)
    assert ev.ready("RSI(TCS,1m,14)") == pytest.approx(57.9, abs=0.15)
    bars(w, monkeypatch, [50.0] * 30)
    assert ev.ready("RSI(INFY,1m)") == 100  # nothing lost


def test_vwap_is_todays(w, ev, monkeypatch):
    rows = bars(w, monkeypatch, [10.0] * 900 + [20.0] * 330 + [40.0] * 331)  # today's from midnight
    assert ev.ready("VWAP(TCS)") == pytest.approx(30, abs=0.5)
    assert rows[0]["time"] < w.clock_now().timestamp() - 86400
    bars(w, monkeypatch, [10.0] * 10, volume=0)
    assert ev.ready("VWAP(INFY)") == "#N/A"


def test_the_last_bar_follows_the_price(w, ev, monkeypatch):
    s = w.stock("TCS")
    bars(w, monkeypatch, [100.0] * 50)
    w.quote(s), w.price(s, 110)
    assert ev.ready("CANDLE(TCS,1m,close)") == 110 and ev("CANDLE(TCS,1m,high)") == 110 and ev("CANDLE(TCS,1m,close,1)") == 100
    w.clock.go(60)  # the next minute: a new bar
    w.price(s, 120)
    assert [ev(f"CANDLE(TCS,1m,{f})") for f in ("open", "high", "low", "close")] == [120] * 4 and ev("CANDLE(TCS,1m,close,1)") == 100


def test_after_the_close_no_new_bar_begins(w, ev, monkeypatch):
    s = w.stock("TCS")
    w.clock.to(dt.datetime(2026, 12, 28, 15, 29, 30, tzinfo=IST))
    rows = bars(w, monkeypatch, [100.0] * 50)
    w.quote(s), w.price(s, 100)
    ev.ready("CANDLE(TCS,1m,close)")
    w.clock.to(dt.datetime(2026, 12, 28, 15, 30, 20, tzinfo=IST))
    w.price(s, 105)
    assert ev("CANDLE(TCS,1m,close)") == 105 and ev("CANDLE(TCS,1m,close,1)") == rows[-2]["close"] and ev("COUNT(CANDLE(TCS,1m,open))") == 1


def test_candles_that_cannot_be_read(w, ev, monkeypatch):
    def down(*a):
        raise RuntimeError("Too many requests")
    monkeypatch.setattr(w.feed, "candles", down)
    assert ev.ready("SMA(TCS,1m,5)") == "#N/A"
    bars(w, monkeypatch, [100.0] * 50)
    w.clock.go(20)  # tried again soon
    ev.w = w.ev.test("SMA(TCS,1m,5)")
    assert real_wait(lambda: w.ev.test("SMA(TCS,1m,5)").get("value") == 100)
    monkeypatch.setattr(w.feed, "candles", down)  # a later failure keeps the last good ones
    w.clock.go(40)
    w.ev.test("SMA(TCS,1m,5)")
    assert real_wait(lambda: not w.ev._fetching) and w.ev.test("SMA(TCS,1m,5)")["ok"]


def test_long_and_joined_intervals(w, ev, monkeypatch):
    asked = []
    real = w.feed.candles
    monkeypatch.setattr(w.feed, "candles", lambda i, iv, a, b: asked.append((iv, (b - a).days)) or real(i, iv, a, b))
    for iv, base in (("7m", "1m"), ("45m", "15m"), ("2h", "1h"), ("1W", "1D"), ("2mo", "1D")):
        asked.clear()
        assert ev.ready(f"SMA(TCS,{iv},3)") > 0 and {a[0] for a in asked} == {base}, iv
    assert all(d <= 2000 for _, d in asked)


# ------------------------------------------------------------------ positions
def test_positions(w, ev):
    o = w.opt(26000)
    assert ev(f"POS({S})") == ev(f"AVGPRICE({S})") == ev(f"PNL({S})") == ev("PNL()") == 0
    w.hold(o, 130, price=100.0), w.hold(o, -65, product="MIS", price=100.0), w.price(o, 110)
    w.clock.go(5)
    assert ev(f"POS({S})") == 65 and ev(f"AVGPRICE({S})") == 100 and ev(f"PNL({S})") == pytest.approx(650) and ev("PNL()") == pytest.approx(650)


def test_functions_of_an_algo_only(w, ev):
    for f in ("ALGOPNL()", "ALGOPEAK()", "LEG(1)"):
        assert ev.err(f) == "#N/A"
    w.ev.algo_vars["a1"] = {"pnl": None, "peak": 5, "legs": ["NFO:X", None]}
    assert ev.err("ALGOPNL()", "a1:0") == "#LOADING" and ev("ALGOPEAK()", "a1:0") == 5 and ev("LEG(1)", "a1:0") == "NFO:X"
    assert ev.err("LEG(2)", "a1:0") == ev.err("LEG(0)", "a1:0") == ev.err("LEG(3)", "a1:0") == "#N/A"


# ------------------------------------------------------------------ signals
def feed(w, ev, src, values, owner="s"):
    s = w.stock("TCS")
    w.quote(s)
    out = []
    for v in values:
        w.price(s, v)
        out.append(ev(src, owner))
    return out


def test_crossing(w, ev):
    assert feed(w, ev, "CROSSUP(LTP(TCS),100)", [101, 99, 100, 101, 102, 100, 100.05]) == [False, False, False, True, False, False, True]
    assert feed(w, ev, "CROSSDOWN(LTP(TCS),100)", [99, 101, 100, 99, 98, 100, 99.95], "s2") == [False, False, False, True, False, False, True]


def test_each_owner_and_each_place_has_its_own_memory(w, ev):
    src = "OR(CROSSUP(LTP(TCS),100),CROSSUP(LTP(TCS),102))"
    assert feed(w, ev, src, [99, 101, 103], "a") == [False, True, True]
    assert feed(w, ev, src, [103], "b") == [False]
    w.ev.reset("a")
    assert feed(w, ev, src, [103], "a") == [False] and any(k[0] == "b" for k in w.ev.state)


def test_latch_prev_hold(w, ev):
    assert feed(w, ev, "LATCH(LTP(TCS)>100,LTP(TCS)<90)", [95, 101, 95, 89, 95]) == [False, True, True, False, False]
    assert ev.err("PREV(1)", "p") == "#N/A" and ev("PREV(1)", "p") == 1
    assert feed(w, ev, "HOLD(LTP(TCS)>100,10)", [101]) == [False]
    w.clock.go(9)
    assert feed(w, ev, "HOLD(LTP(TCS)>100,10)", [101]) == [False]
    w.clock.go(1)
    assert feed(w, ev, "HOLD(LTP(TCS)>100,10)", [101, 99, 101]) == [True, False, False]


# ------------------------------------------------------------------ time
def test_time(w, ev):
    assert ev("TIME()") == "11:00:00" and ev("TIME()>=9:20") and not ev("TIME()>=11:00:01") and ev("TODAY()") == "2026-12-28" and ev("WEEKDAY()") == 1
    for t, want in (("2026-12-28T09:14:59", False), ("2026-12-28T09:15:00", True), ("2026-12-28T15:29:59", True), ("2026-12-28T15:30:00", False), ("2026-12-27T11:00:00", False)):
        w.clock.to(dt.datetime.fromisoformat(t).replace(tzinfo=IST))
        assert ev("MARKETOPEN()") is want, t


# ------------------------------------------------------------------ maths, logic, text
@pytest.mark.parametrize("src,want", [
    ("SUM(1,2,3)", 6), ("AVERAGE(1,2)", 1.5), ("AVG(1,2)", 1.5), ("MIN(3,1,2)", 1), ("MAX(3,1,2)", 3), ("COUNT(1,2)", 2), ("ABS(-2)", 2), ("ROUND(2.345,2)", 2.35),
    ("ROUND(1234,-2)", 1200), ("MROUND(26026,50)", 26050), ("FLOOR(26049,50)", 26000), ("FLOOR(-1.5)", -2), ("CEILING(26001,50)", 26050), ("MOD(-1,3)", 2), ("SQRT(9)", 3),
    ("LN(EXP(2))", 2), ("AND(TRUE,1)", True), ("AND(TRUE,0)", False), ("OR(FALSE,0)", False), ("OR(FALSE,2)", True), ("NOT(FALSE)", True), ("IF(1>2,5)", False),
    ("IF(1<2,5,1/0)", 5), ("IF(1>2,1/0,6)", 6), ("IFERROR(1/0,7)", 7), ("IFERROR(8,1/0)", 8), ("ISERROR(1/0)", True), ("ISERROR(1)", False), ('CONCAT("a",1,TRUE)', "a1TRUE"),
    ("TEXT(1.005,1)", "1.0"), ("TEXT(3)", "3.00"), ("ABOVE(2,1)", True), ("BELOW(2,1)", False), ("ABOVE(1,1)", False),
])
def test_maths_and_logic(ev, src, want):
    got = ev(src)
    assert got == pytest.approx(want, abs=0.011 if "ROUND(2.345" in src else 1e-9) if not isinstance(want, (str, bool)) else got == want


@pytest.mark.parametrize("src", ["SQRT(-1)", "LN(0)", "MROUND(1,0)", "FLOOR(1,0)", "CEILING(1,0)", "MOD(1,0)", "EXP(1000)", 'AND("x")', "TEXT(1,-1)"])
def test_maths_errors_are_errors_not_crashes(ev, src):
    assert ev.err(src).startswith("#")


def test_a_failing_part_fails_the_rule(ev):
    assert ev.err("OR(TRUE,1/0)") == "#DIV/0!" and ev.err("AND(FALSE,LTP(NOSUCH)>1)") == "#N/A"


def test_not_a_number_is_not_sent_to_the_page():
    assert as_display(float("nan")) is None and as_display(float("inf")) is None and as_display(1.5) == 1.5
