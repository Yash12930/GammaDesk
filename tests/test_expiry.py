"""Paper positions, orders and algos on contracts that expired (backend/paper.py)."""
import datetime as dt
import json

import pytest
from conftest import IST, NOW, refused
from test_settle import candle, fo, hist, make, web  # noqa: F401  (fixtures)

from backend import paper
from backend.instruments import InstrumentStore
from backend.providers import ProviderError
from backend.settle import from_symbol

DAY = "2026-12-29"  # NIFTY's expiry: the day after the tests' clock starts


@pytest.fixture
def x(w, hist, make, monkeypatch):  # noqa: F811
    """over(): the server is started again on a later day; the contracts that expired aren't listed any more."""
    monkeypatch.setattr(w.main, "settlements", make())

    class X:
        @staticmethod
        def over(at="2026-12-30", und=26100.0):
            w.clock.to(dt.datetime.fromisoformat(f"{at}T10:00:00+05:30"))
            left = InstrumentStore()
            left.load(w.feed.instruments.by_token.values())
            monkeypatch.setattr(w.feed, "instruments", left)
            w.hub.latest.clear()
            w.feed._subscribed.clear()
            w.ev._positions_at = 0.0
            if und:
                hist[w.nifty().token] = [candle(DAY, und)]

        @staticmethod
        def known(und):
            hist[w.nifty().token] = [candle(DAY, und)]
            w.clock.go(301)

        @staticmethod
        def again():
            b = paper.PaperBroker(w.hub, lambda: w.feed, lambda *a: w.main.settlements.leg(*a))
            w.hub.on_flush.remove(b._on_ticks)
            return b
    return X


def buy(w, inst, side="BUY", px=100, **k):
    w.price(inst, px)
    return w.broker.place_order(inst, side, k.pop("qty", inst.lot_size), k.pop("ot", "MARKET"), k.pop("price", 0), k.pop("trig", 0), k.pop("product", "NRML"))


def rows(w):
    return {(p["symbol"], p["product"]): p for p in w.broker.positions()}


def bare(w):
    """The state as it was saved before the contracts' details were."""
    for y in w.broker._fills + w.broker._orders:
        for k in paper.DETAILS:
            y.pop(k, None)


# ------------------------------------------------------------------ positions
def test_a_fill_keeps_what_its_contract_is(w):
    o, s = w.opt(26000), w.stock()
    buy(w, o), buy(w, s)
    a, b = w.broker._fills
    assert {k: a[k] for k in paper.DETAILS} == {"name": "NIFTY", "kind": "CE", "strike": 26000, "expiry": DAY, "lot_size": 65}
    assert (b["name"], b["kind"], b["expiry"]) == ("RELIANCE", "EQ", None)
    assert not set(paper.DETAILS) & set(w.broker.orders()[0])


def test_settled_once_and_for_good(w, x):
    c, p, f, s = w.opt(26000), w.opt(26000, "PE"), w.fut(), w.stock()
    buy(w, c), buy(w, c, "SELL", 90, product="MIS"), buy(w, p, "SELL", 40), buy(w, f, px=26000), buy(w, s, px=1500)
    x.over()
    before = rows(w)
    assert all(before[k]["pnl"] is None and before[k]["ltp"] is None and before[k]["qty"] for k in before)  # not 0
    w.broker.settle()
    want = {(c.symbol, "NRML"): 0, (c.symbol, "MIS"): 65 * (90 - 100), (p.symbol, "NRML"): 65 * 40, (f.symbol, "NRML"): 65 * 100}
    got = rows(w)
    assert {k: got[k]["pnl"] for k in want} == want == {k: got[k]["realised"] for k in want}
    assert all((got[k]["qty"], got[k]["over"], got[k]["token"], got[k]["expiry"]) == (0, True, 0, DAY) for k in want)
    assert [got[k]["settled"] for k in want] == [100, 100, 0, 26100] == [got[k]["ltp"] for k in want]
    assert got[(s.symbol, "NRML")]["qty"] == 1 and not got[(s.symbol, "NRML")]["over"]
    n = len(w.broker._fills)
    w.broker.settle(), w.broker.settle()
    again = x.again()
    again.settle()
    assert len(w.broker._fills) == len(again._fills) == n == 9 and again.positions() == w.broker.positions()


def test_not_before_its_day_is_over(w, x):
    o = w.opt(26000)
    buy(w, o)
    w.clock.to(dt.datetime(2026, 12, 29, 23, 50, tzinfo=IST))
    w.broker.settle()
    assert w.held() == {o.symbol: 65} and rows(w)[o.symbol, "NRML"]["pnl"] == 0 and not rows(w)[o.symbol, "NRML"]["over"]


def test_while_the_price_is_not_known(w, x, hist, client):  # noqa: F811
    o = w.opt(26000)
    buy(w, o)
    x.over(und=None)
    w.hub.push({"token": o.token, "ltp": 555.0, "ts": 0})  # its token is another contract's now
    w.broker.settle()
    r, = client.get("/api/positions").json()
    assert (r["qty"], r["ltp"], r["pnl"], r["realised"], r["over"], r["token"], r["settled"]) == (65, None, None, 0, True, 0, None)
    assert o.token not in w.broker.open_tokens()
    x.known(26120)
    w.broker.settle()
    r, = client.get("/api/positions").json()
    assert (r["qty"], r["ltp"], r["pnl"], r["settled"]) == (0, 120, 65 * 20, 120)


def test_what_was_booked_before_expiry_stays(w, x):
    o = w.opt(26000)
    buy(w, o, qty=130), buy(w, o, "SELL", 110)
    x.over()
    assert (rows(w)[o.symbol, "NRML"]["realised"], rows(w)[o.symbol, "NRML"]["pnl"]) == (650, None)
    w.broker.settle()
    assert rows(w)[o.symbol, "NRML"]["pnl"] == 650 and w.broker._fills[-1]["qty"] == -65


def test_a_commodity(w, x, hist):  # noqa: F811
    o, f = w.opt(5450, name="CRUDEOIL"), w.fut("CRUDEOIL")
    buy(w, o, px=50, qty=2), buy(w, f, px=5450, qty=1)
    on = o.expiry.isoformat()
    x.over((o.expiry + dt.timedelta(1)).isoformat(), None)
    hist[f.token] = [candle(on, 5600)]
    w.broker.settle()
    assert rows(w)[o.symbol, "NRML"]["pnl"] == 2 * 100 * (150 - 50) and w.held() == {f.symbol: 1}
    x.over((f.expiry + dt.timedelta(1)).isoformat(), None)  # nobody knows what a commodity future was settled at
    w.broker.settle()
    assert w.held() == {f.symbol: 1} and rows(w)[f.symbol, "NRML"]["pnl"] is None


def test_a_position_without_a_price_yet(w):
    """Not expired: right after a restart, say."""
    o = w.opt(26000)
    buy(w, o)
    w.hub.latest.clear()
    assert (rows(w)[o.symbol, "NRML"]["pnl"], rows(w)[o.symbol, "NRML"]["over"]) == (None, False)
    w.price(o, 110)
    assert rows(w)[o.symbol, "NRML"]["pnl"] == 650


def test_a_token_that_came_back(w, x):
    """As another contract: a position of its own."""
    a, b = w.opt(26000), w.opt(26000, expiry=1)
    buy(w, a)
    b2 = type(b)(**{**b.__dict__, "token": a.token})
    x.over()
    w.feed.instruments.by_token[a.token] = b2
    w.hub.push({"token": a.token, "ltp": 300.0, "ts": 0})
    w.broker.place_order(b2, "BUY", 65, "MARKET", 0, 0, "NRML")
    w.broker.settle()
    assert w.held() == {b.symbol: 65} and rows(w)[a.symbol, "NRML"]["pnl"] == 0 and rows(w)[b.symbol, "NRML"]["avg_price"] == 300


def test_reset_while_it_is_being_looked_up(w, x, monkeypatch):
    buy(w, w.opt(26000))
    x.over()
    monkeypatch.setattr(w.broker, "_settled_at", lambda *a: w.broker.reset() or {"price": 5, "lot_size": 65})
    w.broker.settle()
    assert w.broker._fills == [] and w.broker.positions() == []


# ------------------------------------------------------------------ saved before the details were
def test_an_old_one_still_listed_gets_them(w, x):
    o = w.opt(26000)
    buy(w, o), buy(w, w.opt(26100), ot="LIMIT", price=1)
    bare(w)
    w.broker.settle()
    saved = json.loads(paper.STATE_FILE.read_text())
    assert saved["fills"][0]["expiry"] == saved["orders"][0]["expiry"] == DAY
    x.over()
    w.broker.settle()
    assert not w.held() and rows(w)[o.symbol, "NRML"]["pnl"] == 0


def test_an_old_one_gone_already(w, x):
    """The mock's symbols say nothing, and it has no file to check with."""
    o = w.opt(26000)
    buy(w, o), buy(w, w.opt(26100), ot="LIMIT", price=1)
    bare(w)
    x.over()
    w.broker.settle()
    r = rows(w)[o.symbol, "NRML"]
    assert (r["qty"], r["pnl"], r["over"], r["expiry"]) == (65, None, True, None)
    assert w.broker.orders()[0]["message"] == "the contract isn't listed any more"


def old(w, symbol, qty, price=100.0, exchange="NFO", on="2026-12-18"):
    w.broker._fills.append({"token": 990000 + len(w.broker._fills), "symbol": symbol, "exchange": exchange, "product": "NRML", "qty": qty, "price": price, "multiplier": 1,
                            "ts": dt.datetime.fromisoformat(f"{on}T11:00:00+05:30").timestamp()})


def test_an_old_one_by_its_symbol(w, x, hist, web):  # noqa: F811
    """Only as far as the exchange's file bears it out."""
    hist[w.nifty().token] = [candle("2026-12-22", 1), candle(DAY, 1)]
    hist[w.stock("TCS").token] = [candle(DAY, 1)]
    hist[w.store.spot("SENSEX").token] = [candle("2026-12-24", 1)]
    web["NFO", "20261222"] = fo("2026-12-22", ("NIFTY", "CE", "26000", 65, "26150", "2026-12-22"))
    web["NFO", "20261229"] = fo(DAY, ("NIFTY", "PE", "26300", 65, "26100", DAY), ("NIFTY", "", "", 65, "26100", DAY), ("TCS", "CE", "3200", 350, "3300", DAY))
    web["BFO", "20261224"] = fo("2026-12-24", ("SENSEX", "CE", "85000", 20, "85100", "2026-12-24"), zipped=False)
    good = {"NIFTY26D2226000CE": 65 * 50, "NIFTY26DEC26300PE": 65 * 100, "NIFTY26DECFUT": 65 * 26000, "SENSEX26D2485000CE": 20 * 0}
    for s in good:
        old(w, s, 20 if s.startswith("SENSEX") else 65, exchange="BFO" if s.startswith("SENSEX") else "NFO")
    bad = {"TCS26DEC3200CE": 175,        # lots of 350 now: another contract since
           "NIFTY26D2227000CE": 65,      # not in the file
           "NIFTY26N2426000CE": 65,      # over before it was bought
           "CRUDEOIL26DEC5500CE": 1}     # the day isn't in its symbol, and MCX has no file
    for s, q in bad.items():
        old(w, s, q, exchange="MCX" if s.startswith("CRUDE") else "NFO")
    x.over(und=None)
    w.broker.settle()
    got = rows(w)
    assert {s: got[s, "NRML"]["pnl"] for s in good} == good and w.held() == bad and all(got[s, "NRML"]["pnl"] is None for s in bad)


@pytest.mark.parametrize("symbol,want", [
    ("NIFTY26D2226000CE", ("NIFTY", "CE", 26000, "2026-12-22")), ("NIFTY2710526000PE", ("NIFTY", "PE", 26000, "2027-01-05")),
    ("NIFTY26DEC26000CE", ("NIFTY", "CE", 26000, "2026-12-29")), ("NIFTYNXT5026DEC60000CE", ("NIFTYNXT50", "CE", 60000, "2026-12-29")),
    ("ITC26DEC417.5PE", ("ITC", "PE", 417.5, "2026-12-29")), ("M&M27JANFUT", ("M&M", "FUT", None, "2027-01-26")), ("SENSEX26DEC85000CE", ("SENSEX", "CE", 85000, "2026-12-31")),
    ("NIFTY26122926000CE", ("NIFTY", "CE", 926000, "2026-01-22")),  # the mock's: before it was bought, so refused
    ("NIFTY26DECCE", None), ("NIFTY26XYZ26000CE", None), ("NIFTY26D3226000CE", None), ("NIFTY26D22FUT", None), ("NOPE26DEC100CE", None), ("CRUDEOIL26DEC5500CE", None)])
def test_a_trading_symbol(symbol, want):
    names = {"NIFTY": "NFO", "NIFTYNXT50": "NFO", "ITC": "NFO", "M&M": "NFO", "SENSEX": "BFO", "CRUDEOIL": "MCX"}
    c = from_symbol(symbol, names)
    assert (c and (c["name"], c["kind"], c["strike"], c["expiry"])) == want


# ------------------------------------------------------------------ orders
def test_open_orders_are_cancelled(w, x, client):
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    a, b, c = buy(w, o, ot="LIMIT", price=50), buy(w, o, ot="SL", price=150, trig=140), buy(w, n, ot="LIMIT", price=50)
    x.over()
    w.hub.push({"token": o.token, "ltp": 45.0, "ts": 0}), w.flush()  # not a price of it any more
    assert not w.broker._fills
    w.broker.settle()
    got = {r["id"]: r for r in client.get("/api/orders").json()}
    assert all((got[i]["status"], got[i]["message"], got[i]["token"]) == ("CANCELLED", "the contract expired on 29 Dec 2026", 0) for i in (a, b))
    assert got[c]["status"] == "OPEN" and got[c]["token"] == n.token and x.again().orders() == w.broker.orders()


def test_no_new_order_on_one(w, x):
    """The server ran on: it is still in the list."""
    o = w.opt(26000)
    w.price(o, 100)
    w.clock.to(NOW + dt.timedelta(days=2))
    with pytest.raises(ProviderError, match="expired on 29 Dec 2026"):
        w.broker.place_order(o, "BUY", 65, "MARKET", 0, 0, "NRML")
    assert not w.broker.orders()


# ------------------------------------------------------------------ formulas
def test_pnl_in_a_formula(w, x):
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    buy(w, o), buy(w, n)
    w.price(n, 110)
    assert w.ev.test("PNL()") == {"ok": True, "value": 650}
    x.over(und=None)
    w.price(n, 110)
    r = w.ev.test("PNL()")
    assert r["error"] == "#N/A" and f"{o.symbol} expired" in r["message"]
    assert w.ev.test(f'PNL("NFO:{n.symbol}")')["value"] == 650 and w.ev.test(f'POS("NFO:{n.symbol}")')["value"] == 65
    x.known(26150)
    w.broker.settle(), w.price(n, 110)
    assert w.ev.test("PNL()")["value"] == 650 + 50 * 65


def test_pnl_waits_for_a_price(w):
    o = w.opt(26000)
    buy(w, o)
    w.hub.latest.clear(), w.feed._subscribed.clear()
    w.feed._do_subscribe, sub = lambda t: None, w.feed._do_subscribe
    try:
        w.ev._positions_at = 0.0
        assert w.ev.test("PNL()")["error"] == "#LOADING" and o.token in w.feed._subscribed
    finally:
        w.feed._do_subscribe = sub


# ------------------------------------------------------------------ algos
def test_an_algo_s_leg(w, x):
    """What it opened is booked at the settlement price, nothing is sent, and it is done."""
    c, p = w.opt(26000), w.opt(26000, "PE")
    w.price(c, 100), w.price(p, 40)
    i = w.algo([w.leg(c, "SELL"), w.leg(p, "SELL")], [w.rule("ALGOPNL()<=-1000")])
    w.step(3)
    assert w.legs(i) == ["open", "open"] and w.state(i) == "running"
    x.over(und=None)
    w.hub.push({"token": c.token, "ltp": 900.0, "ts": 0})  # another contract's price: no stop loss
    w.restart()
    n = len(w.sent)
    w.step(3)
    v = w.view(i)
    assert w.state(i) == "running" and v["pnl"] is None and [(l["ltp"], l["pnl"]) for l in v["legs"]] == [(None, None)] * 2
    assert "settlement price isn't known" in v["legs"][0]["note"] and w.log(i).count("isn't known yet") == 2 and v["rules"][0]["error"] == "waiting for prices"
    x.known(26130)
    w.broker.settle(), w.step(3)
    v = w.view(i)
    assert w.state(i) == "done" and w.legs(i) == ["closed", "closed"] and [l["exit_price"] for l in v["legs"]] == [130, 0]
    assert v["pnl"] == 65 * (-30 + 40) == sum(p["pnl"] for p in w.broker.positions()) and len(w.sent) == n
    assert f"{c.symbol} -65 expired, settled at 130.00" in w.log(i)
    w.broker._worth.clear()
    assert w.view(i)["pnl"] == 650 and not w.broker._asked  # shown again: nothing is looked up for it


def test_a_held_leg(w, x):
    """Its P&L is the position's, what it had booked before included."""
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    buy(w, o, qty=130), buy(w, o, "SELL", 110), w.price(n, 200)
    i = w.algo([w.leg(o, held=True), w.leg(n)], [w.rule("ALGOPNL()>=1000000")])
    w.step(3)
    assert w.view(i)["legs"][0]["adopted"] and w.view(i)["legs"][0]["qty"] == 130  # 65 left @ 100, and 65 more @ 110
    x.over(und=26120)
    w.price(n, 210)
    w.step()
    assert w.view(i)["pnl"] is None and w.engine.get(i)["rules"][0]["error"] == "waiting for prices"
    w.broker.settle(), w.step(2)
    v, r = w.view(i), rows(w)[o.symbol, "NRML"]
    assert v["legs"][0]["status"] == "closed" and v["legs"][0]["pnl"] == r["pnl"] == r["realised"] == 650 + 130 * (120 - 105)
    assert w.state(i) == "running" and v["pnl"] == pytest.approx(r["pnl"] + 650) and v["legs"][1]["status"] == "open"


def test_exiting_with_an_expired_leg(w, x):
    """The long that hedged it is sold at once; the expired one waits for its price, and no order is tried on it."""
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    w.price(o, 100), w.price(n, 200)
    i = w.algo([w.leg(o, "SELL"), w.leg(n)], [w.NEVER])
    w.step(3)
    w.engine.stop(i)
    x.over(und=None)
    w.price(n, 210)
    n0 = len(w.sent)
    assert w.view(i)["pnl"] is None and w.view(i)["legs"][0]["pnl"] is None  # stopped: said there too
    w.engine.exit_now(i)
    w.step(6)
    assert w.legs(i) == ["open", "closed"] and w.state(i) == "exiting" and [s[:2] for s in w.sent[n0:]] == [("SELL", n.symbol)]
    x.known(26080)
    w.broker.settle(), w.step(2)
    assert w.state(i) == "done" and w.view(i)["pnl"] == 65 * (20 + 10) and len(w.sent) == n0 + 1


def test_expired_before_entry(w, x):
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    buy(w, o), w.price(n, 200)
    i = w.algo([w.leg(n), w.leg(o, held=True)], [w.NEVER], [w.rule("LTP(NIFTY)>99999", "enter")])
    j = w.algo([w.leg(n), w.leg(o)], [w.NEVER], [w.rule("LTP(NIFTY)>99999", "enter")])
    w.step()
    sent = len(w.sent)
    x.over()
    w.step(2)
    for k in (i, j):
        assert w.state(k) == "stopped" and f"{o.symbol} expired before entry" in w.log(k)
    assert w.legs(i) == ["pending", "left"] and w.legs(j) == ["pending", "unsent"] and len(w.sent) == sent
    assert "no open legs" in refused(w.engine.exit_now, j)


def test_a_rule_s_order_on_one(w, x):
    """Its token can be another contract's by now."""
    o, n = w.opt(26000), w.opt(26000, expiry=1)
    w.price(o, 100), w.price(n, 200)
    i = w.algo([w.leg(n)], [w.rule("LTP(TCS)>3500", "orders", actions=[w.order(o, "BUY")]), w.NEVER])
    w.step(3)
    sent = len(w.sent)
    x.over()
    w.feed.instruments.by_token[o.token] = n
    w.price(n, 200), w.price(w.stock("TCS"), 3600), w.step(2)
    assert f"nothing sent: {o.symbol} expired" in w.log(i) and len(w.sent) == sent


def test_an_entry_order_still_open(w, x):
    o = w.opt(26000)
    w.price(o, 100)
    i = w.algo([w.leg(o, order_type="LIMIT", price=50)], [w.NEVER])
    w.step(2)
    assert w.legs(i) == ["entering"]
    x.over()
    w.broker.settle(), w.step(3)
    assert w.legs(i) == ["error"] and w.state(i) == "stopped" and "the contract expired on 29 Dec 2026" in w.log(i) and not w.broker._fills


def test_an_alert_s_leg(w, x):
    o = w.opt(26000)
    w.price(o, 100)
    i = w.alert([w.rule("ALGOPNL()>=3000", "alert")], [w.leg(o)])
    w.step()
    x.over(und=None)
    w.step(2), w.broker.settle(), w.step()
    assert w.view(i)["pnl"] is None and w.state(i) == "running"
    x.known(26150)
    w.broker.settle(), w.step(2)
    assert w.view(i)["legs"][0]["exit_price"] == 150 and w.view(i)["pnl"] == 3250 and "is TRUE" in w.log(i) and not w.sent


def test_an_algo_saved_before_legs_had_their_expiry(w, x):
    o = w.opt(26000)
    w.price(o, 100)
    i = w.algo([w.leg(o)], [w.NEVER])
    w.step(3)
    for k in ("name", "strike", "expiry"):
        w.engine.get(i)["legs"][0].pop(k)
    bare(w)
    x.over()
    w.broker.settle(), w.step(2)
    assert w.view(i)["pnl"] is None and w.state(i) == "running"  # not known: the mock has no file
    w.engine.get(i)["legs"][0].pop("expiry", None)
    w.broker._fills[0].update(paper.details(o))
    w.broker.settle(), w.step(2)
    assert w.state(i) == "done" and w.view(i)["pnl"] == 0


def test_a_real_broker_s_algos_are_left_alone(w, x):
    class Real:
        expired = None

        def __getattr__(self, k):
            return getattr(w.broker, k)
    assert w.engine._expired({"symbol": "X", "exchange": "NFO", "expiry": "2020-01-01"}) == {"price": None}
    w.engine._get_broker, was = lambda: Real(), w.engine._get_broker
    try:
        assert w.engine._expired({"symbol": "X", "exchange": "NFO", "expiry": "2020-01-01"}) is None
    finally:
        w.engine._get_broker = was
