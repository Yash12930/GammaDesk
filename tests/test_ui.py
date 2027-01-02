"""The app in a real browser."""
import pytest

from fake_phone import FakePhone

browser = pytest.importorskip("browser")
pytestmark = pytest.mark.skipif(not browser.CHROME, reason="no Chrome or Edge on this computer")


@pytest.fixture(scope="session")
def _server():
    s = browser.Server()
    yield s
    s.close()


@pytest.fixture(scope="session")
def _chrome():
    c = browser.Chrome()
    yield c
    c.close()


@pytest.fixture
def p(_server, _chrome):
    _server.get("/test/reset")
    page = browser.Page(_chrome, _server)
    page.open()
    yield page
    errors = page.errors
    page.close()
    assert not errors


TABS = ["watchlist", "positions", "holdings", "orders", "chart", "chain", "movers", "pairs", "strategy", "analytics", "algos", "alerts", "baskets"]


def test_every_tab_opens(p):
    for t in TABS:
        p.tab(t)
        assert p.js("document.getElementById(%s).innerText.trim().length", f"view-{t}") > 10, t


class Panel:
    """The Algos tab, or Alerts."""

    def __init__(self, p, alerts=False):
        self.p, self.d, self.view, self.noun = p, "at" if alerts else "al", "alerts" if alerts else "algos", "alert" if alerts else "algo"
        self.mode, self.box = "watch" if alerts else "enter", f"#{self.d}-detail"
        self.expr = f"{self.box} input.expr"

    def open(self):
        self.p.tab(self.view)
        return self

    def new(self):
        self.open()
        self.p.click(f"#{self.d}-new")
        return self

    def btn(self, text, n=0):
        self.p.click(self.box, text, n)
        return self

    # ---------------------------------------------------------------- legs
    def rows(self):
        return self.p.js("""T.all("#%s-legs tbody tr").map(r=>({name:r.querySelector(".lg-name")?.value,sel:[...r.querySelectorAll(".lg-pick select")].map(s=>s.selectedOptions[0]?.text),
          px:r.querySelector(".lg-px")?.value??null,sym:r.querySelector(".lg-sym").innerText,side:r.children[1].querySelector("select")?.value??r.children[1].innerText,
          type:r.querySelector(".otype select")?.value??null,price:r.querySelector(".px-in")?.value??null,lots:r.querySelector("td:not(.q)>input[type=number]:not(.qty-in)")?.value,qty:r.querySelector(".qty-in")?.value,
          ltp:Number(r.querySelector("[data-c=ltp]").innerText.replace(/,/g,""))||0,entry:r.querySelector("[data-c=entry]").innerText,pnl:r.querySelector("[data-c=pnl]").innerText,status:r.querySelector("[data-c=status]").innerText,bad:r.querySelectorAll("input.bad").length}))""" % self.d)

    def row(self, i=0, ok=lambda r: r["sym"] not in ("", "-") and r["sel"]):
        self.p.until(lambda: next(iter(self.rows()[i:i + 1]), None), lambda r: r and ok(r))
        self.p.idle()
        return self.p.until(lambda: self.rows()[i], ok)

    def add(self, n=1):
        for _ in range(n):
            k = len(self.rows())
            self.btn("+ Add leg")
            self.row(k, lambda r: r["sym"] not in ("", "-") and len(r["sel"]) >= 3 and r["ltp"] > 0)
        return self

    def pick(self, i, n, v):
        """The nth list of leg i's row: 0 CE / PE, 1 strike, then steps or >= / <=, and the expiry last."""
        self.p.js("T.set(document.querySelectorAll('#%s-legs tbody tr')[%d].querySelectorAll('.lg-pick select')[%d],%s)" % (self.d, i, n, browser.json.dumps(v)))

    def cell(self, i, sel, v):
        self.p.js("T.set(document.querySelectorAll('#%s-legs tbody tr')[%d].querySelector(%s),%s)" % (self.d, i, browser.json.dumps(sel), browser.json.dumps(v)))

    def name(self, i, text, *keys):
        """Typed into a leg's instrument box, then keys (Enter: at once, before the list is there)."""
        self.p.focus(f"#{self.d}-legs .lg-name", i)
        self.p.type(text)
        if keys != ("Enter",):
            self.p.until("T.all('.lg-namebox .xp-results').length"), self.p.idle()
        self.p.key(*keys)

    # ---------------------------------------------------------------- rules
    def rule(self, text, n=0, then=None):
        self.p.set(self.expr, text, n)
        if then:
            self.p.js("T.set([...T.all('%s .rule-card')[%d].querySelectorAll('select')].find(s=>[...s.options].some(o=>o.value==='orders')),%s)" % (self.box, n, browser.json.dumps(then)))
        return self

    def when(self, n=0):
        return self.p.js("T.all(%s)[%s].value", self.expr, n)

    def value(self, n=0):
        """What Test says the formula is."""
        def once():
            self.p.js("T.all(%s)[%s].closest('.xp-search').parentElement.querySelector('.btn').click()", self.expr, n)
            return self.p.until("T.all(%s)[%d].closest('.xp-search').parentElement.querySelector('.test-out').innerText" % (browser.json.dumps(self.expr), n))
        return self.p.until(once, lambda v: "LOADING" not in v)

    # ---------------------------------------------------------------- the whole
    def save(self):
        self.p.click(f"#{self.d}-save")
        self.p.toast("Saved")
        return self

    def start(self):
        self.btn("Start")
        return self

    def state(self, *want):
        read = "document.querySelector('%s [data-live=state]')?.innerText.toLowerCase()" % self.box
        return self.p.until(read, lambda s: s in want, 25) if want else self.p.js(read)

    def block(self):
        return self.p.js("(()=>{const b=document.getElementById('%s-block');return b&&!b.hidden?b.innerText:''})()" % self.d)

    def log(self):
        return self.p.text(f"#{self.d}-log")

    def cards(self):
        return self.p.js("T.all('#%s-list .algo-card').map(c=>c.querySelector('.nm').innerText)" % self.d)

    def select(self, name):
        self.p.js("T.all('#%s-list .algo-card').find(c=>c.querySelector('.nm').innerText===%s).click()" % (self.d, browser.json.dumps(name)))

    def saved(self):
        return [a for a in self.p.server.get("/api/algos") if a["mode"] == self.mode]

    def fits(self):
        """Nothing runs off the right edge."""
        return self.p.js("(()=>{const d=document.querySelector('%s');return d.scrollWidth<=d.clientWidth})()" % self.box)


@pytest.fixture
def al(p):
    return Panel(p)


@pytest.fixture(params=[False, True], ids=["algos", "alerts"])
def both(p, request):
    return Panel(p, request.param)


# ------------------------------------------------------------------ names, description, the list
def test_new_ones_are_numbered_and_described(p, both):
    a = both
    nm, desc = f"document.querySelector('{a.box} input.nm').value", f"document.querySelector('{a.box} .ad-desc')"
    for k in (1, 2, 3):
        a.new()
        assert p.js(nm) == f"New {a.noun} {k}" and a.state() == "unsaved" and not p.js(desc + ".open")
        a.rule("LTP(NIFTY)>99999") if a.noun == "alert" else a.add()
        a.save()
    p.js(desc + ".querySelector('summary').click()")
    p.focus(f"{a.box} .ad-desc textarea")
    p.type("Sell after 9:30"), p.key("Enter"), p.type("second line")
    assert not p.js(f"document.getElementById('{a.d}-save').disabled")
    a.save()
    assert p.js(desc + ".open") and [x["description"] for x in a.saved()] == ["", "", "Sell after 9:30\nsecond line"]
    a.select(f"New {a.noun} 1")
    assert p.js(desc + ".querySelector('textarea').value") == "" and not p.js(desc + ".open")
    a.select(f"New {a.noun} 3")
    assert "Sell after 9:30" in p.js(desc + ".querySelector('summary').innerText")
    # another name doesn't count; the number of a deleted one is used again
    p.set(f"{a.box} input.nm", "Straddle"), a.save()
    p.until(lambda: "Straddle" in a.cards())
    a.new()
    assert p.js(nm) == f"New {a.noun} 3" and a.cards()[1:] == [f"New {a.noun} 1", f"New {a.noun} 2", "Straddle"]


def test_unsaved_changes_are_not_lost_unasked(p, both):
    a = both
    a.new().rule("LTP(NIFTY)>1") if a.noun == "alert" else a.new().add()
    a.save(), a.new()
    p.answer = False
    a.select(f"New {a.noun} 1")
    assert p.dialogs[-1] == "Discard unsaved changes?" and a.state() == "unsaved"
    p.click(f"#{a.d}-new")
    assert len(p.dialogs) == 2 and a.state() == "unsaved"
    p.answer = True
    a.select(f"New {a.noun} 1")
    assert a.state() == "draft" and a.cards() == [f"New {a.noun} 1"]


def test_delete(p, both):
    a = both
    for _ in range(2):
        a.new().rule("LTP(NIFTY)>1") if a.noun == "alert" else a.new().add()
        a.save()
    p.answer = False
    a.btn("Delete")
    assert len(a.saved()) == 2
    p.answer = True
    a.btn("Delete")
    p.until(lambda: a.cards(), [f"New {a.noun} 1"])
    a.btn("Delete")
    p.until(lambda: a.saved(), [])
    assert "yet. Click" in p.until(lambda: p.text(a.box), lambda t: "yet" in t) and p.text(f"#{a.d}-list") == f"No {a.noun}s"


def test_the_list_beside_or_above(p, both):
    a = both.open()
    top = f"document.getElementById('{a.d}-list').parentElement.classList.contains('top')"
    assert not p.js(top)
    p.click(f"#{a.d}-layout", "Top")
    assert p.js(top)
    p.open(fresh=False)
    a.open()
    assert p.js(top)


# ------------------------------------------------------------------ a leg's instrument
def test_a_new_leg_and_its_steps(p, both):
    a = both.new().add(2)
    r = a.rows()
    assert [(x["name"], x["sel"][:3], x["sym"]) for x in r] == [("NIFTY", ["CE", "ATM", "0 steps"], "NIFTY26122926150CE"), ("NIFTY", ["PE", "ATM", "0 steps"], "NIFTY26122926150PE")]
    a.pick(0, 2, "2")
    assert a.row(0, lambda x: x["sym"].endswith("26250CE"))["sel"][2] == "+2 OTM"
    a.pick(1, 2, "2")
    assert a.row(1, lambda x: x["sym"].endswith("26250PE"))["sel"][2] == "+2 ITM"
    a.pick(0, 2, "-20")
    a.row(0, lambda x: x["sym"].endswith("25150CE"))
    a.pick(0, 0, "PE")
    assert a.row(0, lambda x: x["sym"].endswith("25150PE"))["sel"][2] == "-20 OTM"
    a.add()  # like the last leg
    assert a.rows()[2]["sel"][:3] == ["CE", "ATM", "0 steps"] and a.fits()


def test_exact_strikes_and_expiries(p, both):
    a = both.new().add()
    strikes = p.js("[...document.querySelector('#%s-legs .lg-pick').querySelectorAll('select')[1].options].map(o=>o.text)" % a.d)
    at = strikes.index("ATM")
    assert strikes[at - 1:at + 3] == ["26100", "ATM", "LTP", "26150"]
    a.pick(0, 1, "26300")
    r = a.row(0, lambda x: x["sym"] == "NIFTY26122926300CE" and len(x["sel"]) == 3)
    expiries = p.js("[...document.querySelector('#%s-legs .lg-more select').options].map(o=>o.text)" % a.d)
    assert "Nearest" not in expiries and r["sel"][1] == "26300"
    a.pick(0, 2, expiries[1])
    a.row(0, lambda x: x["sym"] == "NIFTY26010526300CE" or x["sym"] == "NIFTY27010526300CE")
    a.pick(0, 0, "PE")
    a.row(0, lambda x: x["sym"].endswith("26300PE") and len(x["sel"]) == 3)
    a.pick(0, 0, "FUT")
    assert a.row(0, lambda x: x["sym"] == "NIFTY26DECFUT" and len(x["sel"]) == 2)
    a.pick(0, 1, p.js("document.querySelector('#%s-legs .lg-pick').querySelectorAll('select')[1].options[1].text" % a.d))
    a.row(0, lambda x: x["sym"] == "NIFTY27JANFUT")
    a.pick(0, 0, "CE")  # from a future: ATM
    assert a.row(0, lambda x: x["sym"].endswith("CE") and len(x["sel"]) == 4)["sel"][1] == "ATM"
    a.pick(0, 3, expiries[2])
    a.row(0, lambda x: x["sel"][3:] == [expiries[2]])


def test_instruments_by_typing(p, both):
    a = both.new().add(2)
    a.name(0, "SENS", "Enter")
    r = a.row(0, lambda x: x["sym"].startswith("SENSEX"))
    assert r["name"] == "SENSEX" and r["sym"].endswith("85600CE")
    a.name(1, "NIFTY 26000 PE", "Enter")
    a.row(1, lambda x: x["sym"] == "NIFTY26122926000PE" and x["sel"][1] == "26000")
    a.name(0, "RELIANCE", "ArrowDown")  # futures only on the mock: the stock is among them
    hits = p.js("T.all('.lg-namebox .xp-hit').map(h=>h.innerText)")
    n = next(i for i, h in enumerate(hits) if "NSE" in h)
    p.js("T.all('.lg-namebox .xp-hit')[%s].dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}))", n)
    r = a.row(0, lambda x: x["sym"].startswith("RELIANCE") and x["sel"])
    assert r["sel"][0] == "Stock" and r["name"] == "RELIANCE"
    a.name(0, "ZZZZ")
    p.until("T.all('.lg-namebox .xp-results').some(x=>x.innerText.includes('No match'))")
    p.key("Enter"), p.key("Escape")
    assert a.rows()[0]["name"] == "RELIANCE"
    a.name(0, "NIFTY 26000 PE", "Enter")  # on another leg already
    p.toast("is already a leg")
    assert a.rows()[0]["sym"].startswith("RELIANCE") and a.fits()


def test_an_index_is_only_for_alerts(p):
    a = Panel(p, True).new().add()
    a.pick(0, 0, "Index")
    a.row(0, lambda x: x["sym"] == "NIFTY 50")
    b = Panel(p).new().add()
    assert "Index" not in p.js("[...document.querySelector('#al-legs .lg-pick select').options].map(o=>o.text)") and b.rows()


def test_unsaved_and_saved_legs_follow_atm(p, both):
    a = both.new().add()
    a.pick(0, 2, "1"), a.row(0, lambda x: x["sym"].endswith("26200CE"))
    p.server.get("/test/price", name="NIFTY", p=26410)
    a.row(0, lambda x: x["sym"].endswith("26450CE"))
    if a.noun == "alert":
        a.rule("LTP(NIFTY)>99999")
    a.save()
    p.server.get("/test/price", name="NIFTY", p=26000)
    a.row(0, lambda x: x["sym"].endswith("26050CE"))


def test_legs_by_ltp(p, both):
    a = both.new().add()
    first = a.rows()[0]
    a.pick(0, 1, "LTP")
    r = a.row(0, lambda x: x["px"])
    assert r["sel"] == ["CE", "LTP", ">=", "Nearest"] and abs(float(r["px"]) - first["ltp"]) < 1 and r["sym"] == first["sym"]
    p.focus(f"#{a.d}-legs .lg-px")
    p.js("document.activeElement.select()"), p.type("200"), p.js("document.activeElement.blur()")
    up = a.row(0, lambda x: x["ltp"] >= 200)
    a.pick(0, 2, "<=")
    down = a.row(0, lambda x: 0 < x["ltp"] <= 200)
    assert int(down["sym"][-7:-2]) - int(up["sym"][-7:-2]) == 50 and down["px"] == "200"
    a.pick(0, 0, "PE")
    assert a.row(0, lambda x: x["sym"].endswith("PE") and 0 < x["ltp"] <= 200)["sel"][:3] == ["PE", "LTP", "<="]
    a.cell(0, ".lg-px", "")
    assert "enter its LTP" in p.until(a.block) and a.rows()[0]["status"] == "correct it"
    p.click(f"#{a.d}-save")
    p.toast("Not saved")
    a.cell(0, ".lg-px", "100000")
    a.pick(0, 2, ">=")  # no option is that dear
    assert p.until(a.block)
    a.pick(0, 1, "ATM")
    assert a.row(0, lambda x: len(x["sel"]) == 4 and x["sel"][1] == "ATM")["px"] is None
    p.until(lambda: a.block() if a.noun == "algo" else "", "")


def test_the_ltp_box_is_readable_when_zoomed(p, both):
    a = both.new().add()
    a.pick(0, 1, "LTP"), a.row(0, lambda x: x["px"])
    a.cell(0, ".lg-px", "1234.55")
    a.row(0, lambda x: x["ltp"] >= 1234.55)
    for w, h in ((1500, 900), (1000, 600)):
        p.size(w, h)
        assert p.js("(()=>{const i=document.querySelector('#%s-legs .lg-px');return i.scrollWidth<=i.clientWidth})()" % a.d) and a.fits(), (w, h)


# ------------------------------------------------------------------ side, type, lots, quantity
def test_lots_and_quantity_go_together(p, both):
    a = both.new().add()
    a.cell(0, "td:not(.q)>input[type=number]:not(.qty-in)", "3")
    assert a.rows()[0]["qty"] == "195"
    a.cell(0, ".qty-in", "130")
    assert a.rows()[0]["lots"] == "2" and not a.block().startswith("Correct")
    a.cell(0, ".qty-in", "100")
    r = a.rows()[0]
    assert r["qty"] == "100" and r["bad"] == 1 and "multiple of the lot size (65)" in a.block()
    p.click(f"#{a.d}-save"), p.toast("Not saved")
    for bad in ("2.5", "0", "-1", ""):
        a.cell(0, "td:not(.q)>input[type=number]:not(.qty-in)", bad)
        r = a.rows()[0]
        assert r["qty"] == "" and r["bad"] == 1 and "whole number" in a.block(), bad
    assert not a.saved()
    a.btn("Start"), p.toast("Not started")
    a.cell(0, "td:not(.q)>input[type=number]:not(.qty-in)", "1")
    assert a.rows()[0]["bad"] == 0 and "Correct" not in a.block()


def test_order_types_and_prices(p, al):
    a = al.new().add()
    assert a.rows()[0]["type"] == "MARKET" and "at LTP" not in p.text("#al-legs .otype")
    a.cell(0, ".otype select", "LIMIT")
    assert "at LTP" in p.text("#al-legs .otype")
    a.cell(0, ".otype select", "MARKET")
    a.pick(0, 1, "26300")
    a.row(0, lambda x: x["type"] == "MARKET" and x["price"] is None and x["ltp"] > 0)
    a.cell(0, ".otype select", "LIMIT")  # its price starts at the LTP
    r = a.row(0, lambda x: x["price"] and x["ltp"] > 0)
    assert float(r["price"]) == pytest.approx(r["ltp"], abs=0.06)
    for typ, boxes in (("SL", 2), ("SL-M", 1), ("MARKET", 0), ("LIMIT", 1)):
        a.cell(0, ".otype select", typ)
        assert p.js("T.all('#al-legs .px-in').length") == boxes, typ
    a.cell(0, ".otype select", "SL")
    a.cell(0, ".px-in", "120.03")
    assert "price must be a multiple of 0.05" in a.block()
    a.cell(0, ".px-in", "120")
    assert "trigger required" in a.block()
    p.js("T.set(T.all('#al-legs .px-in')[1],'118')")
    assert not a.block()
    a.save()
    l, = a.saved()[0]["legs"]
    assert (l["order_type"], l["price"], l["trigger_price"], l["atm"]) == ("SL", 120, 118, None)
    a.pick(0, 1, "ATM")  # no stop order on an ATM leg
    a.row(0, lambda x: x["type"] == "MARKET" and x["price"] is None)


def test_the_same_leg_twice(p, both):
    a = both.new().add(2)
    a.pick(1, 0, "CE")
    assert "the same as leg 1" in p.until(a.block)
    a.pick(1, 2, "1")
    p.until(lambda: "the same" in a.block(), False)


def test_removing_a_leg_renumbers_the_rules(p, both):
    a = both.new().add(3)
    if a.noun == "algo":
        a.btn("+ Add exit rule")
    a.rule("LTP(LEG(1))+LTP(LEG(3))>1 AND LTP( LEG( 2 ))>1".replace(" AND ", "+0*"))
    p.click(f"#{a.d}-legs .act", None, 1)
    assert a.when() == "LTP(LEG(1))+LTP(LEG(2))>1+0*LTP( LEG(0))>1" and "leg that was removed" in a.block() and len(a.rows()) == 2


def test_a_price_followed_from_its_top(p, both):
    """The page shows what a trailing rule goes by, and the rule fires from it."""
    a = both.new()
    if a.noun == "algo":
        a.add().btn("+ Add exit rule")
    a.rule("FALLFROMTOP(NIFTY, 100, 50)")
    assert a.value() == "now: FALSE"
    a.start(), a.state("running", "active")
    mark = lambda: p.js("document.querySelector('%s .live .mark')?.innerText" % a.box)
    p.until(mark, lambda t: t and "top" in t)
    at = p.server.get("/api/optionchain", underlying="NIFTY")["spot"]
    p.server.get("/test/price", name="NIFTY", p=at + 200)
    p.until(mark, lambda t: t and f"top {at + 200:,.2f}" in t and "0.00 below the top" in t)
    p.server.get("/test/price", name="NIFTY", p=at + 100)
    a.state("done"), p.until(a.log, lambda t: "FALLFROMTOP(NIFTY, 100, 50)" in t)


def test_a_formula_followed_from_its_start(p, both):
    """The same for any formula: its text, and its value now, which no price feed has."""
    a = both.new()
    if a.noun == "algo":
        a.add().btn("+ Add exit rule")
    a.rule("RISEFROMSTART(LTP(NIFTY)*2, 100)")
    a.start(), a.state("running", "active")
    mark = lambda: p.js("document.querySelector('%s .live .mark')?.innerText" % a.box)
    at = p.server.get("/api/optionchain", underlying="NIFTY")["spot"]
    p.until(mark, lambda t: t and t.startswith(f"LTP(NIFTY)*2: from {at * 2:,.2f}"))
    p.server.get("/test/price", name="NIFTY", p=at - 10)
    p.until(mark, lambda t: t and f"now {at * 2 - 20:,.2f}, 20.00 below the top" in t)
    p.server.get("/test/price", name="NIFTY", p=at + 50)
    a.state("done")


# ------------------------------------------------------------------ the formula box
@pytest.fixture
def fx(p, both):
    """An algo (or alert) with one ATM leg and one empty rule."""
    a = both.new().add()
    if a.noun == "algo":
        a.btn("+ Add entry rule")
    p.until(f"T.all('{a.box} .fn-cat').length")

    class Fx:
        panel, expr = a, a.expr

        def cat(self, name): p.js(f"T.all('{a.box} .fn-cat').find(b=>b.textContent===%s).click()", name)
        def chips(self): return p.js(f"T.all('{a.box} .fn-chips .chip').map(b=>b.textContent)")
        def chip(self, name): p.js(f"T.all('{a.box} .fn-chips .chip').find(b=>b.textContent===%s).click()", name)
        def op(self, name): p.js(f"T.all('{a.box} .chip.op').find(b=>b.textContent===%s).click()", name)
        def boxes(self): return p.js("T.all('%s .fn-boxes .fb').map(b=>b.querySelector('span').innerText+'='+[...b.querySelectorAll('input,select')].map(x=>x.value).join(' '))" % a.box)
        def hits(self): return p.js("T.all('.fn-menu .xp-hit').map(h=>h.innerText.split('\\n')[0])")
        def pick(self, start): p.until("T.all('.fn-menu .xp-hit').some(h=>h.innerText.startsWith('%s'))" % start), p.js("T.all('.fn-menu .xp-hit').find(h=>h.innerText.startsWith(%s)).dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}))", start)
        def into(self, n): p.js("T.all('%s .fb')[%d].querySelector('input,select').focus()" % (a.box, n))
        def unit(self, n, u): p.js("T.set(T.all('%s .fb')[%d].querySelector('select'),%s,['change'])" % (a.box, n, browser.json.dumps(u)))
        def caret(self, at): p.js("(()=>{const i=T.all(%s)[0];i.focus();i.setSelectionRange(%s,%s);i.dispatchEvent(new Event('click'))})()", a.expr, at, at)

        def take(self, typed, first, key="Enter"):
            """Typed, and once this is the first of the list, taken."""
            p.type(typed)
            p.until(self.hits, lambda h: h and h[0].startswith(first))
            p.key(key)
            p.until(self.hits, lambda h: not h or not h[0].startswith(first))

        def clear(self): self.op("clear")
        def now(self): return a.when()
    return Fx()


def test_a_function_by_click_box_by_box(p, fx):
    fx.cat("Indicators"), fx.chip("SMA")
    assert [b.split("=")[0] for b in fx.boxes()][:1] == ["INSTRUMENT"] or fx.boxes()[0].lower().startswith("instrument")
    fx.take("nif", "NIFTY")
    assert fx.now() == "SMA(NIFTY)"
    p.type("15"), p.key("Enter"), p.type("20")
    assert fx.now() == "SMA(NIFTY, 15m, 20)"
    p.key("Enter"), p.type(" < 1 ")
    assert fx.now() == "SMA(NIFTY, 15m, 20) < 1 " and fx.panel.value() == "now: FALSE"
    fx.caret(6)
    fx.unit(1, "D")
    assert fx.now() == "SMA(NIFTY, 15D, 20) < 1 "
    fx.into(2), p.key("Backspace", "Backspace", "Backspace")
    p.js("T.set(T.all('%s .fb')[2].querySelector('input'),'')" % fx.panel.box)
    assert fx.now() == "SMA(NIFTY, 15D) < 1 "


def test_functions_inside_functions(p, fx):
    fx.cat("Signals"), fx.chip("CROSSUP"), fx.cat("Indicators"), fx.chip("EMA")
    fx.take("NIFTY", "NIFTY")
    p.type("5"), p.key("Enter"), p.type("9"), p.key("Enter")
    assert fx.now().startswith("CROSSUP(EMA(NIFTY, 5m, 9)")
    fx.into(1), p.type("26000")
    assert fx.now() == "CROSSUP(EMA(NIFTY, 5m, 9), 26000)"


def test_a_formula_by_keyboard(p, fx):
    p.focus(fx.expr)
    p.type("cand"), p.key("Enter")
    fx.take("nifty", "NIFTY"), fx.take("1d", "1D"), fx.take("hi", "high", "Tab")
    assert fx.now() == "CANDLE(NIFTY, 1D, high)"
    p.type(" > 100")
    assert fx.panel.value() == "now: TRUE"
    fx.clear()
    assert fx.now() == ""
    p.type("LTP(NIFTY FUT)>26 "), p.key("Escape")
    assert fx.now() == "LTP(NIFTY FUT)>26 " and fx.panel.value() == "now: TRUE"
    fx.clear(), p.type("AND(LTP(NIFTY)>1,TIME()>=0:01)")
    assert fx.now() == "AND(LTP(NIFTY)>1,TIME()>=0:01)" and fx.panel.value() == "now: TRUE"
    fx.clear(), p.type("LTP(NIFTY")
    assert "ERROR" in fx.panel.value().upper() or "SYNTAX" in fx.panel.value().upper() or ")" in fx.panel.value()


def test_the_list_of_functions_as_one_types(p, fx):
    p.focus(fx.expr), p.type("lt")
    first = p.until(lambda: fx.hits())
    assert first[0].startswith("LTP(")
    p.key("ArrowDown", "ArrowUp", "ArrowUp")
    assert p.js("T.all('.fn-menu .xp-hit').at(-1).classList.contains('on')")
    p.key("Escape")
    assert not fx.hits() and fx.now() == "lt"
    p.type("p"), p.until(lambda: fx.hits()), p.key("ArrowLeft")
    assert not fx.hits()


def test_enter_waits_for_the_list(p, fx):
    """Pressed before the list of what is typed is there, it takes from that list, not from an earlier one."""
    fx.chip("LTP"), p.type("NIFTY 26000 P"), p.until(fx.hits)
    p.type("E"), p.key("Enter")
    p.until(fx.now, "LTP(NFO:NIFTY26122926000PE)")
    fx.clear(), p.type("LTP(relianc"), p.key("Enter")
    p.until(fx.now, "LTP(RELIANCE)")
    fx.clear(), fx.cat("Options"), fx.chip("OPT"), p.type("sens"), p.key("Enter")
    p.until(fx.now, "OPT(SENSEX)")
    fx.clear(), fx.cat("Market data"), fx.chip("LTP"), p.type("ZZZ"), p.key("Enter")  # nothing matches: as typed, on to what is next
    p.until("document.activeElement.classList.contains('expr')")
    assert fx.now() == "LTP(ZZZ)"


def test_a_leg_in_a_formula(p, fx):
    fx.cat("Market data")
    assert fx.chips()[0] == "LTP" and {"TOTALBUY", "TOTALSELL"} <= set(fx.chips())
    fx.chip("LTP"), fx.pick("Leg 1")
    assert fx.now() == "LTP(LEG(1))"
    fx.op(">"), p.type(" 1")
    assert fx.now() == "LTP(LEG(1)) > 1" and fx.panel.value() == "now: TRUE"
    fx.clear(), fx.chip("BIDQTY"), fx.take("NIFTY 26000 C", "NIFTY 29")
    assert fx.now() == "BIDQTY(NFO:NIFTY26122926000CE)"


def test_choices_and_repeated_inputs(p, fx):
    fx.cat("Options"), fx.chip("OPT"), fx.take("sen", "SENSEX")
    p.type("85000"), p.key("Enter"), fx.unit(2, "PE")
    assert fx.now() == "OPT(SENSEX, 85000, PE)"
    fx.clear(), fx.cat("Logic"), fx.chip("AND")
    for t in ("1=1", "2=2", "3=3"):
        p.type(t), p.key("Enter")
    assert fx.now() == "AND(1=1, 2=2, 3=3, )" and len(fx.boxes()) == 4 and fx.panel.value() == "now: TRUE"  # an empty last input doesn't count


def test_an_input_for_anything_takes_a_formula(p, fx):
    """An instrument from the list, or a function from it: its boxes come next, and it is written inside the first."""
    fx.cat("Target & stop"), fx.chip("FALLFROMTOP")
    p.until(fx.hits, lambda h: h and any(x.startswith("PNL(") for x in h) and h[0] == "Leg 1")
    fx.take("PNL", "PNL(")
    p.until(fx.now, lambda v: v == "FALLFROMTOP(PNL())")
    fx.clear(), fx.chip("FALLFROMTOP"), fx.take("NIFTY", "NIFTY"), p.type("100")
    p.until(fx.now, lambda v: v == "FALLFROMTOP(NIFTY, 100)")
    fx.clear(), fx.chip("RISEFROMSTART"), p.type("LTP(TCS)+LTP(INFY)"), p.key("Enter"), p.type("30")
    p.until(fx.now, lambda v: v == "RISEFROMSTART(LTP(TCS)+LTP(INFY), 30)")
    assert fx.boxes()[:2] == ["instrument or formula=LTP(TCS)+LTP(INFY)", "up from the start=30"]


def test_an_old_formula_with_quotes_still_edits(p, fx):
    fx.panel.rule('LTP("NIFTY")>99999')
    fx.caret(6)
    assert fx.boxes()[0].endswith("=NIFTY") and fx.panel.value() == "now: FALSE"


def test_every_function_goes_in_and_out(p, fx):
    """Each function's chip puts it in the formula and shows a box for each input."""
    fns = {f["name"]: f for f in p.server.get("/api/expr/functions")}
    seen = set()
    for cat in p.js("T.all('%s .fn-cat').map(b=>b.textContent)" % fx.panel.box):
        fx.cat(cat)
        for name in fx.chips():
            seen.add(name)
            fx.clear(), fx.chip(name)
            f = fns[name]
            assert fx.now().startswith(name + "(") and len(fx.boxes()) == (2 if f["params"] and f["params"][0].get("repeats") else len(f["params"])), name
    assert seen == set(fns)


# ------------------------------------------------------------------ rules
def test_rules_joined_named_and_deleted(p, al):
    a = al.new().add()
    a.btn("+ Add exit rule"), a.btn("+ Add exit rule")
    a.rule("ALGOPNL()>1", 0), a.rule("ALGOPNL()<-1", 1)
    p.set("#al-detail .rc-name", "target", 0)
    a.btn("ALL are TRUE")
    a.save()
    s = a.saved()[0]
    assert s["exit_join"] == "and" and [r["when"] for r in s["rules"]] == ["ALGOPNL()>1", "ALGOPNL()<-1"] and s["rules"][0]["name"] == "target"
    p.click("#al-detail .rule-card .rc-head .act")
    assert a.when() == "ALGOPNL()<-1" and "ANY is TRUE" not in p.text("#al-detail")


def test_triggers(p, al):
    """The rules wait for it: typed, saved, shown, taken away."""
    a = al.new().add()
    a.btn("+ Add entry trigger")
    assert "Entry trigger: write its condition" in a.block()
    a.rule("LTP(NIFTY)>99999"), a.btn("+ Add exit trigger")
    a.rule("LTP(NIFTY)>99998", 1)
    assert "no exit rules" in a.block() and a.value() == "now: FALSE"
    a.btn("+ Add exit rule"), a.rule("LTP(NIFTY)>1", 2)
    assert not a.block()
    a.start(), a.state("waiting")
    assert "Entry: when the entry trigger is TRUE" in p.dialogs[-1] and "Exit trigger: LTP(NIFTY)>99998" in p.dialogs[-1] and "once the exit trigger has been TRUE" in p.dialogs[-1]
    stat = lambda k: p.js("document.querySelector('#al-detail .rstat[data-trigger=%s]').innerText" % k)
    p.until(lambda: stat("entry_rules"), lambda t: "FALSE now" in t)
    assert "Waits for its entry trigger" in p.text("#al-list")
    a.btn("Square off"), p.click(".modal", "Entry trigger"), p.toast("entry trigger set TRUE")
    a.state("running"), p.until(lambda: stat("rules"), lambda t: "FALSE now" in t)
    assert "Exit rules wait for the exit trigger" in p.text("#al-detail")
    a.btn("Stop"), a.state("stopped")
    s = a.saved()[0]
    assert s["entry_trigger"]["when"] == "LTP(NIFTY)>99999" and s["exit_trigger"]["when"] == "LTP(NIFTY)>99998"
    p.click("#al-detail .rule-card .rc-head .act", None, 0), a.save()
    assert a.saved()[0]["entry_trigger"]["when"] == "" and a.when() == "LTP(NIFTY)>99998"


def test_an_alerts_trigger(p):
    a = Panel(p, True).new()
    a.rule("LTP(NIFTY)>1"), a.btn("+ Add trigger")
    at = p.server.get("/api/optionchain", underlying="NIFTY")["spot"]
    a.rule(f"LTP(NIFTY)>{at + 500}", 0)
    a.start(), a.state("active")
    p.until(lambda: p.text("#at-list"), lambda t: "Waits for its trigger" in t)
    assert "notified 0/1" in p.text("#at-detail")
    p.server.get("/test/price", name="NIFTY", p=at + 600)
    a.state("done")
    assert "Trigger is TRUE" in a.log() and "has been TRUE" in p.text("#at-detail")


def test_a_rule_that_sends_orders(p, al):
    a = al.new().add(2)
    a.pick(1, 1, "26300"), a.row(1, lambda x: x["sym"] == "NIFTY26122926300PE")
    a.btn("+ Add exit rule")
    a.rule("ALGOPNL()>99999999", 0, "orders")
    rows = "T.all('#al-detail .act-row')"
    first = lambda: p.js(rows + "[0].querySelector('select').selectedOptions[0].text")
    assert first().startswith("Leg 1 · NIFTY ATM CE")
    p.js(f"T.set({rows}[0].querySelector('select'),'1')")
    assert first() == "Leg 2 · NIFTY26122926300PE"
    a.pick(1, 1, "ATM"), a.row(1, lambda x: x["sel"][1] == "ATM")
    assert first().startswith("Leg 2 · NIFTY ATM PE")  # the order stays on its leg
    # its quantity, side; one on any other instrument
    p.js(f"T.set({rows}[0].querySelector('.qty-in'),'100')")
    assert "multiple of 65" in p.js(rows + "[0].innerText") and "Exit rule 1" in a.block()
    p.js(f"T.set([...{rows}[0].querySelectorAll('select')].find(s=>[...s.options].some(o=>o.value==='CLOSE')),'CLOSE')")
    assert "all held at that moment" in p.js(rows + "[0].innerText") and not a.block()
    a.btn("+ Add order")
    p.js(f"T.set({rows}[1].querySelector('select'),'other')")
    p.type("RELIANCE")
    p.until(rows + "[1].querySelectorAll('.xp-hit').length"), p.idle()
    p.js("[..." + rows + "[1].querySelectorAll('.xp-hit')].find(h=>h.innerText.includes('NSE')).click()")
    p.js("(()=>{const i=document.querySelector('#al-detail .rc-opts input[type=number]');return T.set(i,'0')})()")
    assert "fire 1 to 100 times" in a.block()
    p.js("T.set(document.querySelector('#al-detail .rc-opts input[type=number]'),'3')")
    p.js("(()=>{const i=document.querySelector('#al-detail .rc-opts input[type=checkbox]');i.click()})()")
    a.save()
    r = a.saved()[0]["rules"][0]
    assert r["times"] == 3 and r["stop"] and [(x["side"], x["leg"]) for x in r["actions"]] == [("CLOSE", 1), ("BUY", None)] and r["actions"][1]["symbol"] == "RELIANCE"
    p.js(rows + "[1].querySelector('.act').click()")
    assert p.js(rows + ".length") == 1


# ------------------------------------------------------------------ from Start to the end
def test_an_algo_from_start_to_square_off(p, al):
    """Waits for its entry rule, follows ATM until then, enters by the page's own words, exits by Square off."""
    a = al.new().add(2)
    a.pick(1, 2, "-1"), a.row(1, lambda x: x["sym"].endswith("26100PE"))
    a.btn("+ Add entry rule"), a.btn("+ Add exit rule")
    a.rule("LTP(NIFTY)>=26400", 0), a.rule("ALGOPNL()>99999999", 1)
    p.answer = False
    a.start()
    text = p.until(lambda: p.dialogs and p.dialogs[-1])
    p.idle()
    assert a.state() == "draft" and "NIFTY ATM CE (now NIFTY26122926150CE) MKT NRML (new trade)" in text and "NIFTY ATM-1 PE" in text
    assert "Entry: when the entry rule is TRUE" in text and "Entry rule 1: LTP(NIFTY)>=26400 → enter" in text and "TRUE NOW" not in text and "paper (simulated)" in text
    p.answer = True
    a.start(), a.state("waiting")
    assert "Waits for its entry rule" in p.text("#al-list") and "not entered" in p.text("#al-live") and not a.saved()[0]["legs"][0]["entry_order"]
    p.server.get("/test/price", name="NIFTY", p=26300)
    a.row(0, lambda x: x["sym"].endswith("26300CE"))
    p.server.get("/test/price", name="NIFTY", p=26410)
    a.state("running")
    p.until(lambda: [x["status"] for x in a.rows()], ["open", "open"])
    r = a.rows()
    assert [x["sym"].split()[0] for x in r] == ["NIFTY26122926400CE", "NIFTY26122926350PE"] and all(x["entry"] != "-" for x in r)
    assert "Entry filled" in a.log() and not p.js("T.all('#al-legs select').length")
    p.until(lambda: "FALSE now" in p.text("#al-detail"))
    held = {x["symbol"]: x["qty"] for x in p.server.get("/api/positions")}
    assert held == {"NIFTY26122926400CE": 65, "NIFTY26122926350PE": 65}
    p.set("#al-detail input.nm", "Renamed"), a.save()  # allowed while it runs
    assert a.saved()[0]["name"] == "Renamed" and a.state() == "running"
    a.btn("Square off")
    assert "exit (square off every leg)" in p.until(lambda: p.dialogs[-1] if "rules of" in p.dialogs[-1] else "")
    a.state("done")
    p.until(lambda: [x["status"] for x in a.rows()], ["closed", "closed"])
    assert not any(x["qty"] for x in p.server.get("/api/positions")) and "REALISED" in p.text("#al-live").upper()
    a.btn("Delete"), p.until(lambda: a.saved(), [])


def test_stop_and_resume(p, al):
    a = al.new().add()
    a.btn("+ Add exit rule"), a.rule("ALGOPNL()>99999999")
    a.start(), a.state("running")
    p.until(lambda: [x["status"] for x in a.rows()], ["open"])
    a.btn("Stop monitoring"), a.state("stopped")
    p.dialogs.clear()
    a.btn("Resume")
    assert "No entry orders are sent" in p.until(lambda: p.dialogs and p.dialogs[0])
    a.state("running")
    a.btn("Stop"), a.state("stopped")
    a.btn("Square off")
    p.until(lambda: "at market now?" in p.dialogs[-1])
    a.state("done", "stopped")
    p.until(lambda: [x["qty"] for x in p.server.get("/api/positions") if x["qty"]], [])
    assert len(p.server.get("/api/orders")) == 2


def test_which_rules_to_set_true(p, al):
    a = al.new().add()
    a.btn("+ Add entry rule"), a.btn("+ Add exit rule")
    a.rule("LTP(NIFTY)>99999", 0), a.rule("ALGOPNL()>99999999", 1)
    a.start(), a.state("waiting")
    p.click("#al-list", "Square off")
    p.until("T.all('.modal').length")
    p.click(".modal", "Cancel")
    assert a.state() == "waiting"
    a.btn("Square off"), p.click(".modal", "Entry rules")
    p.toast("entry rules set TRUE")
    a.state("running")
    p.until(lambda: [x["status"] for x in a.rows()], ["open"])


def test_a_refused_order(p, al):
    a = al.new().add()
    p.server.get("/test/broker", symbol="NIFTY26122926150CE", side="BUY", how="refuse")
    a.start(), a.state("stopped", "done")
    assert "margin shortfall" in p.until(a.log, lambda t: "shortfall" in t) and a.rows()[0]["status"] in ("error", "not sent")
    p.toast("margin shortfall")


def test_stop_while_orders_go_out(p, al):
    a = al.new().add(2)
    p.js("T.set(document.querySelectorAll('#al-legs tbody tr')[1].children[1].querySelector('select'),'SELL')")
    p.server.get("/test/broker", symbol="NIFTY26122926150CE", side="BUY", how="rest")
    a.start(), a.state("sending orders", "entering")
    a.btn("Stop"), a.state("stopped")
    p.until(lambda: any(o["status"] == "OPEN" for o in p.server.get("/api/orders")), False)
    assert not [x for x in p.server.get("/api/positions") if x["qty"]]


def test_start_refused_by_the_server(p, al):
    a = al.new().add()
    a.btn("+ Add exit rule"), a.rule("LTP(NIFTY)>1")
    a.start()
    p.toast("already TRUE")
    assert "⚠ TRUE NOW" in p.dialogs[-1] and a.state() == "draft"
    p.idle(), a.rule("NOPE(1)"), a.start(), p.until("T.all('.toast.err').length")
    assert a.state() == "draft"


def test_what_blocks_a_start(p, al):
    a = al.new()
    a.btn("+ Add exit rule"), a.rule("ALGOPNL()>1")
    assert "No legs: add legs" in a.block()
    a.start(), p.until("T.all('.toast.err').length")
    assert a.state() in ("draft", "unsaved")


def test_an_alert_only_notifies(p):
    a = Panel(p, True).new().add()
    a.rule("LTP(LEG(1))>0")
    a.start()
    a.state("done")
    assert "TRUE" in a.log() and not p.server.get("/api/orders") and "notified 1/1" in p.text("#at-detail") and p.dialogs == []
    p.toast("LTP(LEG(1))>0")
    # with a leg of its own it runs on, and can be stopped
    a.rule("ALGOPNL()>99999999"), a.start(), a.state("active")
    assert p.until(lambda: a.rows()[0]["status"], "followed") and a.rows()[0]["entry"] != "-"
    a.btn("Stop"), a.state("stopped")


def test_an_alert_that_names_orders_sends_none(p):
    a = Panel(p, True).new().add()
    a.rule("LTP(NIFTY)>1", 0, "orders")
    a.start(), a.state("done")
    assert "BUY 65" in a.log() and not p.server.get("/api/orders")


def test_an_alert_without_rules(p):
    a = Panel(p, True).new()
    p.click("#at-detail .rule-card .rc-head .act")
    assert "No rules: add one" in a.block()
    a.btn("+ Add rule"), a.rule("ALGOPNL()>1")
    assert "need legs" in a.block()


def test_the_product_follows_what_is_traded(p, al):
    """Stocks CNC, F&O NRML, in the box, the confirmation, the orders and a basket; MIS stays MIS."""
    box = "[...document.querySelectorAll('#al-detail .ad-sec select')].find(s=>[...s.options].some(o=>o.text==='MIS'))"
    seen = lambda: p.js(f"(s=>[s.selectedOptions[0].text,[...s.options].map(o=>o.text)])({box})")
    sent = lambda: sorted((o["symbol"][:8], o["product"], o["status"]) for o in p.server.get("/api/orders"))
    a = al.new()
    assert seen() == ["NRML", ["NRML", "MIS"]]
    a.add(), a.name(0, "RELIANCE", "Enter"), a.row(0, lambda r: r["sym"] == "RELIANCE" and r["ltp"] > 0)
    assert seen() == ["CNC", ["CNC", "MIS"]]
    a.start(), a.state("done")
    assert "BUY 1 RELIANCE" in p.dialogs[-1] and " CNC " in p.dialogs[-1] and "NRML" not in p.dialogs[-1]
    assert sent() == [("RELIANCE", "CNC", "COMPLETE")]
    # both kinds, and a rule's order on another instrument counts too
    p.server.post("/api/paper/reset")
    a.new().add()
    assert seen()[0] == "NRML"
    a.add(), a.name(1, "INFY", "Enter"), a.row(1, lambda r: r["sym"] == "INFY" and r["ltp"] > 0)
    assert seen() == ["NRML / CNC", ["NRML / CNC", "MIS"]]
    a.btn("Save to basket"), p.until("T.all('.modal').length"), p.click(".modal", "New basket"), p.toast("Added to basket")
    assert [x["product"] for x in p.server.get("/api/baskets")[0]["items"]] == ["NRML", "CNC"]
    a.start(), a.state("done")
    assert sent() == [("INFY", "CNC", "COMPLETE"), ("NIFTY261", "NRML", "COMPLETE")]
    # MIS, kept when the instrument changes
    p.server.post("/api/paper/reset")
    a.new().add(), p.js(f"T.set({box},'MIS')")
    a.name(0, "TCS", "Enter"), a.row(0, lambda r: r["sym"] == "TCS" and r["ltp"] > 0)
    assert seen() == ["MIS", ["CNC", "MIS"]]
    a.start(), a.state("done")
    assert " MIS " in p.dialogs[-1] and sent() == [("TCS", "MIS", "COMPLETE")]


def test_the_description_is_white_in_the_light_theme(p, both):
    both.new(), p.click(f"{both.box} .ad-desc summary")
    bg = lambda: p.js("getComputedStyle(document.querySelector('%s .ad-desc textarea')).backgroundColor" % both.box)
    dark = bg()
    p.js("document.querySelector('#theme-pick [data-t=light]').click()")
    assert bg() == "rgb(255, 255, 255)" != dark


# ------------------------------------------------------------------ the phone
def test_the_phone_is_linked_and_rings_for_a_ticked_one_only(p, both):
    ring, box = "document.querySelector('%s .ad-phone input')" % both.box, "!!document.querySelector('.modal')"
    button, state = f"#view-{both.view} .ph-btn", "document.querySelector('.ph-state')?.innerText"
    read = lambda: p.server.get("/api/phone")
    both.new()
    assert p.text(button) == "📱 Phone off" and not p.js(ring + ".checked")
    p.js(ring + ".click()"), p.until(box)  # nothing linked yet
    p.click(".modal", "Cancel"), p.until(box, False)
    assert not p.js(ring + ".checked") and not read()["on"]
    p.js(ring + ".click()"), p.until(box), p.click(".modal", "Turn on")
    p.until(state, lambda t: t and "Waiting" in t)
    s = read()
    assert p.text(".ph-topic") == s["topic"] and p.js("document.querySelectorAll('.ph-qr svg path').length") == 2
    p.click(".modal", "Send test"), p.until("document.querySelector('.modal .err').innerText", lambda t: "isn't connected" in t)
    host, port = s["server"][7:].split(":")
    phone = FakePhone(host, int(port), s["topic"])
    try:
        p.until(state, lambda t: "Phone connected" in t)
        p.click(".modal", "Send test"), p.until("document.querySelector('.modal .err').innerText", lambda t: t.startswith("Sent."))
        assert len(phone.got) == 1
        p.click(".modal", "Close"), p.until(box, False)
        assert p.js(ring + ".checked") and p.text(button) == "📱 Phone on" and both.fits()
        both.rule("1=1") if both.noun == "alert" else both.add().btn("+ Add entry rule").rule("1=1", then="enter")
        both.start(), both.state("done")
        p.until(lambda: len(phone.got), lambda n: n == 2)
        assert phone.got[-1]["title"] == f"New {both.noun} 1" and "TRUE" in phone.got[-1]["message"]
        assert both.saved()[0]["phone"] and p.js(ring + ".checked")
        p.js(ring + ".click()"), both.save(), both.start(), both.state("done")
        assert len(phone.got) == 2 and not both.saved()[0]["phone"]
    finally:
        phone.leave()
    p.click(button), p.until(box), p.click(".modal", "New code")
    p.until("document.querySelector('.ph-topic').innerText", lambda t: t != s["topic"])
    p.click(".modal", "Turn off"), p.until("T.all('.modal button').some(b=>b.innerText==='Turn on')")
    p.key("Escape"), p.until(box, False)
    assert p.text(button) == "📱 Phone off"


def test_the_page_says_when_the_phone_is_not_there(p):
    p.server.call("PUT", "/api/phone", {"on": True})
    p.open()
    a = Panel(p, True).new().rule("1=1")
    p.until("document.querySelector('#view-alerts .ph-btn').textContent", lambda t: "not connected" in t)
    p.js("document.querySelector('%s .ad-phone input').click()" % a.box)
    a.start(), p.toast("Phone not rung: it isn't connected")
    p.until(a.log, lambda t: "Phone not rung" in t)


# ------------------------------------------------------------------ positions and baskets
def buy(p, q, side="BUY", lots=1):
    i = next(x for x in p.server.get("/api/search", q=q, options="true") if x["tradable"])
    p.server.post("/api/orders", {"token": i["token"], "side": side, "qty": i["lot_size"] * lots, "order_type": "MARKET", "product": "NRML", "price": 0, "trigger_price": 0})
    return i


def test_legs_from_positions(p, both):
    a = both
    i, j = buy(p, "SENSEX 85000 CE", lots=2), buy(p, "NIFTY 26000 PE", "SELL")
    a.new().btn("+ From my positions")
    p.until(f"T.all('{a.box} .picker input[type=checkbox]').length", 2)
    a.btn("Add selected"), p.toast("Tick the positions")
    p.js(f"T.all('{a.box} .picker input[type=checkbox]').forEach(c=>c.click())")
    a.btn("Add selected")
    p.until(lambda: len(a.rows()), 2)
    p.idle()
    r = {x["sym"]: x for x in p.until(a.rows, lambda r: all("held" in x["status"] for x in r))}
    if a.noun == "algo":
        assert "held +40 · BUY 40 at entry" == r[i["symbol"]]["status"] and "held -65 · SELL 65 at entry" == r[j["symbol"]]["status"] and r[i["symbol"]]["entry"] != "-"
        p.js("T.set(T.all('#al-legs tbody tr').find(r=>r.innerText.includes('SENSEX')).children[1].querySelector('select'),'SELL')")
        a.start(), a.state("done")
        assert "you hold +40 → flat" in p.dialogs[-1] and "you hold -65 → -130" in p.dialogs[-1]
        assert {x["symbol"]: x["qty"] for x in p.server.get("/api/positions") if x["qty"]} == {j["symbol"]: -130}
    else:
        a.rule("ALGOPNL()>99999999"), a.start(), a.state("active")
        assert p.until(lambda: [x["status"] for x in a.rows()], ["followed", "followed"])
    a.new().btn("+ From my positions"), a.btn("Close")
    assert not p.js(f"T.all('{a.box} .picker').length")


def test_legs_to_a_basket_and_back(p, al):
    a = al.new().add(2)
    a.pick(1, 1, "26300"), a.row(1, lambda x: x["sym"].endswith("26300PE"))
    a.btn("Save to basket")
    p.until("T.all('.modal').length")
    p.click(".modal", "New basket"), p.toast("Added to basket")
    b, = p.server.get("/api/baskets")
    assert [(x["instrument"]["symbol"], x["side"], x["qty"], x["order_type"]) for x in b["items"]] == [("NIFTY26122926150CE", "BUY", 65, "MARKET"), ("NIFTY26122926300PE", "BUY", 65, "MARKET")]
    a.new().btn("+ From basket"), a.btn("Add")
    p.toast("Added 2 leg(s)")
    assert [x["sym"].split()[0] for x in a.rows()] == ["NIFTY26122926150CE", "NIFTY26122926300PE"]
    # a rule that executes it
    p.click("#al-legs .act"), p.click("#al-legs .act")
    a.btn("+ Add entry rule"), a.rule("LTP(NIFTY)>1", 0, "basket")
    a.start(), a.state("done")
    assert 'execute basket "' in p.dialogs[-1] and len(p.server.get("/api/orders")) == 2
    p.server.call("DELETE", f"/api/baskets/{b['id']}") if b["id"] else None


def test_a_leg_from_the_order_side_of_the_page(p):
    """The sidebar's Add to algo: a tradable goes to the algo, an index to the alert."""
    a, w = Panel(p), Panel(p, True)
    add = "import('/js/algos.js').then(async m=>{const i=(await T.json('/api/search?options=true&q='+encodeURIComponent(%s))).find(x=>%s);m.addToAlgo(i,{side:'SELL'})})"
    p.js(add % ("'NIFTY 26000 PE'", "x.tradable"))
    a.row(0, lambda x: x["sym"] == "NIFTY26122926000PE" and x["side"] == "SELL")
    p.js(add % ("'NIFTY 26000 PE'", "x.tradable"))
    p.toast("is already a leg")
    p.js(add % ("'NIFTY'", "!x.tradable"))
    w.row(0, lambda x: x["sym"] == "NIFTY 50")
    assert "active" in p.js("document.getElementById('view-alerts').className")


def test_algos_pushed_by_the_server(p, al):
    """One made or stopped elsewhere shows up by itself."""
    al.open()
    i = next(x for x in p.server.get("/api/search", q="NIFTY 26000 PE", options="true") if x["tradable"])
    a = p.server.post("/api/algos", {"name": "Elsewhere", "mode": "enter", "legs": [{"token": i["token"], "side": "BUY", "lots": 1, "order_type": "MARKET"}],
                                     "rules": [{"when": "ALGOPNL()>99999999", "then": "exit"}]})
    p.server.post(f"/api/algos/{a['id']}/start")
    p.until(lambda: al.cards(), ["Elsewhere"])
    al.select("Elsewhere"), al.state("running")
    p.server.post(f"/api/algos/{a['id']}/stop")
    al.state("stopped")
    assert "Resume" in p.text("#al-detail")


def test_a_list_pushed_before_the_last_answer_changes_nothing(p, both):
    a = both.new()
    if a.noun == "algo":
        a.add().btn("+ Add entry rule")
    a.rule("LTP(NIFTY)>99999").save()
    stale = lambda: (p.server.get("/api/algos"), 1)
    push = lambda old: p.js("import('/js/api.js').then(m=>m.Feed._emitEvent({type:'algos',algos:%s,seq:%s}))", *old)
    old = stale()
    a.start(), a.state("waiting", "active"), push(old)
    assert a.state() in ("waiting", "active") and "DRAFT" not in p.text(f"#{a.d}-list").upper()
    a.btn("Stop"), a.state("stopped")
    old = stale()
    a.new().rule("LTP(NIFTY)>99999") if a.noun == "alert" else a.new().add()
    a.save(), push(old)
    assert len(a.cards()) == 2
    old = stale()
    a.btn("Delete"), p.until(lambda: len(a.cards()), 1)
    push(old)
    assert len(a.cards()) == 1


# ------------------------------------------------------------------ how the boxes look
def test_what_is_in_a_box_is_centred(p):
    boxes = "[...document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not(.nm),select')].filter(b=>getComputedStyle(b).textAlign!=='center').map(b=>b.outerHTML.slice(0,120))"
    for k, t in enumerate(TABS):
        p.tab(t)
        if t in ("algos", "alerts"):
            a = Panel(p, t == "alerts").new().add()
            a.btn("+ Add exit rule" if t == "algos" else "+ Add rule")
        assert p.js(boxes) == [], t


def test_a_quantity_is_shown_whole(p, both):
    a = both.new().add()
    a.name(0, "ASIANPAINT FUT", "Enter")
    a.row(0, lambda x: x["sym"].startswith("ASIANPAINT"))
    room = "T.all('#%s-legs input').filter(i=>i.scrollWidth>i.clientWidth).map(i=>i.className+'='+i.value)" % a.d
    for w, h in ((1500, 900), (1000, 600)):
        p.size(w, h)
        for q in ("250", "2500", "250000"):
            a.cell(0, ".qty-in", q)
            assert p.js(room) == [], (w, q)
        a.cell(0, "td:not(.q)>input[type=number]:not(.qty-in)", "1")
        p.idle()
        assert a.fits(), (w, h)


# ------------------------------------------------------------------ the order ticket
TICKET = """(()=>{const m=document.querySelector('.modal');if(!m)return null;const [lots,price,trig]=[...m.querySelectorAll('input')],s=[...m.querySelectorAll('select')];
  return {type:s.find(x=>[...x.options].some(o=>o.value==='SL-M')).value,lots:lots.value,price:price.value,trig:trig.value,priceOff:price.disabled,trigOff:trig.disabled,
    ltp:m.querySelector('.quote b')?.innerText.replace(/,/g,''),err:m.querySelector('.err').innerText,text:m.innerText}})()"""


def ticket(p, q, side="BUY"):
    p.js("import('/js/orders.js').then(async o=>{const i=(await T.json('/api/search?options=true&q='+encodeURIComponent(%s))).find(x=>x.tradable);o.openTicket(i,%s)})", q, side)
    return p.until(TICKET, lambda t: t and t.get("ltp") and (t["price"] or t["type"] != "LIMIT"))


@pytest.mark.parametrize("q,side", [("NIFTY 26000 CE", "SELL"), ("SENSEX 85600 PE", "BUY"), ("RELIANCE", "BUY"), ("NIFTY FUT", "SELL"), ("CRUDEOIL 5450 CE", "BUY")])
def test_a_ticket_is_limit_at_ltp(p, q, side):
    t = ticket(p, q, side)
    assert t["type"] == "LIMIT" and t["trigOff"] and not t["priceOff"] and float(t["price"]) == pytest.approx(float(t["ltp"]), abs=1.0)


def test_an_order_from_the_ticket(p):
    t = ticket(p, "NIFTY 26000 CE")
    kind = "T.set([...document.querySelectorAll('.modal select')].find(x=>[...x.options].some(o=>o.value==='SL-M')),'%s')"
    for typ, price_off, trig_off in (("MARKET", True, True), ("SL", False, False), ("SL-M", True, False), ("LIMIT", False, True)):
        p.js(kind % typ)
        now = p.js(TICKET)
        assert (now["priceOff"], now["trigOff"]) == (price_off, trig_off), typ
    assert p.until(TICKET, lambda x: x["price"])["price"] == t["price"]
    p.set(".modal input", "1.5"), p.click(".modal .mf", "BUY")
    assert "whole number" in p.js(TICKET)["err"] and not p.server.get("/api/orders")
    p.set(".modal input", "2"), p.click(".modal .mf", "BUY 2 lot(s)")
    p.toast("placed"), p.until("!document.querySelector('.modal')")
    o, = p.server.get("/api/orders")
    assert (o["side"], o["qty"], o["order_type"], o["status"]) == ("BUY", 130, "LIMIT", "COMPLETE")
    p.tab("positions")
    p.until(lambda: "26000" in p.text("#view-positions"))
    p.tab("orders")
    assert "NIFTY" in p.until(lambda: p.text("#view-orders"), lambda t: "NIFTY" in t)


def test_the_ticket_closes(p):
    ticket(p, "RELIANCE"), p.key("Escape")
    assert not p.js("document.querySelector('.modal')&&1")
    ticket(p, "RELIANCE"), ticket(p, "INFY")
    assert p.js("document.querySelectorAll('.modal').length") == 1
    p.click(".modal", "Cancel")
    assert not p.js("document.querySelector('.modal')&&1")


def test_a_resting_order_is_cancelled_from_the_page(p):
    ticket(p, "RELIANCE")
    p.set(".modal input", "10", 1), p.click(".modal .mf", "BUY"), p.toast("placed")
    p.tab("orders")
    p.until("!!document.querySelector('#view-orders button[title=\"Cancel order\"]')")  # shown on hover
    p.js("document.querySelector('#view-orders button[title=\"Cancel order\"]').click()")
    p.until(lambda: [o["status"] for o in p.server.get("/api/orders")], ["CANCELLED"])


# ------------------------------------------------------------------ baskets
def test_a_basket_from_the_page(p):
    p.tab("baskets"), p.click("#bk-new")
    p.until("T.all('#bk-detail input').length")
    p.focus("#bk-detail input[placeholder^=Add]"), p.type("NIFTY 26000 CE")
    p.until("T.all('#bk-detail .pr').length&&T.all('#bk-detail .pr')[0].innerText.includes('26000 CE')")
    p.click("#bk-detail .pr", "B")
    p.until("T.all('#bk-items tbody tr').length", 1)
    p.set("#bk-items .qty-in", "100")
    assert "multiple of the lot size" in p.text("#bk-block")
    p.set("#bk-items .qty-in", "130")
    p.until(lambda: p.text("#bk-block"), "")
    p.answer = False
    p.click("#bk-detail", "Execute")
    assert "BUY 130 NIFTY26122926000CE" in p.until(lambda: p.dialogs and p.dialogs[-1])
    p.idle()
    assert not p.server.get("/api/orders")
    p.answer = True
    p.click("#bk-detail", "Execute"), p.toast("all filled")
    assert [(o["side"], o["qty"]) for o in p.server.get("/api/orders")] == [("BUY", 130)]
    p.click("#bk-detail", "Delete")
    p.until(lambda: p.server.get("/api/baskets"), [])


def test_a_basket_taken_back(p):
    i, j = (next(x for x in p.server.get("/api/search", q=q, options="true") if x["tradable"]) for q in ("NIFTY 26300 CE", "NIFTY 26000 CE"))
    it = lambda x, side: {"token": x["token"], "side": side, "qty": 65, "product": "NRML", "order_type": "MARKET"}
    p.server.post("/api/baskets", {"name": "spread", "items": [it(j, "SELL"), it(i, "BUY")]})
    p.server.get("/test/broker", symbol=j["symbol"], side="SELL", how="refuse")
    p.tab("baskets"), p.until("T.all('#bk-items tbody tr').length", 2)
    p.click("#bk-detail", "Execute")
    said = p.until(lambda: next((d for d in p.dialogs if "taken back" in d), None), seconds=25)
    assert "FAILED" in said and "THEN REVERSED" in said and not [x for x in p.server.get("/api/positions") if x["qty"]]


# ------------------------------------------------------------------ buy is blue, sell is red
BLUE, RED = "rgb(42, 125, 225)", "rgb(220, 60, 61)"


def test_the_side_box_has_the_colour_of_the_side(p, both):
    fill = "(()=>{const s=document.querySelector('%s select.side-pick');const c=getComputedStyle(s);return [s.value,c.backgroundColor,c.color]})()"
    option = "(()=>{const s=document.querySelector('%s select.side-pick');return [...s.options].map(o=>getComputedStyle(o).color)})()"
    leg, white = f"#{both.d}-legs", "rgb(255, 255, 255)"
    both.new().add()
    for theme in ("dark", "light"):
        p.js("document.querySelector('#theme-pick [data-t=%s]').click()" % theme)
        for side, colour in (("SELL", RED), ("BUY", BLUE)):
            both.cell(0, "select.side-pick", side)
            assert p.js(fill % leg) == [side, colour, white]
        assert len(set(p.js(option % leg))) == 2  # the open list: each in its own
    if both.d == "al":
        both.btn("+ Add exit rule").rule("LTP(NIFTY) > 1", then="orders")
        card = f"{both.box} .rule-card"
        p.until(f"!!document.querySelector('{card} select.side-pick')")
        plain = "getComputedStyle(document.querySelector('%s .act-row select:not(.side-pick)')).backgroundColor" % card
        for side, colour in (("SELL", RED), ("BUY", BLUE), ("CLOSE", p.js(plain))):
            p.js("T.set(document.querySelector('%s select.side-pick'),%s)" % (card, browser.json.dumps(side)))
            assert p.js(fill % card)[:2] == [side, colour]
    else:
        both.rule("LTP(NIFTY) > 1")
    both.cell(0, "select.side-pick", "SELL")
    both.save()
    p.open(fresh=False), both.open()
    p.until(f"!!document.querySelector('{leg} select.side-pick')")
    assert p.js(fill % leg)[:2] == ["SELL", RED]


def test_the_sides_in_a_text(p):
    said = lambda t: p.js("import('/js/fmt.js').then(m=>m.sided(%s).filter(x=>x.nodeType).map(x=>[x.className,x.innerText??x.textContent]))", t)
    assert said("held -75 · SELL 1,300 at entry") == [["side-SELL", "-75"], ["side-SELL", "SELL 1,300"]]
    assert said("open · now +150; BUYBACK, now -2.50%, P&L -75") == [["side-BUY", "+150"]]


def test_the_sides_colours_elsewhere(p):
    i, j = (next(x for x in p.server.get("/api/search", q=q, options="true") if x["tradable"]) for q in ("NIFTY 26000 CE", "NIFTY 26300 CE"))
    it = lambda x, side: {"token": x["token"], "side": side, "qty": 65, "product": "NRML", "order_type": "MARKET"}
    p.server.post("/api/baskets", {"name": "spread", "items": [it(i, "BUY"), it(j, "SELL")]})
    order(p, i), order(p, j, "SELL")
    p.tab("baskets"), p.until("T.all('#bk-items tbody tr').length", 2)
    assert p.js("T.all('#bk-items select.side-pick').map(s=>getComputedStyle(s).backgroundColor)") == [BLUE, RED]
    p.js("T.set(T.all('#bk-items select.side-pick')[0],'SELL')")
    assert p.js("getComputedStyle(T.all('#bk-items select.side-pick')[0]).backgroundColor") == RED
    assert p.js("T.all('#bk-list .sub span').map(s=>[s.className,s.innerText])") == [["side-BUY", "1 buy"], ["side-SELL", "1 sell"]]
    p.set("#bk-items .qty-in", "7")
    p.until("T.all('#bk-block span').map(s=>[s.className,s.innerText])", [["side-SELL", "SELL"]])
    p.focus("#bk-items select.side-pick"), p.key("Tab"), p.js("T.all('#bk-items select.side-pick')[1].focus({focusVisible:true})")
    assert p.js("getComputedStyle(document.activeElement).outlineStyle") == "solid"
    p.tab("positions")
    p.until("T.all('#pos-body .side-BUY').map(s=>s.innerText)", ["+65"]), p.until("T.all('#pos-body .side-SELL').map(s=>s.innerText)", ["-65"])


# ------------------------------------------------------------------ Movers, the watchlist, the option chain
def test_movers_sorted(p):
    p.tab("movers")
    p.click("#mv-direction", "Either way"), p.click("#mv-unit", "since open"), p.set("#mv-pct", "0")
    names = "T.all('#mv-table tr.click').map(r=>r.cells[0]?.innerText.split('\\n')[0].trim())"
    p.until(names, lambda n: len(n) > 20, 25)
    p.click("#view-movers", "Sort"), p.click(".show-menu", "Name")
    p.until(names, lambda n: n and n == sorted(n))
    p.click(".show-menu", "Name")
    p.until(names, lambda n: n and n == sorted(n, reverse=True))
    p.click(".show-menu", "LTP")
    p.until("T.all('#mv-table tr.click').map(r=>Number(r.cells[1].innerText.replace(/,/g,'')))", lambda v: v and v == sorted(v, reverse=True))
    p.key("Escape"), p.set("#mv-pct", "99")
    p.until(names, [])


def test_movers_in_months(p):
    p.tab("movers"), p.click("#mv-direction", "Either way"), p.set("#mv-pct", "0"), p.click("#mv-unit", "months")
    assert p.js("T.all('#mv-minute-presets button').map(b=>b.innerText)") == ["1", "2", "3", "6", "9", "12"]
    p.click("#mv-minute-presets", "6")
    p.until(lambda: p.text("#mv-table th:nth-child(3)"), "Close 6 months ago")
    p.until("T.all('#mv-table tr.click').length", lambda n: n > 20, 25)
    assert "since the close 6 months ago" in p.text("#mv-status") and p.js("document.querySelector('#mv-table tr.click td:nth-child(3)').title") == "Close on 2026-06-26"
    p.set("#mv-minutes", "13"), p.until(lambda: p.text("#mv-status"), "Months must be 1–12; percent 0 or more.")
    p.open(fresh=False), p.tab("movers")
    assert p.js("[document.querySelector('#mv-unit .on').innerText,document.getElementById('mv-minutes').value]") == ["months", "6"]


def interval(p, iv):
    p.js("document.querySelector('.pick-btn').click()"), p.js("T.all('.pick-row button').find(b=>b.innerText===%s).click()", iv)


def test_a_candle_a_month(p):
    p.tab("chart"), p.idle(), interval(p, "1mo")
    times = "(window.__series[0].data||[]).map(b=>new Date(b.time*1000).toISOString().slice(0,10))"
    t = p.until(times, lambda t: len(t) > 60 and all(x.endswith("-01") for x in t))
    assert t[-1] == "2026-12-01" and t[-2] == "2026-11-01"
    p.server.get("/test/price", name="NIFTY", p=26400)  # this month's candle, not a new one
    p.until("window.__series[0].data.at(-1).close", 26400)
    assert p.js(times) == t


def test_the_chart_s_intervals(p):
    p.tab("chart"), p.idle()
    assert p.text(".pick-btn") == "5m ▾" and p.js("document.querySelector('.pick-btn').offsetWidth") < 80
    p.click("#view-chart", "5m ▾")
    assert p.js("T.all('.pick-row').map(r=>[...r.children].map(b=>b.innerText).join(' '))") == ["1m 2m 3m 4m 5m 10m 15m 30m 45m 75m 125m", "1h 2h 3h 4h", "1D 1W 1mo"]
    assert p.js("T.all('.pick-row .on').map(b=>b.title)") == ["5 minutes"]
    p.key("Escape")
    assert not p.js("T.all('.pick-row').length")
    times = "(window.__series[0].data||[]).slice(-40).map(b=>new Date(b.time*1000).toISOString().slice(11,16))"
    interval(p, "75m")
    assert p.text(".pick-btn") == "75m ▾" and not p.js("T.all('.pick-row').length")
    p.until(times, lambda t: len(t) == 40 and set(t) == {"09:15", "10:30", "11:45", "13:00", "14:15"})
    n = p.js("window.__series[0].data.length")
    p.server.get("/test/price", name="NIFTY", p=26400)       # 11:00: the candle of 10:30, not a new one
    p.until("window.__series[0].data.at(-1).close", 26400)
    assert p.js("window.__series[0].data.length") == n and p.js(times)[-1] == "10:30"


def test_a_shut_market_draws_no_candle(p):
    """The last price arrives at any hour, stamped with that hour."""
    p.tab("chart"), p.idle(), interval(p, "1h")
    n = p.until("(window.__series[0].data||[]).length", lambda n: n > 20)
    tick = """(async()=>{const {Feed}=await import('/js/api.js'),t=[...Feed.ticks.values()].find(t=>Math.abs(t.ltp-26150)<200);
      Feed.ws.onmessage({data:JSON.stringify({type:'ticks',data:[{...t,ltp:%s,ts:Date.parse(%s)/1000}]})});return window.__series[0].data.length})()"""
    for at in ("2027-01-02T11:00+05:30", "2026-12-28T20:00+05:30", "2026-12-29T09:08+05:30"):    # a Saturday, an evening, the pre-open
        assert p.js(tick, 26155, at) == n, at
    assert "26,155.00" in p.text("#chart-ltp")
    assert p.js(tick, 26155, "2026-12-29T09:16+05:30") == n + 1


def test_a_commodity_s_candles_start_at_nine(p):
    p.tab("chart"), p.idle(), interval(p, "2h")
    p.js("(async()=>{const m=await import('/js/chart.js'),r=await (await fetch('/api/search?q=GOLD&limit=25&options=true')).json();window.__inst=r.find(i=>i.exchange==='MCX'&&i.kind==='FUT');m.showInstrument(window.__inst)})()")
    p.until("window.__inst&&document.getElementById('chart-title').textContent.includes('GOLD')")
    times = "(window.__series[0].data||[]).slice(-30).map(b=>new Date(b.time*1000).toISOString().slice(11,16))"
    p.until(times, lambda t: len(t) == 30 and set(t) <= {"09:00", "11:00", "13:00", "15:00", "17:00", "19:00", "21:00", "23:00"})


def test_a_click_opens_the_chart(p):
    p.js("T.all('.wl-row')[3].click()")
    p.until("document.getElementById('view-chart').classList.contains('active')")
    p.until("window.__series.some(s=>s.data.length>5)")


def test_the_option_chain(p):
    p.tab("chain")
    p.until("T.all('.chain td.strike').length>10")
    assert p.js("T.all('.chain td.strike').some(t=>t.innerText.includes('26150')||t.innerText.includes('26,150'))")


# ------------------------------------------------------------------ the page itself
def test_the_layout_is_remembered(p):
    p.tab("orders"), p.tab("pairs")
    p.click("#left-toggle")
    p.js("document.querySelector('#theme-pick [data-t=light]').click()")
    p.open(fresh=False)
    on = "[...document.querySelectorAll('.pane-tabs .tab.active')].map(t=>t.dataset.view)"
    assert p.js(on) == ["orders", "pairs"] and p.js("document.querySelector('.layout').classList.contains('no-left')") and p.js("document.documentElement.dataset.theme") == "light"
    menu = "document.querySelector('.tab[data-view=\"%s\"]').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:300,clientY:60}))"
    p.click("#left-toggle"), p.js(menu % "algos"), p.click(".tab-menu", "Move to left side")
    assert p.js("document.getElementById('view-algos').closest('.pane-views').dataset.pane") == "left"
    p.js(menu % "chart")
    assert "Move to" not in p.text(".tab-menu")
    p.click(".tab-menu", "Reset tabs")
    assert p.js("document.getElementById('view-algos').closest('.pane-views').dataset.pane") == "right"


def test_a_damaged_memory_is_ignored(p):
    p.js("localStorage.setItem('tab-layout','{\"left\":[\"nope\",\"chart\"],\"right\":7}'.replace('7','[\"orders\",\"orders\"]'))")
    for k in ("an-hidden", "an-view", "movers", "pair", "wl-sort", "show:positions", "wl-active", "bk-last"):
        p.js("localStorage.setItem(%s,'{oops')", k)
    p.open(fresh=False)
    assert sorted(p.js("[...document.querySelectorAll('.pane-tabs .tab')].map(t=>t.dataset.view)")) == sorted(TABS)


def test_the_page_reconnects(p):
    p.js("import('/js/api.js').then(m=>m.Feed.ws.close())")
    p.until("import('/js/api.js').then(m=>m.Feed.connected)", False)
    p.until("import('/js/api.js').then(m=>m.Feed.connected)")
    p.server.get("/test/price", name="NIFTY", p=26500)
    p.until("document.getElementById('hdr-nifty').innerText", "26,500.00")


def test_the_wheel_leaves_a_number_alone(p, al):
    al.new().add()
    p.focus("#al-legs .qty-in")
    at = p.js("(()=>{const r=T.all('#al-legs .qty-in')[0].getBoundingClientRect();return [r.x+5,r.y+5]})()")
    p.cmd("Input.dispatchMouseEvent", type="mouseWheel", x=at[0], y=at[1], deltaX=0, deltaY=100)
    p.until("document.activeElement===document.body")
    assert al.rows()[0]["qty"] == "65"


# ------------------------------------------------------------------ Positions and Orders
ROWS = "T.all('#%s tr').map(r=>[...r.cells].map(c=>c.innerText.trim())).filter(r=>r.length)"


def right(p, view):
    """The tab on the right side: a full table."""
    p.js("document.querySelector('.tab[data-view=\"%s\"]').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:300,clientY:60}))" % view)
    p.click(".tab-menu", "Move to right side")
    p.until(f"document.getElementById('view-{view}').closest('.pane-views').dataset.pane", "right")


def order(p, i, side="BUY", lots=1, **more):
    return p.server.post("/api/orders", {"token": i["token"], "side": side, "qty": i["lot_size"] * lots, "order_type": "MARKET", "product": "NRML", "price": 0, "trigger_price": 0, **more})


def num(s):
    s = s.replace(",", "").replace("₹", "").replace("%", "").replace("+", "")
    return float(s)


def held(p):
    return {(x["symbol"], x["product"]): x["qty"] for x in p.server.get("/api/positions") if x["qty"]}


@pytest.mark.parametrize("wide", [False, True])
def test_an_exit_from_the_page(p, wide):
    i = buy(p, "NIFTY 26000 CE", lots=2)
    order(p, i, "SELL", product="MIS")
    right(p, "positions") if wide else p.tab("positions")
    row = "[...document.querySelectorAll('#view-positions %s')].find(r=>r.innerText.includes('NRML'))" % ("tr" if wide else ".wl-row")
    btn = row + "?.querySelector('button[title^=Exit]')"
    p.until(f"!!{btn}")
    p.answer = False
    p.js(f"{btn}.click()")
    assert "last shown +130" in p.until(lambda: p.dialogs and p.dialogs[-1])
    p.idle()
    assert held(p) == {(i["symbol"], "NRML"): 130, (i["symbol"], "MIS"): -65}
    p.answer = True
    p.server.get("/test/broker", symbol=i["symbol"], side="SELL", how="refuse")
    p.js(f"{btn}.click()"), p.toast("margin shortfall")
    p.until(f"{btn}?.disabled===false")
    assert held(p)[(i["symbol"], "NRML")] == 130
    p.server.get("/test/broker")
    p.js(f"(()=>{{const b={btn};b.click();b.click()}})()")
    assert "SELL 130" in p.toast("Exit:")
    p.until(lambda: held(p), {(i["symbol"], "MIS"): -65})
    p.until(f"!!{row}&&!{btn}")  # closed: nothing left to exit
    assert len([o for o in p.server.get("/api/orders") if o["status"] == "COMPLETE"]) == 3
    if wide:
        p.until("T.all('#pos-wide tr.closed').length", 1)


@pytest.mark.parametrize("wide", [False, True])
def test_one_contract_held_in_two_products(p, wide):
    """Both rows, and the total, follow the price."""
    i = buy(p, "NIFTY 26000 CE", lots=2)
    order(p, i, "SELL", product="MIS")
    right(p, "positions") if wide else p.tab("positions")
    p.until("document.querySelectorAll('#view-positions button[title^=Exit]').length", 2)
    p.server.get("/test/price", name="NIFTY", p=26400)
    shown = ("T.all('#pos-wide .book-table tr').filter(r=>/NRML|MIS/.test(r.innerText)).map(r=>[r.cells[1].innerText,r.cells[4].innerText,r.cells[5].innerText])" if wide
             else "T.all('#pos-body .wl-row').map(r=>[r.innerText.includes('NRML')?'NRML':'MIS',r.querySelector('.ltp').innerText,r.querySelector('.chg').innerText])")
    total = "document.querySelector('%s').innerText" % ("#pos-total" if wide else "#pos-pnl")

    def same(over=300):
        real = {x["product"]: x for x in p.server.get("/api/positions")}
        got = {k: (num(ltp), num(pnl)) for k, ltp, pnl in p.js(shown)}
        want = {k: (pytest.approx(x["ltp"], abs=0.011), pytest.approx(x["pnl"], abs=2)) for k, x in real.items()}
        return real["NRML"]["ltp"] > over and got == want and num(p.js(total).replace("P&L ", "")) == pytest.approx(sum(x["pnl"] for x in real.values()), abs=2)
    p.until(same), p.idle()
    p.server.get("/test/price", name="NIFTY", p=26800)  # no order since: only the ticks tell
    p.until(lambda: same(700))


def test_the_wide_tables(p):
    i, j = buy(p, "NIFTY 26000 CE", lots=2), buy(p, "SENSEX 85000 PE", "SELL")
    order(p, i, "SELL", 2)
    order(p, j, order_type="LIMIT", price=0.05)
    order(p, i, "SELL", order_type="SL", price=1, trigger_price=2)
    with pytest.raises(Exception):
        order(p, i, order_type="LIMIT", price=-1)
    right(p, "positions"), p.tab("positions")
    r = p.until(ROWS % "pos-wide", lambda r: len(r) == 4)
    assert j["symbol"] in r[1][0] and r[1][1:3] == ["NRML", f"-{j['lot_size']}"] and i["symbol"] in r[2][0] and r[2][2:4] == ["0", "-"] and r[3][0] == "Total"
    done = next(x for x in p.server.get("/api/positions") if not x["qty"])
    assert num(r[2][5]) == pytest.approx(done["pnl"], abs=0.02)
    total = p.text("#pos-sum").replace("\n", " ").lower()
    assert "open positions 1" in total and "closed 1" in total and "unrealised" in total
    # what the columns menu leaves out, and is remembered
    p.click("#pos-wide", "Show")
    for k in ("Product", "P&L"):
        p.js("[...document.querySelectorAll('.show-menu label')].find(l=>l.innerText.trim()===%s).querySelector('input').click()", k)
    assert p.js(ROWS % "pos-wide")[0] == ["Instrument", "Qty", "Avg price", "LTP", "Chg", "Chg %", ""]
    p.open(fresh=False), p.tab("positions")
    assert p.until(ROWS % "pos-wide", lambda r: len(r) == 4)[0] == ["Instrument", "Qty", "Avg price", "LTP", "Chg", "Chg %", ""]
    # orders: open ones first, each cancelled on its own
    right(p, "orders"), p.tab("orders")
    r = p.until(ROWS % "ord-wide", lambda r: len(r) == 7)
    assert {x[2].split("\n")[0].replace("BFO", "").replace("NFO", ""): (x[1], x[5], x[6], x[8]) for x in r[1:3]} == {j["symbol"]: ("BUY", "0.05", "-", "LIMIT"), i["symbol"]: ("SELL", "1.00", "2.00", "SL")}
    assert "open 2" in p.text("#ord-wide .hold-sum").replace("\n", " ").lower()
    p.js("T.all('#ord-wide tr').find(r=>r.innerText.includes(%s)).querySelector('button[title=\"Cancel order\"]').click()", j["symbol"]), p.toast("Order cancelled")
    p.until(lambda: p.text("#ord-wide .hold-sum").replace("\n", " ").lower(), lambda t: "open 1" in t and "cancelled 1" in t)
    # the paper desk emptied, asked first
    p.tab("positions")
    p.answer = False
    p.click("#pos-wide", "Reset paper")
    p.idle()
    assert p.server.get("/api/orders") and "Clear all" in p.dialogs[-1]
    p.answer = True
    p.click("#pos-wide", "Reset paper")
    p.until("document.getElementById('pos-wide').innerText.includes('No positions')")
    assert not p.server.get("/api/orders") and not p.server.get("/api/positions")


def test_positions_that_expired(p):
    """Closed at the settlement price; one whose price nobody knows says so, and isn't in the total as 0."""
    right(p, "positions")
    hold = lambda **k: p.server.get("/test/hold", qty=65, lot=65, **k)
    hold(symbol="NIFTY26122226000CE", name="NIFTY", kind="CE", strike=26000, expiry="2026-12-22", price=1)
    hold(symbol="CRUDEOIL26NOVFUT", name="CRUDEOIL", kind="FUT", expiry="2026-11-18", price=5000)
    row = lambda s: p.js("(r=>r&&[...r.cells].map(c=>c.innerText.trim()))(T.all('#pos-wide tr').find(r=>r.innerText.includes(%s)))", s)
    r = p.until(lambda: (p.click("#pos-wide", "Refresh"), row("NIFTY2612"))[1], lambda r: r and "settled 22 Dec 26" in r[0])
    got = {x["symbol"]: x for x in p.server.get("/api/positions")}
    done = got["NIFTY26122226000CE"]
    assert r[2] == "0" and num(r[4]) == done["settled"] and num(r[5]) == pytest.approx(65 * (done["settled"] - 1), abs=.01)
    u = row("CRUDEOIL")
    assert "expired 18 Nov 26, settlement price not known" in u[0] and (u[2], u[4], u[5]) == ("+65", "-", "-")
    assert not p.js("T.all('#pos-wide tr').filter(r=>/expired|settled/.test(r.innerText)).flatMap(r=>[...r.querySelectorAll('button')]).length")
    assert "(without 1 unpriced)" in p.text("#pos-sum") and num(p.text("#pos-total").split(" (")[0]) == pytest.approx(done["pnl"], abs=.01)
    p.open(), p.tab("positions")
    p.until(lambda: p.text("#pos-body"), lambda t: "settlement price not known" in t and "settled 22 Dec 26" in t)


def test_the_buttons_of_a_position_and_an_order(p):
    i = buy(p, "NIFTY 26000 PE", "SELL", 2)
    order(p, i, order_type="LIMIT", price=0.05, product="MIS")
    p.tab("positions")
    on = lambda view, title: p.until("!!document.querySelector('#view-%s .wl-row button[title=\"%s\"]')" % (view, title)) and p.js("document.querySelector('#view-%s .wl-row button[title=\"%s\"]').click()" % (view, title))
    on("positions", "Buy")
    t = p.until(TICKET, lambda t: t and t["price"])
    assert "BUY 1 lot(s)" in t["text"] and p.js("[...document.querySelectorAll('.modal select')].map(s=>s.value)")[0] == "NRML"
    p.key("Escape")
    on("positions", "Add to basket")
    p.until("T.all('.modal').length"), p.click(".modal", "New basket"), p.toast("Added to basket")
    it, = p.server.get("/api/baskets")[0]["items"]
    assert (it["side"], it["qty"], it["product"], it["order_type"]) == ("SELL", 130, "NRML", "LIMIT") and it["price"] > 1
    p.tab("orders")
    on("orders", "Add to basket")
    p.until("T.all('.modal').length"), p.js("T.all('.modal .bk-pick button')[0].click()"), p.toast("(2 order(s))")
    it = p.server.get("/api/baskets")[0]["items"][1]
    assert (it["side"], it["qty"], it["product"], it["order_type"], it["price"]) == ("BUY", 65, "MIS", "LIMIT", 0.05)
    p.tab("positions")
    on("positions", "Add to algo")
    a = Panel(p)
    assert "held -130" in a.row(0, lambda r: "held" in r["status"])["status"]


def test_the_other_side_in_the_ticket(p):
    t = ticket(p, "NIFTY 26000 CE")
    p.click(".modal", "Switch to SELL")
    assert "SELL 1 lot(s)" in p.js(TICKET)["text"]
    p.set(".modal input", "3")
    p.server.get("/test/broker", symbol="NIFTY26122926000CE", side="SELL", how="refuse")
    p.click(".modal .mf", "SELL 3 lot(s)")
    p.until(TICKET, lambda x: "margin shortfall" in x["err"])  # stays open, nothing lost
    assert p.js(TICKET)["lots"] == "3" and not held(p)
    p.server.get("/test/broker")
    p.click(".modal .mf", "SELL 3 lot(s)"), p.toast("placed")
    assert held(p) == {("NIFTY26122926000CE", "NRML"): -195}
    # a price of one's own stays while the LTP moves; emptied, it is refused
    ticket(p, "NIFTY 26000 CE"), p.set(".modal input", "1.05", 1)
    p.server.get("/test/price", name="NIFTY", p=26300)
    p.until(TICKET, lambda x: x["ltp"] != t["ltp"] and x["price"] == "1.05")
    p.set(".modal input", "", 1), p.click(".modal .mf", "BUY")
    p.until(TICKET, lambda x: x["err"])
    p.set(".modal input", "1.07", 1), p.click(".modal .mf", "BUY")
    p.until(TICKET, lambda x: "multiple of 0.05" in x["err"])
    assert held(p) == {("NIFTY26122926000CE", "NRML"): -195}


# ------------------------------------------------------------------ Strategy Builder
class Strategy:
    def __init__(self, p):
        self.p = p
        p.tab("strategy"), p.until("document.getElementById('st-expiry').options.length>3")

    def btn(self, name):
        self.p.click(f"#st-{name}")

    def rows(self):
        return self.p.js("""[...document.querySelectorAll('#st-legs tr[data-id]')].map(r=>{const s=[...r.querySelectorAll('select')],i=[...r.querySelectorAll('input')];
          return {on:i[0].checked,side:r.querySelector('.pill').innerText,kind:s[0].value,expiry:s[1]?.value??null,strike:s[2]?Number(s[2].value):null,lots:i[1].value,entry:Number(i[2].value),
            bad:i[1].classList.contains('bad'),ltp:r.querySelector('.ltp').innerText,pnl:r.querySelector('.pnl').innerText,iv:i[3]?.value??null,
            g:['delta','gamma','theta','vega'].map(k=>r.querySelector('.g-'+k)?.innerText??null)}})""")

    def legs(self):
        return [(r["side"], r["kind"], r["strike"], int(r["lots"])) for r in self.rows()]

    def set(self, i, what, v):
        n = {"kind": "select')[0]", "expiry": "select')[1]", "strike": "select')[2]", "on": "input')[0]", "lots": "input')[1]", "entry": "input')[2]", "iv": "input')[3]"}[what]
        self.p.js("T.set(document.querySelectorAll('#st-legs tr[data-id]')[%d].querySelectorAll('%s,%s)" % (i, n, browser.json.dumps(v)))
        self.p.idle()

    def act(self, i, title):
        self.p.js("document.querySelectorAll('#st-legs tr[data-id]')[%s].querySelector('button[title^=\"'+%s+'\"]').click()", i, title)

    def template(self, name, n=None):
        self.p.click("#st-templates", name)
        if n:
            self.p.until(lambda: len(self.rows()), n)
        self.p.idle()
        return self

    def cards(self, box="summary"):
        c = self.p.js("Object.fromEntries([...document.querySelectorAll('#st-%s .k')].map(k=>[k.innerText,k.nextElementSibling.innerText]))" % box)
        return {k.lower(): v for k, v in c.items()}

    def chain(self, expiry=None, name="NIFTY"):
        return self.p.server.get("/api/optionchain", underlying=name, strikes=40, **({"expiry": expiry} if expiry else {}))


@pytest.fixture
def st(p):
    return Strategy(p)


SHAPES = {  # side, kind, strikes from ATM, lots
    "Long Call": "B CE 0", "Long Put": "B PE 0", "Bull Call Spread": "B CE 0,S CE 2", "Bear Put Spread": "B PE 0,S PE -2", "Bull Put Spread": "S PE 0,B PE -2",
    "Bear Call Spread": "S CE 0,B CE 2", "Long Straddle": "B CE 0,B PE 0", "Short Straddle": "S CE 0,S PE 0", "Long Strangle": "B CE 3,B PE -3", "Short Strangle": "S CE 3,S PE -3",
    "Iron Condor": "S CE 3,B CE 6,S PE -3,B PE -6", "Iron Butterfly": "S CE 0,S PE 0,B CE 5,B PE -5", "Call Ratio Spread": "B CE 0,S CE 3 2", "Jade Lizard": "S PE -3,S CE 3,B CE 6"}


def test_every_template_and_its_figures(p, st):
    """Premium, max profit and loss, breakevens, probability and Greeks against sums done here."""
    import math

    from backend.greeks import greeks
    c = st.chain()
    ks, lot, spot = [r["strike"] for r in c["rows"]], c["lot_size"], c["spot"]
    row = {r["strike"]: r for r in c["rows"]}
    assert p.js("T.all('#st-templates button').map(b=>b.innerText)") == list(SHAPES)
    for name, shape in SHAPES.items():
        legs = []
        for x in shape.split(","):
            side, kind, off, *lots = x.split()
            k = ks[ks.index(c["atm"]) + int(off)]
            legs.append((side, kind, k, int(lots[0]) if lots else 1))
        st.template(name, len(legs))
        p.until(st.legs, legs)
        prem = [r["entry"] for r in st.rows()]
        assert prem == pytest.approx([row[k][kind.lower()]["ltp"] for _, kind, k, _ in legs], abs=0.3), name  # time passes
        cost = [(1 if s == "B" else -1) * n * lot for s, _, _, n in legs]
        pay = lambda S: sum(q * (max(S - k if kind == "CE" else k - S, 0) - e) for q, e, (_, kind, k, _) in zip(cost, prem, legs))
        ends = [0.0, *sorted(k for _, _, k, _ in legs), 3 * spot]
        up = sum(q for q, (_, kind, _, _) in zip(cost, legs) if kind == "CE")  # the slope past the last strike
        s, vals = st.cards(), [pay(x) for x in ends]
        net = -sum(q * e for q, e in zip(cost, prem))
        assert num(s["net credit" if net >= 0 else "net debit"]) == pytest.approx(abs(net), abs=0.01), name
        assert s["max profit"] == "Unlimited" if up > 0 else num(s["max profit"]) == pytest.approx(max(vals), abs=0.01), name
        assert s["max loss"] == "Unlimited" if up < 0 else num(s["max loss"]) == pytest.approx(min(vals), abs=0.01), name
        bes = [a + (b - a) * -pay(a) / (pay(b) - pay(a)) for a, b in zip(ends, ends[1:]) if (pay(a) < 0) != (pay(b) < 0)]
        assert [float(x) for x in s["breakeven(s)"].split(" / ")] == pytest.approx(bes, abs=0.011), name
        sd, t = c["atm_iv"] / 100, c["years"]
        z = lambda x: 0.0 if x <= 0 else 0.5 * (1 + math.erf((math.log(x / spot) - (c["carry"] - sd * sd / 2) * t) / sd / math.sqrt(t) / math.sqrt(2)))
        cuts = [0.0, *bes, math.inf]
        won = sum((1 if b == math.inf else z(b)) - z(a) for a, b in zip(cuts, cuts[1:]) if pay((a + min(b, a + 200 if a else b)) / 2) > 0)
        assert num(s["prob. of profit"]) == pytest.approx(100 * won, abs=0.03), name
        g = {"delta": 0.0, "gamma": 0.0, "vega": 0.0}
        f = math.exp((c["carry"] - c["rate"]) * t)
        for q, (_, kind, k, _) in zip(cost, legs):
            x = greeks(spot * f, k, t, c["rate"], row[k][kind.lower()]["iv"] / 100, kind == "CE")
            g["delta"] += q * x["delta"] * f
            g["gamma"] += q * x["gamma"] * f * f
            g["vega"] += q * x["vega"]
        got = st.cards("greeks")
        assert num(got["delta"]) == pytest.approx(g["delta"], abs=0.3) and num(got["gamma"]) == pytest.approx(g["gamma"], abs=0.01) and num(got["vega / 1%"]) == pytest.approx(g["vega"], rel=0.01, abs=2), name
        assert abs(num(s["p&l at entry"])) < 100, name


def test_the_builders_orders(p, st):
    st.template("Iron Condor", 4)
    c = st.chain()
    want = [("SELL", "CE"), ("BUY", "CE"), ("SELL", "PE"), ("BUY", "PE")]
    p.answer = False
    st.btn("place")
    said = p.until(lambda: p.dialogs and p.dialogs[-1])
    assert "Place 4 order(s)?" in said and said.count("@ MKT") == 4 and "Hedges go first" in said
    p.idle()
    assert not p.server.get("/api/orders")
    p.answer = True
    p.js("(()=>{const b=document.getElementById('st-place');b.click();b.click()})()"), p.toast("all filled")
    o = p.server.get("/api/orders")
    assert sorted((x["side"], x["symbol"][-2:]) for x in o) == sorted(want) and {(x["qty"], x["order_type"], x["product"]) for x in o} == {(c["lot_size"], "MARKET", "NRML")}
    assert [x["side"] for x in reversed(o)] == ["BUY", "BUY", "SELL", "SELL"]
    # a refused sell: the hedges are taken back
    p.server.post("/api/paper/reset")
    sell = next(x["symbol"] for x in o if x["side"] == "SELL")
    p.server.get("/test/broker", symbol=sell, side="SELL", how="refuse")
    st.btn("place")
    p.until(lambda: next((d for d in p.dialogs if "taken back" in d), None), seconds=25)
    assert not held(p)


def test_how_the_builder_prices_an_order(p, st):
    st.template("Long Call", 1)
    ltp = st.rows()[0]["entry"]
    p.server.get("/test/price", name="NIFTY", p=26300)
    now = num(p.until(lambda: st.rows()[0]["ltp"], lambda v: num(v) != ltp))
    assert st.rows()[0]["entry"] == ltp and st.cards()["p&l at entry"].startswith("+")
    last = lambda: p.server.get("/api/orders")[0] if p.server.get("/api/orders") else {}
    p.set("#st-otype", "LTP"), st.set(0, "lots", "2"), st.btn("place"), p.toast("all filled")
    assert (last()["order_type"], last()["qty"]) == ("LIMIT", 130) and last()["price"] == pytest.approx(now, abs=0.2)
    p.server.post("/api/paper/reset")
    p.set("#st-otype", "LIMIT"), st.set(0, "entry", "12.37"), st.btn("place"), p.toast("not filled yet")
    assert last()["price"] == 12.35 and "Entry 12.37 put on the tick" in p.dialogs[-1]  # a buy: down
    p.server.post("/api/paper/reset")
    p.js("document.querySelector('#st-legs .pill').click()"), st.act(0, "Place this leg"), p.toast("Placed SELL")
    assert last()["price"] == 12.4 and last()["side"] == "SELL" and last()["qty"] == 130
    p.server.post("/api/paper/reset")
    p.set("#st-otype", "MARKET"), p.set("#st-product", "MIS"), st.act(0, "Place this leg"), p.toast("Placed SELL")
    assert (last()["order_type"], last()["product"], last()["status"]) == ("MARKET", "MIS", "COMPLETE") and "@ MKT" in p.dialogs[-1]
    # refused before anything is asked
    p.server.post("/api/paper/reset")
    n = len(p.dialogs)
    for v in ("1.5", "0", "-1", ""):
        st.set(0, "lots", v)
        assert st.rows()[0]["bad"], v
        st.btn("place"), p.toast("lots must be a whole number"), st.act(0, "Place this leg"), p.toast("lots must be a whole number")
        st.btn("save-basket"), p.toast("lots must be a whole number")
    st.set(0, "lots", "1"), p.set("#st-otype", "LIMIT"), st.set(0, "entry", "0"), st.btn("place"), p.toast("Entry is empty or 0")
    st.btn("clear"), st.btn("place"), p.toast("No legs to place"), st.btn("save-basket"), p.toast("No legs to save")
    st.btn("save"), p.toast("No legs to save"), st.btn("shift-up"), p.toast("No open option legs")
    assert len(p.dialogs) == n and not p.server.get("/api/orders") and not p.server.get("/api/baskets")


def test_expiries_of_different_lot_sizes(p, st):
    """Each leg goes in lots of its own contract, whichever expiry is selected."""
    near, far = p.js("(o=>[o[0].value,o[o.length-1].value])(document.getElementById('st-expiry').options)")
    st.template("Long Call", 1)
    p.set("#st-expiry", far), p.idle(), st.btn("add-pe"), p.until(lambda: len(st.rows()), 2)
    assert [r["expiry"] for r in st.rows()] == [near, far] and p.text("#st-lot") == "75"
    prices = [r["entry"] for r in st.rows()]
    assert num(st.cards()["net debit"]) == pytest.approx(65 * prices[0] + 75 * prices[1], abs=0.01)
    st.btn("place"), p.toast("all filled")
    assert sorted((o["symbol"][-2:], o["qty"]) for o in p.server.get("/api/orders")) == [("CE", 65), ("PE", 75)]
    # as saved and taken up again, and from the positions
    p.answer = "calendar"
    st.btn("save"), p.toast("Saved")
    assert [x["lot_size"] for x in p.server.get("/api/strategies")[0]["legs"]] == [65, 75]
    p.answer = True
    p.set("#st-expiry", near), p.idle(), st.btn("clear"), st.btn("positions")
    p.until(lambda: len(st.rows()), 2)
    assert num(st.cards()["net debit"]) == pytest.approx(65 * prices[0] + 75 * prices[1], abs=1)
    st.btn("save-basket"), p.until("T.all('.modal').length"), p.click(".modal", "New basket"), p.toast("Added to basket")
    assert sorted(x["qty"] for x in p.server.get("/api/baskets")[0]["items"]) == [65, 75]
    # the far future too
    st.btn("clear"), p.set("#st-expiry", far), p.idle(), st.btn("add-fut"), p.until(lambda: len(st.rows()), 1)
    p.set("#st-otype", "MARKET"), p.server.post("/api/paper/reset"), st.btn("place"), p.toast("filled")
    o, = p.server.get("/api/orders")
    i = p.server.get(f"/api/instrument/{o['token']}")
    assert i["kind"] == "FUT" and o["qty"] == i["lot_size"]


def test_a_leg_changed(p, st):
    st.template("Long Straddle", 2)
    c = st.chain()
    ks, atm = [r["strike"] for r in c["rows"]], c["atm"]
    up = ks[ks.index(atm) + 1]
    st.set(0, "strike", f"{up:g}")
    ltp = next(r for r in c["rows"] if r["strike"] == up)["ce"]["ltp"]
    assert p.until(st.legs, [("B", "CE", up, 1), ("B", "PE", atm, 1)]) and st.rows()[0]["entry"] == pytest.approx(ltp, abs=0.3)
    st.set(0, "kind", "PE")
    p.until(st.legs, [("B", "PE", up, 1), ("B", "PE", atm, 1)])
    st.btn("shift-up")
    p.until(st.legs, [("B", "PE", ks[ks.index(atm) + 2], 1), ("B", "PE", up, 1)])
    st.btn("shift-dn"), p.until(st.legs, [("B", "PE", up, 1), ("B", "PE", atm, 1)])
    st.set(0, "strike", f"{ks[0]:g}"), p.until(lambda: st.legs()[0][2], ks[0])
    st.btn("shift-dn"), p.toast("no strike below")
    assert st.legs()[1][2] == atm  # none of them moved
    second = p.js("document.getElementById('st-expiry').options[1].value")
    st.set(1, "expiry", second)
    p.until(lambda: st.rows()[1]["expiry"], second)
    st.set(1, "kind", "FUT")
    p.until(lambda: st.rows()[1]["kind"], "FUT")
    st.act(0, "Remove")
    p.until(lambda: len(st.rows()), 1)
    # a future moves one for one, and has no strike to shift
    st.btn("shift-up"), p.toast("No open option legs")
    s = st.cards()
    assert s["max profit"] == "Unlimited" and num(st.cards("greeks")["delta"]) == pytest.approx(c["lot_size"], rel=0.01)
    # ticked off: not counted, not sent
    p.js("document.querySelector('#st-legs tr[data-id] input').click()")
    p.until("document.getElementById('st-summary').innerText.includes('Add legs')")
    st.btn("place"), p.toast("No legs to place")


def test_what_if_iv_and_leg_greeks(p, st):
    st.template("Long Call", 1), st.btn("leggreeks")
    was, vega = st.cards("greeks"), num(st.cards("greeks")["vega / 1%"])
    r = st.rows()[0]
    assert (num(r["g"][0]), num(r["g"][3])) == pytest.approx((num(was["delta"]), vega), abs=0.5)
    st.set(0, "iv", "60")
    assert num(st.cards("greeks")["gamma"]) < num(was["gamma"]) / 2
    p.server.get("/test/price", name="NIFTY", p=26160)
    p.until(lambda: st.rows()[0]["ltp"], lambda v: v != r["ltp"])
    assert st.rows()[0]["iv"] == "60"  # kept when prices move
    st.set(0, "iv", "")
    assert num(st.cards("greeks")["gamma"]) == pytest.approx(num(was["gamma"]), rel=0.1)


def test_a_leg_closed_and_reopened(p, st):
    st.template("Short Straddle", 2)
    e = [r["entry"] for r in st.rows()]
    for bad in ("x", "", "-1"):
        p.answer = bad or " "
        st.act(0, "Close at"), p.toast("Exit price must be a number")
    p.answer = False
    st.act(0, "Close at")
    assert "exit" not in st.rows()[0]["ltp"]
    p.answer = str(e[0] - 10)
    st.act(0, "Close at"), p.until(lambda: st.rows()[0]["ltp"], lambda v: v.startswith("exit"))
    assert num(st.cards()["booked (closed legs)"]) == pytest.approx(650, abs=0.01) and num(st.cards()["net credit"]) == pytest.approx(65 * e[1], abs=0.01)
    p.answer = True
    st.btn("place"), p.toast("all filled")
    assert [o["symbol"][-2:] for o in p.server.get("/api/orders")] == ["PE"]  # a closed leg is not sent
    p.answer = str(e[1] + 1)
    st.act(1, "Close at"), p.until(st.cards, lambda c: "booked (all legs closed)" in c)
    assert num(st.cards()["booked (all legs closed)"]) == pytest.approx(650 - 65, abs=0.01)
    st.act(0, "Reopen"), p.until(st.cards, lambda c: "net credit" in c)


def test_saved_strategies(p, st):
    st.template("Bull Call Spread", 2)
    p.answer = False
    st.btn("save"), p.idle()
    assert not p.server.get("/api/strategies")
    p.answer = "one"
    st.btn("save"), p.toast('Saved "one"')
    legs = st.legs()
    st.set(0, "lots", "3"), st.btn("save"), p.toast('Saved "one"')  # the same name: over it
    s, = p.server.get("/api/strategies")
    assert [x["lots"] for x in s["legs"]] == [3, 1] and all(x["mark"] for x in s["legs"])
    p.answer = "two"
    st.set(0, "lots", "1"), st.btn("save"), p.toast('Saved "two"')  # another name: another
    assert [x["name"] for x in p.server.get("/api/strategies")] == ["one", "two"]
    p.server.get("/test/price", name="NIFTY", p=26300)
    p.until(lambda: next((v for k, v in st.cards().items() if k.startswith("since 28 dec, 1")), "+0"), lambda v: num(v) > 100)
    # taken up again after a restart, at the entries saved
    p.open(fresh=False)
    st2 = Strategy(p)
    p.set("#st-saved", s["id"]), p.until(lambda: st2.legs(), [(*legs[0][:3], 3), legs[1]])
    assert [r["entry"] for r in st2.rows()] == [x["entry"] for x in s["legs"]]
    p.answer = False
    p.set("#st-saved", "two · NIFTY")
    assert "Replace the current legs" in p.dialogs[-1] and p.js("document.getElementById('st-saved').value") == s["id"] and st2.legs()[0][3] == 3
    # beside each other
    st2.btn("compare"), p.until("T.all('.cmp-table th').length", 4)
    t = {r[0]: r[1:] for r in p.until(lambda: p.js("T.all('.cmp-table tr').map(r=>[...r.cells].map(c=>c.innerText.trim()))"), lambda t: "…" not in t[-1])}
    assert t["Max profit"][0] == t["Max profit"][1] != t["Max profit"][2] and t["Margin"] == ["-"] * 3
    p.click(".modal.cmp", "Close")
    # and their P&L
    st2.btn("portfolio"), p.until("T.all('.modal tr').length", 4)
    r = p.until("T.all('.modal tr').map(r=>[...r.cells].map(c=>c.innerText.trim()))", lambda r: "…" not in r[1])
    real = p.server.get("/api/strategies/pnl")
    assert [num(x[5]) for x in r[1:3]] == pytest.approx([v["pnl"] for v in real.values()], abs=1) and num(r[3][2]) == pytest.approx(sum(v["pnl"] for v in real.values()), abs=2)
    p.click(".modal", "Close")
    st2.btn("del"), p.idle()
    assert len(p.server.get("/api/strategies")) == 2
    p.answer = True
    st2.btn("del"), p.until(lambda: [x["name"] for x in p.server.get("/api/strategies")], ["two"])
    p.until("document.getElementById('st-saved').value", "")
    st2.btn("del"), p.toast("Pick a saved strategy")


def test_an_expired_strategy(p, st):
    leg = {"side": "SELL", "kind": "CE", "expiry": "2026-12-22", "strike": 26000, "lots": 1, "entry": 150, "mark": 140, "lot_size": 65, "multiplier": 1}
    old = [leg, {**leg, "kind": "PE", "entry": 120}]
    save = lambda name, legs, und="NIFTY": p.server.post("/api/strategies", {"name": name, "underlying": und, "legs": legs})
    a, b = save("over", old), save("half", [leg, {**leg, "expiry": "2026-12-29", "side": "BUY"}])
    unknown = save("unknown", [{**leg, "expiry": "2026-11-18", "kind": "FUT", "strike": None, "lot_size": 100}], "CRUDEOIL")
    und = a["legs"][0]["settle"]["und"]
    worth = [max(und - 26000, 0), max(26000 - und, 0)]
    final = 65 * (150 - worth[0] + 120 - worth[1])
    assert p.server.get("/api/strategies/pnl")[a["id"]]["pnl"] == pytest.approx(final, abs=1)
    p.open(fresh=False)
    st = Strategy(p)
    assert p.js("[...document.querySelectorAll('#st-saved option')].map(o=>o.text)")[1:] == ["over · NIFTY · expired", "half · NIFTY", "unknown · CRUDEOIL · expired"]
    p.set("#st-saved", a["id"]), p.until(lambda: len(st.rows()), 2)
    c = p.until(st.cards, lambda c: "final p&l" in c)
    assert num(c["final p&l"]) == pytest.approx(final, abs=1) and num(c["max profit"]) == pytest.approx(65 * 270, abs=1) and c["max loss"] == "Unlimited"
    assert num(next(v for k, v in c.items() if k.startswith("since 28 dec, "))) == pytest.approx(65 * (280 - sum(worth)), abs=1) and "prob. of profit" not in c and c["breakeven(s)"] == "25730.00 / 26270.00"
    assert st.cards("greeks") == {"expired": "22 Dec 26", "settled at": f"{und:.2f}"} and all(r["ltp"].startswith("settled") for r in st.rows())
    p.click("#st-views", "Table")
    assert p.js("T.all('#st-ptable th').map(x=>x.innerText)") == ["Spot", "Chg", "Chg %", "P&L expiry"]
    p.click("#st-views", "Payoff")
    st.btn("place"), p.toast("No legs to place")
    # another exit typed for one; saved again, and both as they were settled when loaded
    p.answer = "10"
    st.act(0, "Set the exit"), p.until(lambda: st.rows()[0]["ltp"], "exit 10.00")
    assert num(st.rows()[0]["pnl"]) == pytest.approx(65 * 140, abs=1)
    p.answer = "over"
    st.btn("save"), p.toast('Saved "over"')
    s = next(x for x in p.server.get("/api/strategies") if x["id"] == a["id"])
    assert [x.get("exit") for x in s["legs"]] == [10, None] and [x["mark"] for x in s["legs"]] == [140, 140]
    # one leg over, the other still trading: what the first was settled at is booked
    p.answer = True
    p.set("#st-saved", b["id"]), p.until(st.cards, lambda c: "prob. of profit" in c)
    assert num(st.cards()["booked (closed legs)"]) == pytest.approx(65 * (150 - worth[0]), abs=1) and num(st.cards("greeks")["delta"]) > 0
    st.btn("compare"), p.until("T.all('.cmp-table th').map(x=>x.innerText)", ["", "Current", "half"])  # not the expired one
    p.click(".modal.cmp", "Close"), st.btn("portfolio")
    r = p.until("T.all('.modal tr').map(r=>[...r.cells].map(c=>c.innerText.trim()))", lambda r: len(r) > 3 and "…" not in r[1])
    assert [x[3] for x in r[1:4]] == ["2 expired", "1 open · 1 expired", "1 expired"] and "*" in r[3][5]
    p.click(".modal", "Close")
    # nobody knows what it was settled at: an exit typed does
    p.set("#st-saved", unknown["id"]), p.until(lambda: [x["ltp"] for x in st.rows()], ["expired"])
    p.until(lambda: p.text("#st-summary"), lambda t: "Without 1 expired leg(s): no settlement price" in t)
    assert st.rows()[0]["pnl"] == "-"
    p.answer = "140"
    st.act(0, "Set the exit"), p.until(lambda: num(st.cards()["booked (all legs closed)"]), 1000)


def test_another_underlying(p, st):
    st.template("Long Call", 1)
    p.answer = False
    p.set("#st-underlying", "BANKEX")
    assert p.js("document.getElementById('st-underlying').value") == "NIFTY" and len(st.rows()) == 1
    p.answer = True
    # changed again at once, with legs asked for in between: only the last one's contracts are there
    p.set("#st-underlying", "BANKEX"), p.click("#st-templates", "Long Straddle"), p.set("#st-underlying", "SENSEX"), p.idle()
    st.template("Long Straddle", 2)
    c = st.chain(name="SENSEX")
    assert [x[2] for x in st.legs()] == [c["atm"]] * 2 and p.text("#st-lot") == str(c["lot_size"])
    st.btn("place"), p.toast("all filled")
    assert all(o["symbol"].startswith("SENSEX") for o in p.server.get("/api/orders"))
    # a commodity: rupees per point
    p.set("#st-underlying", "CRUDEOIL"), p.idle(), st.template("Long Call", 1)
    c = st.chain(name="CRUDEOIL")
    r = st.rows()[0]
    assert num(st.cards()["max loss"]) == pytest.approx(-r["entry"] * c["lot_size"] * c["multiplier"], abs=0.02)


def test_a_chain_that_comes_late(p, st):
    """The old underlying's chain, answered after the change, is not taken for the new one's."""
    p.js("""(()=>{const f=window.fetch;window.fetch=async(u,...a)=>{if(String(u).includes('underlying=NIFTY&')&&String(u).includes('expiry='))await new Promise(r=>setTimeout(r,1500));return f(u,...a)}})()""")
    second = p.js("document.getElementById('st-expiry').options[2].value")
    p.set("#st-expiry", second), p.click("#st-add-ce"), p.set("#st-underlying", "BANKEX")
    p.toast("NIFTY was changed to BANKEX")
    p.idle()
    assert not st.rows() and p.text("#st-lot") == str(st.chain(name="BANKEX")["lot_size"])
    st.btn("add-ce"), p.until(lambda: len(st.rows()), 1)
    st.act(0, "Place this leg"), p.toast("Placed")
    assert p.server.get("/api/orders")[0]["symbol"].startswith("BANKEX")


def test_legs_from_the_positions_and_the_chain(p, st):
    st.btn("positions"), p.toast("No open F&O positions")
    i, j = buy(p, "NIFTY 26000 CE", "SELL", 3), buy(p, "SENSEX 85000 PE")
    r = next(x for x in p.server.get("/api/search", q="RELIANCE", options="true") if x["kind"] == "EQ")
    p.server.post("/api/orders", {"token": r["token"], "side": "BUY", "qty": 5, "order_type": "MARKET", "product": "CNC", "price": 0, "trigger_price": 0})
    st.btn("positions"), p.until("T.all('.modal .bk-pick button').length", 2)
    p.click(".modal", "SENSEX")
    assert p.until(st.legs, lambda x: x) == [("B", "PE", 85000, 1)] and p.js("document.getElementById('st-underlying').value") == "SENSEX"
    st.btn("positions"), p.click(".modal", "NIFTY") if p.until("T.all('.modal .bk-pick button').length", 2) else None
    assert p.until(st.legs, lambda x: x and x[0][0] == "S") == [("S", "CE", 26000, 3)]
    st.btn("positions"), p.until("T.all('.modal').length"), p.click(".modal", "Cancel")
    p.tab("chain"), p.until("T.all('.chain td.strike').length>10")


def test_the_payoff_views(p, st):
    st.template("Bull Call Spread", 2)
    c = st.chain()
    lit = "(()=>{const c=document.getElementById('payoff'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0;for(let i=3;i<d.length;i+=4)n+=d[i]>0;return n})()"
    assert p.js(lit) > 1000
    move = "(()=>{const c=document.getElementById('payoff'),r=c.getBoundingClientRect();c.dispatchEvent(new MouseEvent('mousemove',{clientX:r.left+r.width/2,clientY:r.top+50,bubbles:true}));return document.getElementById('payoff-tip').innerText})()"
    assert "Expiry" in p.js(move)
    p.click("#st-views", "Table")
    r = p.until(ROWS % "st-ptable", lambda r: len(r) > 10)
    a, b = st.rows()
    for row in r[1:]:
        S = float(row[0])
        want = 65 * (max(S - a["strike"], 0) - a["entry"] - max(S - b["strike"], 0) + b["entry"])
        assert num(row[4]) == pytest.approx(want, abs=0.02), S
    n = len(r)
    p.set("#st-range", "12", 0), p.until("T.all('#st-ptable tr').length", lambda k: k > 1.5 * n)
    # on the last day the target is the expiry's evening before; more IV is worth more to a buyer
    st.template("Long Straddle", 2)
    at = lambda: num(p.js("document.querySelector('#st-ptable tr.at').cells[3].innerText"))
    was = at()
    p.set("#st-ivshift", "50"), p.until(at, lambda v: v > was + 100)
    p.set("#st-ivshift", "0"), p.set("#st-days", "1"), p.until(at, lambda v: v < was - 100)
    p.click("#st-views", "Premium"), p.idle(), p.until(lit, lambda n: n > 1000)
    p.until(move, lambda t: "Premium" in t)
    st.btn("clear"), p.click("#st-views", "Table")
    assert "No legs" in p.until(lambda: p.text("#st-ptable"))


# ------------------------------------------------------------------ watchlists
class Watch:
    def __init__(self, p):
        self.p = p
        p.tab("watchlist"), p.until("T.all('.wl-row').length")

    def lists(self):
        return self.p.js("T.all('#wl-tabs .tab').map(t=>t.innerText)")

    def names(self):
        return self.p.js("T.all('#wl-body .wl-row .sym').map(r=>r.innerText)")

    def values(self, sel=".ltp"):
        return [num(x) if x not in ("-", "") else None for x in self.p.js("T.all('#wl-body .wl-row').map(r=>r.querySelector(%s).innerText.split(' ')[0])", sel)]

    def new(self, name):
        self.p.answer = name
        self.p.click("#wl-tabs .tab.add")
        self.p.until("document.querySelector('#wl-tabs .active').innerText", name.strip())
        self.p.answer = True

    def add(self, text, *keys):
        self.p.focus("#search"), self.p.js("document.getElementById('search').value=''"), self.p.type(text)
        self.p.key(*(keys or ("Enter",)))


@pytest.fixture
def wl(p):
    return Watch(p)


def test_a_watchlist_of_ones_own(p, wl):
    first = wl.lists()
    p.answer = False
    p.click("#wl-tabs .tab.add"), p.idle()
    assert wl.lists() == first
    wl.new("Mine")
    assert "Empty" in p.text("#wl-body")
    wl.add("RELIANCE"), p.toast("Added RELIANCE")
    wl.add("NIFTY 26000 CE"), p.toast("26000 CE")
    wl.add("NIFTY 26000 PE"), p.toast("26000 PE")
    wl.add("INFY"), p.toast("Added INFY")
    p.until(lambda: len(wl.names()), 4)
    wl.add("INFY"), p.idle()  # twice: once
    assert len(wl.names()) == 4
    p.key("Escape")
    p.until("document.getElementById('search-results').classList.contains('hidden')")
    p.open(fresh=False)  # the list chosen is remembered, and what is in it
    wl2 = Watch(p)
    assert len(p.until(wl2.names, lambda n: len(n) == 4)) == 4 and p.js("document.querySelector('#wl-tabs .active').innerText") == "Mine"
    p.js("[...document.querySelectorAll('#wl-body .wl-row')].find(r=>r.innerText.includes('RELIANCE')).querySelector('button[title=Remove]').click()")
    p.until(lambda: len(wl2.names()), 3)
    p.answer = "Yours"
    p.click("#wl-tools", "Rename"), p.until(wl2.lists, lambda x: "Yours" in x and "Mine" not in x)
    p.answer = False
    p.click("#wl-tools", "Delete"), p.idle()
    assert "Yours" in wl2.lists()
    p.answer = True
    p.click("#wl-tools", "Delete"), p.until(wl2.lists, lambda x: "Yours" not in x)
    assert [w["name"] for w in p.server.get("/api/watchlists")] == [x for x in wl2.lists() if x not in ("F&O", "+")]


def test_a_watchlist_sorted(p, wl):
    wl.new("Sorted")
    for q in ("RELIANCE", "INFY", "NIFTY 26000 CE", "TCS"):
        wl.add(q), p.toast("Added")
    own = p.until(wl.names, lambda n: len(n) == 4)
    p.until(lambda: None not in wl.values())
    p.click("#wl-tools", "Sort")
    pick = lambda text: p.click(".show-menu", text)
    pick("Name"), p.until(wl.names, sorted(own))
    pick("Name"), p.until(wl.names, sorted(own, reverse=True))
    pick("LTP"), p.until(wl.values, sorted(wl.values(), reverse=True))
    pick("LTP"), p.until(wl.values, sorted(wl.values()))
    pick("Change %")
    chg = lambda: p.js("T.all('#wl-body .chg').map(c=>Number(c.innerText.match(/([-+][\\d.]+)%/)[1]))")
    p.until(chg, lambda v: v == sorted(v, reverse=True))
    pick("Expiry"), p.until(lambda: "26000" in wl.names()[0])  # no expiry: last
    pick("Expiry"), p.until(lambda: "26000" in wl.names()[0])  # either way round
    pick("LTP"), p.key("Escape")
    p.server.get("/test/price", name="INFY", p=9999)
    p.until(lambda: wl.names()[0], "INFY")  # the order follows the prices
    p.open(fresh=False)
    p.until(Watch(p).names, lambda n: len(n) == 4 and n[0] == "INFY")
    p.click("#wl-tools", "Sort"), pick("Order added"), p.until(wl.names, own)


def test_what_a_watchlist_row_shows(p, wl):
    wl.new("Shown"), wl.add("NIFTY FUT"), p.toast("Added")
    p.until(lambda: None not in wl.values())
    p.click("#wl-tools", "Show")
    tick = lambda label: p.js("[...document.querySelectorAll('.show-menu label')].find(l=>l.innerText.trim()===%s).querySelector('input').click()", label)
    for k in ("Open, high, low", "Previous close", "Volume", "Open interest", "Bid / ask", "Direction arrow"):
        tick(k)
    p.until("T.all('#wl-body .extra').length")
    e = p.text("#wl-body .extra")
    assert all(x in e for x in ("O ", " H ", " L ", "C ", "Vol", "OI", " / ")) and any(a in p.text("#wl-body .chg") for a in "▲▼")
    tick("Change"), tick("Change %"), tick("Direction arrow")
    p.until(lambda: p.text("#wl-body .chg"), "")
    tick("Change"), p.set(".show-menu select", "open")
    q = p.server.get("/api/search", q="NIFTY FUT")[0]["token"]
    t = p.server.get("/api/quotes", tokens=q)
    t = t[0] if isinstance(t, list) else next(iter(t.values()))
    assert num(p.until(lambda: p.text("#wl-body .chg"))) == pytest.approx(t["ltp"] - t["open"], abs=0.02)


def test_the_fno_list(p, wl):
    p.click("#wl-tabs", "F&O")
    p.until(wl.names, lambda n: len(n) > 20)
    p.set("#wl-tools input", "nifty")
    assert p.until(wl.names, lambda n: n and all("NIFTY" in x for x in n))
    sub = p.until(lambda: p.text("#wl-body .wl-row .sub"), lambda t: "FUT -" not in t)
    assert "FUT " in sub and "lot" in sub
    p.js("document.querySelector('#wl-body .wl-row button[title^=\"Sell \"]').click()")
    t = p.until(TICKET, lambda t: t and t["price"])
    assert "SELL 1 lot(s)" in t["text"] and "FUT" in t["text"]
    p.key("Escape")
    wl.add("RELIANCE"), p.toast("Pick one of your watchlists first")
    p.answer = "1"
    p.js("document.querySelector('#wl-body .wl-row button[title=\"Add to watchlist\"]').click()"), p.toast("Added to")
    p.set("#wl-tools input", "zzz")
    assert "No match" in p.text("#wl-body")


def test_the_buttons_of_a_search_result(p, wl):
    hit = "[...document.querySelectorAll('#search-results .res')].find(r=>r.innerText.includes('26000 CE'))"
    down = "%s.querySelector('%s').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}))"

    def find():
        p.js("document.getElementById('search').value=''"), p.focus("#search"), p.type("NIFTY 26000 CE")
        p.until(f"!!{hit}")
    find(), p.js(down % (hit, ".act.b"))
    assert "BUY 1 lot(s)" in p.until(TICKET, lambda t: t and t["price"])["text"]
    p.key("Escape")
    find(), p.js(down % (hit, "[title=\"Add to basket\"]"))
    p.until("T.all('.modal').length"), p.click(".modal", "New basket"), p.toast("Added to basket")
    it, = p.server.get("/api/baskets")[0]["items"]
    assert it["instrument"]["symbol"] == "NIFTY26122926000CE" and it["price"] > 0
    find(), p.js(down % (hit, "[title=\"Add to algo\"]"))
    assert Panel(p).row(0)["sym"] == "NIFTY26122926000CE"
    find(), p.js(hit + ".dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}))")
    p.tab("chart"), p.until(lambda: "26000" in p.text("#view-chart"))
    p.focus("#search"), p.js("document.getElementById('search').value=''"), p.type("qqqqzz")
    p.until("document.getElementById('search-results').innerText.includes('No results')")


# ------------------------------------------------------------------ margin, as Kite answers it
def margin(p, **m):
    """What the page is told a margin is (there is no Kite here)."""
    p.js("""(()=>{const f=window.__f||(window.__f=window.fetch);window.fetch=(u,...a)=>String(u).endsWith('/api/margin')?new Promise(r=>setTimeout(()=>r(new Response(JSON.stringify(%s),{status:200,headers:{'Content-Type':'application/json'}})),50)):f(u,...a)})()""",
         {"initial": 100000, "final": 60000, "charges": 12.5, "live": True, "available": 45000, "segment": "equity", **m})


def test_not_enough_margin_is_said_everywhere(p):
    margin(p)
    ticket(p, "NIFTY 26000 CE", "SELL")
    t = p.until(TICKET, lambda t: "short by" in t["text"])["text"]
    assert "60,000.00" in t and "45,000.00" in t and "15,000.00" in t
    margin(p, available=90000), p.set(".modal input", "2")
    assert "short by" not in p.until(TICKET, lambda t: "90,000.00" in t["text"])["text"]
    p.key("Escape")
    margin(p)
    i = next(x for x in p.server.get("/api/search", q="NIFTY 26000 CE", options="true") if x["tradable"])
    p.tab("baskets"), p.click("#bk-new"), p.until("T.all('#bk-detail input').length")
    p.focus("#bk-detail input[placeholder^=Add]"), p.type("NIFTY 26000 CE")
    p.until("T.all('#bk-detail .pr').length&&T.all('#bk-detail .pr')[0].innerText.includes('26000 CE')"), p.click("#bk-detail .pr", "S")
    t = p.until(lambda: p.text("#bk-margin"), lambda t: "short" in t)  # read once: it is painted again after each change
    assert "short by ₹15,000.00" in t and "without hedge benefit" in t and "charges" in t
    p.answer = False
    p.click("#bk-detail", "Execute")
    assert "NOT ENOUGH MARGIN: short by ₹15,000.00" in p.until(lambda: p.dialogs and p.dialogs[-1]) and not p.server.get("/api/orders")
    margin(p, available=None, live=False)
    p.answer = True
    p.until("!document.getElementById('bk-detail').inert")
    p.click("#bk-detail", "Execute"), p.toast("all filled")
    assert "paper: funds not checked" in p.dialogs[-1] and held(p) == {(i["symbol"], "NRML"): -65}
    st = Strategy(p)
    margin(p)
    st.template("Short Straddle", 2)
    assert "short by" in p.until(lambda: p.text("#st-margin"), lambda t: "short" in t)


# ------------------------------------------------------------------ the boxes of a basket
def test_what_a_basket_refuses(p):
    i = next(x for x in p.server.get("/api/search", q="NIFTY 26000 CE", options="true") if x["tradable"])
    it = {"token": i["token"], "side": "BUY", "qty": 65, "product": "NRML", "order_type": "LIMIT", "price": 10}
    p.server.post("/api/baskets", {"name": "a", "items": [it]}), p.server.post("/api/baskets", {"name": "b", "items": []})
    p.open(), p.tab("baskets"), p.until("T.all('#bk-items tbody tr').length", 1)
    box = lambda n, v: p.js("T.set(document.querySelectorAll('#bk-items tbody input')[%s],%s)", n, v)
    row = lambda: p.js("[...document.querySelectorAll('#bk-items tbody input')].map(i=>i.value)")
    typ = lambda v: p.js("T.set([...document.querySelectorAll('#bk-items select')].find(s=>[...s.options].some(o=>o.value==='SL-M')),%s)", v)
    box(0, "2")
    assert row()[:2] == ["2", "130"]
    box(1, "195")
    assert row()[:2] == ["3", "195"]
    for n, v, say in ((0, "1.5", "lots must be a whole number"), (0, "", "lots must be"), (1, "100", "multiple of the lot size"), (1, "-65", "multiple of the lot size"), (1, "65", ""), (2, "10.02", "0.05"), (2, "", "price"), (2, "10", "")):
        box(n, v)
        said = p.text("#bk-block")
        assert say.lower() in said.lower() and bool(said) == bool(say), (n, v, said)
        if say:
            p.click("#bk-detail", "Save"), p.toast("Not saved: correct"), p.click("#bk-detail", "Execute"), p.toast("correct")
    typ("SL")
    assert "trigger" in p.text("#bk-block").lower()
    box(3, "9.5"), typ("SL-M")
    assert not p.text("#bk-block") and len(row()) == 3
    # unsaved changes are kept unless one says so
    p.answer = False
    p.js("T.all('#bk-list .algo-card').find(c=>c.innerText.includes('b')&&!c.classList.contains('sel')).click()")
    assert p.dialogs[-1] == "Discard unsaved changes?" and len(row()) == 3
    p.click("#bk-detail", "Save"), p.toast("Saved")
    x, = p.server.get("/api/baskets")[0]["items"]
    assert (x["qty"], x["order_type"], x["trigger_price"]) == (65, "SL-M", 9.5) and not p.server.get("/api/orders")
    p.click("#bk-items button[title=Remove]")
    p.until(lambda: "No orders yet" in p.text("#bk-detail"))
    p.answer = True
    p.click("#bk-detail", "Execute"), p.toast("The basket is empty")
    assert not p.server.get("/api/baskets")[0]["items"] and not p.server.get("/api/orders")


def test_a_basket_list_that_comes_late(p):
    """What was typed, or made, while the list was loading stays."""
    i = next(x for x in p.server.get("/api/search", q="NIFTY 26000 CE", options="true") if x["tradable"])
    p.server.post("/api/baskets", {"name": "a", "items": [{"token": i["token"], "side": "BUY", "qty": 65, "product": "NRML", "order_type": "MARKET"}]})
    p.open()
    p.js("(()=>{const f=window.fetch;window.fetch=async(u,o)=>{const r=await f(u,o);if(String(u).endsWith('/api/baskets')&&!o?.body)await new Promise(d=>setTimeout(d,700));return r}})()")
    late = lambda: p.js("new Promise(r=>setTimeout(r,1000))")
    p.tab("baskets"), p.set("#bk-items .qty-in", "130"), late()
    assert p.js("document.querySelector('#bk-items .qty-in').value") == "130"
    p.click("#bk-detail", "Save"), p.toast("Saved")
    p.tab("algos"), p.tab("baskets"), p.click("#bk-new"), late()
    assert len(p.js("T.all('#bk-list .algo-card').map(c=>c.innerText)")) == 2 and "No orders yet" in p.text("#bk-detail")


# ------------------------------------------------------------------ Holdings
def test_holdings_on_either_side(p):
    real = {h["symbol"]: h for h in p.server.get("/api/holdings")["rows"]}
    gain = sum((h["ltp"] - h["avg_price"]) * h["qty"] for h in real.values())
    p.tab("holdings")
    assert num(p.until(lambda: p.text("#hold-pnl")).split("&L ")[1].split(" ")[0]) == pytest.approx(gain, abs=0.05)
    p.js("document.querySelector('#hold-body .wl-row button[title=Sell]').click()")
    t = p.until(TICKET, lambda t: t and t["price"])
    assert "SELL 1 qty" in t["text"] and p.js("[...document.querySelectorAll('.modal select')].map(s=>s.value)")[0] == "CNC"
    p.key("Escape"), right(p, "holdings")
    r = p.until(ROWS % "hold-table", lambda r: len(r) == 7)
    assert {x[0] for x in r[1:]} == set(real)
    p.server.get("/test/price", name="INFY", p=2000)
    pnl = [k for k, h in enumerate(r[0]) if h == "P&L"][0]
    p.until(lambda: num(next(x for x in p.js(ROWS % "hold-table") if x[0] == "INFY")[pnl]), pytest.approx((2000 - real["INFY"]["avg_price"]) * 30, abs=0.05))


# ------------------------------------------------------------------ Analytics
def test_analytics_numbers(p):
    p.tab("analytics")
    p.until("document.getElementById('an-expiry').options.length>3")
    p.click("#an-format", "Tables")
    c = p.server.get("/api/optionchain", underlying="NIFTY", strikes=15)
    card = "#an-body [data-panel=%s] .ch-table"
    rows = lambda k: p.js("T.all('%s tr').map(r=>[...r.cells].map(c=>c.innerText.trim()))" % (card % k))
    r = p.until(lambda: rows("oiBars"), lambda r: len(r) == len(c["rows"]) + 1)
    assert [float(x[0]) for x in r[1:]] == [x["strike"] for x in c["rows"]]
    stats = p.text("#an-oi-stats").lower().replace("\n", " ")
    assert f"{c['pcr']:.3f}" in stats and f"{c['max_pain']:g}" in stats
    # one contract tracked: four at most, each once
    strike = lambda k: (p.set("#an-track-strike", f"{k:g}"), p.click("#an-body [data-panel=track]", "Add"), p.idle())
    p.until("T.all('#an-track .chip').length", 2)
    for k in c["rows"][:3]:
        strike(k["strike"])
    p.toast("At most 4"), p.until("T.all('#an-track .chip').length", 4)
    # one panel over all, hidden, brought back; remembered
    p.set("#an-solo", "pain"), p.until("T.all('#an-oi .an-card').length", 1)
    p.set("#an-solo", ""), p.js("document.querySelector('[data-panel=pcr] .an-hide').click()"), p.until("T.all('#an-oi .an-card').length", 3)
    p.open(fresh=False), p.tab("analytics")
    p.until("T.all('#an-oi .an-card').length", 3)
    p.until(lambda: len(rows("oiBars")) > 10)
    # quickly to another underlying and back, and another segment
    p.set("#an-underlying", "SENSEX"), p.set("#an-underlying", "BANKEX")
    p.until(lambda: rows("oiBars"), lambda r: len(r) > 5 and all(60000 < float(x[0]) < 75000 for x in r[1:]))
    p.idle()
    assert 60000 < float(rows("oiBars")[1][0]) < 75000
    p.click("#an-mode", "Volatility"), p.click("#an-format", "Tables")
    p.until(lambda: len(rows("term")), lambda n: n > 1)
    p.click("#an-mode", "Futures"), p.click("#an-buildup", "Indices"), p.click("#an-buildup", "Stocks"), p.click("#an-buildup", "Indices")
    names = "T.all('#an-bu-table tr').slice(1).map(r=>r.cells[0].innerText)"
    p.until(names, lambda n: n and "NIFTY" in n)
    p.idle()
    assert "RELIANCE" not in p.js(names)
    p.click("#an-bu-table th"), p.until(names, lambda n: n == sorted(n, reverse=True)), p.click("#an-bu-table th"), p.until(names, lambda n: n == sorted(n))


def test_a_future_from_the_buildup(p):
    p.tab("analytics"), p.click("#an-mode", "Futures"), p.click("#an-buildup", "Indices")
    row = "T.all('#an-bu-table tr.click').find(r=>r.cells[0].innerText==='BANKNIFTY')"
    p.until(f"!!{row}")
    sym = p.js(row + ".cells[0].title")
    for act, side in ((".act.b", "BUY"), (".act.s", "SELL")):
        p.js(f"{row}.querySelector('{act}').click()")
        assert f"{side} 1 lot(s)" in p.until(TICKET, lambda t: t and t["price"])["text"] and "BANKNIFTY" in p.text(".modal .sym")
        p.key("Escape"), p.until("!document.querySelector('.modal')")
    add = row + ".querySelector('[title^=\"Add to\"]').click()"
    p.js(add), p.toast("Added")
    assert any(i["instrument"]["symbol"] == sym for w in p.server.get("/api/watchlists") for i in w["items"])
    assert p.js("document.getElementById('view-analytics').classList.contains('active')")  # a button doesn't open the chart too
    p.js(row + ".cells[1].click()")
    p.until("document.getElementById('view-chart').classList.contains('active')"), p.until(lambda: "BANKNIFTY" in p.text("#view-chart"))


def test_the_strategy_chart(p):
    p.tab("analytics"), p.click("#an-mode", "Strategy")
    legs = lambda: p.js("T.all('.cb-leg[data-i]').map(x=>[x.querySelector('.pill').innerText,x.querySelector('input[type=number]').value,...[...x.querySelectorAll('select')].map(s=>s.selectedOptions[0].text)])")
    names = "T.all('.cb-chart .name').map(x=>x.innerText)"
    text = lambda: p.text(".cb-chart .chart-legend")
    drawn = "(k)=>window.__series.slice(k).map(s=>s.data)"
    price = lambda i: num(p.until(lambda: p.text(f".cb-leg[data-i='{i}'] b"), lambda t: t != "-"))
    pick = lambda i, n, v: (p.js("T.set(document.querySelectorAll('.cb-leg[data-i=\"%d\"] select')[%d],%s)" % (i, n, browser.json.dumps(v))), p.idle())
    p.until(names, ["26150 CE + 26150 PE"])  # at first: the ATM straddle, combined only
    assert [x[0:3] + x[4:] for x in legs()] == [["B", "1", "CE", "ATM · 26150"], ["B", "1", "PE", "ATM · 26150"]]
    p.until(lambda: p.text("#cb-now"), lambda t: t != "-")
    p.until(lambda: num(p.text("#cb-now")), lambda v: v == pytest.approx(price(0) + price(1), abs=0.01))
    assert "O " in text() and num(p.js("T.all('.cb-chart .chart-legend b')[3].innerText")) == pytest.approx(price(0) + price(1), abs=0.01)
    # the legs too, then one alone, as a line and as candles
    p.js("T.all('.cb-leg[data-i] .cb-show input').forEach(x=>x.click())")
    p.until(names, ["26150 CE + 26150 PE", "26150 CE", "26150 PE"])
    p.js("T.all('.cb-show input')[0].click()"), p.js("T.all('.cb-show input')[2].click()"), p.until(names, ["26150 CE"])
    assert "O " in text()
    n = p.js("window.__series.length")
    p.click("#cb-style", "Line"), p.until(lambda: text(), lambda t: "O " not in t)
    line = p.js(f"({drawn})({n})")[-1]
    assert len(line) > 100 and set(line[-1]) == {"time", "value"} and line[-1]["value"] == pytest.approx(price(0), abs=0.01)
    p.js("T.all('.cb-show input').forEach(x=>{if(x.checked)x.click()})"), p.until(text, "Nothing is ticked")
    p.js("T.all('.cb-show input')[0].click()")
    # the other side is taken away; lots count; a strike, an expiry, a future
    p.click(".cb-leg[data-i='1']", "B"), p.until(names, ["26150 CE − 26150 PE"])
    p.set(".cb-leg[data-i='1'] input[type=number]", "2"), p.until(names, ["26150 CE − 2 × 26150 PE"])
    p.until(lambda: num(p.text("#cb-now")), lambda v: v == pytest.approx(price(0) - 2 * price(1), abs=0.01))
    p.set(".cb-leg[data-i='1'] input[type=number]", "1.5"), p.toast("Lots: a whole number")
    p.idle(), pick(1, 2, "26300"), p.until(names, ["26150 CE − 2 × 26300 PE"])
    pick(0, 0, "FUT"), p.until(lambda: p.js(names)[0], lambda t: t.startswith("FUT "))
    pick(0, 0, "CE"), p.until(lambda: legs()[0][4], "ATM · 26150")
    # another day's candles, a third leg, one taken out; all remembered
    p.click("#cb-interval", "1D"), p.idle(), p.click(".cb-legs", "+ Add leg"), p.until(lambda: len(legs()), 3)
    p.idle(), p.js("document.querySelector('.cb-leg[data-i=\"0\"] .act').click()"), p.until(lambda: len(legs()), 2)
    p.idle()
    was, title = legs(), p.js(names)
    p.open(fresh=False), p.tab("analytics"), p.click("#an-mode", "Strategy")
    p.until(names, title)
    assert legs() == was and p.js("[document.querySelector('#cb-interval .on').innerText,document.querySelector('#cb-style .on').innerText]") == ["1D", "Line"]
    # another underlying: its own straddle. The other views are as they were
    p.set("#cb-name", "SENSEX"), p.until(names, ["85600 CE + 85600 PE"])
    p.click("#an-mode", "OI"), p.until("T.all('#an-oi .an-card').length", 4)


def test_the_strategy_chart_follows_the_atm(p):
    p.tab("analytics"), p.click("#an-mode", "Strategy")
    names = "T.all('.cb-chart .name').map(x=>x.innerText)"
    strikes = "T.all('.cb-leg[data-i]').map(x=>x.querySelectorAll('select')[2].selectedOptions[0].text)"
    pick = lambda i, n, v: (p.js("T.set(document.querySelectorAll('.cb-leg[data-i=\"%d\"] select')[%d],%s)" % (i, n, browser.json.dumps(v))), p.idle())
    p.until(names, ["26150 CE + 26150 PE"]), p.idle()
    # one strike below it, and one that stays where it is
    p.click(".cb-legs", "+ Add leg"), p.until(strikes, ["ATM · 26150", "ATM · 26150", "ATM +1 · 26200"]), p.idle()
    pick(1, 2, "atm-1"), pick(2, 2, "26300"), p.until(names, ["26150 CE + 26100 PE + 26300 CE"])
    assert p.js("[...document.querySelectorAll('.cb-leg[data-i=\"0\"] optgroup')].map(g=>g.label)") == ["Follows the ATM", "Fixed strike"]
    assert p.js(strikes) == ["ATM · 26150", "ATM −1 · 26100", "26300"]
    p.click("#cb-interval", "15m"), p.idle()
    p.server.get("/test/price", name="NIFTY", p=26390)
    p.until(names, ["26400 CE + 26350 PE + 26300 CE"], 15)
    assert p.js(strikes) == ["ATM · 26400", "ATM −1 · 26350", "26300"]
    now = p.server.get("/api/quotes", tokens=",".join(str(t) for t in p.js("JSON.parse(localStorage.combo).legs.map(l=>l.token)")))
    p.until(lambda: num(p.text("#cb-now")), lambda v: v == pytest.approx(sum(x["ltp"] for x in now.values()), abs=0.02))
    # taken up again: still following, at the strike it is by then; a commodity too
    p.server.get("/test/price", name="NIFTY", p=26150)
    p.open(fresh=False), p.tab("analytics"), p.click("#an-mode", "Strategy")
    p.until(names, ["26150 CE + 26100 PE + 26300 CE"])
    pick(0, 2, "26150"), p.until(strikes, ["26150", "ATM −1 · 26100", "26300"])
    p.set("#cb-name", "CRUDEOIL"), p.until(strikes, lambda s: len(s) == 2 and all(x.startswith("ATM · ") for x in s))


def test_an_atm_leg_that_cannot_follow(p):
    """Its strike isn't listed at the new ATM: the others go on, and the page says so."""
    p.tab("analytics"), p.click("#an-mode", "Strategy")
    names = "T.all('.cb-chart .name').map(x=>x.innerText)"
    p.until(names, ["26150 CE + 26150 PE"]), p.idle()
    p.click(".cb-legs", "+ Add leg"), p.until(names, ["26150 CE + 26150 PE + 26200 CE"]), p.idle()
    p.js("(()=>{const f=window.fetch;window.__f=f;window.fetch=async(u,...a)=>String(u).includes('/api/atm')&&String(u).includes('steps=1')?new Response(JSON.stringify({detail:\"that strike isn't listed\"}),{status:400}):f(u,...a)})()")
    p.server.get("/test/price", name="NIFTY", p=26390)
    p.until(names, ["26400 CE + 26400 PE + 26200 CE"], 15)
    said = "document.getElementById('view-analytics').innerText.includes(\"ATM +1 CE stays at 26200: that strike isn't listed\")"
    p.until(said)
    p.js("(()=>{window.fetch=window.__f})()")
    p.until(names, ["26400 CE + 26400 PE + 26450 CE"], 15), p.until("!" + said)


def test_the_strategy_charts_table(p):
    p.tab("analytics"), p.click("#an-mode", "Strategy"), p.until("T.all('.cb-table tbody tr').length", 100), p.idle()
    for i in (0, 1):
        p.js("T.set(document.querySelectorAll('.cb-leg[data-i=\"%d\"] select')[2],'26150')" % i), p.idle()
    table = lambda: p.js("T.all('.cb-table tr').map(r=>[...r.cells].map(c=>c.innerText.trim()))")
    head, new, old = table()[:3]
    assert head == ["Time", "Combined", "Chg", "Chg %", "Open", "High", "Low", "26150 CE", "26150 PE"] and new[0] == "28 Dec 11:00" and old[0] == "28 Dec 10:55"
    assert num(new[1]) == pytest.approx(num(new[7]) + num(new[8]), abs=0.02) and num(new[2]) == pytest.approx(num(new[1]) - num(old[1]), abs=0.02)
    assert num(new[6]) <= min(num(new[1]), num(new[4])) and num(new[5]) >= max(num(new[1]), num(new[4]))
    # below the chart: the wheel over the chart scrolls down to it, its headings stay, and older candles come
    d = lambda iv: len(p.server.get("/api/analytics/combo", legs=",".join(f"{i}:1" for i in p.js("JSON.parse(localStorage.combo).legs.map(l=>l.token)")), interval=iv)["rows"])
    y = "document.querySelector('.cb-table %s').getBoundingClientRect().y-document.getElementById('an-body').getBoundingClientRect().y"
    top, high = "document.getElementById('an-body').scrollTop", p.js("document.getElementById('an-body').clientHeight")
    assert p.js(top) == 0 and high - 40 < p.js(y % "th") < high and p.js(y % "tbody tr") > high - 10
    x, at = p.js("(()=>{const r=document.querySelector('.cb-chart').getBoundingClientRect();return [r.x+300,r.y+200]})()")

    def wheel():
        p.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=at)
        p.cmd("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=at, deltaX=0, deltaY=300)
        return p.js(top)
    p.until(wheel, lambda t: t > high)
    assert abs(p.js(y % "th")) < 1
    p.js(top + "=1e9"), p.until("T.all('.cb-table tbody tr').length", 200)
    p.click("#cb-interval", "1h")
    p.until(lambda: p.js(top + "=1e9") and len(table()), d("1h") + 1)
    # the price moves its first row
    p.js(top + "=0"), p.server.get("/test/price", name="NIFTY", p=26400)
    p.until(lambda: num(table()[1][1]), lambda v: v > 200)
    assert len(table()) == d("1h") + 1
    # the other views are as they were, and it starts at the chart again
    p.js(top + "=1e9"), p.click("#an-mode", "OI"), p.until("T.all('#an-oi .an-card').length", 4)
    p.click("#an-mode", "Strategy"), p.until(top, 0)


def test_the_strategy_chart_follows_the_price(p):
    p.tab("analytics"), p.click("#an-mode", "Strategy"), p.click("#cb-style", "Line")
    p.until("T.all('.cb-chart .name').length"), p.idle()
    for i in (0, 1):
        p.js("T.set(document.querySelectorAll('.cb-leg[data-i=\"%d\"] select')[2],'26150')" % i), p.idle()
    at = "(()=>{const s=window.__series.at(-1).data.at(-1);return s&&s.value})()"
    p.until(at)
    p.server.get("/test/price", name="NIFTY", p=26400)
    i, j = (next(x for x in p.server.get("/api/search", q=q, options="true") if x["tradable"]) for q in ("NIFTY 26150 CE", "NIFTY 26150 PE"))
    q = p.server.get("/api/quotes", tokens=f"{i['token']},{j['token']}")
    want = sum(x["ltp"] for x in q.values())
    assert want > 200
    p.until(at, lambda v: v == pytest.approx(want, abs=0.02))
    assert num(p.text("#cb-now")) == pytest.approx(want, abs=0.02)


# ------------------------------------------------------------------ Pairs
def test_pairs_figures(p):
    """Ratio, mean, Z-score and correlation against sums done here."""
    import statistics as s
    from math import log
    p.tab("pairs")
    st = lambda: p.js("Object.fromEntries([...document.querySelectorAll('#pr-stats .stat')].map(x=>[x.children[0].innerText.toLowerCase(),x.children[1].innerText]))")
    p.until(lambda: st().get("ratio"))
    for win, basis in ((60, "Returns"), (20, "Returns"), (20, "Prices")):
        p.set("#pr-window", str(win), 0), p.click("#pr-basis", basis)
        d = p.server.get("/api/pair", a="HDFCBANK|EQ", b="ICICIBANK|EQ", interval="1D")
        a, b = [r[1][3] for r in d["rows"]], [r[2][3] for r in d["rows"]]
        ratio = [x / y for x, y in zip(a, b)][-win:]
        x, y = (a, b) if basis == "Prices" else ([0, *(log(q / o) for o, q in zip(v, v[1:]))] for v in (a, b))
        got = p.until(st, lambda g: f"mean ({win})" in g)
        assert num(got["ratio"]) == pytest.approx(ratio[-1], abs=1e-3) and num(got[f"mean ({win})"]) == pytest.approx(s.mean(ratio), abs=1e-3)
        assert num(got["z-score"]) == pytest.approx((ratio[-1] - s.mean(ratio)) / s.stdev(ratio), abs=0.05)
        assert num(got[f"correlation ({win})"]) == pytest.approx(s.correlation(x[-win:], y[-win:]), abs=0.02), (win, basis)
    p.set("#pr-window", "2"), p.toast("Window: a whole number")
    assert p.js("document.getElementById('pr-window').value") == "20"
    was = num(st()["ratio"])
    p.click("#pr-swap"), p.until(lambda: num(st()["ratio"]), pytest.approx(1 / was, rel=1e-3))
    p.focus("#pr-a"), p.type("HDFCBANK")
    p.until("T.all('#pr-a-results .res').length"), p.key("Enter"), p.toast("two different")
    p.focus("#pr-a"), p.type("INFY"), p.until("T.all('#pr-a-results .res').length"), p.key("Enter")
    p.until(lambda: "INFY" in p.text("#pr-charts"))
    p.server.get("/test/price", name="INFY", p=3260)
    p.until(lambda: num(st()["ratio"]), pytest.approx(3260 / 1985, rel=1e-3))
    p.click("#pr-view", "Ratio")
    assert p.js("document.getElementById('pr-charts').classList.contains('solo')")
    p.click("#pr-intervals", "15m"), p.idle(), p.open(fresh=False), p.tab("pairs")
    assert p.js("[document.querySelector('#pr-intervals .on').dataset.iv,document.querySelector('#pr-view .on').dataset.v]") == ["15m", "ratio"]


# ------------------------------------------------------------------ panes and tabs by mouse
def test_a_pane_dragged_wider(p):
    at = "(()=>{const h=T.all('.splitter')[0],r=h.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2,h.previousElementSibling.getBoundingClientRect().width]})()"
    x, y, w = p.js(at)
    m = lambda t, x, n=0: p.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=n, buttons=1)
    m("mousePressed", x, 1), m("mouseMoved", x + 40), m("mouseMoved", x + 80), m("mouseReleased", x + 80, 1)
    assert p.js(at)[2] == pytest.approx(w + 80, abs=3)
    p.open(fresh=False)
    assert p.js(at)[2] == pytest.approx(w + 80, abs=3)
    p.js("T.all('.splitter')[0].dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
    assert p.js(at)[2] == pytest.approx(w, abs=3)


def test_a_tab_dragged_to_the_other_side(p):
    p.js("""(()=>{const d=new DataTransfer(),t=document.querySelector('.tab[data-view="movers"]'),to=document.getElementById('view-watchlist').parentElement,ev=(n,k)=>n.dispatchEvent(new DragEvent(k,{bubbles:true,cancelable:true,dataTransfer:d,clientX:50,clientY:400}));
      ev(t,'dragstart');ev(to,'dragover');ev(to,'drop');ev(t,'dragend')})()""")
    side = "document.getElementById('view-%s').closest('.pane-views').dataset.pane"
    assert p.js(side % "movers") == "left"
    p.js("""(()=>{const d=new DataTransfer(),t=document.querySelector('.tab[data-view="chart"]'),to=document.getElementById('view-watchlist').parentElement,ev=(n,k)=>n.dispatchEvent(new DragEvent(k,{bubbles:true,cancelable:true,dataTransfer:d,clientX:50,clientY:400}));
      ev(t,'dragstart');ev(to,'dragover');ev(to,'drop');ev(t,'dragend')})()""")
    assert p.js(side % "chart") == "right"  # it only fits there
