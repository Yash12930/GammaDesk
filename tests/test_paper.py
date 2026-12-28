"""The paper broker: fills, order types, positions and P&L."""
import json

import pytest

from backend import paper
from backend.providers import ProviderError


def place(w, inst, side="BUY", qty=None, ot="MARKET", price=0, trig=0, product="NRML"):
    return w.broker.place_order(inst, side, qty or inst.lot_size, ot, price, trig, product)


def test_market_fills_at_the_ltp(w):
    o = w.opt(26000)
    w.price(o, 100)
    r = w.row(place(w, o))
    assert (r["status"], r["avg_price"], r["filled_qty"]) == ("COMPLETE", 100, 65)
    assert w.held() == {o.symbol: 65}


def test_market_without_a_price_is_rejected_and_kept_in_the_book(w):
    o = w.opt(26000)
    with pytest.raises(ProviderError, match="no live price"):
        place(w, o)
    assert w.broker.orders()[0]["status"] == "REJECTED" and not w.held()


@pytest.mark.parametrize("side,limit,fills", [("BUY", 101, True), ("BUY", 100, True), ("BUY", 99, False),
                                              ("SELL", 99, True), ("SELL", 100, True), ("SELL", 101, False)])
def test_limit_through_the_market_fills_at_the_market(w, side, limit, fills):
    o = w.opt(26000)
    w.price(o, 100)
    r = w.row(place(w, o, side, ot="LIMIT", price=limit))
    assert r["status"] == ("COMPLETE" if fills else "OPEN")
    assert r["avg_price"] == (100 if fills else 0)


def test_a_resting_limit_fills_at_its_own_price(w):
    o = w.opt(26000)
    w.price(o, 100)
    r = w.row(place(w, o, ot="LIMIT", price=95))
    w.price(o, 95.05)
    assert r["status"] == "OPEN"
    w.price(o, 90)
    assert (r["status"], r["avg_price"]) == ("COMPLETE", 95)


def test_a_limit_waits_when_there_is_no_price_yet(w):
    o = w.opt(26000)
    r = w.row(place(w, o, ot="LIMIT", price=95))
    assert r["status"] == "OPEN"


@pytest.mark.parametrize("ot", ["SL", "SL-M"])
@pytest.mark.parametrize("side,trig,limit,before,after", [("BUY", 110, 112, 109.95, 111), ("SELL", 90, 88, 90.05, 89)])
def test_stop_orders_wait_for_their_trigger(w, ot, side, trig, limit, before, after):
    o = w.opt(26000)
    w.price(o, 100)
    r = w.row(place(w, o, side, ot=ot, price=limit if ot == "SL" else 0, trig=trig))
    assert r["status"] == "TRIGGER PENDING"
    w.price(o, before)
    assert r["status"] == "TRIGGER PENDING"
    w.price(o, after)
    assert r["status"] == "COMPLETE" and r["avg_price"] == (limit if ot == "SL" else after)


def test_a_triggered_stop_limit_that_gapped_past_its_limit_rests(w):
    o = w.opt(26000)
    w.price(o, 100)
    r = w.row(place(w, o, ot="SL", price=112, trig=110))
    w.price(o, 120)
    assert r["status"] == "OPEN"          # triggered, but the limit is 112
    w.price(o, 105)
    assert r["status"] == "COMPLETE" and r["avg_price"] == 112


def test_cancel(w):
    o = w.opt(26000)
    w.price(o, 100)
    oid = place(w, o, ot="LIMIT", price=50)
    w.broker.cancel_order(oid)
    w.price(o, 40)
    assert w.row(oid)["status"] == "CANCELLED" and not w.held()
    for bad, why in ((oid, "CANCELLED"), ("nope", "not found")):
        with pytest.raises(ProviderError, match=why):
            w.broker.cancel_order(bad)


def test_above_the_freeze_quantity_is_refused(w):
    o = w.opt(26000)
    w.price(o, 100)
    place(w, o, qty=1755)
    with pytest.raises(ProviderError, match="freeze limit"):
        place(w, o, qty=1755 + 65)


def pos(w):
    return w.broker.positions()[0]


def test_positions_average_reduce_close_and_flip(w):
    o = w.opt(26000)
    w.hold(o, 65, price=100), w.hold(o, 65, price=110)
    w.price(o, 120)
    assert (pos(w)["qty"], pos(w)["avg_price"], pos(w)["pnl"]) == (130, 105, 1950)
    w.hold(o, -65, price=125)                     # reduce: the average stays
    assert (pos(w)["qty"], pos(w)["avg_price"], pos(w)["realised"], pos(w)["pnl"]) == (65, 105, 1300, 1300 + 975)
    w.hold(o, -130, price=115)                    # flip: the rest opened there
    assert (pos(w)["qty"], pos(w)["avg_price"], pos(w)["realised"]) == (-65, 115, 1950)
    assert pos(w)["pnl"] == 1950 - 325
    w.hold(o, 65, price=115)                      # flat, the P&L stays
    assert (pos(w)["qty"], pos(w)["avg_price"], pos(w)["pnl"]) == (0, 0, 1950)


def test_a_short_earns_when_the_price_falls(w):
    o = w.opt(26000)
    w.hold(o, -65, price=100)
    w.price(o, 90)
    assert pos(w)["pnl"] == 650


def test_products_are_separate_positions(w):
    o = w.opt(26000)
    w.hold(o, 65, "NRML", 100), w.hold(o, -65, "MIS", 100)
    assert sorted((p["product"], p["qty"]) for p in w.broker.positions()) == [("MIS", -65), ("NRML", 65)]


def test_mcx_pnl_uses_the_multiplier(w):
    f = w.fut("CRUDEOIL")
    w.hold(f, 1, price=5450)
    w.price(f, 5451)
    assert pos(w)["pnl"] == 100


def test_state_survives_a_restart(w):
    o = w.opt(26000)
    w.price(o, 100)
    place(w, o), place(w, o, ot="LIMIT", price=50)
    again = paper.PaperBroker(w.hub)
    w.hub.on_flush.remove(again._on_ticks)
    assert again.orders() == w.broker.orders() and again.positions() == w.broker.positions()


def test_an_unreadable_state_file_is_not_thrown_away(w):
    paper.STATE_FILE.write_text('{"orders": [{"id": "A"')   # cut short by a crash
    again = paper.PaperBroker(w.hub)
    w.hub.on_flush.remove(again._on_ticks)
    assert again.orders() == []
    again.reset()                                            # the next save
    kept = [p for p in paper.STATE_FILE.parent.iterdir() if "corrupt" in p.name]
    assert kept and kept[0].read_text().startswith('{"orders": [{"id": "A"')
    assert json.loads(paper.STATE_FILE.read_text()) == {"orders": [], "fills": []}
