"""A trigger: a list's rules aren't checked until it has been TRUE, once."""
import pytest
from conftest import refused

ABOVE = {"when": "LTP(NIFTY)>=26100"}


@pytest.fixture
def c(w):
    class C:
        a, tcs = w.opt(26150), w.stock("TCS")
    w.quote(w.nifty(), C.a, C.tcs)
    w.price(w.nifty(), 26000), w.price(C.tcs, 3000)
    return C


def nifty(w, px, n=1):
    w.price(w.nifty(), px), w.step(n)


def test_entry_rules_wait_for_the_trigger_then_it_stays(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER], [w.rule("LTP(TCS)>3050", "enter")], entry_trigger=ABOVE)
    w.price(c.tcs, 3100), w.step(2)
    a = w.engine.get(i)
    assert w.state(i) == "waiting" and not w.sent and a["entry_trigger"]["now"] is False and a["entry_rules"][0]["now"] is None
    w.price(c.tcs, 3000), nifty(w, 26100)
    assert w.state(i) == "waiting" and a["entry_trigger"]["met"] and a["entry_rules"][0]["now"] is False
    nifty(w, 25900, 2)  # back below: once is enough
    w.price(c.tcs, 3100), w.step(3)
    assert w.state(i) == "running" and w.sides() == [("BUY", c.a.symbol)] and w.log(i).count("Entry trigger is TRUE") == 1


def test_both_true_at_once_enters(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER], [w.rule("LTP(TCS)>2000", "enter")], entry_trigger=ABOVE)
    w.step(2)
    assert w.state(i) == "waiting"
    nifty(w, 26100, 3)
    assert w.state(i) == "running"


def test_a_crossing_before_the_trigger_does_not_count(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER], [w.rule("LATCH(LTP(TCS)>3050, 1=2)", "enter")], entry_trigger=ABOVE)
    w.step(), w.price(c.tcs, 3100), w.step(), w.price(c.tcs, 3000), w.step()
    nifty(w, 26100, 2)
    assert w.state(i) == "waiting"
    w.price(c.tcs, 3100), w.step(3)
    assert w.state(i) == "running"


def test_without_entry_rules_the_trigger_enters(w, c):
    i = w.algo([w.leg(c.a)], [w.rule("LTP(TCS)>2000")], entry_trigger=ABOVE)  # its exit rule is TRUE, but not checked yet
    w.step(2)
    assert w.state(i) == "waiting" and not w.sent
    nifty(w, 26100)
    assert "Entry: its trigger is TRUE" in w.log(i) and w.sides()[0] == ("BUY", c.a.symbol)


def test_order_rules_wait_too(w, c):
    i = w.algo([], [], [w.rule("LTP(TCS)>2000", "orders", actions=[w.order(c.a, "BUY")])], entry_trigger=ABOVE)
    w.step(3)
    assert w.state(i) == "waiting" and not w.sent
    nifty(w, 26100, 3)
    assert w.state(i) == "done" and w.sides() == [("BUY", c.a.symbol)]


@pytest.mark.parametrize("join", ["or", "and"])
def test_exit_rules_wait_for_the_trigger_then_it_stays(w, c, join):
    i = w.algo([w.leg(c.a)], [w.rule("LTP(TCS)>3050"), w.rule("LTP(TCS)>3040")], exit_trigger=ABOVE, exit_join=join)
    w.step(3)
    w.price(c.tcs, 3100), w.step(2)
    assert w.state(i) == "running" and w.held() and "waiting for the exit trigger" in w.log(i)
    w.price(c.tcs, 3000), nifty(w, 26100), nifty(w, 25900, 2)
    assert w.state(i) == "running"
    w.price(c.tcs, 3100), w.step(4)
    assert w.state(i) == "done" and not w.held()


def test_the_exit_trigger_is_watched_from_entry(w, c):
    i = w.algo([w.leg(c.a)], [w.rule("LTP(TCS)>2000")], [w.rule("LTP(TCS)>3050", "enter")], exit_trigger=ABOVE)
    nifty(w, 26100), nifty(w, 26000)
    w.price(c.tcs, 3100), w.step(3)
    assert w.state(i) == "running" and not w.engine.get(i)["exit_trigger"]["met"]
    nifty(w, 26100, 4)
    assert w.state(i) == "done"


def test_the_exit_trigger_counts_while_an_entry_order_waits(w, c):
    i = w.algo([w.leg(c.a, order_type="LIMIT", price=0.05)], [w.rule("LTP(TCS)>3050")], exit_trigger=ABOVE)
    w.price(c.tcs, 3100), w.step(3)
    assert w.state(i) == "entering"
    nifty(w, 26100, 4)
    assert w.state(i) == "done" and not w.open_orders() and not w.held()


def test_a_top_is_since_the_trigger(w, c):
    i = w.algo([w.leg(c.a)], [w.rule("FALLFROMTOP(TCS, 50)")], exit_trigger=ABOVE)
    w.step(3)
    w.price(c.tcs, 3200), w.step(), w.price(c.tcs, 3000), w.step()
    nifty(w, 26100, 2)
    assert w.state(i) == "running"
    assert next(iter(w.engine.get(i)["marks"].values()))["high"] == pytest.approx(3000, abs=5)
    w.price(c.tcs, 2900), w.step(4)
    assert w.state(i) == "done"


def test_an_alert_waits_for_its_trigger(w, c):
    i = w.alert([w.rule("LTP(TCS)>3050", "alert")], exit_trigger=ABOVE, entry_trigger=ABOVE)
    assert w.engine.get(i)["entry_trigger"]["when"] == ""
    w.price(c.tcs, 3100), w.step(2)
    assert w.state(i) == "running" and "is TRUE" not in w.log(i) and "waiting for its trigger" in w.log(i)
    nifty(w, 26100)
    assert w.state(i) == "done" and "\nTrigger is TRUE: LTP(NIFTY)>=26100; checking the rules\nRule 1 is TRUE" in w.log(i) and not w.sent


def test_it_outlasts_a_restart_and_a_resume_and_begins_again_at_start(w, c):
    i = w.algo([w.leg(c.a)], [w.rule("LTP(TCS)>3050")], exit_trigger=ABOVE)
    w.step(3), nifty(w, 26100), nifty(w, 25900)
    met = lambda: w.engine.get(i)["exit_trigger"]["met"]  # noqa: E731
    w.restart()
    assert met()
    w.engine.stop(i)
    w.engine.update(i, {"name": "n", "exit_trigger": ABOVE, "rules": [w.rule("LTP(TCS)>3050")]})  # saved again as it was
    w.engine.start(i)
    assert met() and w.state(i) == "running"
    w.price(c.tcs, 3100), w.step(4)
    assert w.state(i) == "done"
    w.price(c.tcs, 3000), w.engine.start(i)
    assert not met()
    w.step(3), w.engine.stop(i)
    w.engine.update(i, {"exit_trigger": {"when": "LTP(NIFTY)>1"}})
    assert not met()


def test_a_resume_is_refused_only_for_rules_that_are_checked(w, c):
    i = w.algo([w.leg(c.a)], [w.rule("LTP(TCS)>3050")], exit_trigger=ABOVE)
    w.step(3), w.engine.stop(i), w.price(c.tcs, 3100), w.step()
    w.engine.start(i)
    w.step(2)
    assert w.state(i) == "running"
    w.engine.stop(i), nifty(w, 26100)
    assert "already TRUE" in refused(w.engine.start, i) and not w.engine.get(i)["exit_trigger"]["met"]


def test_square_off_does_not_wait(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER], entry_trigger=ABOVE, exit_trigger=ABOVE)
    w.step()
    assert w.engine.force_options(w.engine.get(i)) == ["entry", "exit"]
    w.engine.exit_now(i, "entry"), w.step(3)
    assert w.state(i) == "running" and "entry trigger set TRUE" in w.log(i)
    w.engine.exit_now(i), w.step(4)
    assert w.state(i) == "done" and not w.held()


def test_an_error_in_it_checks_nothing(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER], [w.rule("1=1", "enter")], entry_trigger={"when": "1/(LTP(TCS)-3100)<-1"})
    w.price(c.tcs, 3100), w.step(2)
    assert w.state(i) == "waiting" and "#DIV/0!" in w.engine.get(i)["entry_trigger"]["error"] and w.log(i).count("Entry trigger: #DIV/0!") == 1


def test_mistakes(w, c):
    rules = [w.leg(c.a)], [w.NEVER]
    for field, name in (("entry_trigger", "entry trigger"), ("exit_trigger", "exit trigger")):
        for when in ("NOPE(1)", "LTP(NIFTY)"):
            assert refused(w.engine.start, w.make(*rules, **{field: {"when": when}})).startswith(name + ": #"), when
        assert "must be an object" in refused(w.make, *rules, **{field: "1=1"})
    assert refused(w.engine.start, w.alert([w.NEVER | {"then": "alert"}], start=False, exit_trigger={"when": "NOPE(1)"})).startswith("trigger: #")
    assert "add legs" in refused(w.engine.start, w.alert([w.rule("1=1", "alert")], start=False, exit_trigger={"when": "STOPLOSS(5)"}))
    assert "no exit rules" in refused(w.engine.start, w.make([w.leg(c.a)], exit_trigger=ABOVE))
    i = w.algo(*rules, entry_trigger=ABOVE)
    assert "stop the algo" in refused(w.engine.update, i, {"entry_trigger": {"when": ""}})


def test_algos_from_before_have_none(w, c):
    i = w.algo([w.leg(c.a)], [w.NEVER])
    a = w.engine.get(i)
    del a["entry_trigger"], a["exit_trigger"]
    w.restart(), w.step(3)
    assert w.state(i) == "running" and w.engine.get(i)["exit_trigger"] == {"when": "", "met": False, "now": None, "error": None}
