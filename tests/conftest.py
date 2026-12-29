"""What every test runs on: mock prices that only move when a test moves them, the paper broker, a clock that only
moves when something sleeps or a test moves it, and state files of its own.

Safe beside a running server: .env is never read, state goes to data-test/, live orders are off, and a connection to
anything but this computer raises.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import random
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import dotenv
import pytest
import time_machine

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA = ROOT / "data-test" / f"pytest-{os.getenv('PYTEST_XDIST_WORKER', 'main')}"

# ------------------------------------------------------------------ before the app is imported
dotenv.load_dotenv = lambda *a, **k: False
for _name in re.findall(r'(?:_env|_flag|getenv)\(\s*"([A-Z0-9_]+)"', (ROOT / "backend" / "config.py").read_text(encoding="utf-8")):
    os.environ.pop(_name, None)
SAFE = {"DATA_DIR": str(DATA.relative_to(ROOT)), "PORT": "8765", "PAPER_PORT": "0", "DATA_PROVIDER": "mock", "BROKER": "paper",
        "ALLOW_LIVE_ORDERS": "false", "PHONE_HOST": "127.0.0.1"}
CLEAN_ENV = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "TEMP", "TMP", "USERPROFILE", "HOME", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA", "SYSTEMDRIVE", "PROGRAMDATA", "ALLUSERSPROFILE")}  # for servers in processes of their own
os.environ.update(SAFE)
shutil.rmtree(DATA, ignore_errors=True)

_connect = socket.socket.connect


def _local_only(self, address):
    if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
        raise OSError(f"tests don't use the network (tried {address[0]})")
    return _connect(self, address)


socket.socket.connect = _local_only

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime(2026, 12, 28, 11, 0, tzinfo=IST)  # a Monday, in the session; NIFTY's weekly expiry is the next day
_sleep = time.sleep


class Clock:
    """The time everywhere in the process. A sleep moves it on at once."""

    def __init__(self, at: dt.datetime = NOW) -> None:
        self._travel, self._lock = time_machine.travel(at, tick=False), threading.Lock()

    def __enter__(self):
        self._at = self._travel.start()
        time.sleep = self.sleep
        return self

    def __exit__(self, *_):
        time.sleep = _sleep
        self._travel.stop()

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self._at.shift(max(0.0, seconds))
        _sleep(0.0005)

    def go(self, seconds: float) -> None:
        with self._lock:
            self._at.shift(seconds)

    def to(self, at: dt.datetime) -> None:
        with self._lock:
            self._at.move_to(at)


with Clock():
    import backend.main as main
    from backend import algos, baskets, config
    from backend.providers import ProviderError

    assert config.DATA_DIR == DATA and config.BROKER == "paper" and not config.ALLOW_LIVE_ORDERS
    logging.getLogger().setLevel(logging.CRITICAL)
    feed = main.data
    feed._rng = random.Random(7)
    feed.start_feed = lambda: None  # prices stand still
    feed.start()
    assert feed.ready, feed.message
_STATE0 = {t: dict(s) for t, s in feed._state.items()}
_TICK = feed._tick
_PLACE = main.paper.place_order


def real_wait(until, seconds: float = 30.0) -> bool:
    """Wait (in real time) for another thread."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if until():
            return True
        _sleep(0.001)
    return False


class World:
    """The app with its prices, broker and algo engine under a test's control."""

    def __init__(self, clock: Clock) -> None:
        self.clock, self.main, self.feed, self.hub = clock, main, feed, main.hub
        self.store, self.broker, self.desk = feed.instruments, main.paper, main.desks["main"]
        self.engine, self.ev = self.desk.algos, self.desk.evaluator
        self.over: dict[int, dict] = {}
        self.script: dict[tuple, list] = {}   # (token, side) -> what the broker does with each order, the last one repeating
        self.sent: list[tuple] = []           # (side, symbol, qty, order type, price, product)
        self.reset()

    def reset(self) -> None:
        e = self.engine
        for a in e.algos:
            e._halt(a)
            a["state"] = "stopped"
        assert real_wait(lambda: not e._steps), "a step of the last test is still running"
        assert real_wait(lambda: not self.ev._fetching), "a candle read of the last test is still running"
        while DATA.exists():  # a file still open somewhere (a virus scanner's look) keeps it a moment
            shutil.rmtree(DATA, ignore_errors=True)
            _sleep(0.01 if DATA.exists() else 0)
        DATA.mkdir(parents=True)
        e.algos.clear(), e._orders.clear(), e._misses.clear(), e._gone.clear(), e._chain_at.clear()
        e._orders_at = e._dirty_at = 0.0
        e.closing = e._no_save = False
        ev = self.ev
        ev.state.clear(), ev.algo_vars.clear(), ev._candles.clear(), ev._missing.clear()
        ev._positions, ev._positions_at, ev._last_rest = [], 0.0, 0.0
        h = self.hub
        h.latest.clear(), h.more.clear(), h._pending.clear(), h._events.clear()
        f = self.feed
        for t, s in _STATE0.items():
            f._state[t] = dict(s)
        f._subscribed.clear()
        f.feed_down_since, f.max_subscriptions, f.ready, f._tick = None, None, True, self._tick
        self.broker.place_order = self._place
        self.broker.reset()
        h._events.clear()

    # ---------------------------------------------------------------- prices
    def _tick(self, token: int) -> dict:
        q, o = _TICK(token), self.over.get(token)
        if o:
            q.update(o)
            if "ltp" in o:
                q["change"] = o["ltp"] - q["close"]
                q["change_pct"] = q["change"] / q["close"] * 100
                if "bid" not in o:
                    q.update(bid=round(o["ltp"] - 0.05, 2), ask=round(o["ltp"] + 0.05, 2))
        return q

    def price(self, inst, ltp: float, **more) -> None:
        """This instrument trades at ltp (a tick arrives, and resting orders see it)."""
        if inst.token in self.feed._state:
            self.feed._state[inst.token]["price"] = float(ltp)
        self.over[inst.token] = {"ltp": float(ltp), "volume": 1000, **more}
        self.hub.push(self._tick(inst.token))
        self.flush()

    def flush(self) -> None:
        """What the hub does every 250 ms."""
        with self.hub._lock:
            pending, self.hub._pending = self.hub._pending, {}
        for cb in self.hub.on_flush:
            cb(pending)

    def ltp(self, inst) -> float:
        return self.hub.ltp(inst.token)

    # ---------------------------------------------------------------- instruments
    def nifty(self):
        return self.store.spot("NIFTY")

    def opt(self, strike: float, kind: str = "CE", expiry: int = 0, name: str = "NIFTY"):
        return self.store.chain(name, self.store.expiries(name)[expiry])[float(strike)][kind]

    def fut(self, name: str = "NIFTY", n: int = 0):
        return self.store.futures(name)[n]

    def stock(self, name: str = "RELIANCE"):
        return self.store.resolve(f"NSE:{name}")

    # ---------------------------------------------------------------- broker
    def _place(self, inst, side, qty, order_type, price, trigger_price, product, tag=None):
        """How the paper broker takes the next order on an instrument, as scripted: refuse | lost (a timeout, not placed) |
        lost-placed (a timeout, but placed) | rest (stays open) | reject (taken, then rejected) | cancel (taken, then
        cancelled) | part:<n> (n fill, the rest stays open) | None (as usual)."""
        q = self.script.get((inst.token, side))
        do = (q.pop(0) if len(q) > 1 else q[0]) if q else None
        self.sent.append((side, inst.symbol, qty, order_type, price, product))
        if do == "refuse":
            raise ProviderError("margin shortfall")
        if do == "lost":
            raise TimeoutError("read timed out")
        if do in (None, "lost-placed"):
            oid = _PLACE(inst, side, qty, order_type, price, trigger_price, product, tag=tag)
            if do:
                raise TimeoutError("read timed out")
            return oid
        oid = _PLACE(inst, side, qty, "LIMIT", 0.05 if side == "BUY" else 9_999_999.0, 0, product, tag=tag)
        o = self.row(oid)
        if do == "reject":
            o.update(status="REJECTED", message="RMS: margin exceeds")
        elif do == "cancel":
            o.update(status="CANCELLED", message="cancelled by the exchange")
        elif do.startswith("part:"):
            self.fill(oid, int(do[5:]))
        else:
            assert do == "rest", do
        return oid

    def on(self, inst, side: str, *what) -> None:
        self.script[(inst.token, side)] = list(what)

    def row(self, oid: str) -> dict:
        return next(o for o in self.broker._orders if o["id"] == oid)

    def fill(self, oid: str, qty: int | None = None, price: float | None = None) -> None:
        """An open order fills, or qty units of it."""
        o = self.row(oid)
        left = o["qty"] - o["filled_qty"]
        q = left if qty is None else qty
        px = price or self.hub.ltp(o["token"])
        o["avg_price"] = (o["avg_price"] * o["filled_qty"] + px * q) / (o["filled_qty"] + q)
        o["filled_qty"] += q
        if q == left:
            o["status"] = "COMPLETE"
        self.broker._fills.append({"token": o["token"], "symbol": o["symbol"], "exchange": o["exchange"], "product": o["product"],
                                   "qty": q if o["side"] == "BUY" else -q, "price": px, "multiplier": o["multiplier"], "ts": time.time()})

    def hold(self, inst, qty: int, product: str = "NRML", price: float | None = None) -> None:
        """A position held already."""
        self.quote(inst)
        self.broker._fills.append({"token": inst.token, "symbol": inst.symbol, "exchange": inst.exchange, "product": product, "qty": qty,
                                   "price": price or self.ltp(inst), "multiplier": inst.multiplier, "ts": time.time()})

    def quote(self, *insts) -> None:
        self.feed.subscribe([i.token for i in insts])
        self.hub.push_many([self._tick(i.token) for i in insts])

    def held(self) -> dict:
        """{symbol: net quantity}, flat ones left out."""
        out: dict[str, int] = {}
        for p in self.broker.positions():
            out[p["symbol"]] = out.get(p["symbol"], 0) + p["qty"]
        return {s: q for s, q in out.items() if q}

    def open_orders(self) -> list[dict]:
        return [o for o in self.broker.orders() if o["status"] in ("OPEN", "TRIGGER PENDING")]

    def sides(self) -> list[tuple]:
        return [(s[0], s[1]) for s in self.sent]

    # ---------------------------------------------------------------- algos
    @staticmethod
    def leg(inst, side: str = "BUY", order_type: str = "MARKET", price: float = 0, lots: int = 1, **k) -> dict:
        return {"token": inst.token, "side": side, "lots": lots, "order_type": order_type, "price": price, **k}

    @staticmethod
    def atm(kind: str = "CE", steps: int = 0, side: str = "BUY", order_type: str = "LIMIT", expiry: str = "", name: str = "NIFTY", lots: int = 1) -> dict:
        return {"side": side, "lots": lots, "order_type": order_type, "atm": {"name": name, "kind": kind, "steps": steps, "expiry": expiry}}

    @classmethod
    def by_ltp(cls, op: str, price: float, kind: str = "CE", side: str = "BUY", **k) -> dict:
        leg = cls.atm(kind, side=side, **k)
        leg["atm"].update(op=op, price=price)
        return leg

    @staticmethod
    def rule(when: str, then: str = "exit", **k) -> dict:
        return {"when": when, "then": then, **k}

    @staticmethod
    def order(inst, side: str, qty: int | None = None, **k) -> dict:
        return {"token": inst.token, "side": side, "qty": inst.lot_size if qty is None else qty, "order_type": "MARKET", **k}

    NEVER = {"when": "1=2", "then": "exit"}

    def make(self, legs=(), exits=(), entries=(), **k) -> str:
        return self.engine.create({"name": "t", "mode": "enter", "legs": list(legs), "rules": list(exits),
                                   "entry_rules": list(entries), **k})["id"]

    def algo(self, legs=(), exits=(), entries=(), **k) -> str:
        i = self.make(legs, exits, entries, **k)
        self.engine.start(i)
        return i

    def alert(self, rules, legs=(), start: bool = True, **k) -> str:
        i = self.engine.create({"name": "w", "mode": "watch", "legs": list(legs), "rules": list(rules), **k})["id"]
        if start:
            self.engine.start(i)
        return i

    def step(self, n: int = 1, seconds: float = 2.0) -> None:
        """n turns of the engine's loop, each waiting for what it sent."""
        for _ in range(n):
            self.clock.go(seconds)
            self.hub.push_many([self._tick(t) for t in list(self.feed._subscribed) if self.store.get(t)])
            self.flush()
            self.engine.step()
            self.settle()

    def settle(self, seconds: float = 20.0) -> None:
        assert real_wait(lambda: not self.engine._steps, seconds), "the engine's step did not end"

    def view(self, i: str) -> dict:
        """As the page gets it, less its number (every view has a new one)."""
        return {k: v for k, v in self.engine.view(self.engine.get(i)).items() if k != "seq"}

    def state(self, i: str) -> str:
        return self.engine.get(i)["state"]

    def legs(self, i: str) -> list[str]:
        return [l["status"] for l in self.engine.get(i)["legs"]]

    def log(self, i: str) -> str:
        """The algo's log, oldest first."""
        return "\n".join(x["msg"] for x in reversed(self.engine.get(i)["log"]))

    def restart(self) -> algos.AlgoEngine:
        """The engine as a new process would load it from disk; the world goes on with it."""
        e = self.engine
        e._save()
        new = algos.AlgoEngine(e._get_data, e._get_broker, e._place, e._batch, e.hub, e.ev, e.interval, state_file=e.state_file)
        self.engine = new
        return new


@pytest.fixture(autouse=True)
def clock():
    with Clock() as c:
        yield c


@pytest.fixture
def w(clock):
    world = World(clock)
    yield world
    world.engine = world.desk.algos
    feed._tick = _TICK
    main.paper.place_order = _PLACE


@pytest.fixture
def tune(monkeypatch):
    """Set one of the algo engine's constants, wherever in backend.algos it is used."""
    def set_(name: str, value) -> None:
        mods = [x for n, x in list(sys.modules.items()) if (n == "backend.algos" or n.startswith("backend.algos.")) and name in vars(x)]
        assert mods, f"no constant {name}"
        for x in mods:
            monkeypatch.setattr(x, name, value)
    return set_


@pytest.fixture
def during(monkeypatch, clock):
    """during(when, do): do() the first time when() is true while a batch waits, as if from the page."""
    from backend import batch

    def set_(when, do) -> list:
        done: list = []

        def nap(s: float) -> None:
            clock.sleep(s)
            if not done and when():
                done.append(1)
                done.append(do())
        monkeypatch.setattr(batch, "_nap", nap)
        return done
    return set_


@pytest.fixture
def client(w):
    from starlette.testclient import TestClient
    return TestClient(main.app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False)  # no "with": the loops don't start


def refused(fn, *a, **k) -> str:
    """The reason an algo call is refused with."""
    with pytest.raises(algos.AlgoError) as e:
        fn(*a, **k)
    return str(e.value)


@pytest.fixture(scope="session", autouse=True)
def _clean_up():
    yield
    shutil.rmtree(DATA, ignore_errors=True)


class FakeKite:
    """What KiteConnect answers. fail[name]: an exception that call raises; calls: (name, kwargs) of each."""
    VARIETY_REGULAR, VALIDITY_DAY = "regular", "DAY"

    def __init__(self) -> None:
        self.calls, self.fail, self.book, self.pos, self.q, self.token = [], {}, [], [], {}, None
        self.placed_anyway = False  # a failing place_order did reach the exchange

    def _call(self, name: str, **k):
        self.calls.append((name, k))
        e = self.fail.get(name)
        if isinstance(e, list):
            e = e.pop(0) if e else None
        if e:
            raise e

    def set_access_token(self, t): self.token = t
    def set_session_expiry_hook(self, f): self.hook = f
    def login_url(self): return "https://kite.example/connect/login?api_key=k&v=3"

    def profile(self):
        self._call("profile", token=self.token)
        return {}

    def generate_session(self, request_token, api_secret):
        self._call("generate_session", request_token=request_token)
        return {"access_token": "new"}

    def place_order(self, **k):
        failing = bool(self.fail.get("place_order"))
        if self.placed_anyway or not failing:
            self.book.append({"order_id": f"K{len(self.book) + 1}", "order_timestamp": None, "tradingsymbol": k["tradingsymbol"], "exchange": k["exchange"], "instrument_token": 0,
                              "transaction_type": k["transaction_type"], "quantity": k["quantity"], "order_type": k["order_type"], "product": k["product"],
                              "status": "OPEN", "tag": k.get("tag"), "variety": "regular"})
        self._call("place_order", **k)
        return self.book[-1]["order_id"]

    def orders(self):
        self._call("orders")
        return self.book

    def cancel_order(self, variety, order_id): self._call("cancel_order", variety=variety, order_id=order_id)

    def positions(self):
        self._call("positions")
        return {"net": self.pos}

    def quote(self, names):
        self._call("quote", names=names)
        return {n: self.q[n] for n in names if n in self.q}

    def sent(self) -> list[dict]:
        return [k for n, k in self.calls if n == "place_order"]


@pytest.fixture
def kite(w, monkeypatch):
    """The Kite provider on a fake Kite, with the mock's instruments."""
    from backend.providers.kite import KiteProvider
    monkeypatch.setattr(config, "KITE_API_KEY", "k")
    monkeypatch.setattr(config, "KITE_API_SECRET", "s")
    p = KiteProvider(main.hub)
    p.kite, p.access_token, p.instruments, p.ready, p.message = FakeKite(), "tok", feed.instruments, True, "live"
    return p


@pytest.fixture
def live(w, kite, monkeypatch):
    """A server whose main desk is Kite (real orders switched on), with a paper desk on port 8766."""
    monkeypatch.setattr(config, "PAPER_PORT", 8766)
    monkeypatch.setattr(config, "ALLOW_LIVE_ORDERS", True)
    monkeypatch.setattr(main, "desks", {"main": main.Desk("main", kite, DATA / "algos_live.json"), "paper": w.desk})
    monkeypatch.setattr(main, "providers", {"mock": feed, "kite": kite})
    return kite


@pytest.fixture
def paper_client(live):
    from starlette.testclient import TestClient
    return TestClient(main.app, base_url="http://127.0.0.1:8766", raise_server_exceptions=False)
