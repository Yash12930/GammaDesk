"""Several orders sent as one (backend/batch.py), against a scripted broker."""
import itertools
import random
from types import SimpleNamespace

import pytest

from backend import batch as B


def inst(tok, sym, kind, lot=75):
    return SimpleNamespace(token=tok, symbol=sym, kind=kind, lot_size=lot, name="NIFTY")


CE1, CE2, PE1, PE2 = inst(1, "CE1", "CE"), inst(2, "CE2", "CE"), inst(3, "PE1", "PE"), inst(4, "PE2", "PE")
FUT, EQ = inst(5, "FUT", "FUT"), inst(6, "EQ", "EQ", 1)
PRICE = {"CE1": 100, "CE2": 50, "PE1": 90, "PE2": 40, "FUT": 26000, "EQ": 10}


def O(i, side, qty=75, t="MARKET", px=0.0, trg=0.0, prod="NRML", **k):
    return dict(inst=i, target=i, side=side, qty=qty, order_type=t, price=px, trigger_price=trg, product=prod, **k)


class IO:
    """rules: {(symbol, side): [what happens to each try]}, the last one repeating: fill | refuse | reject | rest | part:N |
    lost (unknown, not placed) | ghost (unknown, placed and filled) | ghost-rest | cxl | trig | late:N (fills after N s)"""

    def __init__(self, clock, rules=None, held=None, cap=None, lag=0, bad_held=0, no_book=0):
        self.clock, self.rules, self.pos, self.cap = clock, rules or {}, dict(held or {}), cap
        self.start, self.lag, self.bad_held, self.no_book = dict(self.pos), lag, bad_held, no_book
        self.o, self.hist, self.nth, self.tags, self.reads, self.naked, self.cancels_fail = {}, [], {}, {}, 0, 0, 0

    def fill(self, o, q):
        o["filled_qty"] += q
        o["avg_price"] = PRICE[o["sym"]]
        k = (o["tok"], o["prod"])
        self.pos[k] = self.pos.get(k, 0) + (q if o["side"] == "BUY" else -q)
        self.hist.append(("fill", o["side"], o["sym"], q))
        short = sum(-v for (t, _), v in self.pos.items() if v < 0 and t in (1, 3, 5))
        self.naked = max(self.naked, short - sum(v for v in self.pos.values() if v > 0))

    def place(self, v, q):
        sym = v["inst"].symbol
        k = (sym, v["side"])
        n = self.nth[k] = self.nth.get(k, 0) + 1
        b = self.rules.get(k, ["fill"])
        b = b[min(n, len(b)) - 1]
        self.hist.append(("place", v["side"], sym, q, v["order_type"], v["price"], self.clock_now()))
        if b == "refuse":
            raise B.Refused("margin")
        if b == "lost":
            raise B.Unclear("status unknown", "nowhere")
        oid = f"o{len(self.o) + 1}"
        o = self.o[oid] = dict(status="OPEN", filled_qty=0, avg_price=0, message="", sym=sym, tok=v["target"].token, side=v["side"],
                               prod=v["product"], qty=q)
        if b in ("fill", "ghost"):
            self.fill(o, q)
            o["status"] = "COMPLETE"
        elif b == "reject":
            o.update(status="REJECTED", message="RMS: margin")
        elif b == "cxl":
            o["status"] = "CANCELLED"
        elif b.startswith("part:"):
            self.fill(o, int(b[5:]))
        elif b == "trig":
            o["status"] = "TRIGGER PENDING"
        elif b.startswith("late:"):
            o["due"] = self.clock_now() + float(b[5:])
        if b.startswith("ghost"):
            self.tags["T" + oid] = oid
            raise B.Unclear("status unknown", "T" + oid)
        return oid

    def clock_now(self):
        return B.time.time()

    def find(self, tag):
        return self.tags.get(tag)

    def book(self):
        if self.no_book:
            self.no_book -= 1
            raise RuntimeError("down")
        for o in self.o.values():
            if o["status"] == "OPEN" and o.get("due", 1e18) <= self.clock_now():
                self.fill(o, o["qty"])
                o["status"] = "COMPLETE"
        return {k: dict(v) for k, v in self.o.items()}

    def cancel(self, oid):
        if self.cancels_fail:
            self.cancels_fail -= 1
            raise RuntimeError("down")
        o = self.o[oid]
        if o["status"] not in ("OPEN", "TRIGGER PENDING"):
            raise B.Refused("final")
        o["status"] = "CANCELLED"
        self.hist.append(("cancel", o["side"], o["sym"]))

    def held(self):
        self.reads += 1
        if self.bad_held:
            self.bad_held -= 1
            raise RuntimeError("down")
        if self.lag and self.reads > 1:
            self.lag -= 1
            return dict(self.start)
        return dict(self.pos)

    def slices(self, v):
        c, q = self.cap or v["qty"], v["qty"]
        return [c] * (q // c) + ([q % c] if q % c else [])

    # what a test looks at
    sent = property(lambda self: [h[1:3] for h in self.hist if h[0] == "place"])
    now = property(lambda self: {t: v for (t, _), v in self.pos.items() if v})
    live = property(lambda self: [o for o in self.o.values() if o["status"] in ("OPEN", "TRIGGER PENDING")])


@pytest.fixture
def run(clock, monkeypatch):
    monkeypatch.setattr(B, "_nap", clock.go)

    def go(orders, rules=None, wait=5.0, on=lambda: True, **k):
        io = k.pop("io", None) or IO(clock, rules, **k)
        log = []
        r = B.Batch(io, orders, wait, go=on, say=lambda m, level="info", kind=None: log.append(m)).run()
        return SimpleNamespace(outcome=r["outcome"], why=r["why"], rows=r["rows"], st=[x["status"] for x in r["rows"]], io=io, log=log)
    return go


CONDOR = [O(CE1, "SELL"), O(PE1, "SELL"), O(CE2, "BUY"), O(PE2, "BUY")]
SPREAD = {(1, "NRML"): -75, (2, "NRML"): 75}  # held: short CE1, long CE2


# ------------------------------------------------------------------ getting in
def test_the_hedges_go_first(run):
    r = run(CONDOR)
    assert r.outcome == "placed" and r.st == ["filled"] * 4 and r.io.naked == 0
    assert r.io.sent == [("BUY", "CE2"), ("BUY", "PE2"), ("SELL", "CE1"), ("SELL", "PE1")]


@pytest.mark.parametrize("how", ["refuse", "reject"])
def test_the_last_leg_is_tried_three_times(run, how):
    r = run(CONDOR, {("PE1", "SELL"): [how, how, "fill"]})
    assert r.outcome == "placed" and r.io.sent.count(("SELL", "PE1")) == 3 and r.io.now[3] == -75
    at = [h[6] for h in r.io.hist if h[:3] == ("place", "SELL", "PE1")]
    assert all(b - a >= B.RETRY_GAP for a, b in zip(at, at[1:]))


@pytest.mark.parametrize("how", ["refuse", "reject"])
def test_three_refusals_take_everything_back_shorts_first(run, how):
    r = run(CONDOR, {("PE1", "SELL"): [how]})
    h = [x[:4] for x in r.io.hist]
    assert r.outcome == "undone" and not r.io.now and r.io.sent.count(("SELL", "PE1")) == 3 and r.io.naked == 0
    assert h.index(("fill", "BUY", "CE1", 75)) < h.index(("fill", "SELL", "CE2", 75))
    assert r.st == ["reversed", "failed", "reversed", "reversed"]


@pytest.mark.parametrize("how", ["refuse", "reject"])
def test_no_short_without_its_hedge(run, how):
    r = run(CONDOR, {("PE2", "BUY"): [how]})
    assert not r.io.now and r.st == ["not sent", "not sent", "reversed", "failed"]
    assert ("SELL", "CE1") not in r.io.sent and ("SELL", "PE1") not in r.io.sent


def test_a_hedge_that_does_not_fill_in_time(run):
    r = run(CONDOR, {("PE2", "BUY"): ["rest"]})
    assert not r.io.now and not r.io.live and r.st == ["not sent", "not sent", "reversed", "cancelled"] and "not filled in 5 seconds" in r.why


def test_a_hedge_that_fills_just_in_time(run):
    r = run(CONDOR, {("PE2", "BUY"): ["late:4.5"]})
    assert r.outcome == "placed" and r.io.naked == 0 and r.st == ["filled"] * 4


def test_a_hedge_filling_as_it_is_cancelled_is_sold_back(run):
    io_rules = {("PE2", "BUY"): ["late:5.3"]}
    r = run(CONDOR, io_rules)
    assert r.outcome in ("placed", "undone") and r.io.naked == 0 and not r.io.live
    assert r.outcome == "placed" or not r.io.now


def test_a_partly_filled_hedge_is_not_enough(run):
    r = run(CONDOR, {("PE2", "BUY"): ["part:25"]})
    assert r.outcome == "undone" and not r.io.now and r.rows[3]["reversed"] == 25 and ("SELL", "PE1") not in r.io.sent


def test_a_resting_short_is_cancelled_when_the_last_fails(run):
    r = run(CONDOR, {("CE1", "SELL"): ["rest"], ("PE1", "SELL"): ["refuse"]})
    assert r.st[0] == "cancelled" and not r.io.now and not r.io.live


def test_a_partly_filled_short_is_bought_back(run):
    r = run(CONDOR, {("CE1", "SELL"): ["part:25"], ("PE1", "SELL"): ["refuse"]})
    assert r.st[0] == "reversed" and r.rows[0]["reversed"] == 25 and not r.io.now


# ------------------------------------------------------------------ taking back that goes wrong
def test_a_short_that_cannot_be_bought_back_keeps_its_hedges(run):
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"], ("CE1", "BUY"): ["refuse"]})
    assert r.outcome == "stuck" and r.st == ["open", "failed", "open", "open"] and r.io.now == {1: -75, 2: 75, 4: 75} and r.io.naked == 0
    assert any("hedge" in m for m in r.log)


@pytest.mark.parametrize("tries", [["rest", "rest", "fill"], ["part:25", "fill"], ["reject", "fill"], ["refuse", "reject", "fill"]])
def test_buying_back_is_tried_again_and_never_too_much(run, tries):
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"], ("CE1", "BUY"): tries})
    assert r.outcome == "undone" and not r.io.now


def test_a_bought_leg_that_cannot_be_sold_back(run):
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"], ("CE2", "SELL"): ["refuse"]})
    assert r.outcome == "stuck" and r.io.now == {2: 75} and r.st == ["reversed", "failed", "open", "reversed"]


def test_an_order_of_unknown_fate_is_never_sent_again(run):
    r = run(CONDOR, {("PE1", "SELL"): ["lost"]})
    assert r.outcome == "stuck" and r.io.sent.count(("SELL", "PE1")) == 1 and r.st[1] == "unknown"
    assert r.io.now == {2: 75, 4: 75}  # its hedge stays, the known short is closed


@pytest.mark.parametrize("how", ["ghost", "ghost-rest"])
def test_an_order_of_unknown_fate_is_found_by_its_tag(run, how):
    r = run(CONDOR, {("PE1", "SELL"): [how]})
    assert r.outcome == "undone" and not r.io.now and not r.io.live and r.io.sent.count(("SELL", "PE1")) == 1


def test_a_reversal_of_unknown_fate_is_not_doubled(run):
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"], ("CE1", "BUY"): ["ghost", "fill"]})
    assert r.io.pos[(1, "NRML")] == 0 and r.io.sent.count(("BUY", "CE1")) == 1
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"], ("CE1", "BUY"): ["lost", "fill"]})
    assert r.outcome == "stuck" and r.io.sent.count(("BUY", "CE1")) == 1 and r.io.now[2] == 75


def test_one_cancelled_by_hand_is_not_sent_again(run):
    r = run(CONDOR, {("PE1", "SELL"): ["cxl"]})
    assert r.io.sent.count(("SELL", "PE1")) == 1 and not r.io.now and "cancelled at the broker" in r.why


def test_positions_that_lag(run):
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"]}, lag=2)
    assert r.outcome == "undone" and not r.io.now
    r = run(CONDOR, {("PE1", "SELL"): ["refuse"]}, lag=99)  # they never show the short
    assert r.outcome == "stuck" and r.io.now[2] == 75


def test_positions_that_cannot_be_read(run, clock):
    io = IO(clock, bad_held=3)
    with pytest.raises(B.NothingSent):
        run(CONDOR, io=io)
    assert not io.sent
    assert run(CONDOR, bad_held=2).outcome == "placed"


def test_the_order_book_down(run):
    r = run(CONDOR, no_book=10 ** 6)
    assert r.outcome == "stuck" and all(s == "BUY" for s, _ in r.io.sent)
    r = run(CONDOR, no_book=3)
    assert r.outcome == "placed" and r.io.naked == 0


def test_a_cancel_that_fails_is_asked_again(run, clock):
    io = IO(clock, {("PE2", "BUY"): ["rest"]})
    io.cancels_fail = 2
    r = run(CONDOR, io=io)
    assert r.outcome == "undone" and not io.live and not io.now


def test_an_unexpected_error_leaves_nothing_half_sent(run, clock):
    io = IO(clock)
    real = io.place

    def boom(v, q):
        if v["inst"] is PE1:
            raise KeyError("bug")
        return real(v, q)
    io.place = boom
    r = run(CONDOR, io=io)
    assert r.outcome == "undone" and not io.now and "unexpected error" in r.why


# ------------------------------------------------------------------ freeze quantity slices
def test_a_sliced_short_whose_second_slice_is_refused(run):
    r = run([O(CE1, "SELL", 225), O(CE2, "BUY", 225)], {("CE1", "SELL"): ["fill", "refuse"]}, cap=75)
    assert r.outcome == "undone" and not r.io.now and r.io.naked == 0


def test_a_slice_of_the_hedge_is_retried_alone(run):
    r = run([O(CE1, "SELL", 225), O(CE2, "BUY", 225)], {("CE2", "BUY"): ["fill", "reject", "reject", "fill"]}, cap=75)
    assert r.outcome == "placed" and r.io.now == {2: 225, 1: -225} and r.io.naked == 0
    assert r.rows[1]["sent"] == 225 and len(r.rows[1]["order_ids"]) == 3


# ------------------------------------------------------------------ with positions already held
def test_closing_a_spread_buys_the_short_first(run):
    r = run([O(CE2, "SELL"), O(CE1, "BUY")], held=SPREAD)
    assert r.io.sent == [("BUY", "CE1"), ("SELL", "CE2")] and not r.io.now


def test_a_short_that_cannot_be_closed_keeps_its_hedge(run):
    r = run([O(CE2, "SELL"), O(CE1, "BUY")], {("CE1", "BUY"): ["refuse"]}, held=SPREAD)
    assert r.io.pos == SPREAD and r.st == ["not sent", "failed"]


def test_a_failed_roll_leaves_what_it_closed_closed(run):
    r = run([O(CE2, "SELL"), O(CE1, "BUY"), O(PE2, "BUY"), O(PE1, "SELL")], {("PE1", "SELL"): ["refuse"]}, held=SPREAD)
    assert r.io.now == {2: 75} and r.st == ["not sent", "filled", "reversed", "failed"]


def test_a_failed_closing_sell_reverses_nothing(run):
    r = run([O(CE2, "SELL"), O(PE2, "BUY")], {("CE2", "SELL"): ["refuse"]}, held={(2, "NRML"): 75})
    assert r.outcome == "placed" and r.st == ["failed", "filled"] and r.io.sent.count(("SELL", "CE2")) == 3


def test_only_the_part_that_opened_is_reversed(run):
    r = run([O(CE1, "BUY", 150), O(PE1, "SELL")], {("PE1", "SELL"): ["refuse"]}, held={(1, "NRML"): -75})
    assert r.io.pos[(1, "NRML")] == 0 and r.st[0] == "partly reversed" and r.rows[0]["left"] == 75


def test_the_same_contract_in_another_product_is_another_position(run):
    r = run([O(CE1, "SELL", prod="MIS"), O(CE2, "BUY", prod="MIS")], held={(1, "NRML"): 75})
    assert r.io.sent[0] == ("BUY", "CE2") and r.io.pos == {(1, "NRML"): 75, (1, "MIS"): -75, (2, "MIS"): 75}


# ------------------------------------------------------------------ what is waited for
def test_a_future_waits_for_its_put(run):
    r = run([O(FUT, "BUY", t="LIMIT", px=1), O(PE2, "BUY")], {("PE2", "BUY"): ["rest"]})
    assert r.io.sent == [("BUY", "PE2")] and r.st == ["not sent", "cancelled"]


@pytest.mark.parametrize("target,how", [(O(CE1, "BUY", t="LIMIT", px=5.0), "rest"), (O(CE1, "BUY", t="SL-M", trg=150.0), "trig"),
                                        (O(CE1, "BUY", t="SL", px=151.0, trg=150.0), "trig")])
def test_a_target_or_stop_is_not_waited_for(run, target, how):
    r = run([O(CE1, "SELL"), target, O(CE2, "BUY")], {("CE1", "BUY"): [how]})
    assert r.outcome == "placed" and r.st == ["filled", "waiting", "filled"]


def test_delivery_stock_is_kept(run):
    r = run([O(EQ, "BUY", 10, prod="CNC"), O(CE1, "SELL")], {("CE1", "SELL"): ["refuse"]})
    assert r.io.pos[(6, "CNC")] == 10 and r.st == ["filled", "failed"]


def test_a_delivery_sale_does_not_wait(run):
    r = run([O(EQ, "SELL", 10, prod="CNC"), O(CE2, "BUY", t="LIMIT", px=1.0)], {("CE2", "BUY"): ["rest"]})
    assert r.outcome == "placed" and r.st == ["filled", "waiting"]


def test_buys_alone_may_rest(run):
    r = run([O(CE2, "BUY", t="LIMIT", px=1.0), O(PE2, "BUY", t="LIMIT", px=1.0)], {("CE2", "BUY"): ["rest"], ("PE2", "BUY"): ["rest"]})
    assert r.outcome == "placed" and r.st == ["waiting"] * 2


def test_both_sides_of_one_contract_need_no_reversal(run):
    r = run([O(CE1, "SELL"), O(CE1, "BUY"), O(PE1, "SELL")], {("PE1", "SELL"): ["refuse"]})
    assert not r.io.now and sum(s == "CE1" for _, s in r.io.sent) == 2 and r.st == ["reversed", "reversed", "failed"]


def test_a_limit_is_priced_again_at_each_try(run):
    px = iter([10.0, None, 12.0])
    r = run([O(CE2, "BUY", t="LIMIT", px=9.0, reprice=lambda: next(px))], {("CE2", "BUY"): ["refuse", "refuse", "fill"]})
    assert [h[5] for h in r.io.hist if h[0] == "place"] == [10, 10, 12]  # no price: the last one is kept


# ------------------------------------------------------------------ stop
@pytest.mark.parametrize("n", range(30))
@pytest.mark.parametrize("rules", [{("PE2", "BUY"): ["rest"], ("CE1", "SELL"): ["rest"]}, {("PE1", "SELL"): ["reject"]}, {}])
def test_stop_at_any_moment(run, n, rules):
    left = [n]

    def on():
        left[0] -= 1
        return left[0] >= 0
    r = run(CONDOR, rules, on=on)
    assert r.io.naked == 0
    if r.outcome == "stopped":
        assert not r.io.live and ("SELL", "CE2") not in r.io.sent  # nothing left resting, nothing traded back


# ------------------------------------------------------------------ every mix
BEH = ["fill", "refuse", "reject", "rest", "part:25", "lost", "ghost", "ghost-rest", "cxl", "late:3", "late:5.2", "late:9"]


def test_every_mix_of_what_a_broker_can_do(run, clock):
    """Never a short without its hedge, never an order left resting unsaid, and the report is what is held."""
    rng = random.Random(1)
    legs = [("CE2", "BUY"), ("PE2", "BUY"), ("CE1", "SELL"), ("PE1", "SELL")]
    combos = list(itertools.product(BEH, repeat=4))
    for c in rng.sample(combos, 2500):
        rules = {k: [b, rng.choice(BEH), "fill"] for k, b in zip(legs, c)}
        for k in (("CE1", "BUY"), ("PE1", "BUY"), ("CE2", "SELL"), ("PE2", "SELL")):
            rules[k] = [rng.choice(["fill", "fill", "refuse", "reject", "rest", "part:25", "ghost", "late:2", "late:11"]), rng.choice(["fill", "rest"])]
        io = IO(clock, rules, cap=rng.choice([None, None, 25, 50]), lag=rng.choice([0, 0, 1, 2]))
        r = run([O(CE1, "SELL"), O(PE1, "SELL"), O(CE2, "BUY"), O(PE2, "BUY")], io=io)
        shown = {}
        for x in r.rows:
            shown[x["token"]] = shown.get(x["token"], 0) + (x["left"] if x["side"] == "BUY" else -x["left"])
        info = (c, rules, r.outcome, r.st, io.now, shown, io.live)
        assert io.naked <= 0, info
        assert {k: v for k, v in shown.items() if v} == io.now or "unknown" in r.st, info
        if r.outcome == "undone":
            assert not io.now and not io.live, info
        elif r.outcome == "stuck":
            assert "unknown" in r.st or "open" in r.st or io.now, info
        assert max(io.nth.values()) <= 3 * 3, info
