"""What is sent to Kite, and how its answers are read. Kite itself is faked."""
import datetime as dt
from types import SimpleNamespace

import pytest
from conftest import IST
from kiteconnect import exceptions as kex

from backend import config
from backend.providers import ProviderError
from backend.providers import kite as K


def book(w, inst, ltp, bid=None, ask=None, age=0):
    w.hub.latest[inst.token] = {"token": inst.token, "ltp": ltp, "bid": bid, "ask": ask, "ts": w.clock and __import__("time").time() - age}


# ------------------------------------------------------------------ orders
def test_what_an_order_carries(w, kite):
    o = w.opt(26000)
    assert kite.place_order(o, "BUY", 65, "LIMIT", 100.05, 7, "NRML", tag="GD1") == "K1"
    kite.place_order(o, "SELL", 65, "SL", 99, 100, "MIS"), kite.place_order(o, "SELL", 65, "SL-M", 1, 100, "MIS")
    a, b, c = kite.kite.sent()
    assert a == {"variety": "regular", "exchange": "NFO", "tradingsymbol": o.symbol, "transaction_type": "BUY", "quantity": 65, "product": "NRML", "order_type": "LIMIT", "validity": "DAY", "tag": "GD1", "price": 100.05}
    assert (b["price"], b["trigger_price"]) == (99, 100) and "market_protection" not in b and "tag" not in b
    assert c["trigger_price"] == 100 and c["market_protection"] == -1 and "price" not in c


@pytest.mark.parametrize("err,known", [(kex.InputException, True), (kex.OrderException, True), (kex.TokenException, True), (kex.PermissionException, True),
                                       (kex.GeneralException, False), (kex.NetworkException, False), (kex.DataException, False), (TimeoutError, False)])
def test_only_a_clear_refusal_is_a_refusal(w, kite, err, known):
    kite.kite.fail["place_order"] = err("no")
    with pytest.raises(ProviderError if known else err) as e:
        kite.place_order(w.opt(26000), "BUY", 65, "MARKET", 0, 0, "NRML")
    assert known == isinstance(e.value, ProviderError)


# ------------------------------------------------------------------ market protection
@pytest.mark.parametrize("side,ltp,bid,ask,want", [
    ("BUY", 100, 99.9, 100.1, 2),       # Kite's own band is wide enough
    ("BUY", 100, 99, 104, 5),           # offer 104 + 2 ticks = 4.1%
    ("SELL", 100, 96, 101, 5),
    ("BUY", 0.4, 0.35, 0.5, 50),        # 0.50 + 2 ticks = 0.60
    ("SELL", 0.4, 0.3, 0.45, 50),
    ("BUY", 100, 50, 300, 20),          # a wide spread isn't chased
    ("SELL", 100, 10, 101, 20),
    ("BUY", 0.05, 0, 0.1, 100), ("BUY", 0.05, 0.05, 0.05, 100),
    ("SELL", 0.05, 0.05, 0.1, -1),      # a limit below one tick can't be
    ("BUY", 100, 99, None, -1), ("SELL", 100, None, 101, -1), ("BUY", 5, 4.95, 5, 5), ("BUY", 600, 599, 600, 1),
])
def test_how_far_a_market_order_may_reach(w, kite, side, ltp, bid, ask, want):
    o = w.opt(26000)
    book(w, o, ltp, bid, ask)
    kite.kite.q[f"NFO:{o.symbol}"] = {"last_price": ltp, "depth": {"buy": [{"price": bid or 0}], "sell": [{"price": ask or 0}]}}
    kite.place_order(o, side, 65, "MARKET", 0, 0, "NRML")
    assert kite.kite.sent()[0]["market_protection"] == want


def test_protection_uses_a_fresh_quote_when_the_feed_is_old(w, kite, monkeypatch):
    o = w.opt(26000)
    book(w, o, 100, 99.9, 100.1, age=10)
    kite.kite.q[f"NFO:{o.symbol}"] = {"last_price": 100, "depth": {"buy": [{"price": 99}], "sell": [{"price": 110}]}}
    assert kite._protection(o, "BUY") == 11
    kite.kite.fail["quote"] = RuntimeError("down")
    assert kite._protection(o, "BUY") == -1
    monkeypatch.setattr(config, "MARKET_PROTECTION", "auto")
    book(w, o, 100, 99, 110)
    assert kite._protection(o, "BUY") == -1


# ------------------------------------------------------------------ reading Kite
def test_orders_positions_and_funds(w, kite):
    kite.kite.book = [{"order_id": "1", "order_timestamp": dt.datetime(2026, 12, 28, 10), "tradingsymbol": "X", "exchange": "NFO", "transaction_type": "BUY", "quantity": 65, "order_type": "LIMIT",
                       "product": "NRML", "status": "OPEN", "price": None, "average_price": None, "status_message": None, "variety": "amo"},
                      {"order_id": "2", "order_timestamp": dt.datetime(2026, 12, 28, 11), "tradingsymbol": "Y", "exchange": "NFO", "transaction_type": "BUY", "quantity": 65, "order_type": "LIMIT",
                       "product": "NRML", "status": "COMPLETE", "filled_quantity": 65, "average_price": 5.5, "tag": "GD"}]
    rows = kite.orders()
    assert [r["id"] for r in rows] == ["2", "1"] and rows[1]["price"] == rows[1]["avg_price"] == rows[1]["filled_qty"] == 0 and rows[0]["tag"] == "GD"
    kite.cancel_order("1"), kite.cancel_order("99")
    assert [k["variety"] for n, k in kite.kite.calls if n == "cancel_order"] == ["amo", "regular"]
    kite.kite.pos = [{"tradingsymbol": "X", "exchange": "MCX", "instrument_token": 5, "product": "NRML", "quantity": -1, "average_price": 10, "last_price": 9, "pnl": 100, "multiplier": 100}]
    assert kite.positions()[0]["multiplier"] == 100 and kite.positions()[0]["qty"] == -1
    kite.kite.margins = lambda: {"equity": {"enabled": True, "net": 1000.456}, "commodity": {"enabled": False, "net": 5}, "x": None}
    assert kite.funds() == {"equity": 1000.46}


def test_a_basket_margin(w, kite):
    kite.kite.basket_order_margins = lambda p, consider_positions: SimpleNamespace(**{"p": p}) and {"initial": {"total": 100}, "final": {"total": 40.004}, "orders": [{"total": 60, "charges": {"total": 1.5}}, {"total": 40}]}
    o = {"inst": w.opt(26000), "side": "BUY", "qty": 65, "order_type": "MARKET", "price": 0, "trigger_price": 0, "product": "NRML"}
    assert kite.basket_margin([o, o], True) == {"initial": 100, "final": 40, "charges": 1.5, "orders": [60, 40]}


def test_a_quote_and_a_tick_say_the_same(w, kite):
    o = w.opt(26000)
    o.extra["q"] = f"NFO:{o.symbol}"
    at = dt.datetime(2026, 12, 28, 10, 59, 58)  # Kite's times have no zone: IST
    depth = {"buy": [{"price": 99.9, "quantity": 65, "orders": 2}], "sell": [{"price": 100.1, "quantity": 130, "orders": 3}]}
    kite.kite.q[f"NFO:{o.symbol}"] = {"instrument_token": o.token, "last_price": 100, "last_quantity": 65, "average_price": 99.5, "buy_quantity": 11, "sell_quantity": 22, "volume": 3, "oi": 4, "oi_day_high": 6,
                                      "oi_day_low": 2, "last_trade_time": at, "lower_circuit_limit": 50, "upper_circuit_limit": 150, "ohlc": {"open": 98, "high": 101, "low": 97, "close": 96}, "depth": depth}
    q = kite.quotes([o.token, 10 ** 9])
    assert list(q) == [o.token] and w.hub.latest[o.token]["bid"] == 99.9 and w.hub.latest[o.token]["change"] == 4
    rest = dict(w.hub.more[o.token])
    tick = kite._more({"total_buy_quantity": 11, "total_sell_quantity": 22, "last_traded_quantity": 65, "average_traded_price": 99.5, "oi_day_high": 6, "oi_day_low": 2, "last_trade_time": at, "depth": depth})
    assert rest.pop("circuit_high") == 150 and rest.pop("circuit_low") == 50 and rest.pop("circuit_at") and rest == tick
    assert tick["ltt"] == at.replace(tzinfo=IST).timestamp() and tick["bids"] == [(99.9, 65, 2)]
    kite.kite.q[f"NFO:{o.symbol}"]["depth"] = {"buy": [{"price": 0, "quantity": 0, "orders": 0}], "sell": []}
    assert "bid" not in kite.quotes([o.token])[o.token]  # nobody bidding is not a bid of 0


def test_the_instrument_list(clock, kite):
    e = dt.date(2026, 12, 29)
    row = lambda **k: {"instrument_token": 1, "tradingsymbol": "X", "name": "X", "segment": "", "instrument_type": "EQ", "expiry": "", "strike": 0, "lot_size": 1, "tick_size": 0.05, **k}
    lists = {"NSE": [row(tradingsymbol="NIFTY 50", segment="INDICES"), row(tradingsymbol="TCS", segment="NSE", tick_size=0), row(segment="NSE", instrument_type="BOND")],
             "NFO": [row(tradingsymbol="N1", name="NIFTY", instrument_type="CE", expiry=e, strike=26000, lot_size=65), row(tradingsymbol="N2", name="NIFTY", instrument_type="FUT", expiry=e, lot_size=65)],
             "BSE": [row(tradingsymbol="SENSEX", segment="INDICES"), row(tradingsymbol="BSE IT", segment="INDICES")], "BFO": [row(tradingsymbol="S1", name="SENSEX", instrument_type="PE", expiry=e, strike=85000, lot_size=20),
             row(name="RELIANCE", instrument_type="PE", expiry=e, strike=85000)], "MCX": [row(tradingsymbol="C1", name="CRUDEOIL", instrument_type="FUT", expiry=e, lot_size=1), row(instrument_type="COM")]}
    kite.kite.instruments = lambda ex: lists[ex]
    got = kite.load_instruments()
    assert [(i.exchange, i.symbol, i.name, i.kind) for i in got] == [("INDEX", "NIFTY 50", "NIFTY", "IDX"), ("NSE", "TCS", "TCS", "EQ"), ("NFO", "N1", "NIFTY", "CE"), ("NFO", "N2", "NIFTY", "FUT"),
                                                                     ("INDEX", "SENSEX", "SENSEX", "IDX"), ("BFO", "S1", "SENSEX", "PE"), ("MCX", "C1", "CRUDEOIL", "FUT")]
    assert got[1].tick_size == 0.05 and got[3].strike is None and got[-1].multiplier == 100


def test_a_big_snapshot_goes_in_batches_and_keeps_what_worked(w, kite):
    asked = []

    def ohlc(b):
        asked.append(len(b))
        if len(asked) == 2:
            raise RuntimeError("down")
        return {k: {"instrument_token": int(k), "last_price": 1, "ohlc": {"open": 1, "close": 2}} for k in b}
    kite.kite.ohlc = ohlc
    toks = list(w.store.by_token)[:2500]
    got = kite.snapshot(toks)
    assert sum(asked) == 2500 and max(asked) <= 1000 and len(got) == 2500 - asked[1]
    kite.kite.ohlc = lambda b: (_ for _ in ()).throw(RuntimeError("down"))
    with pytest.raises(ProviderError):
        kite.snapshot(toks[:5])


# ------------------------------------------------------------------ login
def test_a_saved_login_kite_refuses_is_dropped(kite):
    kite.save_token("old"), setattr(kite, "access_token", "old")
    kite.kite.fail["profile"] = kex.TokenException("no")
    kite._check_token()
    assert kite.access_token is None and not kite.is_authenticated() and kite.status()["login_url"]


def test_no_network_is_not_the_logins_fault(kite):
    kite.kite.fail["profile"] = kex.NetworkException("down")
    kite._check_token()
    assert kite.access_token == "tok"


def test_a_newer_saved_login_is_tried(kite):
    kite.save_token("saved")
    kite.kite.fail["profile"] = [kex.TokenException("no")]
    kite._check_token()
    assert kite.access_token == kite.kite.token == "saved"


def test_yesterdays_login_is_not_used(kite, clock):
    kite.save_token("t")
    assert kite.load_saved_token() == "t"
    clock.go(86400)
    assert kite.load_saved_token() is None
    kite._session_file().write_text("{broken")
    assert kite.load_saved_token() is None


def test_a_login_refused_while_running_asks_for_a_new_one(kite, monkeypatch):
    kite.kite.set_session_expiry_hook(kite._on_refused)
    assert kite.status()["login_url"] is None
    kite.kite.hook()
    assert kite.status()["login_url"] and "Log in again" in kite.status()["message"]
    restarted = []
    monkeypatch.setattr(K.reactor, "callFromThread", lambda f, *a: restarted.append(f))
    kite.kite.fail["generate_session"] = [kex.TokenException("bad request token")]
    with pytest.raises(kex.TokenException):
        kite.complete_login("r")
    assert kite.status()["login_url"]
    kite.complete_login("r")
    assert kite.access_token == "new" == kite.load_saved_token() and kite.status()["login_url"] is None and restarted
    kite.kite.hook()  # a call still out with the old token
    assert kite.status()["login_url"] is None
    assert "port%3D8765" in kite.login_url()


def test_the_feed(w, kite, monkeypatch):
    made = []

    class Ticker:
        MODE_FULL = "full"

        def __init__(self, key, token):
            made.append(self)
            self.asked, self.up = [], False

        def connect(self, threaded): self.up = True
        def is_connected(self): return self.up
        def subscribe(self, t): self.asked += t
        def set_mode(self, m, t): self.mode = m
    monkeypatch.setattr(K, "KiteTicker", Ticker)
    s = w.stock("TCS")
    kite._subscribed = {s.token}
    kite.start_feed()
    t = made[0]
    t.on_connect(t, None)
    assert t.asked == [s.token] and kite.subscribe([s.token, 7]) == [] and t.asked == [s.token, 7]
    t.on_ticks(t, [{"instrument_token": s.token, "last_price": 3000.0, "ohlc": {"open": 0, "high": 0, "low": 0, "close": 2900.0}, "exchange_timestamp": dt.datetime(2026, 12, 28, 11), "volume_traded": 5}])
    assert w.ltp(s) == 3000 and w.hub.latest[s.token]["change"] == 100
    t.on_close(t, 1006, "lost")
    down = kite.status()["feed_down_since"]
    w.clock.go(5), t.on_reconnect(t, 1)
    assert down and kite.status()["feed_down_since"] == down
    t.on_noreconnect(t)
    assert kite.status()["feed_gave_up"]
    kite.start_feed()  # after a new login
    made[1].on_connect(made[1], None)
    t.on_close(t, 1000, "old one closed"), t.on_noreconnect(t)
    assert kite.status()["feed_down_since"] is None and not kite.status()["feed_gave_up"] and kite.message == "live"


def test_the_feeds_token_limit(kite):
    kite.max_subscriptions = 3
    assert kite.subscribe([1, 2, 2]) == [] and kite.subscribe([2, 3, 4, 5]) == [4, 5] and kite.is_streaming(3) and not kite.is_streaming(4) and not kite.has_room(1)


def test_history_calls_take_turns(kite, clock):
    import time
    a = time.time()
    for _ in range(4):
        kite.hist_wait()
    assert time.time() - a == pytest.approx(1.5)
