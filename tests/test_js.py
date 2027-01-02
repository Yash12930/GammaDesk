"""The page's code: its own tests (tests/js), its types (jsconfig.json, frontend/types.d.ts), and that it works out what the server
does the way the server does."""
import datetime as dt
import json
import random
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import CLEAN_ENV, DATA, IST, ROOT

from backend.algos.atm import _to_tick
from backend.greeks import bs_price, expiry_close, greeks, trading_close, years_to_expiry
from backend.instruments import INDEX_ORDER
from backend.models import Instrument, price_error

try:
    import nodejs_wheel
    NODE = next((x for x in (Path(nodejs_wheel.__file__).parent / n for n in ("node.exe", "bin/node")) if x.exists()), None)
except ImportError:
    NODE = shutil.which("node")
TSC = ROOT / "node_modules" / "typescript" / "bin" / "tsc"
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed: pip install -r requirements-dev.txt")
types = pytest.mark.skipif(not TSC.exists(), reason="TypeScript is not installed (README, Tests)")


def node(*args, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run([str(NODE), *map(str, args)], cwd=ROOT, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=60, env=CLEAN_ENV)


def js(module: str, body: str, data):
    """What the function (m, d) => body says, m being frontend/js/<module> and d the data."""
    src = f"""import "./tests/js/page.js"; const m = await import("./frontend/js/{module}");
        let s = ""; for await (const c of process.stdin) s += c;
        process.stdout.write(JSON.stringify(((m, d) => {body})(m, JSON.parse(s))) ?? "null");"""
    r = node("--input-type=module", "-e", src, stdin=json.dumps(data))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_pages_own_tests():
    files = sorted((ROOT / "tests" / "js").glob("*.test.js"))
    assert files
    r = node("--test", *files)
    assert r.returncode == 0, r.stdout + r.stderr


# ------------------------------------------------------------------ types
def tsc(*args) -> str:
    return node(TSC, "--pretty", "false", *args).stdout


@types
def test_types():
    assert tsc("-p", "jsconfig.json") == ""


@types
def test_the_server_sends_what_the_types_say(w, client, tmp_path):
    """Every field an algo, a position... has is in frontend/types.d.ts, of that type, and none is missing."""
    a, b, s = w.opt(26000), w.opt(26000, "PE"), w.stock("TCS")
    w.price(a, 100), w.price(b, 90), w.price(s, 3000), w.hold(b, 65)
    order = w.order(a, "SELL")
    seen = [w.view(w.make([w.leg(a), w.leg(b, held=True), w.atm("PE"), w.by_ltp(">=", 50)], [w.rule("LTP(TCS)>1", then="orders", actions=[order, w.order(a, "CLOSE", 0)])]))]
    i = w.algo([w.leg(a), w.leg(b, held=True, side="SELL"), w.atm("CE", 2)], [w.rule("LTP(TCS)>3100")], [w.rule("LTP(TCS)>3050", then="enter")], entry_join="and", exit_join="and", description="d",
               entry_trigger={"when": "LTP(TCS)>3040"}, exit_trigger={"when": "LTP(TCS)>3100"})
    seen.append(w.view(i))
    w.price(s, 3060), w.step()
    seen.append(w.view(i))
    w.step(3)
    seen.append(w.view(i))
    assert w.state(i) == "running"
    w.price(s, 3110), w.step(4)
    seen.append(w.view(i))
    assert w.state(i) == "done"
    w.on(a, "BUY", "refuse")
    i = w.algo([w.leg(a)], [w.NEVER])
    w.step(8)
    seen.append(w.view(i))
    i = w.alert([w.rule("LTP(TCS)>1", then="alert"), w.rule("1/(LTP(TCS)-3200)>9", then="alert")], [w.leg(b, held=True)])
    w.step(), w.price(s, 3200), w.step(2)
    seen.append(w.view(i))
    assert {l["status"] for v in seen for l in v["legs"]} >= {"pending", "open", "closed"} and any(r["error"] for v in seen for r in v["rules"])

    get = lambda url: client.get(url).json()  # noqa: E731
    exp = a.expiry.isoformat()
    values = [*(("Algo", {**v, "seq": 1}) for v in seen), *(("Position", p) for p in get("/api/positions")), ("Fn[]", get("/api/expr/functions")),
              *(("Inst", get(f"/api/instrument/{x.token}")) for x in (a, s, w.fut(), w.nifty())), ("AtmInst", get("/api/atm?name=NIFTY&kind=CE&steps=1")),
              ("Contracts", get("/api/contracts?name=NIFTY")), ("Contracts", get(f"/api/contracts?name=NIFTY&expiry={exp}")), ("Contracts", get("/api/contracts?name=TCS")),
              *(("Tick", t) for t in get(f"/api/quotes?tokens={a.token},{s.token},{w.nifty().token}").values())]
    assert sum(k == "Position" for k, _ in values) >= 2 and sum(k == "Tick" for k, _ in values) == 3
    src = DATA / "server.ts"
    src.write_text("".join(f"const v{n}: {kind} = {json.dumps(v)};\n" for n, (kind, v) in enumerate(values)) + "export {};\n", encoding="utf-8")
    assert tsc("--noEmit", "--strictNullChecks", "--skipLibCheck", "--ignoreConfig", "--target", "es2023", "--types", "", src, ROOT / "frontend" / "types.d.ts") == ""


# ------------------------------------------------------------------ the page's sums are the server's
def test_option_prices_and_greeks():
    rnd = random.Random(3)
    cases = [(s := rnd.uniform(50, 60000), s * rnd.uniform(0.6, 1.5), rnd.choice([0, 1e-6, 0.002, 0.02, 0.3, 2]), rnd.choice([0, 0.055, 0.1]), rnd.choice([0, 0.05, 0.15, 0.6, 2]), rnd.random() < 0.5)
             for _ in range(400)]
    got = js("bs.js", "d.map((c) => [m.price(...c), m.greeks(...c)])", cases)
    for c, (price, g) in zip(cases, got):
        assert price == pytest.approx(bs_price(*c), abs=1e-6 * c[0] + 1e-9), c
        ours = greeks(*c)
        for k in ("delta", "gamma", "theta", "vega"):
            assert g[k] == pytest.approx(ours[k], rel=1e-3, abs=2e-6 * max(1, c[0] / 100)), (k, c)


def test_time_to_expiry():
    now = dt.datetime(2026, 12, 28, 11, 0, tzinfo=IST)
    days = [dt.date(2026, 12, 27), dt.date(2026, 12, 28), dt.date(2026, 12, 29), dt.date(2027, 6, 24)]
    got = js("bs.js", "d.map(([iso, close, at]) => m.yearsTo(iso, at * 1000, close))", [[d.isoformat(), f"{expiry_close(d, x):%H:%M}", now.timestamp()] for d in days for x in ("NFO", "MCX")])
    assert got == pytest.approx([years_to_expiry(d, now, x) for d in days for x in ("NFO", "MCX")], abs=1e-12)


def test_trading_hours():
    day, later = dt.date(2026, 12, 29), dt.date(2027, 1, 26)
    insts = [Instrument(1, n, x, n, "FUT" if e else "EQ", expiry=e) for n in [*INDEX_ORDER, "RELIANCE"] for x, e in (("NSE", None), ("NFO", day), ("BFO", day), ("NFO", later))]
    insts.append(Instrument(1, "GOLD", "MCX", "GOLD", "FUT", expiry=later))
    at = int(dt.datetime(2026, 12, 29, tzinfo=dt.timezone.utc).timestamp())  # the page's times are shifted to IST
    got = js("chart.js", "d.x.map((i) => [m.hours(i, d.at + 43200)[1], ...[-60, 0].map((s) => m.trading(i, d.at + m.hours(i, d.at)[1] + s))])", {"x": [i.to_dict() for i in insts], "at": at})
    ends = [trading_close(i, day) for i in insts]
    assert got == [[t.hour * 3600 + t.minute * 60, True, False] for t in ends]


def test_prices_on_the_tick():
    rnd = random.Random(5)
    cases = [(round(rnd.choice([rnd.uniform(0.01, 5), rnd.uniform(5, 90000)]), rnd.choice([2, 4, 9])), t, s) for t in (0.01, 0.05, 0.1, 0.5, 1, 5) for s in ("BUY", "SELL") for _ in range(150)]
    cases += [(round(n * t, 4), t, s) for n in (1, 3, 7, 1999, 23457) for t in (0.01, 0.05, 0.1, 1) for s in ("BUY", "SELL")]
    assert js("fmt.js", "d.map((c) => m.toTick(...c))", cases) == [_to_tick(*c) for c in cases]


def test_the_page_refuses_the_prices_the_server_refuses(w):
    cases = [(p, t) for t in (0.01, 0.05, 0.1, 1, 5) for p in (0, -1, 0.01, 0.05, 0.1, 0.15, 1, 2.5, 5, 99.95, 100.03, 100.05, 24999.95, 71234.35, 100.0500001, 100.051)]
    page = js("fmt.js", "d.map(([p, t]) => m.pxProblem(p, t) === '')", cases)
    assert page == [price_error(replace(w.opt(26000), tick_size=t), "LIMIT", p, 0) is None for p, t in cases]
    assert True in page and False in page


def test_what_an_algo_allows_now(w):
    """Which buttons the page shows, from the algo as sent: the server does the same."""
    a, s = w.opt(26000), w.stock("TCS")
    w.price(a, 100), w.price(s, 3000)
    views = []

    def look(i):
        x = w.engine.get(i)
        resumes = x["mode"] == "enter" and x["state"] == "stopped" and any(l["status"] == "open" for l in x["legs"]) and any(l.get("entry_order") or l.get("adjust_order") for l in x["legs"])
        views.append((w.view(i), w.engine.force_options(x), bool(resumes)))
    i = w.make([w.leg(a)], [w.rule("LTP(TCS)>3100")], [w.rule("LTP(TCS)>3050", then="enter")])
    look(i)
    w.engine.start(i), look(i)
    w.engine.stop(i), look(i)
    w.engine.start(i), w.price(s, 3060), w.step(), look(i)
    w.step(2), look(i)
    w.engine.stop(i), look(i)
    w.engine.start(i), look(i)
    w.price(s, 3110), w.step(), look(i)
    w.step(3), look(i)
    j = w.alert([w.rule("1=2", then="alert")], [w.leg(a)])
    look(j)
    look(w.algo([w.leg(a)], [], entry_trigger={"when": "LTP(TCS)>9999"}))
    got = js("algos/text.js", "d.map((a) => [m.forceOptions(a), m.resumable(a)])", [v for v, _, _ in views])
    assert got == [[f, r] for _, f, r in views]
    assert {v["state"] for v, _, _ in views} >= {"draft", "waiting", "stopped", "running", "done"} and any(r for _, _, r in views)
