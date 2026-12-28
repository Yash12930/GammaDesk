"""Algos across a restart, a crash, a damaged file, and the server stopping."""
import json
import threading
import time

import pytest
from conftest import real_wait

from backend import algos


@pytest.fixture
def c(w):
    class C:
        s, h, h2 = w.opt(26050), w.opt(26150), w.opt(26250)
    w.quote(w.nifty(), C.s, C.h, C.h2)
    w.price(w.nifty(), 26000)
    return C


# ------------------------------------------------------------------ restart
def test_a_running_algo_goes_on_after_a_restart(w, c):
    i = w.algo([w.leg(c.h)], [w.rule("LTP(NIFTY)>26100")])
    w.step(3)
    w.restart()
    assert w.state(i) == "running" and "Server restarted" in w.log(i)
    n = len(w.sent)
    w.price(w.nifty(), 26150), w.step(4)
    assert w.state(i) == "done" and not w.held() and len(w.sent) == n + 1


def test_every_state_survives(w, c):
    ids = [w.make([w.leg(c.h)]), w.algo([w.leg(c.h)], [w.NEVER], [w.rule("LTP(NIFTY)>27000", "enter")]), w.algo([w.leg(c.s, order_type="LIMIT", price=0.05)], [w.NEVER]), w.algo([w.leg(c.h2)], [w.NEVER])]
    w.step(3)
    ids.append(w.alert([w.rule("LTP(NIFTY)>27000", "alert")], [w.leg(c.h)]))
    before = {i: {k: v for k, v in w.view(i).items() if k != "log"} for i in ids}
    assert [before[i]["state"] for i in ids] == ["draft", "waiting", "entering", "running", "running"]
    w.restart()
    assert {i: {k: v for k, v in w.view(i).items() if k != "log"} for i in ids} == before
    w.step(3)
    assert [w.state(i) for i in ids] == ["draft", "waiting", "entering", "running", "running"] and len(w.sent) == 2


def test_an_exit_under_way_is_finished_not_doubled(w, c):
    i = w.algo([w.leg(c.h)], [w.NEVER])
    w.step(3)
    w.on(c.h, "SELL", "rest", None)
    w.engine.exit_now(i), w.step(1)
    assert w.legs(i) == ["exiting"]
    w.restart()
    w.fill(w.open_orders()[0]["id"]), w.step(4)
    assert w.state(i) == "done" and not w.held() and w.sides().count(("SELL", c.h.symbol)) == 1


def test_a_restart_between_the_exit_rule_and_the_exit(w, c):
    i = w.algo([w.leg(c.h)], [w.NEVER])
    w.step(3)
    w.engine.exit_now(i)  # exiting, nothing sent yet: that it is still to do isn't kept on disk
    w.restart()
    w.step(5)
    assert w.state(i) == "done" and not w.held()


def test_the_server_dies_while_orders_go_out(w, c, during):
    w.on(c.h2, "BUY", "rest")
    i = w.algo([w.leg(c.s, "SELL"), w.leg(c.h), w.leg(c.h2)], [w.NEVER])
    raw = []
    during(lambda: w.open_orders(), lambda: (w.engine._save(), raw.append(w.engine.state_file.read_text(encoding="utf-8")), w.engine.stop(i)))
    w.step(1)
    w.engine.state_file.write_text(raw[0], encoding="utf-8")
    e = w.engine
    w.engine = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, 1.0, state_file=e.state_file)
    a = w.engine.get(i)
    assert w.legs(i) == ["unsent", "entering", "entering"] and not a["sending"] and a["log"][0]["level"] == "error"
    w.step(3)
    assert w.state(i) == "stopped" and w.legs(i) == ["unsent", "open", "error"] and ("SELL", c.s.symbol) not in w.sides()


# ------------------------------------------------------------------ the file
def files(w):
    return sorted(p.name for p in w.engine.state_file.parent.iterdir() if p.name.startswith("algos"))


def test_a_damaged_file_falls_back_to_the_backup(w, c):
    i = w.make([w.leg(c.h)], name="one")
    w.engine.update(i, {"name": "two"})
    f = w.engine.state_file
    f.write_text('[{"id": "x"', encoding="utf-8")
    e = w.engine
    new = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, 1.0, state_file=f)
    assert [a["id"] for a in new.algos] == [i] and "algos.json.corrupt-1" in files(w)
    f.write_text("{}", encoding="utf-8"), f.with_name("algos.json.bak").write_text("", encoding="utf-8")
    new = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, 1.0, state_file=f)
    assert new.algos == [] and {"algos.json.corrupt-1", "algos.json.corrupt-2", "algos.json.bak.corrupt-1"} <= set(files(w))


def test_a_damaged_file_that_cannot_be_set_aside_is_never_written_over(w, c, monkeypatch):
    f = w.engine.state_file
    f.write_text("broken", encoding="utf-8")
    e = w.engine
    no = lambda *a: (_ for _ in ()).throw(OSError("locked"))
    monkeypatch.setattr(algos.os if hasattr(algos, "os") else __import__("os"), "replace", no)
    monkeypatch.setattr(__import__("shutil"), "copyfile", no)
    new = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, 1.0, state_file=f)
    monkeypatch.undo()
    new.create({"name": "x", "mode": "enter", "legs": [], "rules": []})
    assert f.read_text(encoding="utf-8") == "broken"


def test_a_save_that_fails_breaks_nothing(w, c, monkeypatch):
    i = w.algo([w.leg(c.h)], [w.NEVER])
    monkeypatch.setattr(__import__("os"), "replace", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    w.step(3)
    assert w.state(i) == "running"


def test_the_log_keeps_its_last_200(w, c):
    i = w.make([w.leg(c.h)])
    for n in range(250):
        w.engine._log(w.engine.get(i), f"m{n}", save=False)
    assert len(w.engine.get(i)["log"]) == 200 and w.engine.get(i)["log"][0]["msg"] == "m249"


# ------------------------------------------------------------------ files from before
def old(w, c, **k):
    leg = {"token": c.h.token, "symbol": c.h.symbol, "exchange": "NFO", "kind": "CE", "lot_size": 65, "multiplier": 1, "side": "BUY", "lots": 1, "qty": 65, "entry_price": None, "exit_price": None, "status": "pending",
           "entry_order": None, "exit_order": None, "exit_tries": 0, "note": "", "group": "A"}
    a = {"id": "old1", "name": "old", "mode": "enter", "state": "draft", "product": "NRML", "legs": [leg], "pnl": 0, "peak": None, "realised": 0, "exit_reason": None, "started": None, "ended": None, **k}
    w.engine.state_file.write_text(json.dumps([a]), encoding="utf-8")
    e = w.engine
    w.engine = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, 1.0, state_file=e.state_file)
    return w.engine.get("old1")


@pytest.mark.parametrize("entry,when", [({"type": "time", "time": "9:20"}, 'TIME() >= "9:20"'), ({"type": "cross_above", "level": 26150.25}, 'CROSSUP(LTP("NIFTY"), 26150.25)'), ({"type": "cross_below", "level": 0, "symbol": "TCS"}, 'CROSSDOWN(LTP("TCS"), 0)'),
                                        ({"type": "expr", "expr": " 1=1 "}, "1=1"), ({"type": "pnl_above", "pnl": -5}, "ALGOPNL() > -5"), ({"type": "pnl_below", "pnl": 5, "scope": "A"}, "ALGOPNL() < 5"), ({"type": "now"}, None), ({"type": "cross_above", "level": ""}, None)])
def test_old_entry_types(w, c, entry, when):
    a = old(w, c, entry=entry)
    assert [r["when"] for r in a["entry_rules"]] == ([when] if when else []) and "entry" not in a and "group" not in a["legs"][0]
    assert ("Not carried over" in w.log("old1")) == ("scope" in entry)


def test_old_exits(w, c):
    on = lambda **k: {"on": True, **k}
    a = old(w, c, exits={"target": on(value=500), "stoploss": on(value=-300), "floor": on(value=-10), "trail": on(activate=100, trail=50), "time": on(at="15:15"), "spot": on(above=27000, below="", symbol=None), "expr": on(expr="1=2"), "leg_sl": on(value=1),
                         "compare": on(), })
    assert [r["when"] for r in a["rules"]] == ["ALGOPNL() >= 500", "ALGOPNL() <= -300", "ALGOPNL() < -10", "AND(ALGOPEAK() >= 100, ALGOPNL() <= ALGOPEAK() - 50)", 'TIME() >= "15:15"', 'LTP("NIFTY") >= 27000', "1=2"]
    assert w.log("old1").count("Not carried over") == 2
    w.engine.start("old1"), w.step(3)
    assert w.held() == {c.h.symbol: 65}


def test_an_old_watch_only_algo_is_an_alert(w, c):
    a = old(w, c, mode="watch", rules=[{**w.rule("LTP(NIFTY)>26100"), "times": 1, "fired": 0, "armed": True, "actions": [], "basket": "", "stop": False}])
    assert a["rules"][0]["then"] == "alert" and a["rules"][0]["stop"]
    w.engine.start("old1"), w.price(w.nifty(), 26150), w.step(2)
    assert w.state("old1") == "done" and not w.sent


def test_the_old_monitor_mode(w, c):
    a = old(w, c, mode="monitor", rules=[])
    assert a["mode"] == "enter" and a["legs"][0]["held"]


def test_an_order_id_from_before_slicing(w, c):
    i = w.algo([w.leg(c.h, order_type="LIMIT", price=0.05)], [w.NEVER])
    w.step(2)
    l = w.engine.get(i)["legs"][0]
    l["entry_order"] = l["entry_order"][0]
    w.restart()
    w.fill(l["entry_order"], price=50), w.step(3)
    assert w.state(i) == "running" and w.engine.get(i)["legs"][0]["entry_price"] == 50


# ------------------------------------------------------------------ the server stopping
def test_stopping_finishes_an_exit_and_leaves_the_rest(w, c, monkeypatch):
    i, j = w.algo([w.leg(c.h)], [w.NEVER]), w.algo([w.leg(c.h2)], [w.NEVER])
    w.step(3)
    w.on(c.h, "SELL", "rest", None)
    w.engine.exit_now(i)
    w.engine.start_loop()
    assert real_wait(lambda: w.open_orders())
    out, step, asked = [], w.engine.step, []

    def stopping_step(states):  # j's rule turns TRUE only once it is stopping: not acted on
        if states == ("exiting",) and not w.engine._steps:
            w.engine.get(j)["rules"][0]["when"] = "1=1"
            asked.append(states)
        step(states)
    monkeypatch.setattr(w.engine, "step", stopping_step)
    t = threading.Thread(target=lambda: out.extend(w.engine.close(time.time() + 60)))
    t.start(), t.join(20)
    assert asked and not t.is_alive() and w.state(i) == "done" and w.held() == {c.h2.symbol: 65} and [a["id"] for a in out] == [j]
    assert {a["id"]: a["state"] for a in json.loads(w.engine.state_file.read_text(encoding="utf-8"))} == {i: "done", j: "running"}


def test_stopping_gives_up_at_the_deadline(w, c):
    i = w.algo([w.leg(c.h)], [w.NEVER])
    w.step(3)
    w.on(c.h, "SELL", "rest")
    w.engine.exit_now(i)
    w.engine.start_loop()
    t0 = time.time()
    try:
        left = w.engine.close(t0 + 5)
        assert [a["id"] for a in left] == [i] and time.time() - t0 < 60
    finally:
        with w.engine.lock:
            w.engine.get(i)["state"] = "stopped"
        assert real_wait(w.engine._loop_over.is_set)


def test_a_later_view_has_a_higher_number(w, c):
    """Also after a restart: the page drops a view older than the one it has."""
    i = w.make([w.leg(c.h)])
    a, b = w.engine.list()[0]["seq"], w.engine.view(w.engine.get(i))["seq"]
    w.clock.go(1)
    assert a < b < w.restart().list()[0]["seq"] < 2 ** 53
