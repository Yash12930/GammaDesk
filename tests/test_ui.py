"""The app in a real browser."""
import pytest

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
    assert a.rows()[0]["type"] == "LIMIT" and "at LTP" in p.text("#al-legs .otype")
    a.pick(0, 1, "26300")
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
    a.row(0, lambda x: x["type"] == "LIMIT" and x["price"] is None)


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
            p.until(lambda: not self.hits() or not self.hits()[0].startswith(first))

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
    assert a.state() == "draft" and "NIFTY ATM CE (now NIFTY26122926150CE) LMT at LTP NRML (new trade)" in text and "NIFTY ATM-1 PE" in text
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
    a.rule("NOPE(1)"), a.start(), p.until("T.all('.toast.err').length")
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
    a.pick(1, 1, "26300"), a.row(1, lambda x: x["sym"].endswith("26300PE") and x["price"])
    a.btn("Save to basket")
    p.until("T.all('.modal').length")
    p.click(".modal", "New basket"), p.toast("Added to basket")
    b, = p.server.get("/api/baskets")
    assert [(x["instrument"]["symbol"], x["side"], x["qty"], x["order_type"]) for x in b["items"]] == [("NIFTY26122926150CE", "BUY", 65, "LIMIT"), ("NIFTY26122926300PE", "BUY", 65, "LIMIT")]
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
