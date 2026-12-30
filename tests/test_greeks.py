"""Option pricing, the market's clock and the forward."""
import datetime as dt
import math

import pytest
from conftest import IST, NOW, real_wait

from backend import config, forward as fw
from backend import greeks as g
from backend.models import Instrument

D = dt.date


def test_put_call_parity_and_known_price():
    assert g.bs_price(100, 100, 1, 0.05, 0.2, True) == pytest.approx(10.4506, abs=1e-4) and g.bs_price(100, 100, 1, 0.05, 0.2, False) == pytest.approx(5.5735, abs=1e-4)
    x = g.greeks(100, 100, 1, 0.05, 0.2, True)
    assert (x["delta"], x["gamma"], x["vega"], x["theta"]) == pytest.approx((0.6368, 0.01876, 0.3752, -0.01757), abs=1e-4)
    assert g.greeks(100, 100, 1, 0.05, 0.2, False)["delta"] == pytest.approx(0.6368 - 1, abs=1e-4)


@pytest.mark.parametrize("call", [True, False])
def test_implied_vol_finds_the_vol(call):
    for k in (80, 95, 100, 105, 120):
        for t in (1 / 365, 30 / 365, 1):
            for v in (0.08, 0.2, 0.9, 3):
                p = g.bs_price(100, k, t, 0.055, v, call)
                iv = g.implied_vol(p, 100, k, t, 0.055, call)
                if g.greeks(100, k, t, 0.055, v, call)["vega"] > 1e-4:
                    assert iv == pytest.approx(v, abs=1e-3)


def test_implied_vol_of_what_cannot_be():
    for args in ((None, 100, 100, 1), (0, 100, 100, 1), (-1, 100, 100, 1), (5, 0, 100, 1), (5, 100, 100, 0), (1, 120, 100, 1), (150, 100, 100, 1)):
        assert g.implied_vol(*args, 0.05, True) is None


def test_at_and_after_expiry():
    assert g.bs_price(110, 100, 0, 0.05, 0.2, True) == 10 and g.bs_price(110, 100, 0, 0.05, 0.2, False) == 0 and g.bs_price(110, 100, 1, 0.05, 0, True) == 10
    assert g.greeks(110, 100, 0, 0.05, 0.2, True)["delta"] == 1 and g.greeks(90, 100, 0, 0.05, 0.2, False)["delta"] == -1 and g.greeks(90, 100, 0, .05, .2, True)["delta"] == 0
    assert g.years_to_expiry(D(2026, 12, 25)) == 0


def test_mcx_closes_later_in_the_american_winter():
    assert g.expiry_close(D(2026, 12, 1), "MCX") == dt.time(23, 55) and g.expiry_close(D(2026, 7, 1), "MCX") == dt.time(23, 30) and g.expiry_close(D(2026, 7, 1)) == dt.time(15, 30)
    assert [g._us_dst(d) for d in (D(2026, 3, 7), D(2026, 3, 8), D(2026, 10, 31), D(2026, 11, 1))] == [False, True, True, False]


@pytest.mark.parametrize("exchange,name,expiry,close", [
    ("NSE", "RELIANCE", None, "15:30"), ("BSE", "RELIANCE", None, "15:30"), ("INDEX", "NIFTY", None, "15:30"),
    ("NFO", "NIFTY", "2026-12-29", "15:30"), ("BFO", "SENSEX", "2026-12-29", "15:30"),    # an index's, expiring that day
    ("NFO", "NIFTY", "2027-01-05", "15:45"), ("BFO", "SENSEX", "2026-12-31", "15:45"),
    ("NFO", "RELIANCE", "2026-12-29", "15:45"), ("NFO", "RELIANCE", "2027-01-26", "15:45"),  # a stock's, that day too
    ("MCX", "GOLD", "2026-12-29", "23:55"),
])
def test_when_trading_stops(exchange, name, expiry, close):
    """SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026, 4.2.4 and 4.2.5."""
    kind = "FUT" if expiry else "IDX" if exchange == "INDEX" else "EQ"
    i = Instrument(1, name, exchange, name, kind, expiry=expiry and D.fromisoformat(expiry))
    assert f"{g.trading_close(i, D(2026, 12, 29)):%H:%M}" == close


def test_what_expires_settles_on_the_price_until_half_past_three():
    assert g.expiry_close(D(2026, 12, 29)) == dt.time(15, 30)  # a stock's option trades on, but has no time value left


@pytest.fixture
def exchange():
    keep = dict(g._exchange_time)
    g._exchange_time.clear()
    yield g._exchange_time
    g._exchange_time.clear(), g._exchange_time.update(keep)


@pytest.mark.parametrize("now,want", [("2026-12-28T11:00", "2026-12-28T11:00"), ("2026-12-28T15:30", "2026-12-28T15:30"), ("2026-12-28T20:00", "2026-12-28T15:30"),
                                      ("2026-12-28T09:00", "2026-12-25T15:30"), ("2026-12-27T12:00", "2026-12-25T15:30")])
def test_time_stands_still_while_the_market_is_shut(clock, exchange, now, want):
    clock.to(dt.datetime.fromisoformat(now).replace(tzinfo=IST))
    assert g.market_now().isoformat()[:16] == want


def test_a_holiday_shows_as_silence(clock, exchange):
    last = NOW - dt.timedelta(days=3, hours=-4)
    g.note_exchange_time("NFO", last.timestamp())
    assert g.market_now() == last
    g.note_exchange_time("NSE", NOW.timestamp() - 5)
    g.note_exchange_time("NSE", 1)  # an older one changes nothing
    assert g.market_now() == NOW
    assert g.market_now("MCX") == NOW  # its own clock


# ------------------------------------------------------------------ the forward
def chain_quotes(w, F=26100.0, r=0.07, expiry=0, spread=0.0, keep=lambda k: True):
    exp = w.store.expiries("NIFTY")[expiry]
    chain, t, q = w.store.chain("NIFTY", exp), g.years_to_expiry(exp), {}
    for k, row in chain.items():
        for kind, o in row.items():
            if keep(k):
                p = g.bs_price(F * math.exp(-r * t), k, t, r, 0.14, kind == "CE")
                q[o.token] = {"ltp": p, "bid": p - spread, "ask": p + spread}
    return chain, exp, t, q


def test_the_forward_comes_from_parity_then_the_future_then_the_spot(w):
    chain, exp, t, q = chain_quotes(w)
    assert fw.forward(w.store, lambda i: q.get(i.token), "NIFTY", exp, 26000, t, 0.07) == (pytest.approx(26100), "synthetic")
    fut = w.fut()
    assert fut.expiry == exp and fw.forward(w.store, lambda i: {"ltp": 26123.0} if i is fut else None, "NIFTY", exp, 26000, t, 0.07) == (26123, "future")
    assert fw.forward(w.store, lambda i: None, "NIFTY", exp, 26000, t, 0.07) == (pytest.approx(26000 * math.exp(0.07 * t)), "spot")


def test_one_bad_quote_does_not_move_the_forward(w):
    chain, exp, t, q = chain_quotes(w, F=26000)
    q[chain[26000.0]["CE"].token] = {"ltp": 900}
    assert fw.forward(w.store, lambda i: q.get(i.token), "NIFTY", exp, 26000, t, 0.07)[0] == pytest.approx(26000, abs=1)


def test_the_middle_of_the_book():
    assert fw.mid(None) is None and fw.mid({"ltp": 5}) == 5 and fw.mid({"bid": 4, "ask": 8, "ltp": 5}) == 6 and fw.mid({"bid": 8, "ask": 4, "ltp": 5}) == 5 and fw.mid({"bid": 0, "ask": 4, "ltp": 5}) == 5


def test_the_rate_from_a_box_spread(w):
    chain, exp, t, q = chain_quotes(w, expiry=5)
    get = lambda i: q.get(i.token)
    assert fw.implied_rate(chain, get, 26100, t) == pytest.approx(0.07, abs=1e-6)
    assert fw.implied_rate(chain, get, 26100, 0) is None and fw.implied_rate(chain, lambda i: None, 26100, t) is None
    chain, exp, t, q = chain_quotes(w, expiry=5, r=0.4)
    assert fw.implied_rate(chain, lambda i: q.get(i.token), 26100, t) is None  # noise


def test_the_market_rate_and_its_fallback(w, monkeypatch):
    m = fw.MarketRate(lambda: w.feed)
    w.feed.ready = False
    assert m.value is None and m.get() == config.RISK_FREE_RATE and "default" in m.source()
    assert real_wait(lambda: m._busy.acquire(blocking=False)) and (m._busy.release() or True)
    w.feed.ready = True
    chain, exp, t, q = chain_quotes(w, expiry=5)
    spot = w.nifty().token
    monkeypatch.setattr(w.feed, "quotes", lambda toks: {x: {"ltp": 26100} if x == spot else q.get(x) for x in toks})
    w.clock.go(1000)
    m.get()
    assert real_wait(lambda: m.value is not None) and m.get() == pytest.approx(0.07, abs=1e-4) and "2027" in m.source()
