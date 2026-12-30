"""The server the browser tests use: mock prices that stand still until a test moves them, paper orders, its own state.
NIFTY's last expiry has a lot of 75, the others 65 (as when the exchange changes it).
  GET /test/price?name=NIFTY&p=26000   this underlying is at p now (its futures and options follow)
  GET /test/broker?symbol=&side=&how=  how the next orders on it go: refuse | rest | "" (as usual)
  GET /test/hold?...                   a position in a contract, listed or not: a fill's fields
  GET /test/whose                      its DATA_DIR
  GET /test/reset                      no algos, baskets, strategies, orders or positions, the first watchlists and prices"""
import datetime as dt
import functools
import os
import socket
import sys
from pathlib import Path

import dotenv
import time_machine

NOW = dt.datetime(2026, 12, 28, 11, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))  # a Monday, in the session
time_machine.travel(NOW, tick=True).start()

dotenv.load_dotenv = lambda *a, **k: False  # .env is never read
os.environ.update(DATA_PROVIDER="mock", BROKER="paper", ALLOW_LIVE_ORDERS="false", PAPER_PORT="0", ACCOUNT="", HEDGE_WAIT="4", NTFY_SERVER="", PHONE_HOST="127.0.0.1")
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    os.environ["PHONE_PORT"] = str(_s.getsockname()[1])
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from backend import baskets, config, main, phone, strategies, watchlists  # noqa: E402
from backend.providers import ProviderError, mock  # noqa: E402

assert main.broker is main.paper and not config.ALLOW_LIVE_ORDERS and "data-test" in config.DATA_DIR.parts
feed, RULES = main.data, {}
_place = main.paper.place_order
feed._rng.gauss = lambda *a: 0.0  # no random moves
mock.years_to_expiry = functools.cache(mock.years_to_expiry)  # nor time decay: a limit at the price just read would not fill


def push():
    """Every price known so far, again, all at once (a chain read now must not mix old and new ones)."""
    main.hub.push_many([feed._tick(t) for t in list(main.hub.latest)])


def price(name: str, p: float):
    feed._state[feed._name_token[name]]["price"] = float(p)
    push()
    return {"ok": True}


def broker(symbol: str = "", side: str = "", how: str = ""):  # noqa: A002
    RULES.clear() if not symbol else RULES.update({(symbol, side): how})
    return {"ok": True}


def hold(symbol: str, name: str, kind: str, expiry: str, qty: int, price: float, lot: int, strike: float | None = None):
    main.paper._fills.append({"token": 1, "symbol": symbol, "exchange": "MCX" if name == "CRUDEOIL" else "NFO", "product": "NRML", "qty": qty, "price": price,
                              "multiplier": 1, "ts": 0, "name": name, "kind": kind, "strike": strike, "expiry": expiry, "lot_size": lot})
    return {"ok": True}


def reset():
    e = main.desks["main"].algos
    with e.lock:
        for a in e.algos:
            e._halt(a)
            a["state"] = "stopped"
        e.algos.clear()
        e._save()
    for b in baskets.all_baskets():
        baskets.delete(b["id"])
    for s in (strategies, watchlists):
        s.FILE.unlink(missing_ok=True)
    RULES.clear()
    phone.turn(False)
    main.paper.reset()
    for t, p in START.items():
        feed._state[t]["price"] = p
    push()
    return {"ok": True}


def place(inst, side, qty, order_type, price, trigger_price, product, tag=None):
    do = RULES.get((inst.symbol, side))
    if do == "refuse":
        raise ProviderError("margin shortfall")
    if do == "rest":
        order_type, price = "LIMIT", 0.05 if side == "BUY" else 9_999_999.0
    return _place(inst, side, qty, order_type, price, trigger_price, product, tag=tag)


main.paper.place_order = place
phone.GRACE = 2
_load = feed.load_instruments


def load():
    items = _load()
    last = max(i.expiry for i in items if i.name == "NIFTY" and i.kind == "CE")
    for i in items:
        if i.name == "NIFTY" and i.kind != "IDX" and i.expiry == last:
            i.lot_size = 75
    START.update({t: s["price"] for t, s in feed._state.items()})
    return items


START: dict = {}
feed.load_instruments = load


def whose():
    """Which run's server this is: another's can have taken the port."""
    return {"dir": os.environ["DATA_DIR"]}


for path, fn in (("/test/whose", whose), ("/test/price", price), ("/test/broker", broker), ("/test/hold", hold), ("/test/reset", reset)):
    main.app.add_api_route(path, fn)
    main.app.router.routes.insert(0, main.app.router.routes.pop())  # before the page's catch-all
uvicorn.run(main.app, host="127.0.0.1", port=config.PORT, log_level="warning")
