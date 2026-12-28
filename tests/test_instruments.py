"""Contracts: finding them, and what an order on one may look like."""
import datetime as dt

import pytest

from backend.instruments import InstrumentStore, canonical_index_name, mcx_multiplier
from backend.models import Instrument, max_order_qty, order_product, order_slices, price_error

D = dt.date


@pytest.mark.parametrize("text,sym", [
    ("NIFTY", "NIFTY 50"), ("nifty 50", "NIFTY 50"), (" Nifty  50 ", "NIFTY 50"), ("BANKNIFTY", "NIFTY BANK"), ("VIX", "INDIA VIX"), ("NSE:NIFTY 50", "NIFTY 50"), ("RELIANCE", "RELIANCE"), ("BSE:SENSEX", "SENSEX"),
    ("M&M", "M&M"), ("NIFTY FUT", "NIFTY26DECFUT"), ("NIFTY FUT 1", "NIFTY27JANFUT"), ("NIFTY 26000 CE", "NIFTY26122926000CE"), ("nifty 26000.0 pe 1", "NIFTY27010526000PE"),
    ("NIFTY 26000 CE 2027-01-05", "NIFTY27010526000CE"), ("NFO:NIFTY26DECFUT", "NIFTY26DECFUT"), ("NIFTY26DECFUT", "NIFTY26DECFUT"), ("CRUDEOIL FUT", "CRUDEOIL27JANFUT"),
])
def test_resolve(w, text, sym):
    assert w.store.resolve(text).symbol == sym


@pytest.mark.parametrize("text", ["", " ", "NOPE", "NSE:NOPE", "XYZ:NIFTY", "NIFTY FUT 9", "NIFTY 26001 CE", "NIFTY abc CE", "NIFTY nan CE", "NIFTY 26000 CE 99", "NIFTY 26000 CE x", "NIFTY 26000 CE 2027-13-01", "NIFTY 26000",
                                  "RELIANCE 1500 CE", "NIFTY 26000 CE ²", ":"])
def test_resolve_finds_nothing(w, text):
    assert w.store.resolve(text) is None


def test_exchange_picks_the_listing(w):
    assert w.store.resolve("RELIANCE").exchange == "NSE" and w.store.resolve("BSE:RELIANCE").exchange == "BSE"


def names(w, q, **k):
    return [i.symbol for i in w.store.search(q, **k)]


def test_search(w):
    assert names(w, "nifty", limit=2) == ["NIFTY 50", "NIFTY26DECFUT"] and not names(w, "") and not names(w, "zzz")
    assert not any(i.kind in ("CE", "PE") for i in w.store.search("NIFTY", limit=500))
    assert names(w, "NIFTY 26000 CE")[:2] == ["NIFTY26122926000CE", "NIFTY27010526000CE"]
    assert all("270105" in s for s in names(w, "NIFTY 26000 5 JAN")) and names(w, "NIFTY 26000 5 JAN") == names(w, "NIFTY 26000 05JAN") == names(w, "NIFTY 26000 JAN5") == names(w, "NIFTY 26000 2027-01-05")
    assert names(w, "NIFTY 26000 5 FEB") == [] == names(w, "NIFTY 2026-13-45") == names(w, "NIFTY 2026-02-30")
    near = w.store.search("NIFTY", options=True, ref=lambda n: 26140.0, limit=500)
    assert next(i for i in near if i.kind == "CE").strike == 26150
    assert names(w, "RELIANCE FUT") == ["RELIANCE26DECFUT", "RELIANCE27JANFUT", "RELIANCE27FEBFUT"] and names(w, "NIFTY26122926000CE") == ["NIFTY26122926000CE"]
    for odd in ("(", "NIFTY *", "NIFTY 99 JAN", "JAN", "5", "NIFTY JAN FEB", "NIFTY 0 JAN", "\\"):
        w.store.search(odd)


def test_underlyings(w):
    s = w.store
    assert s.option_underlyings()[:2] == ["NIFTY", "SENSEX"]
    assert s.option_underlying(w.opt(26000)) == (w.nifty(), False)
    c = s.resolve("CRUDEOIL FUT")
    o = next(iter(next(iter(s.chain("CRUDEOIL", s.expiries("CRUDEOIL")[0]).values())).values()))
    und, fut = s.option_underlying(o)
    assert fut and und is c and und.expiry >= o.expiry
    assert len(s.fno_stocks()) == 30 and all(f.exchange == "MCX" for f in s.mcx_near_futures())
    rows = s.fno_underlyings()
    assert rows[0]["name"] == "NIFTY" and rows[0]["is_index"] and next(r for r in rows if r["name"] == "GOLD")["spot"] is None


def test_expired_contracts_are_left_out(clock):
    s = InstrumentStore()
    s.load([Instrument(1, "A", "NFO", "X", "FUT", expiry=D(2026, 12, 27)), Instrument(2, "B", "NFO", "X", "FUT", expiry=D(2026, 12, 28)),
            Instrument(3, "X", "BSE", "X", "EQ"), Instrument(4, "X", "NSE", "X", "EQ"), Instrument(5, "X", "INDEX", "X", "IDX")])
    assert [f.symbol for f in s.futures("X")] == ["B"] and s.spot("X").kind == "IDX" and s.get(1) is None and len(s) == 4
    s.load([])
    assert len(s) == 0 and s.resolve("X") is None


def test_an_mcx_option_past_its_last_future():
    s = InstrumentStore()
    s._futures["G"] = [Instrument(1, "F", "MCX", "G", "FUT", expiry=D(2027, 1, 5))]
    assert s.option_underlying(Instrument(2, "O", "MCX", "G", "CE", expiry=D(2027, 2, 5), strike=1))[0].symbol == "F"
    assert s.option_underlying(Instrument(2, "O", "MCX", "H", "CE", expiry=D(2027, 2, 5), strike=1)) == (None, False)


def test_names_and_multipliers():
    assert canonical_index_name("Nifty Fin Service") == "FINNIFTY" and canonical_index_name("NIFTY IT") == "NIFTYIT"
    assert mcx_multiplier("CRUDEOIL", 1) == 100 and mcx_multiplier("CRUDEOIL", 100) == 1 and mcx_multiplier("NEWONE", 1) == 1


# ------------------------------------------------------------------ orders on them
def test_keys_match_across_providers(w):
    assert w.opt(26000).key == "NIFTY|CE|2026-12-29|26000" and w.fut().key == "NIFTY|FUT|2026-12-29" and w.stock("TCS").key == "TCS|EQ"
    assert w.store.resolve("BSE:TCS").key == "TCS|EQ|BSE" and w.nifty().key == "NIFTY|IDX" and Instrument(1, "s", "MCX", "NG", "CE", D(2027, 1, 1), 332.5).key.endswith("|332.5")
    d = w.nifty().to_dict()
    assert d["tradable"] is False and "extra" not in d and w.fut().to_dict()["expiry"] == "2026-12-29"


def test_prices_are_refused_not_rounded(w):
    o = w.opt(26000)
    ok = [("MARKET", 0, 0), ("MARKET", 1.03, None), ("LIMIT", 100.05, 0), ("LIMIT", "100.05", 0), ("SL", 101, 100), ("SL-M", 0, 100), ("LIMIT", 0.05, 0), ("LIMIT", 99999.95, 0)]
    bad = [("LIMIT", 0, 0), ("LIMIT", None, 0), ("LIMIT", -5, 0), ("LIMIT", 100.03, 0), ("LIMIT", "abc", 0), ("LIMIT", float("nan"), 0), ("LIMIT", float("inf"), 0), ("SL", 101, 0), ("SL", 0, 100), ("SL", 101, 100.01),
           ("SL-M", 0, 0), ("MARKET", float("nan"), 0), ("LIMIT", [1], 0)]
    assert [x for x in ok if price_error(o, *x)] == [] and [x for x in bad if not price_error(o, *x)] == []
    gold = Instrument(1, "G", "MCX", "GOLD", "FUT", tick_size=1.0)
    assert price_error(gold, "LIMIT", 132000.5, 0) and not price_error(gold, "LIMIT", 132001, 0)


def test_the_product_that_fits():
    assert [order_product(*x) for x in (("NSE", "nrml"), ("NSE", "MIS"), ("BSE", "CNC"), ("NFO", "CNC"), ("MCX", "MIS"))] == ["CNC", "MIS", "CNC", "NRML", "MIS"]


def test_freeze_quantity(w):
    o = w.opt(26000)  # 1755 = 27 lots
    assert max_order_qty(o) == 1755 and max_order_qty(w.stock()) is None and max_order_qty(w.nifty()) is None and max_order_qty(w.fut("RELIANCE")) is None
    assert order_slices(o, 1755) == [1755] and order_slices(o, 1820) == [1755, 65] and order_slices(o, 5265) == [1755] * 3 and order_slices(o, 1780) == [1755, 25]
    big = Instrument(1, "x", "NFO", "NIFTY", "FUT", lot_size=2000)
    assert max_order_qty(big) == 2000  # never less than a lot
    for q in range(1, 9000, 37):
        s = order_slices(o, q)
        assert sum(s) == q and max(s) <= 1755 and all(x % 65 == 0 for x in s[:-1])
