"""Algos end to end on the paper broker: entry, exit, rules, Stop and Square off."""
import pytest
from conftest import refused

from backend import baskets, config


@pytest.fixture
def c(w):
    """An iron condor's contracts: s1 / s2 sold, h1 / h2 their hedges."""
    class C:
        s1, s2, h1, h2, other = w.opt(26050), w.opt(25950, "PE"), w.opt(26150), w.opt(25850, "PE"), w.opt(26100)
        legs = [w.leg(s1, "SELL"), w.leg(s2, "SELL"), w.leg(h1), w.leg(h2)]
    w.quote(w.nifty(), C.s1, C.s2, C.h1, C.h2, C.other)
    w.price(w.nifty(), 26000)
    return C


LOT = 65


# ------------------------------------------------------------------ in and out
def test_a_condor_in_and_out(w, c):
    i = w.algo(c.legs, [w.NEVER])
    w.step(3)
    assert w.sides() == [("BUY", c.h1.symbol), ("BUY", c.h2.symbol), ("SELL", c.s1.symbol), ("SELL", c.s2.symbol)]
    assert w.state(i) == "running" and w.legs(i) == ["open"] * 4
    w.sent.clear()
    w.engine.exit_now(i)
    w.step(4)
    assert w.state(i) == "done" and not w.held() and [s for s, _ in w.sides()] == ["BUY", "BUY", "SELL", "SELL"]
    assert {x[3] for x in w.sent} == {"MARKET"}


def test_no_exit_rules_done_once_filled(w, c):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05)])
    w.step(5)
    assert w.state(i) == "entering"
    w.fill(w.engine.get(i)["legs"][0]["entry_order"][0])
    w.step(2)
    assert w.state(i) == "done" and w.legs(i) == ["left"] and w.held() == {c.h1.symbol: LOT}
    w.engine.exit_now(i)  # what it left open can still be squared off
    w.step(3)
    assert w.held() == {} and w.state(i) == "done"


@pytest.mark.parametrize("how", ["refuse", "reject"])
def test_the_last_leg_fails(w, c, how):
    w.on(c.s2, "SELL", how)
    i = w.algo(c.legs, [w.NEVER])
    w.step(2)
    assert not w.held() and not w.open_orders() and w.state(i) == "stopped" and w.sides().count(("SELL", c.s2.symbol)) == 3
    assert "taken back" in w.log(i) and w.legs(i) == ["error"] * 4
    w.script.clear()
    w.engine.start(i)  # a fresh start sends them all
    w.step(3)
    assert w.state(i) == "running" and len(w.held()) == 4


def test_the_last_leg_goes_at_the_third_try(w, c):
    w.on(c.s2, "SELL", "reject", "refuse", None)
    i = w.algo(c.legs, [w.NEVER])
    w.step(3)
    assert w.state(i) == "running" and len(w.held()) == 4


def test_a_hedge_that_does_not_fill(w, c):
    w.on(c.h2, "BUY", "rest")
    i = w.algo(c.legs, [w.NEVER])
    w.step(2)
    assert not w.held() and not w.open_orders() and w.state(i) == "stopped" and ("SELL", c.s1.symbol) not in w.sides()


def test_a_short_that_cannot_be_bought_back(w, c):
    w.on(c.s2, "SELL", "refuse"), w.on(c.s1, "BUY", "refuse")
    i = w.algo(c.legs, [w.NEVER])
    w.step(2)
    assert w.held() == {c.s1.symbol: -LOT, c.h1.symbol: LOT, c.h2.symbol: LOT} and w.legs(i) == ["open", "error", "open", "open"] and w.state(i) == "stopped"
    w.script.clear()
    w.engine.exit_now(i)
    w.step(4)
    assert not w.held() and w.state(i) == "done"


def test_an_order_of_unknown_fate(w, c):
    w.on(c.s2, "SELL", "lost")
    i = w.algo(c.legs, [w.NEVER])
    w.step(2)
    assert w.sides().count(("SELL", c.s2.symbol)) == 1 and w.held() == {c.h1.symbol: LOT, c.h2.symbol: LOT} and w.state(i) == "stopped"
    assert "unknown" in w.engine.get(i)["legs"][1]["note"]


def test_a_reversed_entry_is_in_the_pnl(w, c):
    w.price(c.h1, 50)
    w.on(c.s1, "SELL", "refuse")
    real = w.engine._batch

    def drop(orders, **k):
        w.price(c.h1, 50)
        return real(orders, **k)
    w.engine._batch = drop
    w.script[(c.h1.token, "SELL")] = [None]
    i = w.algo([w.leg(c.s1, "SELL"), w.leg(c.h1)], [w.NEVER])
    place = w.broker.place_order

    def cheaper(inst, side, *a, **k):
        if (inst.token, side) == (c.h1.token, "SELL"):
            w.price(c.h1, 48)
        return place(inst, side, *a, **k)
    w.broker.place_order = cheaper
    try:
        w.step(2)
    finally:
        w.engine._batch = real
    bought = next(o for o in w.broker.orders() if o["side"] == "BUY")["avg_price"]
    sold = next(o for o in w.broker.orders() if o["side"] == "SELL")["avg_price"]
    assert w.state(i) == "stopped" and w.view(i)["pnl"] == pytest.approx((sold - bought) * LOT) and sold < bought


# ------------------------------------------------------------------ exits that go wrong
def test_a_short_that_cannot_be_closed_keeps_its_hedges(w, c):
    i = w.algo(c.legs, [w.NEVER])
    w.step(3)
    w.on(c.s1, "BUY", "refuse"), w.sent.clear()
    w.engine.exit_now(i)
    w.step(8)
    assert w.held() == {c.s1.symbol: -LOT, c.h1.symbol: LOT, c.h2.symbol: LOT} and w.state(i) == "stopped" and w.sides().count(("BUY", c.s1.symbol)) == 3
    assert "EXIT FAILED for 1 leg(s) after 3 tries" in w.log(i) and "kept as the hedge" in w.log(i)
    w.script.clear()
    w.engine.exit_now(i)
    w.step(4)
    assert not w.held() and w.state(i) == "done"


def test_an_exit_that_rests_is_sent_again(w, c):
    i = w.algo(c.legs, [w.NEVER])
    w.step(3)
    w.on(c.s1, "BUY", "rest", None)
    w.engine.exit_now(i)
    w.step(2)
    assert len(w.open_orders()) == 1 and w.held()[c.h1.symbol] == LOT
    w.step(8)
    assert not w.held() and not w.open_orders() and w.state(i) == "done"


def test_only_the_rest_of_a_partly_filled_exit_is_sent_again(w, c):
    i = w.algo([w.leg(c.s1, "SELL", lots=3)], [w.NEVER])
    w.step(3)
    w.on(c.s1, "BUY", "part:65", None)
    w.engine.exit_now(i)
    w.step(9)
    assert not w.held() and w.sent[-1][2] == 130 and w.state(i) == "done"


def test_a_leg_closed_by_hand_is_not_reversed(w, c):
    i = w.algo([w.leg(c.h1), w.leg(c.h2, lots=2)], [w.NEVER])
    w.step(3)
    w.hold(c.h1, -LOT), w.hold(c.h2, -LOT)
    w.sent.clear()
    w.engine.exit_now(i)
    w.step(4)
    assert w.sent == [("SELL", c.h2.symbol, LOT, "MARKET", 0.0, "NRML")] and not w.held() and w.state(i) == "done" and "already flat" in w.log(i)


def test_no_exit_while_positions_cannot_be_read(w, c, monkeypatch):
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    real = w.broker.positions
    monkeypatch.setattr(w.broker, "positions", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    w.engine.exit_now(i), w.sent.clear()
    w.step(6)
    assert not w.sent and w.state(i) == "exiting" and "Could not read positions" in w.log(i)
    monkeypatch.setattr(w.broker, "positions", real)
    w.step(3)
    assert not w.held() and w.state(i) == "done"


def test_two_algos_on_one_contract_exit_only_their_own(w, c):
    a, b = w.algo([w.leg(c.h1)], [w.NEVER]), w.algo([w.leg(c.h1, lots=2)], [w.NEVER])
    w.step(3)
    assert w.held() == {c.h1.symbol: 3 * LOT}
    w.engine.exit_now(a)
    w.step(4)
    assert w.held() == {c.h1.symbol: 2 * LOT} and w.state(a) == "done" and w.state(b) == "running"
    w.engine.exit_now(b)
    w.step(4)
    assert not w.held()


def test_two_algos_on_one_contract_both_exiting(w, c):
    a, b = w.algo([w.leg(c.h1)], [w.NEVER]), w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    w.hold(c.h1, -LOT)  # one of the two closed by hand
    w.on(c.h1, "SELL", "rest", None)
    w.engine.exit_now(a), w.engine.exit_now(b)
    w.step(12)
    assert not w.held() and w.state(a) == w.state(b) == "done"


def test_an_exit_goes_in_the_product_it_was_bought_in(w, c):
    s = w.stock("TCS")
    w.quote(s), w.hold(s, 1, "MIS")
    i = w.algo([w.leg(s, lots=1), w.leg(c.h1)], [w.NEVER], product="NRML")
    w.step(3)
    w.engine.exit_now(i)
    w.step(4)
    assert [x[5] for x in w.sent if x[1] == "TCS"] == ["CNC", "CNC"] and w.held() == {"TCS": 1}


def test_above_the_freeze_quantity(w, c):
    i = w.algo([w.leg(c.h1, lots=30), w.leg(c.s1, "SELL", lots=30)], [w.NEVER])
    w.step(3)
    assert w.held() == {c.h1.symbol: 1950, c.s1.symbol: -1950} and len(w.engine.get(i)["legs"][0]["entry_order"]) == 2 and w.view(i)["legs"][0]["max_qty"] == 1755
    w.on(c.s1, "BUY", None, "refuse", None)  # the exit's second slice
    w.engine.exit_now(i)
    w.step(8)
    assert not w.held() and w.state(i) == "done"


# ------------------------------------------------------------------ rules
def test_entry_and_exit_rules(w, c):
    n = w.nifty()
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100")], [w.rule("LTP(NIFTY)<25900", "enter")])
    w.step(3)
    assert w.state(i) == "waiting" and not w.sent
    w.price(n, 25890), w.step(3)
    assert w.state(i) == "running" and w.held() == {c.h1.symbol: LOT}
    w.price(n, 26110), w.step(4)
    assert w.state(i) == "done" and not w.held() and "Exit rule 1 is TRUE" in w.engine.get(i)["exit_reason"]


def test_target_stop_and_trail_on_the_algos_pnl(w, c):
    for rule, moves, end in (("ALGOPNL()>=650", [105, 109, 110], 650), ("ALGOPNL()<=-650", [95, 91, 90], -650),
                             ("AND(ALGOPEAK()>=650,ALGOPNL()<=ALGOPEAK()-325)", [104, 115, 111, 109], 585)):
        w.broker.reset()
        w.price(c.h1, 100)
        i = w.algo([w.leg(c.h1)], [w.rule(rule)])
        w.step(3)
        buy = w.engine.get(i)["legs"][0]["entry_price"]
        for p in moves[:-1]:
            w.price(c.h1, buy + p - 100), w.step(2)
            assert w.state(i) == "running", (rule, p)
        w.price(c.h1, buy + moves[-1] - 100), w.step(4)
        v = w.view(i)
        assert v["state"] == "done" and v["pnl"] == pytest.approx(end, abs=10), rule
        assert v["low"] <= v["pnl"] <= v["peak"] or rule.startswith("ALGOPNL()>=")


@pytest.mark.parametrize("join,after_one,after_both", [("or", "running", "running"), ("and", "waiting", "running")])
def test_rules_joined_by_and_or(w, c, join, after_one, after_both):
    i = w.algo([w.leg(c.h1)], [w.NEVER], [w.rule("LTP(NIFTY)>26050", "enter"), w.rule(f"LTP(TCS)>5000", "enter")], entry_join=join)
    w.step(3)
    w.price(w.nifty(), 26060), w.step(3)
    assert w.state(i) == after_one
    w.price(w.stock("TCS"), 5001), w.step(3)
    assert w.state(i) == after_both


def test_an_error_in_one_rule_holds_those_joined_by_and(w, c):
    for join, state in (("and", "running"), ("or", "done")):
        w.price(w.nifty(), 26000)
        i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100"), w.NEVER], exit_join=join)
        w.engine.get(i)["rules"][1]["when"] = "1/(LTP(NIFTY)-26150)>0"
        w.step(3), w.price(w.nifty(), 26150), w.step(4)
        assert w.state(i) == state
        w.price(w.nifty(), 26160), w.step(4)
        assert w.state(i) == "done"


def test_a_formula_mistake_is_refused_at_start(w, c):
    for bad in ("LTP(NIFTY)", "NOPE(1)>1", "LTP(NOSUCH)>1", "1+", '"abc"', "1/0>1"):
        i = w.make([w.leg(c.h1)], [w.rule(bad)])
        assert "exit rule 1" in refused(w.engine.start, i)
        assert w.state(i) == "draft" and not w.sent


def test_an_exit_rule_already_true_is_refused(w, c):
    i = w.make([w.leg(c.h1)], [w.rule("LTP(NIFTY)>1")])
    assert "already TRUE" in refused(w.engine.start, i) and w.state(i) == "draft"
    i = w.make([w.leg(c.h1)], [w.rule("LTP(NIFTY)>1")], [w.rule("LTP(NIFTY)>27000", "enter")])
    w.engine.start(i)  # with entry rules, only what holds after entry matters


def test_an_exit_rule_beats_the_target_before_the_entry_fills(w, c):
    i = w.algo([w.leg(c.h1), w.leg(c.other, order_type="LIMIT", price=0.05)], [w.rule("LTP(NIFTY)>26100")])
    w.step(3)
    assert w.state(i) == "entering" and w.held() == {c.h1.symbol: LOT}
    w.price(w.nifty(), 26200), w.step(4)
    assert w.state(i) == "done" and not w.held() and not w.open_orders()


def test_an_order_rule_fires_n_times_and_rearms(w, c):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", times=2, actions=[w.order(c.other, "BUY")]), w.NEVER])
    w.step(3)
    for px, n in ((26150, 1), (26160, 1), (26050, 1), (26150, 2), (26050, 2), (26150, 2)):
        w.price(w.nifty(), px), w.step(2)
        assert w.sides().count(("BUY", c.other.symbol)) == n, (px, n)
    assert w.state(i) == "running" and w.held()[c.other.symbol] == 2 * LOT


def test_a_rules_orders_go_hedge_first_and_a_failure_is_taken_back(w, c):
    r = w.rule("1=1", "orders", actions=[w.order(c.s2, "SELL"), w.order(c.h2, "BUY")])
    i = w.algo([w.leg(c.other)], [r, w.NEVER])
    w.step(4)
    assert [s for s, _ in w.sides()] == ["BUY", "BUY", "SELL"] and [o["status"] for o in w.view(i)["orders"]] == ["filled"] * 2
    w.engine.stop(i), w.broker.reset(), w.on(c.s2, "SELL", "refuse")
    i = w.algo([w.leg(c.other)], [r, w.NEVER])
    w.step(4)
    assert w.held() == {c.other.symbol: LOT} and [o["status"] for o in w.view(i)["orders"]] == ["reversed"] and w.state(i) == "running"


def test_a_rules_order_on_a_leg_changes_the_leg(w, c):
    w.price(c.h1, 100)
    i = w.algo([w.leg(c.h1, lots=2)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.h1, "SELL")]), w.NEVER])
    w.step(3)
    w.price(c.h1, 110), w.price(w.nifty(), 26150), w.step(3)
    v = w.view(i)
    assert v["legs"][0]["qty"] == LOT and v["legs"][0]["status"] == "open" and v["pnl"] == pytest.approx(2 * 10 * LOT, abs=15)
    w.engine.exit_now(i), w.step(4)
    assert not w.held()


def test_a_rule_that_closes_and_stops(w, c):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[{"token": c.h1.token, "side": "CLOSE"}], stop=True)])
    w.step(3), w.price(w.nifty(), 26150), w.step(3)
    assert not w.held() and w.state(i) == "stopped" and "stops the algo" in w.log(i)


def test_closing_what_is_not_held(w, c):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[{"token": c.other.token, "side": "CLOSE"}]), w.NEVER])
    w.step(3), w.price(w.nifty(), 26150), w.step(3)
    assert "no open NRML position" in w.log(i) and w.state(i) == "running" and len(w.sent) == 1
    w.price(w.nifty(), 26050), w.hold(c.other, -130, "MIS")
    w.engine.stop(i), w.engine.exit_now(i), w.step(4)
    i = w.algo([w.leg(c.h1)], [w.rule("1=1", "orders", actions=[{"token": c.other.token, "side": "CLOSE"}]), w.NEVER])
    w.step(4)
    assert ("BUY", c.other.symbol, 130, "MARKET", 0.0, "MIS") in w.sent and c.other.symbol not in w.held()


def test_orders_only_no_legs(w, c):
    i = w.algo([], [], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.h1, "BUY"), w.order(c.s1, "SELL")])])
    w.step(2), w.price(w.nifty(), 26150), w.step(4)
    assert w.state(i) == "done" and w.held() == {c.h1.symbol: LOT, c.s1.symbol: -LOT}


def test_a_rule_with_a_basket(w, c):
    item = lambda inst, side: {"key": inst.key, "side": side, "qty": LOT, "order_type": "MARKET", "price": 0, "trigger_price": 0, "product": "MIS"}
    b = baskets.create("hedge", [item(c.s2, "SELL"), item(c.h2, "BUY")])
    r = w.rule("LTP(NIFTY)>26100", "basket", basket=b["id"])
    i = w.algo([w.leg(c.h1)], [r, w.NEVER])
    w.step(3), w.price(w.nifty(), 26150), w.step(3)
    assert [x[5] for x in w.sent[1:]] == ["MIS", "MIS"] and [s for s, _ in w.sides()[1:]] == ["BUY", "SELL"]
    w.price(w.nifty(), 26000)
    for change, why in ((lambda: baskets.update(b["id"], None, [{**item(c.s2, "SELL"), "key": "NIFTY|CE|2026-01-01|1"}, item(c.h2, "BUY")]), "not listed any more"), (lambda: baskets.delete(b["id"]), "deleted")):
        i = w.algo([w.leg(c.h1)], [r, w.NEVER])
        w.step(3)
        n = len(w.sent)
        change()
        w.price(w.nifty(), 26150), w.step(3)
        assert why in w.log(i) and len(w.sent) == n and w.state(i) == "running"
        w.price(w.nifty(), 26000)
    j = w.make([w.leg(c.h1)], [w.NEVER])
    assert "pick the basket" in refused(w.engine.update, j, {"rules": [r]})
    w.engine.stop(i)
    assert "was deleted" in refused(w.engine.start, i)


def test_baskets_that_cannot_be_read_send_nothing(w, c, monkeypatch):
    b = baskets.create("b", [baskets.clean_item({**w.order(c.h2, "BUY"), "product": "NRML"}, c.h2)])
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "basket", basket=b["id"]), w.NEVER])
    w.step(3)
    monkeypatch.setattr(baskets, "get", lambda i: (_ for _ in ()).throw(PermissionError("in use")))
    w.price(w.nifty(), 26150), w.step(3)
    assert "could not read the baskets" in w.log(i) and len(w.sent) == 1 and w.state(i) == "running"


def test_a_rule_waits_for_prices(w, c):
    s = w.stock("TCS")
    real, w.feed._do_subscribe = w.feed._do_subscribe, lambda t: None
    quotes, w.feed.quotes = w.feed.quotes, lambda t: {}
    try:
        i = w.algo([w.leg(c.h1)], [w.NEVER], [w.rule("LTP(TCS)>1", "enter")])
        w.feed._subscribed.discard(s.token)
        w.engine.step(), w.settle()
        assert w.state(i) == "waiting" and w.engine.get(i)["entry_rules"][0]["error"] == "waiting for prices"
    finally:
        w.feed._do_subscribe = real
        del w.feed.quotes
    w.quote(s), w.step(3)
    assert w.state(i) == "running"


# ------------------------------------------------------------------ held legs
def test_a_held_leg_is_adopted_and_its_order_sent_as_typed(w, c):
    w.hold(c.h1, 2 * LOT, price=100), w.price(c.h1, 110)
    i = w.algo([w.leg(c.h1, held=True)], [w.NEVER])
    v = w.view(i)
    assert v["legs"][0]["qty"] == 2 * LOT and v["pnl"] == pytest.approx(1300) and "held position(s) adopted" in w.log(i)
    w.step(3)
    assert w.held() == {c.h1.symbol: 3 * LOT} and w.view(i)["legs"][0]["qty"] == 3 * LOT and w.state(i) == "running"
    w.engine.exit_now(i), w.step(4)
    assert not w.held() and w.view(i)["pnl"] == pytest.approx(w.broker.positions()[0]["pnl"], abs=0.01)


def test_a_held_leg_in_another_product(w, c):
    w.hold(c.h1, LOT, "MIS")
    i = w.algo([w.leg(c.h1, "SELL", held=True)], [w.NEVER])
    w.step(3)
    assert w.sent == [("SELL", c.h1.symbol, LOT, "MARKET", 0.0, "MIS")] and not w.held()


def test_a_held_leg_not_held(w, c):
    i = w.algo([w.leg(c.h1, held=True)], [w.NEVER])
    w.step(3)
    assert "ordered at entry like a new trade" in w.engine.get(i)["legs"][0]["note"] and w.held() == {c.h1.symbol: LOT} and w.state(i) == "running"


def test_held_legs_need_positions(w, c, monkeypatch):
    i = w.make([w.leg(c.h1, held=True)], [w.NEVER])
    monkeypatch.setattr(w.broker, "positions", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert "could not read your positions" in refused(w.engine.start, i) and w.state(i) == "draft"


# ------------------------------------------------------------------ Stop and Square off
def test_stop_leaves_the_legs_and_start_resumes(w, c):
    i = w.algo(c.legs, [w.rule("LTP(NIFTY)>26100")])
    w.step(3)
    w.engine.stop(i), w.price(w.nifty(), 26200), w.step(3)
    assert len(w.held()) == 4 and w.state(i) == "stopped" and "not running" in refused(w.engine.stop, i)
    assert "already TRUE" in refused(w.engine.start, i) and w.state(i) == "stopped" and w.legs(i) == ["open"] * 4
    w.price(w.nifty(), 26000), w.sent.clear()
    w.engine.start(i)
    assert w.state(i) == "running" and not w.sent
    w.price(w.nifty(), 26200), w.step(4)
    assert not w.held() and w.state(i) == "done"


def test_stop_while_waiting_then_start_afresh(w, c):
    i = w.algo([w.leg(c.h1)], [w.NEVER], [w.rule("LTP(NIFTY)>26100", "enter")])
    w.step(2), w.engine.stop(i)
    w.engine.start(i)
    assert w.state(i) == "waiting"


def test_stop_cancels_an_entry_that_rests(w, c):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05), w.leg(c.h2)], [w.NEVER])
    w.step(3)
    assert w.state(i) == "entering" and len(w.open_orders()) == 1
    w.engine.stop(i)
    assert not w.open_orders() and w.legs(i) == ["error", "open"] and w.state(i) == "stopped"


def test_stop_when_the_entry_filled_first(w, c):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(3)
    w.fill(w.engine.get(i)["legs"][0]["entry_order"][0])
    w.engine.stop(i)
    assert w.legs(i) == ["open"] and "Could not cancel" in w.log(i) or w.legs(i) == ["open"]


def test_stop_while_the_hedge_waits(w, c, during):
    w.on(c.h2, "BUY", "rest")
    i = w.algo(c.legs, [w.NEVER])
    refusals = []

    def do():
        for f in (lambda: w.engine.update(i, {"name": "x"}), lambda: w.engine.delete(i), lambda: w.engine.start(i)):
            refusals.append(refused(f))
        assert w.engine.get(i)["_busy"] and w.view(i)["sending"] == "Entry"
        return w.engine.stop(i)
    done = during(lambda: w.open_orders(), do)
    w.step(1)
    assert done and all("going out right now" in r for r in refusals)
    assert not w.open_orders() and w.held() == {c.h1.symbol: LOT} and w.state(i) == "stopped" and w.legs(i) == ["unsent", "unsent", "open", "error"]


def test_square_off_while_the_hedge_waits(w, c, during):
    w.on(c.h2, "BUY", "rest")
    i = w.algo(c.legs, [w.NEVER])
    assert during(lambda: w.open_orders(), lambda: w.engine.exit_now(i)) == []
    w.step(5)
    assert not w.open_orders() and not w.held() and w.state(i) == "done"


def test_an_exit_rule_ends_a_waiting_entry(w, c, during):
    w.on(c.h2, "BUY", "rest")
    i = w.algo(c.legs, [w.rule("LTP(NIFTY)>26100")])
    during(lambda: w.open_orders(), lambda: w.price(w.nifty(), 26200))
    w.step(5)
    assert not w.open_orders() and not w.held() and w.state(i) == "done" and "Exit rule 1" in w.engine.get(i)["exit_reason"]


def test_a_stop_loss_is_not_held_up_by_a_rules_waiting_hedge(w, c, during):
    i = w.algo([w.leg(c.other)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.s2, "SELL"), w.order(c.h2, "BUY")]), w.rule("LTP(NIFTY)>26300")])
    w.step(3)
    w.on(c.h2, "BUY", "rest"), w.price(w.nifty(), 26150)
    during(lambda: w.open_orders(), lambda: w.price(w.nifty(), 26400))
    w.step(6)
    assert not w.held() and not w.open_orders() and w.state(i) == "done" and ("SELL", c.s2.symbol) not in w.sides()


def test_stop_just_as_the_last_order_goes_in(w, c):
    i = w.make(c.legs, [w.NEVER])
    real = w.engine._batch

    def late(orders, **k):
        r = real(orders, **k)
        w.engine.stop(i)
        return r
    w.engine.start(i)
    w.engine._batch = late
    try:
        w.step(1)
    finally:
        w.engine._batch = real
    assert w.state(i) == "stopped" and w.legs(i) == ["open"] * 4 and len(w.held()) == 4
    w.step(2)
    assert w.state(i) == "stopped"
    w.engine.exit_now(i), w.step(4)
    assert not w.held()


def test_other_algos_go_on_while_one_waits(w, c, during):
    j = w.algo([w.leg(c.other)], [w.rule("LTP(NIFTY)>26100")])
    w.step(3)
    w.on(c.h2, "BUY", "rest")
    i = w.algo(c.legs, [w.NEVER])
    seen = []

    def do():
        w.price(w.nifty(), 26200)
        for _ in range(6):
            w.clock.go(2)
            w.engine.step()
            from conftest import real_wait
            real_wait(lambda: j not in w.engine._steps)
        seen.append((w.state(j), w.engine.get(i).get("_busy")))
    during(lambda: w.open_orders(), do)
    w.step(1)
    assert seen == [("done", True)]


def test_square_off_can_set_the_rules_true(w, c):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>27000", "orders", actions=[{"token": c.h1.token, "side": "CLOSE"}]), w.rule("LTP(NIFTY)>27000")], [w.rule("LTP(NIFTY)>27000", "enter")])
    w.step(2)
    assert w.engine.force_options(w.engine.get(i)) == ["entry", "exit"] and "choose which" in refused(w.engine.exit_now, i) and "choose which" in refused(w.engine.exit_now, i, "x")
    w.engine.exit_now(i, "entry"), w.step(2)
    assert w.held() == {c.h1.symbol: LOT} and w.state(i) == "running"
    w.engine.exit_now(i), w.step(5)
    assert not w.held() and w.state(i) == "done"


def test_square_off_with_nothing_open(w, c):
    i = w.make([w.leg(c.h1)], [w.NEVER])
    assert "no open legs" in refused(w.engine.exit_now, i)


# ------------------------------------------------------------------ the order book
def test_an_order_gone_from_the_order_book(w, c):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(2)
    w.broker._orders.clear()
    w.step(3)
    assert w.state(i) == "entering"  # a few reads without it aren't the end of it
    w.step(6)
    assert w.state(i) == "stopped" and "not found" in w.engine.get(i)["legs"][0]["note"]


def test_an_order_book_that_cannot_be_read_changes_nothing(w, c, monkeypatch):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(2)
    monkeypatch.setattr(w.broker, "orders", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    w.step(12)
    assert w.state(i) == "entering"


def test_one_algo_that_breaks_does_not_stop_the_others(w, c):
    a, b = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100")]), w.algo([w.leg(c.h2)], [w.rule("LTP(NIFTY)>26100")])
    w.step(3)
    w.engine.get(a)["rules"] = [{"broken": 1}]
    w.price(w.nifty(), 26200), w.step(4)
    assert w.state(b) == "done"


def test_a_step_with_the_live_lock_on(w, live, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_LIVE_ORDERS", False)
    import backend.main as main
    e = main.desks["main"].algos
    w.quote(w.nifty(), w.opt(26100))
    i = e.create({"name": "t", "mode": "enter", "legs": [w.leg(w.opt(26100))], "rules": [w.NEVER], "entry_rules": []})["id"]
    e.start(i), e.step()
    from conftest import real_wait
    assert real_wait(lambda: not e._steps)
    a = e.get(i)
    assert a["state"] == "stopped" and "locked" in a["log"][1]["msg"] + a["log"][0]["msg"] and not live.kite.sent()
