"""Targets, stop losses and trailing: on the algo's P&L, on one leg, and on any price."""
import html
import re

import pytest
from conftest import ROOT, refused

from backend.expr.functions import FUNCS, RETIRED
from test_algos import LOT, c  # noqa: F401  (a fixture)


def entered(w, c, *rules, legs=None, **k):
    """An algo in one lot of h1 (or these legs), and h1's entry price."""
    w.price(c.h1, 100)
    i = w.algo(legs or [w.leg(c.h1)], [w.rule(r) for r in rules], **k)
    w.step(3)
    assert w.state(i) == "running", w.log(i)
    return i, w.engine.get(i)["legs"][0]["entry_price"]


@pytest.mark.parametrize("rule,moves", [  # points from entry; TRUE at the last one only
    ("TAKEPROFIT(650)", [5, 9.9, 10]), ("STOPLOSS(650)", [-5, 9, -9.9, -10]),
    ("TRAILSTOP(325)", [-4.9, 3, -1.9, -2]), ("TRAILSTOP(325, 650)", [-8, 9, 0, 12, 7.1, 7]),
    ("TRAILSTOP(30, 650, percent)", [-8, 9, 0, 20, 14.1, 14]), ("TRAILSTOP(50, 0, percent)", [-8, -2, 10, 5.1, 5]),
    ("LOCKPROFIT(650)", [-9, 9, -1, 10, 0.1, 0]), ("LOCKPROFIT(650, 325)", [4, 10, 5.1, 5]),
    ("LOCKPROFIT(650, 325, 130, 65)", [10, 5.1, 14.1, 7.1, 7]), ("LOCKPROFIT(650, 325, 130)", [10, 14, 9.1, 9]),
    ("LEGTAKEPROFIT(1, 1300)", [10, 19.9, 20]), ("LEGSTOPLOSS(1, 1300)", [30, -19.9, -20]),
    ("LEGTAKEPROFIT(1, 20, points)", [10, 19.9, 20]), ("LEGSTOPLOSS(1, 20, points)", [30, -19.9, -20]), ("LEGTAKEPROFIT(1, 20, percent)", [19, 21]),
    ("LEGTRAILSTOP(1, 325)", [-4, 3, -1.9, -2]), ("LEGTRAILSTOP(1, 325, 1300)", [15, 5, 20, 15.1, 15]),
    ("LEGTRAILSTOP(1, 5, 20, points)", [15, 5, 20, 15.1, 15]), ("LEGTRAILSTOP(1, 30, 650, percent)", [-8, 9, 0, 20, 14.1, 14]), ("LEGGAIN(1) <= -455", [5, -6.9, -7]), ("LEGGAIN(1, points) <= -7", [5, -6.9, -7]),
    ("FALLFROMTOP(LEG(1), 10)", [5, 15, 5.1, 5]), ("FALLFROMTOP(LEG(1), 10, 20)", [15, 5, 25, 15.1, 15]),
])
def test_when_each_is_true(w, c, rule, moves):
    i, at = entered(w, c, rule)
    w.price(c.h1, at), w.step(1)
    for m in moves[:-1]:
        w.price(c.h1, at + m), w.step(2)
        assert w.state(i) == "running", (m, w.log(i))
    w.price(c.h1, at + moves[-1]), w.step(4)
    assert w.state(i) == "done" and not w.held(), w.log(i)


def test_a_sold_leg_gains_as_its_price_falls(w, c):
    w.price(c.s1, 100)
    for rule, moves in (("LEGTAKEPROFIT(1, 1300)", [20, -19, -20]), ("LEGSTOPLOSS(1, 1300)", [-30, 19, 20]), ("LEGTRAILSTOP(1, 325, 650)", [5, -10, -5.1, -5]),
                        ("LEGTRAILSTOP(1, 5, 10, points)", [5, -10, -5.1, -5])):
        w.price(c.s1, 100)
        i = w.algo([w.leg(c.s1, "SELL")], [w.rule(rule)])
        w.step(3)
        at = w.engine.get(i)["legs"][0]["entry_price"]
        for m in moves:
            assert w.state(i) == "running", (rule, m)
            w.price(c.s1, at + m), w.step(3)
        w.step(2)
        assert w.state(i) == "done", rule


def test_one_leg_stopped_the_other_goes_on(w, c):
    """Its stop closes leg 1 only, once; for a leg that is closed the functions are FALSE."""
    w.price(c.h1, 100)
    i = w.algo([w.leg(c.h1), w.leg(c.h2)], [w.rule("LEGSTOPLOSS(1, 650)", "orders", times=3, actions=[w.order(c.h1, "CLOSE")]), w.NEVER])
    w.step(3)
    w.price(c.h1, w.engine.get(i)["legs"][0]["entry_price"] - 10), w.step(4)
    assert w.legs(i) == ["closed", "open"] and w.held() == {c.h2.symbol: LOT} and w.state(i) == "running"
    r = w.engine.get(i)["rules"][0]
    assert r["fired"] == 1 and r["now"] is False and w.engine.test(i, "LEGGAIN(1)<0")["value"] is True


# ------------------------------------------------------------------ a price's top and bottom
def test_up_50_then_down_100_from_the_top_sends_orders(w, c):
    n = w.nifty()
    w.price(n, 26000)
    i = w.algo([], [], [w.rule("FALLFROMTOP(NIFTY, 100, 50)", "orders", actions=[w.order(c.h1, "BUY")])])
    w.step(1)
    for p in (25890, 26049, 25940, 26180, 26081):  # down 110, but never up 50; then a top 180 up, 99 below it
        w.price(n, p), w.step(2)
        assert not w.sent, p
    m = next(iter(w.view(i)["marks"].values()))
    assert (m["start"], m["high"], m["low"]) == (26000, 26180, 25890)
    w.price(n, 26080), w.step(3)
    assert w.sides() == [("BUY", c.h1.symbol)]


def test_rise_from_the_bottom_and_percent(w):
    n = w.nifty()
    for rule, moves in (("RISEFROMBOTTOM(NIFTY, 100)", [25900, 25999, 26000]), ("RISEFROMBOTTOM(NIFTY, 100, 200)", [25900, 26000, 25800, 25900]),
                        ("FALLFROMTOP(NIFTY, 1, 0, percent)", [30000, 29701, 29700]), ("FALLFROMTOP(NIFTY, 1, 10, percent)", [28500, 28000, 28600, 28314])):
        w.price(n, 26000)
        i = w.alert([w.rule(rule, "alert")])
        w.step(1)
        for p in moves:
            assert w.state(i) == "running", (rule, p)
            w.price(n, p), w.step(2)
        assert w.state(i) == "done" and rule in w.log(i), rule


def test_it_fires_again_after_another_top(w):
    n = w.nifty()
    w.price(n, 26000)
    i = w.alert([w.rule("FALLFROMTOP(NIFTY, 100)", "alert", times=2)])
    w.step(1)
    for p, fired in ((25900, 1), (25800, 1), (26200, 1), (26101, 1), (26100, 2)):
        w.price(n, p), w.step(2)
        assert w.engine.get(i)["rules"][0]["fired"] == fired, p


def test_the_exit_rules_top_is_since_entry(w, c):
    n = w.nifty()
    w.price(n, 26000)
    i = w.algo([w.leg(c.h1)], [w.rule("FALLFROMTOP(NIFTY, 100)")], [w.rule("AND(TOP(NIFTY) >= 26300, LTP(NIFTY) <= 26150)", "enter")])
    w.step(1)
    w.price(n, 26300), w.step(2), w.price(n, 26150), w.step(4)
    assert w.state(i) == "running", w.log(i)  # 150 below the top before entry
    w.price(n, 26200), w.step(2), w.price(n, 26101), w.step(2)
    assert w.state(i) == "running" and w.engine.test(i, "AND(TOP(NIFTY) = 26200, STARTVALUE(NIFTY) = 26150, BOTTOM(NIFTY) = 26101)")["value"] is True
    w.price(n, 26100), w.step(4)
    assert w.state(i) == "done"


def test_a_top_while_the_entry_order_waits_does_not_count(w, c):
    w.price(c.h1, 100)
    i = w.algo([w.leg(c.h1, order_type="LIMIT", price=80)], [w.rule("FALLFROMTOP(LEG(1), 15)")])
    w.step(2)
    w.price(c.h1, 110), w.step(2)
    w.price(c.h1, 80), w.step(3)
    assert w.state(i) == "running" and w.held(), w.log(i)
    w.price(c.h1, 65), w.step(4)
    assert w.state(i) == "done" and not w.held()


def test_they_outlast_a_restart_and_begin_again_at_start(w, c):
    n = w.nifty()
    w.price(n, 26000)
    i, at = entered(w, c, "OR(FALLFROMTOP(NIFTY, 100), LEGTRAILSTOP(1, 650))")
    w.price(n, 26080), w.price(c.h1, at + 8), w.step(2)
    w.engine._save(), w.engine._load()
    w.ev.state.clear(), w.ev.algo_vars.clear()
    a = w.engine.get(i)
    assert a["legs"][0]["best"] == pytest.approx(at + 8) and next(iter(a["marks"].values()))["high"] == 26080
    w.price(c.h1, at - 1), w.step(2)
    assert w.state(i) == "running"
    w.price(n, 25980), w.step(4)
    assert w.state(i) == "done"
    w.engine.start(i), w.step(3)  # as a new run
    assert w.state(i) == "running" and next(iter(w.engine.get(i)["marks"].values()))["high"] == 25980


def test_an_error_beside_it_does_not_hide_a_top(w, c):
    n = w.nifty()
    w.price(n, 26000)
    i, _ = entered(w, c, "AND(FALLFROMTOP(NIFTY, 100), 1/(LTP(NIFTY)-26150)>-99)")
    w.price(n, 26150), w.step(2)
    assert "#DIV/0!" in w.engine.get(i)["rules"][0]["error"]
    w.price(n, 26050), w.step(4)
    assert w.state(i) == "done"


def test_testing_a_formula_begins_nothing(w, c):
    i, _ = entered(w, c, "1=2")
    assert w.engine.test(i, "FALLFROMTOP(NIFTY, 100)")["value"] is False and w.engine.get(i)["marks"] == {}
    d = [w.leg(c.h1)]
    for f in ("FALLFROMTOP(TCS, 1)", "LEGSTOPLOSS(1, 5)", "STOPLOSS(5)", "LOCKPROFIT(5)"):
        w.quote(w.stock("TCS"))
        assert w.engine.test(None, f, "enter", d)["value"] is False, f


def test_mistakes_are_refused_at_start(w, c):
    for bad in ("STOPLOSS(-500)", "TAKEPROFIT(0)", "TRAILSTOP(100, -1)", "LOCKPROFIT(500, 500)", "LOCKPROFIT(500, 0, 100, 200)", "LEGSTOPLOSS(2, 10)",
                "LEGSTOPLOSS(0, 10)", "LEGSTOPLOSS(1, 10, lots)", "TRAILSTOP(10, 0, points)", "LEGGAIN(1, lots)>1", "FALLFROMTOP(NIFTY, 0)", "TOP(NIFTY)"):
        i = w.make([w.leg(c.h1)], [w.rule(bad)])
        assert "exit rule 1" in refused(w.engine.start, i), bad
    i = w.alert([w.rule("STOPLOSS(500)", "alert")], start=False)
    assert "add legs" in refused(w.engine.start, i)
    assert w.ev.test("FALLFROMTOP(NIFTY, 100)", "x")["error"] == "#N/A" == w.ev.test("LEGGAIN(1)", "x")["error"]


# ------------------------------------------------------------------ anything, not only an instrument's price
@pytest.mark.parametrize("rule,moves", [  # NIFTY from 26,000, TCS stays at 3,000; TRUE at the last one only
    ("RISEFROMSTART(NIFTY, 50)", [-60, 49, 50]), ("FALLFROMSTART(NIFTY, 50)", [60, 0, -49, -50]),
    ("RISEFROMSTART(NIFTY, 1, percent)", [259, 260]), ("FALLFROMSTART(NIFTY, 1, percent)", [300, -259, -260]),
    ("FALLFROMTOP(LTP(NIFTY)+LTP(TCS), 100, 50)", [-110, 49, -60, 180, 81, 80]), ("RISEFROMBOTTOM(LTP(NIFTY)-LTP(TCS), 100)", [-200, -101, -100]),
    ("FALLFROMTOP(-LTP(NIFTY), 100)", [-50, 49, 50]), ("RISEFROMSTART(100*LTP(NIFTY)/LTP(TCS), 1)", [29, 31]),
    ("TOP(LTP(NIFTY)*2)-LTP(NIFTY)*2 >= 100", [30, -19, -20]), ("LTP(NIFTY) < STARTVALUE(LTP(NIFTY)+0)-9", [5, -9, -10]),
    ("FALLFROMTOP(IF(TRUE, \"NIFTY\"), 100)", [100, 1, 0]),
])
def test_any_formula_is_followed(w, rule, moves):
    n, t = w.nifty(), w.stock("TCS")
    w.price(n, 26000), w.price(t, 3000)
    i = w.alert([w.rule(rule, "alert")])
    w.step(1)
    for m in moves:
        assert w.state(i) == "running", (rule, m, w.log(i))
        w.price(n, 26000 + m), w.step(2)
    assert w.state(i) == "done", w.view(i)["marks"]


def test_the_p_and_l_of_positions_is_trailed(w, c):
    """A position this algo has nothing to do with, and the whole account: with orders sent when it turns."""
    held, _ = entered(w, c, w.NEVER["when"])
    at = w.engine.get(held)["legs"][0]["entry_price"]
    w.price(c.h1, at), w.step(1)
    ids = [w.algo([], [], [w.rule(f"FALLFROMTOP({x}, 650, 1300)", "orders", actions=[w.order(c.h2, "BUY")])]) for x in (f"PNL({c.h1.symbol})", "PNL()")]
    w.step(1)
    for m in (-15, 19, 5, 30, 21):  # x 65 a point
        w.price(c.h1, at + m), w.ev.__dict__.update(_positions_at=0), w.step(2)
        assert not [i for i in ids if w.engine.get(i)["entry_rules"][0]["fired"]], m
    m = w.view(ids[1])["marks"]["PNL()"]
    assert m["token"] is None and m["high"] - m["start"] == pytest.approx(1950) and m["high"] - m["now"] == pytest.approx(585)
    w.price(c.h1, at + 20), w.ev.__dict__.update(_positions_at=0), w.step(3)
    assert [w.engine.get(i)["entry_rules"][0]["fired"] for i in ids] == [1, 1]


def test_a_formula_s_top_outlasts_a_restart_and_an_error_beside_it(w, c):
    n = w.nifty()
    w.price(n, 26000)
    i, _ = entered(w, c, "AND(1/(LTP(NIFTY)-26150)>-99, FALLFROMTOP(LTP(NIFTY)*1, 100))")  # the error comes first: the rest isn't worked out
    w.price(n, 26150), w.step(2)
    assert "#DIV/0!" in w.engine.get(i)["rules"][0]["error"]
    w.engine._save(), w.engine._load(), w.ev.state.clear(), w.ev.algo_vars.clear()
    w.price(n, 26050), w.step(4)
    assert w.state(i) == "done"


def test_another_contract_in_a_leg_is_not_a_fall(w, c):
    """The legs' premium together: when an ATM leg moves to another strike before entry its top begins again."""
    a = {"marks": {"LTP(LEG(1))": {"token": None}, "PNL()": {"token": None}, "NFO:X": {"token": 5}}, "id": "x", "legs": [w.leg(c.h1)], "rules": [], "entry_rules": [],
         "entry_trigger": {"when": "", "met": False}, "exit_trigger": {"when": "", "met": False}}
    a["legs"][0].update(side="BUY", lots=1)
    w.engine._set_contract(a, 0, c.h2, c.h2.strike)
    assert list(a["marks"]) == ["PNL()", "NFO:X"]


def test_percent_of_nothing_is_an_error_not_a_trigger(w, c):
    i, _ = entered(w, c, w.NEVER["when"])
    for f in ("FALLFROMTOP(0*LTP(NIFTY), 10, 0, percent)", "RISEFROMSTART(-LTP(NIFTY), 10, percent)", "FALLFROMTOP(LTP(NIFTY)*0, 1, 10, percent)"):
        w.quote(w.nifty())
        assert w.engine.test(i, f)["error"] == "#NUM!", f
    assert w.engine.test(i, "TOP((1=1))")["error"] == "#VALUE!" and w.engine.test(i, "TOP(NOSUCH THING)")["error"] == "#N/A"


def test_the_algo_s_own_p_and_l_from_its_legs(w, c):
    """A bought and a sold leg: the sum of their positions' P&L, and their gains, are the algo's."""
    w.price(c.s1, 100)
    i, at = entered(w, c, w.NEVER["when"], legs=[w.leg(c.h1), w.leg(c.s1, "SELL")])
    same = f"AND(ABS(PNL(LEG(1))+PNL(LEG(2))-ALGOPNL())<0.01, ABS(LEGGAIN(1)+LEGGAIN(2)-ALGOPNL())<0.01, ALGOPNL()<>0)"
    w.price(c.h1, at + 12), w.price(c.s1, 93), w.ev.__dict__.update(_positions_at=0), w.step(1)
    assert w.engine.test(i, same)["value"] is True


def test_a_leg_s_gain_is_of_its_whole_quantity(w, c):
    """Of every lot, and with what an order that cut the leg booked; its last value once closed."""
    i, at = entered(w, c, w.NEVER["when"], legs=[w.leg(c.h1, lots=3)])
    gain = lambda: w.ev.evaluate("LEGGAIN(1)", i)
    w.price(c.h1, at + 10), w.step(1)
    assert gain() == pytest.approx(10 * 3 * LOT)
    a = w.engine.get(i)
    w.engine._apply_delta(a, a["legs"][0], at + 10, -LOT)
    w.price(c.h1, at + 4), w.step(1)
    assert gain() == pytest.approx(10 * LOT + 4 * 2 * LOT) == w.view(i)["pnl"]
    w.engine._apply_delta(a, a["legs"][0], at + 4, -2 * LOT)
    w.engine._set_vars(a)
    assert gain() == pytest.approx(18 * LOT)


def test_a_leg_s_functions_and_the_algo_s_agree(w, c):
    """With one leg of several lots, the same numbers mean the same."""
    i, at = entered(w, c, w.NEVER["when"], legs=[w.leg(c.h1, lots=2)])
    for m in (3, 12, 9, 6, 5.9, -4, -11):
        w.price(c.h1, at + m), w.step(1)
        for f, x in (("TAKEPROFIT", "700"), ("STOPLOSS", "500"), ("TRAILSTOP", "780"), ("TRAILSTOP", "780, 1500"), ("TRAILSTOP", "780, 1600"), ("TRAILSTOP", "50, 1000, percent")):
            assert w.engine.test(i, f"{f}({x})")["value"] is w.engine.test(i, f"LEG{f}(1, {x})")["value"], (m, f, x)


# ------------------------------------------------------------------ the guide
def test_the_guide_has_every_function_and_its_formulas_work(w, c):
    page = re.sub(r'src="data:[^"]*"', "", (ROOT / "docs" / "algo-functions.html").read_text(encoding="utf-8"))
    codes = [html.unescape(x) for x in re.findall(r"<code[^>]*>(.*?)</code>", page)]
    assert not [f for f in FUNCS if (f in RETIRED) is any(re.search(rf"\b{f}\(", x) or x == f for x in codes)]
    legs = [w.leg(c.h1), w.leg(c.h2)]
    w.quote(c.h1, c.h2)
    for f in [html.unescape(x) for x in re.findall(r'<code class="x">(.*?)</code>', page)]:
        r = w.engine.test(None, f, "enter", legs)
        assert r["ok"] or r["error"] in ("#LOADING", "#N/A"), (f, r)
