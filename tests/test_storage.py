"""Watchlists, baskets and saved strategies, and the files they are kept in."""
import json
import os

import pytest

from backend import baskets, files, strategies, watchlists


@pytest.mark.parametrize("mod", [baskets, strategies, watchlists])
@pytest.mark.parametrize("bad", ['[{"id": "a"', "", '{"id": 1}', "\x00\x00\x00"])
def test_an_unreadable_file_is_kept_aside_not_written_over(w, mod, bad):
    mod.FILE.write_text(bad)
    mod._read()
    mod._write([])
    aside = mod.FILE.with_name(mod.FILE.name + ".corrupt-1")
    assert aside.read_text() == bad and mod._read() == []
    mod.FILE.write_text(bad)  # a second time
    mod._read()
    assert mod.FILE.with_name(mod.FILE.name + ".corrupt-2").exists() and aside.exists()


def test_a_crash_while_saving_keeps_the_last_file(w, monkeypatch):
    baskets.create("one", [])
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("power cut")))
    with pytest.raises(OSError):
        baskets.create("two", [])
    monkeypatch.undo()
    assert [b["name"] for b in baskets.all_baskets()] == ["one"]


def test_a_file_that_cannot_be_opened_is_not_taken_for_empty(w, monkeypatch):
    baskets.create("one", [])
    monkeypatch.setattr(type(baskets.FILE), "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError("in use")))
    with pytest.raises(PermissionError):
        baskets.create("two", [])
    monkeypatch.undo()
    assert [b["name"] for b in baskets.all_baskets()] == ["one"]


def test_a_file_busy_for_a_moment_is_retried(w, monkeypatch):
    baskets.create("one", [])
    real, left = os.replace, [2]

    def busy(a, b):
        if left[0]:
            left[0] -= 1
            raise PermissionError("in use")
        return real(a, b)
    monkeypatch.setattr(os, "replace", busy)
    baskets.create("two", [])
    assert [b["name"] for b in baskets.all_baskets()] == ["one", "two"]


def test_non_ascii_text_survives(w):
    p = baskets.FILE.with_name("x.json")
    files.write_json(p, [{"name": "नमस्ते ₹"}])
    assert files.read_json(p, list) == [{"name": "नमस्ते ₹"}]


# ------------------------------------------------------------------ watchlists
def test_watchlists(w):
    assert [x["id"] for x in watchlists.all_lists()] == ["indices", "favourites"]
    a = watchlists.create("  " + "x" * 60)
    assert a["name"] == "x" * 38 or len(a["name"]) == 40
    assert watchlists.create("   ")["name"] == "Watchlist"
    watchlists.add_key(a["id"], "TCS|EQ"), watchlists.add_key(a["id"], "TCS|EQ")
    assert watchlists.add_key(a["id"], "INFY|EQ")["keys"] == ["TCS|EQ", "INFY|EQ"]
    assert watchlists.remove_key(a["id"], "NOPE")["keys"] == ["TCS|EQ", "INFY|EQ"]
    assert watchlists.remove_key(a["id"], "TCS|EQ")["keys"] == ["INFY|EQ"]
    assert watchlists.rename(a["id"], "  ")["name"] == a["name"]  # an empty name changes nothing
    watchlists.delete(a["id"])
    for fn in (watchlists.delete, lambda i: watchlists.rename(i, "x"), lambda i: watchlists.add_key(i, "x"), lambda i: watchlists.remove_key(i, "x")):
        with pytest.raises(KeyError):
            fn(a["id"])


def test_every_list_can_be_deleted_and_stays_deleted(w):
    for x in watchlists.all_lists():
        watchlists.delete(x["id"])
    assert watchlists.all_lists() == []


def test_the_defaults_are_not_changed_by_an_edit(w):
    watchlists.add_key("indices", "TCS|EQ")
    watchlists.FILE.unlink()
    assert "TCS|EQ" not in watchlists.all_lists()[0]["keys"]


# ------------------------------------------------------------------ baskets
ITEM = {"side": "buy", "qty": 65, "order_type": "limit", "price": 100.05, "product": "nrml"}


def test_a_basket_item_is_checked(w):
    o, idx = w.opt(26000), w.nifty()
    got = baskets.clean_item(ITEM, o)
    assert got == {"key": o.key, "side": "BUY", "qty": 65, "product": "NRML", "order_type": "LIMIT", "price": 100.05, "trigger_price": 0}
    for change, why in (({"side": "HOLD"}, "side"), ({"order_type": "ICEBERG"}, "order type"), ({"product": "BO"}, "product"), ({"qty": 0}, "lot size"),
                        ({"qty": 66}, "lot size"), ({"qty": -65}, "lot size"), ({"price": 0}, "price required"), ({"price": 100.03}, "multiple of"),
                        ({"price": float("nan")}, "finite"), ({"order_type": "SL"}, "trigger price required"), ({"order_type": "SL-M"}, "trigger price")):
        with pytest.raises(baskets.BasketError, match=why):
            baskets.clean_item({**ITEM, **change}, o)
    with pytest.raises(baskets.BasketError, match="not tradable"):
        baskets.clean_item(ITEM, idx)


def test_prices_an_order_type_does_not_use_are_dropped(w):
    got = baskets.clean_item({**ITEM, "order_type": "MARKET", "trigger_price": 90}, w.opt(26000))
    assert got["price"] == got["trigger_price"] == 0


def test_a_basket_holds_at_most_50(w):
    it = baskets.clean_item(ITEM, w.opt(26000))
    b = baskets.create("b", [it] * 49)
    baskets.add_items(b["id"], [it])
    with pytest.raises(baskets.BasketError, match="at most 50"):
        baskets.add_items(b["id"], [it])
    assert len(baskets.get(b["id"])["items"]) == 50
    assert baskets.update(b["id"], None, [])["name"] == "b"
    assert baskets.update(b["id"], "c", None)["items"] == []
    baskets.delete(b["id"])
    assert baskets.get(b["id"]) is None
    with pytest.raises(KeyError):
        baskets.delete(b["id"])


# ------------------------------------------------------------------ strategies
LEG = {"side": "buy", "kind": "ce", "expiry": "2026-12-29", "strike": 26000, "lots": 1, "entry": 100}


def test_a_strategy_is_checked():
    s = strategies.clean(" ", "NIFTY", [LEG, {**LEG, "kind": "FUT", "strike": 1}])
    assert s["name"] == "Strategy" and s["legs"][0]["strike"] == 26000 and s["legs"][1]["strike"] is None and s["legs"][0]["on"] is True
    for change, why in (({"kind": "XX"}, "type"), ({"side": ""}, "side"), ({"expiry": "29-12-2026"}, "expiry"), ({"expiry": None}, "expiry"),
                        ({"strike": None}, "strike"), ({"lots": 1.5}, "whole"), ({"lots": 0}, "whole"), ({"lots": None}, "whole"), ({"entry": -1}, "0 or more"),
                        ({"entry": "abc"}, "number"), ({"entry": float("inf")}, "number"), ({"iv": 0}, "IV"), ({"iv": 6}, "IV"), ({"exit": -1}, "exit price")):
        with pytest.raises(strategies.StrategyError, match=why):
            strategies.clean("s", "NIFTY", [{**LEG, **change}])
    for legs, why in (([], "no legs"), ([LEG] * 31, "at most 30")):
        with pytest.raises(strategies.StrategyError, match=why):
            strategies.clean("s", "NIFTY", legs)
    with pytest.raises(strategies.StrategyError, match="underlying"):
        strategies.clean("s", "", [LEG])


def test_lots_that_are_not_a_number_are_refused_not_a_crash():
    for lots in (float("nan"), float("inf")):
        with pytest.raises(strategies.StrategyError):
            strategies.clean("s", "NIFTY", [{**LEG, "lots": lots}])


def test_strategies_are_kept_changed_and_deleted(w):
    s = strategies.create(strategies.clean("s", "NIFTY", [LEG]))
    assert strategies.update(s["id"], strategies.clean("t", "NIFTY", [LEG, LEG]))["name"] == "t"
    assert len(json.loads(strategies.FILE.read_text())[0]["legs"]) == 2
    strategies.delete(s["id"])
    for fn in (lambda: strategies.delete(s["id"]), lambda: strategies.update(s["id"], {})):
        with pytest.raises(KeyError):
            fn()
