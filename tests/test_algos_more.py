"""Corners of the algo engine found by breaking it on purpose: several legs, several orders, orders that end half way."""
import json
import time

import pytest
from conftest import refused

from backend.providers import ProviderError
from test_algos import LOT, c  # noqa: F401  (a fixture)


def cancelled(w, oid, message="cancelled at the broker"):
    w.row(oid).update(status="CANCELLED", message=message)


# ------------------------------------------------------------------ several legs
def test_one_leg_closed_the_others_still_watched(w, c):
    """Its order rule has fired and one leg is flat: the exit rule still has the other leg to exit."""
    i = w.algo([w.leg(c.h1), w.leg(c.h2)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.h1, "SELL")]), w.rule("LTP(NIFTY)>26500")])
    w.step(3)
    w.price(w.nifty(), 26150), w.step(4)
    assert w.legs(i) == ["closed", "open"] and w.state(i) == "running" and w.held() == {c.h2.symbol: LOT}
    w.price(w.nifty(), 26600), w.step(4)
    assert not w.held() and w.state(i) == "done"


def test_legs_cannot_be_changed_while_one_of_them_is_open(w, c):
    i = w.algo([w.leg(c.h1), w.leg(c.h2)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.h1, "SELL")]), w.NEVER])
    w.step(3)
    w.price(w.nifty(), 26150), w.step(3)
    w.engine.stop(i)
    assert w.legs(i) == ["closed", "open"]
    assert "holds open legs" in refused(w.engine.update, i, {"legs": [w.leg(c.other)]}) and len(w.engine.get(i)["legs"]) == 2


def test_two_legs_on_one_contract_share_what_is_left(w, c):
    """130 held by two legs, 65 of them sold by hand: one exit order of 65, not two."""
    w.hold(c.h1, LOT)
    i = w.algo([w.leg(c.h1, "SELL", held=True, order_type="LIMIT", price=9999), w.leg(c.h1)], [w.NEVER])
    w.step(3)
    e = w.engine.get(i)
    rest = e["legs"][0]["adjust_order"]
    if rest:  # its own order (a sale) rests; not wanted here
        cancelled(w, rest[0]), w.step(2)
    if w.state(i) != "running":
        w.engine.start(i), w.step(2)
    assert w.legs(i) == ["open", "open"] and w.held() == {c.h1.symbol: 2 * LOT}
    w.hold(c.h1, -LOT)
    w.sent.clear()
    w.engine.exit_now(i), w.step(4)
    assert not w.held() and [(s[0], s[2]) for s in w.sent] == [("SELL", LOT)] and "already flat" in w.log(i) and w.state(i) == "done"


def test_a_leg_waits_for_every_other_exit_on_its_contract(w, c):
    """Three algos hold 65 each. Two exits rest: the third can't tell yet what is its own to close."""
    ids = [w.algo([w.leg(c.h1)], [w.NEVER]) for _ in range(3)]
    w.step(3)
    w.hold(c.h1, -LOT)  # one lot of the three sold by hand
    w.on(c.h1, "SELL", "rest")
    for i in ids[:2]:
        w.engine.exit_now(i), w.step(1)
    w.sent.clear()
    w.engine.exit_now(ids[2]), w.step(1)
    assert not w.sent and "another exit on this NRML position is still open" in w.log(ids[2])
    w.script.clear()
    for o in w.open_orders():
        w.fill(o["id"])
    w.step(4)
    assert not w.held() and not w.sent and [w.state(i) for i in ids] == ["done"] * 3


def test_the_sign_of_a_leg(w, c):
    i = w.make([w.leg(c.s1, "SELL", lots=2), w.leg(c.h1)])
    assert [l["qty"] for l in w.view(i)["legs"]] == [-2 * LOT, LOT]


# ------------------------------------------------------------------ P&L
def test_the_highest_and_the_lowest(w, c):
    w.price(c.h1, 100)
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    e = w.engine.get(i)["legs"][0]["entry_price"]
    for px, now, peak, low in ((90, -10, 0, -10), (95, -5, 0, -10), (80, -20, 0, -20), (110, 10, 10, -20), (105, 5, 10, -20)):
        w.price(c.h1, e + now), w.step(1)
        v = w.view(i)
        assert (v["pnl"], v["peak"], v["low"]) == pytest.approx((now * LOT, peak * LOT, low * LOT)), px


def test_a_held_leg_shows_its_pnl_while_waiting(w, c):
    w.hold(c.h1, LOT, price=100), w.hold(c.h2, LOT, price=100)
    i = w.algo([w.leg(c.h1, held=True), w.leg(c.s1)], [w.NEVER], [w.rule("LTP(NIFTY)>27000", "enter")])
    w.step(1)
    w.price(c.h1, 130), w.clock.go(5)
    assert w.state(i) == "waiting" and w.view(i)["pnl"] == pytest.approx(30 * LOT) and w.view(i)["legs"][0]["pnl"] == pytest.approx(30 * LOT)


def test_a_position_known_only_by_its_symbol(w, c, monkeypatch):
    w.hold(c.h1, 2 * LOT), w.hold(c.h2, 3 * LOT)
    rows = w.broker.positions
    monkeypatch.setattr(w.broker, "positions", lambda: [{**p, "token": None} for p in rows()])
    i = w.algo([w.leg(c.h1, held=True)], [w.NEVER], [w.rule("LTP(NIFTY)>27000", "enter")])
    assert w.engine.get(i)["legs"][0]["qty"] == 2 * LOT


# ------------------------------------------------------------------ rule orders that end half way
def with_resting_order(w, c, qty=2 * LOT, inst=None):
    """An algo holding 65 of h1, and a rule's LIMIT order that rests."""
    o = w.order(inst or c.h1, "BUY", qty, order_type="LIMIT", price=0.05)
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[o]), w.NEVER])
    w.step(3)
    w.price(w.nifty(), 26150), w.step(2)
    order, = w.open_orders()
    return i, order["id"]


def test_what_a_cancelled_rule_order_had_filled_counts(w, c):
    i, oid = with_resting_order(w, c)
    w.fill(oid, LOT), cancelled(w, oid), w.step(3)
    l, = w.engine.get(i)["legs"]
    assert l["qty"] == 2 * LOT and f"{LOT} of {2 * LOT} filled" in w.log(i)
    w.engine.exit_now(i, "exit"), w.step(4)
    assert not w.held()


def test_a_cancelled_rule_order_that_filled_nothing(w, c):
    i, oid = with_resting_order(w, c)
    cancelled(w, oid), w.step(3)
    assert w.engine.get(i)["legs"][0]["qty"] == LOT and "CANCELLED for BUY 130" in w.log(i) and w.state(i) == "running"


@pytest.fixture
def no_cancel(w, monkeypatch):
    def no(oid):
        raise ProviderError("exchange busy")
    monkeypatch.setattr(w.broker, "cancel_order", no)


def test_an_exit_waits_for_a_rule_order_it_could_not_cancel(w, c, no_cancel):
    i, oid = with_resting_order(w, c, LOT)
    w.engine._square_off(w.engine.get(i), "test")
    w.step(2)
    assert w.state(i) == "exiting" and not w.held()  # the leg is out; the order may still fill
    w.fill(oid, price=50), w.step(4)
    assert not w.held() and w.state(i) == "done" and "after its exit" in w.log(i)


def test_a_rule_order_that_never_ends_does_not_hold_an_exit_for_ever(w, c, no_cancel):
    i, oid = with_resting_order(w, c, LOT)
    w.engine._square_off(w.engine.get(i), "test")
    w.step(12)
    assert w.state(i) == "done" and "Could not confirm these orders" in w.log(i) and oid in w.log(i)


# ------------------------------------------------------------------ slices
def sliced_entry(w, c, rule=None):
    """54 lots as a resting LIMIT: two orders of 1,755."""
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05, lots=54)], [w.NEVER])
    w.step(2)
    a, b = w.engine.get(i)["legs"][0]["entry_order"]
    assert [w.row(x)["qty"] for x in (a, b)] == [1755, 1755]
    return i, a, b


def test_one_slice_rejected_the_other_open(w, c):
    i, a, b = sliced_entry(w, c)
    w.row(a).update(status="REJECTED", message="RMS")
    w.step(3)
    assert w.row(b)["status"] == "CANCELLED" and w.legs(i) == ["error"] and not w.held() and f"slice {a}" in w.log(i)


def test_one_slice_rejected_the_other_filled(w, c):
    i, a, b = sliced_entry(w, c)
    w.fill(b, price=40), w.row(a).update(status="REJECTED", message="RMS")
    w.step(3)
    l, = w.engine.get(i)["legs"]
    assert l["qty"] == 1755 and l["entry_price"] == 40 and l["status"] == "open"
    w.engine.exit_now(i), w.step(5)
    assert not w.held()


def test_slices_that_fill_at_two_prices(w, c):
    i, a, b = sliced_entry(w, c)
    w.fill(a, price=40), w.step(2)
    assert w.legs(i) == ["entering"]
    w.fill(b, price=50), w.step(2)
    assert w.engine.get(i)["legs"][0]["entry_price"] == 45 and w.state(i) == "running"


# ------------------------------------------------------------------ square off by the rules
def test_a_rule_that_has_fired_fires_again_at_square_off(w, c):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.other, "BUY")]), w.NEVER])
    w.step(3)
    w.price(w.nifty(), 26150), w.step(3)
    assert w.held()[c.other.symbol] == LOT and w.engine.get(i)["rules"][0]["fired"] == 1
    w.engine.exit_now(i, "exit"), w.step(4)
    assert w.held() == {c.other.symbol: 2 * LOT} and w.state(i) == "done"


def test_an_entry_that_was_not_sent(w, c, monkeypatch):
    """Refused before anything went out: the legs say so, and a fresh Start sends them."""
    w.hold(c.h1, LOT)
    monkeypatch.setattr(w.main.config, "BROKER", "kite")
    real = w.engine._batch

    def no(*a, **k):
        from backend.batch import NothingSent
        raise NothingSent("live orders are locked")
    w.engine._batch = no
    i = w.algo([w.leg(c.h1, held=True), w.leg(c.s1)], [w.NEVER])
    w.step(2)
    assert w.state(i) == "stopped" and not w.sent and w.legs(i) == ["open", "unsent"] and "live orders are locked" in w.log(i)
    w.engine._batch = real
    w.engine.start(i), w.step(3)
    assert w.held() == {c.h1.symbol: 2 * LOT, c.s1.symbol: LOT} and w.state(i) == "running"


# ------------------------------------------------------------------ prices to order by
def test_an_old_tick_is_replaced_by_a_quote(w, c, monkeypatch):
    e, i = w.engine, w.make([w.leg(c.h1)])
    w.price(c.h1, 50), w.price(c.h2, 60)
    w.clock.go(6)
    w.price(c.h2, 61)
    asked = []
    monkeypatch.setattr(w.feed, "quotes", lambda toks: asked.append(list(toks)) or {c.h1.token: {"ltp": 55}})
    a = e.get(i)
    with e.lock:
        assert e._ltp_now(a, [c.h1.token, c.h2.token]) == {c.h1.token: 55, c.h2.token: 61}
    assert asked == [[c.h1.token]]


def test_a_batch_that_waits_prices_its_orders_as_they_go(w, c):
    """An ATM leg's LIMIT is at the LTP of the moment it is sent; without a fresh price, at the one it had."""
    x = w.engine._order_out({"token": c.h1.token, "order_type": "LIMIT", "price": 40, "tick_size": 0.05}, "BUY", LOT, "NRML", True)
    w.price(c.h1, 47.5)
    assert x["reprice"]() == 47.5
    w.clock.go(6)
    assert x["reprice"]() is None


# ------------------------------------------------------------------ the loop
def test_stopping_with_nothing_under_way_is_quick(w, c):
    i, j = w.algo([w.leg(c.h1)], [w.NEVER]), w.algo([w.leg(c.h2)], [w.NEVER])
    w.step(3)
    w.engine.start_loop()
    t0 = time.time()
    assert {a["id"] for a in w.engine.close(t0 + 3600)} == {i, j} and time.time() - t0 < 30 and w.engine._loop_over.is_set()


def test_the_loop_saves_now_and_then(w, c):
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    saved = lambda: next(a for a in json.loads(w.engine.state_file.read_text(encoding="utf-8")) if a["id"] == i)["pnl"]
    before = saved()
    w.price(c.h1, w.ltp(c.h1) + 20), w.step(4)
    assert saved() == pytest.approx(before + 20 * LOT)


# ------------------------------------------------------------------ positions changed by hand
def test_a_short_bought_back_by_hand_is_not_bought_again(w, c):
    i = w.algo([w.leg(c.s1, "SELL")], [w.NEVER])
    w.step(3)
    w.hold(c.s1, LOT)
    w.sent.clear()
    w.engine.exit_now(i), w.step(3)
    assert not w.sent and not w.held() and w.state(i) == "done" and "already flat" in w.log(i)


@pytest.mark.parametrize("side,by_hand", [("BUY", -2 * LOT), ("SELL", 2 * LOT)])
def test_a_position_reversed_by_hand_is_not_added_to(w, c, side, by_hand):
    i = w.algo([w.leg(c.h1, side)], [w.NEVER])
    w.step(3)
    w.hold(c.h1, by_hand)
    w.sent.clear()
    w.engine.exit_now(i), w.step(3)
    assert not w.sent and w.held() == {c.h1.symbol: by_hand // 2} and w.state(i) == "done"


def test_positions_that_could_not_be_read_at_exit(w, c, monkeypatch):
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    read = w.broker.positions

    def no():
        raise ProviderError("Kite is down")
    monkeypatch.setattr(w.broker, "positions", no)
    w.engine._square_off(w.engine.get(i), "test"), w.step(4)
    assert w.state(i) == "exiting" and w.held.__self__ is w and w.sides() == [("BUY", c.h1.symbol)]
    monkeypatch.setattr(w.broker, "positions", read)
    w.step(3)
    log = w.log(i)
    assert not w.held() and w.state(i) == "done" and log.count("Could not read positions") == 1 and log.count("Positions read again") == 1


def test_the_log_of_an_exit_with_nothing_wrong(w, c):
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    w.engine.exit_now(i), w.step(3)
    assert "Positions read again" not in w.log(i) and w.state(i) == "done"


# ------------------------------------------------------------------ orders missing from the broker's order book
def lose(w, oid):
    w.broker._orders.remove(w.row(oid))


def test_an_entry_order_that_disappears(w, c):
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(2)
    oid, = w.engine.get(i)["legs"][0]["entry_order"]
    lose(w, oid), w.step(3)
    assert w.legs(i) == ["entering"]  # a read or two without it proves nothing
    w.step(5)
    assert w.legs(i) == ["error"] and "not found at broker" in w.log(i)


def test_an_order_on_a_held_position_that_disappears(w, c):
    w.hold(c.h1, LOT)
    i = w.algo([w.leg(c.h1, "SELL", held=True, order_type="LIMIT", price=9999)], [w.NEVER])
    w.step(2)
    oid, = w.engine.get(i)["legs"][0]["adjust_order"]
    lose(w, oid), w.step(8)
    l, = w.engine.get(i)["legs"]
    assert l["status"] == "open" and l["qty"] == LOT and l["adjust_failed"] and "not found at broker" in l["note"] and w.held() == {c.h1.symbol: LOT}


def test_a_rule_order_that_disappears(w, c):
    i, oid = with_resting_order(w, c)
    lose(w, oid), w.step(8)
    assert w.engine.get(i)["legs"][0]["qty"] == LOT and "MISSING for BUY 130" in w.log(i) and w.state(i) == "running"


def test_an_exit_order_that_disappears_is_sent_again(w, c):
    i = w.algo([w.leg(c.h1)], [w.NEVER])
    w.step(3)
    w.on(c.h1, "SELL", "rest")
    w.engine.exit_now(i), w.step(1)
    oid, = w.engine.get(i)["legs"][0]["exit_order"]
    lose(w, oid)
    w.script.clear()
    w.step(10)
    assert not w.held() and w.state(i) == "done"


# ------------------------------------------------------------------ rule orders and legs
def test_a_rule_order_goes_to_the_open_leg_on_its_contract(w, c):
    """Two legs on one contract, the first closed: the order belongs to the second."""
    w.hold(c.h1, LOT)
    e = w.engine.get(w.make([w.leg(c.h1, held=True), w.leg(c.h1)]))
    e["legs"][1]["status"] = "open"
    e["legs"][0]["status"] = "closed"
    assert w.engine._leg_for(e, c.h1.token) is e["legs"][1]
    e["legs"][1]["status"] = "closed"
    assert w.engine._leg_for(e, c.h1.token) is e["legs"][0] and w.engine._leg_for(e, c.other.token) is None


@pytest.mark.parametrize("press,says", [("stop", "Stop came in"), ("square_off", "Square off came in")])
def test_what_the_log_says_was_pressed(w, c, press, says):
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[w.order(c.h2, "BUY"), w.order(c.other, "BUY")]), w.NEVER])
    w.step(3)
    place, done = w.broker.place_order, []
    do = {"stop": lambda: w.engine.stop(i), "square_off": lambda: w.engine._square_off(w.engine.get(i), "test")}[press]

    def slow(inst, *a, **k):
        if inst is c.h2 and not done:
            done.append(1)
            do()
        return place(inst, *a, **k)
    w.broker.place_order = slow
    w.price(w.nifty(), 26150), w.step(4)
    assert says in w.log(i) and w.held().get(c.other.symbol) is None


# ------------------------------------------------------------------ Start and Stop
def test_stopped_before_entry_nothing_counts_as_not_sent(w, c):
    i = w.algo([w.leg(c.h1), w.leg(c.h2)], [w.NEVER], [w.rule("LTP(NIFTY)>27000", "enter")])
    w.step(2)
    w.engine.stop(i)
    assert w.legs(i) == ["pending", "pending"] and not w.sent


def test_the_order_of_the_rule_that_ends_an_algo_is_left_to_fill(w, c):
    o = w.order(c.other, "BUY", order_type="LIMIT", price=0.05)
    i = w.algo([w.leg(c.h1)], [w.rule("LTP(NIFTY)>26100", "orders", actions=[o], stop=True), w.NEVER])
    w.step(3)
    w.price(w.nifty(), 26150), w.step(4)
    assert len(w.open_orders()) == 1 and w.state(i) in ("done", "stopped"), w.log(i)
