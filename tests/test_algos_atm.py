"""Legs whose contract is worked out at entry: ATM and by LTP."""
import datetime as dt

import pytest
from conftest import IST, refused

from backend.algos import clean_atm, live_expiries


@pytest.fixture
def m(w):
    """A CE ladder of 200 at 26000 and 10 less per strike up; PE the other way round."""
    ch = w.store.chain("NIFTY", w.store.expiries("NIFTY")[0])

    class M:
        ce, pe = {k: v["CE"] for k, v in ch.items()}, {k: v["PE"] for k, v in ch.items()}
        go, wait = w.rule("LTP(NIFTY)>1", "enter"), w.rule("LTP(NIFTY)>27000", "enter")

        @staticmethod
        def ladder(shift=0.0):
            for k in ch:
                for i, sign in ((M.ce[k], -1), (M.pe[k], 1)):
                    p = max(0.05, round(200 + shift + sign * (k - 26000) / 5, 2))
                    w.over[i.token] = {"ltp": p, "volume": 100}
            w.quote(w.nifty(), *M.ce.values(), *M.pe.values())
            w.flush()

        @staticmethod
        def now(op, price, kind="CE"):
            return w.engine.atm_contract(clean_atm(w.store, w.by_ltp(op, price, kind)["atm"]))[0]
    w.price(w.nifty(), 26000)
    M.ladder()
    return M


def sent(w):
    return [x[1] for x in w.sent]


def test_which_option_a_price_picks(w, m):
    for op, price, k in ((">=", 200, 26000), (">", 200, 25950), ("<=", 200, 26000), ("<", 200, 26050), (">=", 201, 25950), ("<=", 201, 26000), (">=", 0.05, None), ("<=", 0.05, 27000)):
        if k:
            assert m.now(op, price) is m.ce[k], (op, price)
    assert m.now(">", 200, "PE") is m.pe[26050] and m.now("<", 200, "PE") is m.pe[25950]
    assert "no option is at that price" in refused(w.make, [w.by_ltp(">", 1e6)])


def test_an_ltp_leg_is_picked_when_the_order_goes(w, m):
    i = w.make([w.by_ltp(">=", 200)])
    w.engine.start(i)
    assert w.engine.get(i)["legs"][0]["symbol"] == m.ce[26000].symbol
    m.ladder(shift=20)
    w.step(3)
    assert sent(w) == [m.ce[26100].symbol] and w.sent[0][3:5] == ("LIMIT", 200) and w.state(i) == "done"


def test_it_follows_while_waiting_and_stays_after_entry(w, m):
    i = w.algo([w.by_ltp(">", 200, "PE", "SELL"), w.by_ltp("<", 50, "PE")], [w.NEVER], [m.wait])
    w.step(2)
    assert w.engine.get(i)["legs"][0]["symbol"] == m.pe[26050].symbol
    m.ladder(shift=-30), w.step(2)
    assert w.engine.get(i)["legs"][0]["symbol"] == m.pe[26200].symbol and not w.sent
    m.ladder(shift=30), w.price(w.nifty(), 27100), w.step(3)
    assert w.sides() == [("BUY", m.pe[25050].symbol), ("SELL", m.pe[25900].symbol)] and w.state(i) == "running"
    m.ladder(shift=80), w.step(2)
    assert [l["symbol"] for l in w.engine.get(i)["legs"]] == [m.pe[25900].symbol, m.pe[25050].symbol]
    w.engine.exit_now(i), w.step(5)
    assert not w.held() and w.state(i) == "done"
    w.price(w.nifty(), 26000), w.engine.start(i)  # a new run picks again
    assert w.engine.get(i)["legs"][0]["symbol"] == m.pe[25650].symbol


def test_old_trades_and_untraded_options_are_passed_over(w, m):
    w.over[m.ce[25000].token] = {"ltp": 201, "bid": 399.5, "ask": 400.5, "volume": 5}
    w.over[m.ce[25100].token] = {"ltp": 200.5, "bid": None, "ask": None, "volume": 0}
    w.quote(*m.ce.values())
    w.algo([w.by_ltp(">", 200)])
    w.step(3)
    assert sent(w) == [m.ce[25950].symbol]


def test_none_at_that_price_at_entry(w, m):
    i = w.algo([w.by_ltp(">=", 200), w.leg(m.pe[25000])], [w.NEVER], [m.wait])
    m.ladder(shift=-5000), w.price(w.nifty(), 27100), w.step(3)
    assert not w.sent and w.state(i) == "stopped" and "no option is at that price" in w.log(i)


def test_prices_that_cannot_be_read_at_entry(w, m, monkeypatch):
    i = w.make([w.by_ltp(">=", 200)])
    w.engine.start(i)
    monkeypatch.setattr(w.feed, "quotes", lambda t: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(w.feed, "feed_down_since", 1.0)
    w.clock.go(60)
    w.engine.step(), w.settle()
    assert not w.sent and w.state(i) == "stopped" and "couldn't be read" in w.log(i)


def test_two_legs_that_come_out_the_same(w, m):
    i = w.algo([w.by_ltp(">=", 200), w.by_ltp("<=", 200)])
    w.step(2)
    assert not w.sent and "came out as two legs" in w.log(i) and w.state(i) == "stopped"


def test_an_atm_leg(w, m):
    i = w.algo([w.atm(steps=1), w.atm("PE", -1, "SELL", "MARKET")], [w.NEVER], [m.wait])
    w.price(w.nifty(), 26110), w.step(2)
    assert [l["atm_strike"] for l in w.engine.get(i)["legs"]] == [26100, 26100] and w.engine.get(i)["legs"][0]["symbol"] == m.ce[26150].symbol
    w.price(w.nifty(), 27010), w.step(3)
    assert w.sides() == [("BUY", m.ce[27050].symbol), ("SELL", m.pe[26950].symbol)] and [x[3] for x in w.sent] == ["LIMIT", "MARKET"]
    w.price(w.nifty(), 26000), w.step(2)
    assert w.engine.get(i)["legs"][0]["symbol"] == m.ce[27050].symbol


def test_leg_n_and_rule_orders_follow_the_contract(w, m):
    r = w.rule("LTP(LEG(1))>=300", "orders", actions=[{"leg": 0, "side": "CLOSE"}], stop=True)
    i = w.algo([w.atm()], [r], [m.wait])
    w.price(w.nifty(), 26210), w.step(2)
    assert w.engine.get(i)["rules"][0]["actions"][0]["symbol"] == m.ce[26200].symbol
    w.price(w.nifty(), 27010), w.step(3)
    got = m.ce[27000]
    assert w.held() == {got.symbol: 65}
    w.price(got, 301), w.step(4)
    assert not w.held() and w.state(i) == "stopped"


def test_a_leg_removed_under_a_rule(w, m):
    i = w.make([w.atm(), w.leg(m.pe[26000])], [w.rule("1=1", "orders", actions=[{"leg": 0, "side": "CLOSE"}])])
    assert "was removed" in refused(w.engine.update, i, {"legs": [w.leg(m.pe[26000])]})


def test_a_crossing_of_one_contract_to_another_is_not_one(w, m):
    i = w.algo([w.atm()], [w.NEVER], [w.rule("CROSSUP(LTP(LEG(1)),250)", "enter")])
    w.step(2)
    w.over[m.ce[26200].token]["ltp"] = 260  # the new ATM is above 250 already
    w.price(w.nifty(), 26210), w.step(3)
    assert w.state(i) == "waiting"


def test_a_limit_is_on_the_tick_and_never_worse(w, m):
    from backend.algos.atm import _to_tick
    assert _to_tick(100.07, 0.05, "BUY") == 100.05 and _to_tick(100.07, 0.05, "SELL") == 100.1 and _to_tick(100.05, 0.05, "SELL") == _to_tick(100.05, 0.05, "BUY") == 100.05


def test_the_expiry_day(w):
    first, second = w.store.expiries("NIFTY")[:2]
    assert live_expiries(w.store, "NIFTY")[0] == first
    w.clock.to(dt.datetime(2026, 12, 29, 15, 29, tzinfo=IST))
    assert live_expiries(w.store, "NIFTY")[0] == first
    w.clock.to(dt.datetime(2026, 12, 29, 15, 30, tzinfo=IST))
    assert live_expiries(w.store, "NIFTY")[0] == second  # the nearest is now next week's
    w.quote(w.nifty())
    assert w.engine.atm_contract(clean_atm(w.store, {"name": "NIFTY", "kind": "CE"}))[0].expiry == second
    assert "is over" in refused(w.make, [w.atm(expiry="2026-12-29")])


def test_a_commoditys_atm_is_by_its_future(w):
    f = w.fut("CRUDEOIL")
    w.quote(f), w.price(f, 5510)
    inst, strike = w.engine.atm_contract(clean_atm(w.store, {"name": "CRUDEOIL", "kind": "PE", "steps": -1}))
    assert strike == 5500 and inst.strike == 5450 and inst.exchange == "MCX"


def test_an_alert_with_an_ltp_leg(w, m):
    i = w.alert([w.rule("LTP(LEG(1))>=200", "alert")], [w.by_ltp(">=", 200)])
    w.step(2)
    assert w.state(i) == "done" and not w.sent
