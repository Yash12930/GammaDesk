"""What an algo or alert may be, and when it can be changed."""
import pytest
from conftest import refused

N = 26000


@pytest.fixture
def o(w):
    w.quote(w.nifty(), w.opt(N), w.opt(N + 50))
    w.price(w.nifty(), N)
    return w.opt(N)


def leg_bad(w, o):
    return [({"token": 0}, "unknown instrument"), ({"token": "x"}, "whole number"), ({"token": w.nifty().token}, "index"), ({"side": "X"}, "BUY or SELL"), ({"lots": 0}, "at least 1"), ({"lots": 1.5}, "whole number"),
            ({"lots": True}, "whole number"), ({"lots": -1}, "at least 1"), ({"lots": "nan"}, "whole number"), ({"order_type": "X"}, "order type"), ({"order_type": "LIMIT"}, "enter the price"),
            ({"order_type": "LIMIT", "price": 1.03}, "multiple of"), ({"order_type": "LIMIT", "price": "x"}, "number"), ({"order_type": "SL", "price": 1}, "trigger price"), ({"order_type": "SL-M"}, "trigger price"),
            ({"order_type": "SL-M", "trigger_price": 1.03}, "multiple of"), ({"atm": {"name": "NIFTY", "kind": "CE"}, "held": True}, "held leg"), ({"atm": {"name": "NOPE", "kind": "CE"}}, "no options"),
            ({"atm": {"name": "NIFTY", "kind": "FUT"}}, "CE or PE"), ({"atm": {"name": "NIFTY", "kind": "CE", "steps": 201}}, "at most"), ({"atm": {"name": "NIFTY", "kind": "CE", "steps": 1.5}}, "whole"),
            ({"atm": {"name": "NIFTY", "kind": "CE", "expiry": "x"}}, "YYYY-MM-DD"), ({"atm": {"name": "NIFTY", "kind": "CE", "expiry": "2026-12-28"}}, "over or not listed"), ({"atm": {"name": "NIFTY", "kind": "CE", "steps": 100}}, "isn't listed"),
            ({"atm": {"name": "NIFTY", "kind": "CE"}, "order_type": "SL"}, "MARKET, or LIMIT"), ({"atm": {"name": "NIFTY", "kind": "CE", "op": "=", "price": 5}}, "pick >"),
            ({"atm": {"name": "NIFTY", "kind": "CE", "op": ">=", "price": 0}}, "enter the price"), ({"atm": {"name": "NIFTY", "kind": "CE", "op": ">=", "price": "x"}}, "number")]


def test_legs_that_cannot_be(w, o):
    for change, why in leg_bad(w, o):
        assert why in refused(w.make, [{**w.leg(o), **change}], [w.NEVER]), change
    assert "twice" in refused(w.make, [w.leg(o), w.leg(o, "SELL")]) and w.make([w.leg(o), w.leg(o, held=True)])
    assert "twice" in refused(w.make, [w.by_ltp(">=", 50), w.by_ltp(">=", 50)]) and not w.engine.list()[1:]


def test_rules_that_cannot_be(w, o):
    act = w.order(o, "BUY")
    r = lambda **k: {"when": "1=1", "then": "orders", "actions": [act], **k}
    for rule, why in ((r(when=" "), "write its condition"), (r(then="enter"), "then must be"), (r(then="basket", basket="x"), "pick the basket"), (r(times=0.5), "whole"), (r(times=101), "1 to 100"), (r(times=-1), "1 to 100"),
                      (r(actions=[]), "at least one order"), (r(actions=[{**act, "token": 0}]), "pick the instrument"), (r(actions=[{**act, "token": w.nifty().token}]), "index"), (r(actions=[{**act, "side": "X"}]), "BUY, SELL or CLOSE"),
                      (r(actions=[{**act, "qty": 0}]), "enter the quantity"), (r(actions=[{**act, "qty": 66}]), "lots of 65"), (r(actions=[{**act, "leg": 5}]), "pick the instrument"), (r(actions=[{**act, "leg": -1}]), "pick the instrument"),
                      (r(actions=[{**act, "order_type": "LIMIT"}]), "enter the price")):
        assert "exit rule 1" in refused(w.make, [w.leg(o)], [rule]) and why in refused(w.make, [w.leg(o)], [rule]), rule
    assert "entry rule 1" in refused(w.make, [w.leg(o)], [], [w.rule("1=1", "exit")])
    assert "only set at entry" in refused(w.make, [w.atm()], [], [r(actions=[{"leg": 0, "side": "BUY", "qty": 65}])])


def test_what_an_algo_is(w, o):
    for k, why in (({"mode": "x"}, "mode must"), ({"product": "BO"}, "product must"), ({"entry_join": "xor"}, "and / or")):
        assert why in refused(w.make, [w.leg(o)], **k)
    i = w.make([w.leg(o)], name="  ", description="d" * 3000)
    a = w.engine.get(i)
    assert a["name"].strip() == "" or a["name"] and len(a["description"]) == 2000
    assert w.engine.get(w.make([], name="n" * 100))["name"] == "n" * 60
    assert "add legs" in refused(w.engine.start, w.make([], [w.rule("1=2")]))


def test_an_alert_never_becomes_an_algo(w, o):
    a, t = w.alert([w.rule("1=2", "alert")], start=False), w.make([w.leg(o)])
    assert "can't become" in refused(w.engine.update, a, {"mode": "enter"}) and "can't become" in refused(w.engine.update, t, {"mode": "watch"})
    w.engine.update(a, {"entry_rules": [w.rule("1=1", "alert")]})
    assert w.engine.get(a)["entry_rules"] == []


def test_a_refused_change_changes_nothing(w, o):
    i = w.make([w.leg(o)], [w.NEVER], name="before")
    before = w.view(i)
    refused(w.engine.update, i, {"name": "after", "legs": [w.leg(w.opt(N + 50))], "rules": [w.rule("", "exit")]})
    assert w.view(i) == before


def test_changing_while_it_runs(w, o):
    i = w.algo([w.leg(o)], [w.NEVER])
    w.step(3)
    for body, why in (({"legs": [w.leg(o)]}, "legs can't be changed"), ({"rules": [w.NEVER]}, "stop the algo"), ({"exit_join": "and"}, "stop the algo"), ({"product": "MIS"}, "stop the algo")):
        assert why in refused(w.engine.update, i, body)
    w.engine.update(i, {"name": "new", "description": "note"})
    assert w.view(i)["name"] == "new" and w.state(i) == "running" and "stop the algo before deleting" in refused(w.engine.delete, i)
    w.engine.stop(i)
    assert "legs can't be changed" in refused(w.engine.update, i, {"legs": []}) and "close its legs" in refused(w.engine.update, i, {"product": "MIS"})
    w.engine.update(i, {"rules": [w.rule("LTP(NIFTY)>26500")]})
    w.engine.start(i)
    assert w.state(i) == "running"


def test_changing_while_orders_are_pending(w, o):
    i = w.algo([w.leg(o, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(2)
    assert "wait for the pending orders" in refused(w.engine.update, i, {"name": "x"})


def test_unknown_algos(w):
    for f in (w.engine.start, w.engine.stop, w.engine.delete, w.engine.exit_now, lambda i: w.engine.update(i, {})):
        with pytest.raises(KeyError):
            f("nope")


def test_starting_twice_and_before_the_feed(w, o):
    i = w.algo([w.leg(o)], [w.NEVER])
    assert "already running" in refused(w.engine.start, i)
    w.engine.stop(i)
    w.feed.ready = False
    assert "not ready" in refused(w.engine.start, i)


def test_an_edited_crossing_forgets_the_old_one(w, o):
    i = w.algo([w.leg(o)], [], [w.rule("CROSSUP(LTP(NIFTY),26010)", "enter")])
    w.step(2), w.engine.stop(i)
    w.engine.update(i, {"entry_rules": [w.rule("CROSSUP(LTP(NIFTY),26020)", "enter")]})
    w.price(w.nifty(), 26100), w.engine.start(i), w.step(3)
    assert w.state(i) == "waiting"  # already above when it started: not a crossing
    w.price(w.nifty(), 26000), w.step(2), w.price(w.nifty(), 26030), w.step(3)
    assert w.state(i) == "done"


def test_the_test_button(w, o):
    i = w.make([w.leg(o)], [w.NEVER])
    t = w.engine.test
    assert t(i, "ALGOPNL()=0")["value"] is True and t(None, "ALGOPNL()=0", "enter", [])["value"] is True and t(None, "ALGOPNL()=0")["error"] == "#N/A"
    assert t(i, "LTP(NIFTY)")["error"] == "#VALUE!" and t(i, "LTP(LEG(1))>0")["value"] is True and t(i, "LTP(LEG(2))>0")["error"] == "#N/A"
    w.hold(o, 65, price=100), w.price(o, 110)
    w.clock.go(5)
    assert t(None, "ALGOPNL()=650", "enter", [w.leg(o, held=True)])["value"] is True
    # trying it out doesn't use up a crossing
    i = w.algo([w.leg(w.opt(N + 50))], [], [w.rule("CROSSUP(LTP(NIFTY),26010)", "enter")])
    w.step(2), w.price(w.nifty(), 26020)
    t(i, "CROSSUP(LTP(NIFTY),26010)"), t(i, "CROSSUP(LTP(NIFTY),26010)")
    w.step(2)
    assert w.state(i) in ("entering", "done")


# ------------------------------------------------------------------ alerts
def test_an_alert_only_notifies(w, o):
    acts = [w.order(o, "SELL"), {"token": w.opt(N + 50).token, "side": "CLOSE"}]
    i = w.alert([w.rule("LTP(NIFTY)>26100", "alert", times=2), w.rule("LTP(NIFTY)>26200", "orders", actions=acts)])
    seen = lambda: [e["entry"]["msg"] for e in w.hub._events if e["type"] == "algo_log" and e["notify"] == "condition"]
    w.step(2)
    assert not seen()
    w.price(w.nifty(), 26150), w.step(3)
    assert len(seen()) == 1 and "Rule 1 is TRUE" in seen()[0]
    w.price(w.nifty(), 26250), w.step(3)
    assert len(seen()) == 2 and f"Not sent: SELL 65 {o.symbol}, close" in seen()[1]
    w.price(w.nifty(), 26000), w.step(2), w.price(w.nifty(), 26150), w.step(3)
    assert len(seen()) == 3 and w.state(i) == "done" and not w.sent  # each has fired as often as it may


def test_an_alert_joined_by_and(w, o):
    i = w.alert([w.rule("LTP(NIFTY)>26100", "alert"), w.rule("LTP(TCS)>5000", "alert")], exit_join="and")
    w.price(w.nifty(), 26150), w.step(2)
    assert w.state(i) == "running" and "TRUE" not in w.log(i)
    w.price(w.stock("TCS"), 5001), w.step(2)
    assert w.state(i) == "done" and "All 2 rules are TRUE" in w.log(i)


def test_an_alert_that_ends_when_it_fires(w, o):
    i = w.alert([w.rule("LTP(NIFTY)>26100", "alert", times=5, stop=True)])
    w.price(w.nifty(), 26150), w.step(2)
    assert w.state(i) == "done"


def test_an_alert_on_the_pnl_of_its_legs(w, o):
    w.hold(o, -65, price=100), w.price(o, 100), w.price(w.nifty(), N)
    i = w.alert([w.rule("ALGOPNL()<=-1300", "alert")], [w.leg(o, "SELL", held=True), w.leg(w.nifty(), lots=1)])
    w.price(o, 110), w.step(2)
    assert w.state(i) == "running" and w.view(i)["pnl"] == pytest.approx(-650)
    w.price(w.nifty(), N - 700), w.step(2)
    assert w.state(i) == "done" and not w.sent and w.held() == {o.symbol: -65}
    assert "add legs" in refused(w.alert, [w.rule("ALGOPNL()>1", "alert")]) and "add a rule" in refused(w.alert, [])


def test_square_off_and_stop_on_an_alert(w, o):
    w.hold(o, 65)
    i = w.alert([w.rule("LTP(NIFTY)>27000", "alert")], [w.leg(o, held=True)])
    w.step(1), w.engine.stop(i)
    assert w.state(i) == "stopped" and w.held() == {o.symbol: 65} and not w.sent
    w.engine.start(i)
    assert w.state(i) == "running"
    w.engine.stop(i), w.engine.delete(i)
    assert not w.engine.list()
