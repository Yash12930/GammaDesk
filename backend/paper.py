"""Paper broker: simulated order book and positions, filled against the live feed.

Once a contract's expiry day is over, its open orders are cancelled and its position is closed at what the exchange
settled it at (settle.py), by a fill marked "settled": kept with the others, so it is done once. Until that price is known
the position stays open without a price or a P&L. Its token is given as 0: the exchange gives old ones to new contracts."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import date, datetime
from typing import Callable, Optional

from .config import DATA_DIR
from .files import read_json, write_json
from .greeks import IST
from .hub import TickHub
from .models import Instrument, max_order_qty
from .providers.base import ProviderError
from .settle import from_symbol

log = logging.getLogger("paper")

STATE_FILE = DATA_DIR / "paper_state.json"
DETAILS = ("name", "kind", "strike", "expiry", "lot_size")  # what a contract is, kept with its orders and fills
LIVE = ("OPEN", "TRIGGER PENDING")
SETTLE_EVERY = 5.0  # seconds between looks for what has expired


def details(inst: Instrument) -> dict:
    return {"name": inst.name, "kind": inst.kind, "strike": inst.strike,
            "expiry": inst.expiry.isoformat() if inst.expiry else None, "lot_size": inst.lot_size}


def _day(iso: str) -> str:
    return f"{date.fromisoformat(iso):%d %b %Y}"


def _today() -> str:
    return datetime.now(IST).date().isoformat()


class PaperBroker:
    name = "paper"
    can_trade = True

    def __init__(self, hub: TickHub, get_data: Callable = lambda: None, settled_at: Callable = lambda name, leg, expiry: None) -> None:
        """settled_at: Settlements.leg."""
        self.hub, self._get_data, self._settled_at = hub, get_data, settled_at
        self._lock = threading.RLock()
        self._settling = threading.Lock()
        self._worth: dict[tuple, float] = {}   # (exchange, symbol) -> what an expired contract was settled at
        self._asked: dict[tuple, dict] = {}    # the ones an algo wants to know that of
        self._orders: list[dict] = []
        self._fills: list[dict] = []
        self._load()
        hub.on_flush.append(self._on_ticks)

    def status(self) -> dict:
        return {"name": "paper", "authenticated": True, "ready": True, "message": "simulated fills", "login_url": None}

    def is_authenticated(self) -> bool:
        return True

    # -- persistence ------------------------------------------------------
    def _load(self) -> None:
        d = read_json(STATE_FILE, dict) or {}
        self._orders, self._fills = d.get("orders", []), d.get("fills", [])
        self._worth = {(f["exchange"], f["symbol"]): f["price"] for f in self._fills if f.get("settled")}

    def _save(self) -> None:
        write_json(STATE_FILE, {"orders": self._orders, "fills": self._fills})

    def reset(self) -> None:
        with self._lock:
            self._orders, self._fills = [], []
            self._asked.clear(), self._worth.clear()
            self._save()
        self.hub.event({"type": "orders"})

    # -- expiry -----------------------------------------------------------
    def _listed(self, x: dict) -> Optional[Instrument]:
        data = self._get_data()
        return data.instruments.by_symbol.get((x["exchange"], x["symbol"].upper())) if data and data.ready else None

    def _over(self, x: dict) -> bool:
        """Whether a contract's expiry day is over. x: an order, a fill, a position or an algo's leg; one saved before
        the details were goes by whether it is still listed."""
        if x["exchange"] not in ("NFO", "BFO", "MCX"):
            return False
        if x.get("expiry"):
            return x["expiry"] < _today()
        data = self._get_data()
        return bool(data and data.ready) and not self._listed(x)

    def _fill_in(self) -> bool:
        """The details of what was saved before they were, for as long as it is listed. Whether there was any."""
        n = 0
        for x in self._orders + self._fills:
            inst = None if x.get("kind") else self._listed(x)
            if inst:
                x.update(details(inst))
                n += 1
        return n > 0

    def _price_of(self, x: dict, since: float = 0) -> Optional[float]:
        """What an expired contract was settled at, or None. Slow: the exchange's file may have to be downloaded.
        since: when it was first traded."""
        guess = None
        if not x.get("expiry"):
            data = self._get_data()
            if not data or not data.daily_files:  # nothing to check it against
                return None
            guess = from_symbol(x["symbol"].upper(), {n: e for n, e in data.instruments._deriv_exchange.items() if e == x["exchange"]})
            if not guess or guess["expiry"] < datetime.fromtimestamp(since, IST).date().isoformat():
                return None
            guess["lot_size"] = x.get("lot_size")
        c = guess or x
        got = self._settled_at(c["name"], {k: c[k] for k in ("kind", "strike", "lot_size")}, date.fromisoformat(c["expiry"]))
        if not got or (guess and x.get("qty") and x["qty"] % got["lot_size"]):  # lots of another size: changed by a bonus
            return None
        return got["price"]

    def expired(self, leg: dict, ask: bool = False) -> Optional[dict]:
        """None while the contract of an algo's leg still trades, else {"price": what it was settled at}, None until that
        is known. ask: look it up, in the background."""
        if leg.get("exchange") not in ("NFO", "BFO", "MCX") or not leg.get("symbol"):
            return None
        if not leg.get("expiry"):  # a leg saved before they were kept there
            with self._lock:
                leg = next(({**leg, **{k: f[k] for k in DETAILS}} for f in self._fills if f["symbol"] == leg["symbol"]
                            and f["exchange"] == leg["exchange"] and f.get("expiry")), leg)
        if not self._over(leg):
            return None
        k = (leg["exchange"], leg["symbol"])
        with self._lock:
            px = self._worth.get(k)
            if px is None and ask:
                self._asked[k] = {x: leg.get(x) for x in ("exchange", "symbol", *DETAILS)}
        return {"price": px}

    def settle(self) -> None:
        """Cancel the open orders on expired contracts, and close the positions in them whose settlement price is known."""
        with self._settling:
            with self._lock:
                changed = self._fill_in()
                gone = [o for o in self._orders if o["status"] in LIVE and self._over(o)]
                for o in gone:
                    o.update(status="CANCELLED", message=f"the contract expired on {_day(o['expiry'])}" if o.get("expiry") else
                             "the contract isn't listed any more")
                if changed or gone:
                    self._save()
                todo = {**self._asked, **{(p["exchange"], p["symbol"]): p for p in self._book() if p["qty"] and self._over(p)}}
            if gone:
                self.hub.event({"type": "orders"})
            got = {}
            for k, x in todo.items():  # not under the lock: orders go on meanwhile
                px = self._worth.get(k)
                got[k] = self._price_of(x, x.get("since", 0)) if px is None else px
            got = {k: px for k, px in got.items() if px is not None}
            if not got:
                return
            with self._lock:
                self._worth.update(got)
                for k in got:
                    self._asked.pop(k, None)
                done = [(p, got[k]) for p in self._book() if p["qty"] and self._over(p) and (k := (p["exchange"], p["symbol"])) in got]
                for p, px in done:
                    self._fills.append({"token": p["token"], "symbol": p["symbol"], "exchange": p["exchange"], "product": p["product"],
                                        "qty": -p["qty"], "price": px, "multiplier": p["multiplier"], "ts": time.time(),
                                        **{x: p[x] for x in DETAILS if p.get("kind")}, "settled": True})
                    log.info("%s %+d %s expired: settled at %.2f", p["symbol"], p["qty"], p["product"], px)
                if done:
                    self._save()
            if done:
                self.hub.event({"type": "orders"})

    def start_loop(self) -> None:
        def loop() -> None:
            while True:
                data = self._get_data()
                if data and data.ready:
                    try:
                        self.settle()
                    except Exception:
                        log.exception("settling what expired")
                time.sleep(SETTLE_EVERY)
        threading.Thread(target=loop, daemon=True, name="paper-settle").start()

    # -- orders -----------------------------------------------------------
    def place_order(self, inst: Instrument, side: str, qty: int, order_type: str,
                    price: float, trigger_price: float, product: str, tag: str | None = None) -> str:
        if inst.expiry and inst.expiry.isoformat() < _today():  # still in a list read before today
            raise ProviderError(f"{inst.symbol} expired on {_day(inst.expiry.isoformat())}")
        cap = max_order_qty(inst)
        if cap and qty > cap:  # as the exchange does: the caller slices bigger orders
            raise ProviderError(f"quantity {qty} is above the freeze limit ({cap} per order) for {inst.symbol}")
        oid = uuid.uuid4().hex[:10].upper()
        order = {
            "id": oid, "time": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "symbol": inst.symbol,
            "exchange": inst.exchange, "token": inst.token, "side": side, "qty": int(qty), "filled_qty": 0,
            "price": float(price or 0), "trigger_price": float(trigger_price or 0), "avg_price": 0.0,
            "order_type": order_type, "product": product, "status": "OPEN", "message": "",
            "triggered": order_type in ("MARKET", "LIMIT"), "multiplier": inst.multiplier, "tag": tag,
            **details(inst),
        }
        with self._lock:
            self._orders.insert(0, order)
            ltp = self.hub.ltp(inst.token)
            if ltp is None and order_type == "MARKET":
                order["status"], order["message"] = "REJECTED", "no live price for this instrument yet"
            elif ltp is not None:
                self._try_fill(order, ltp, initial=True)
            if order["status"] == "OPEN" and order_type != "MARKET":
                order["status"] = "OPEN" if order["triggered"] else "TRIGGER PENDING"
            self._save()
        self.hub.event({"type": "orders"})
        if order["status"] == "REJECTED":
            raise ProviderError(order["message"])
        return oid

    def _try_fill(self, o: dict, ltp: float, initial: bool = False) -> bool:
        buy = o["side"] == "BUY"
        if not o["triggered"]:
            hit = ltp >= o["trigger_price"] if buy else ltp <= o["trigger_price"]
            if not hit:
                return False
            o["triggered"] = True
            o["status"] = "OPEN"
        kind = o["order_type"]
        if kind in ("MARKET", "SL-M"):
            px = ltp
        else:
            if (buy and ltp > o["price"]) or (not buy and ltp < o["price"]):
                return False
            # marketable on arrival -> fill at the market; resting order -> fill at its limit
            px = ltp if initial else o["price"]
        o.update(status="COMPLETE", filled_qty=o["qty"], avg_price=round(px, 2))
        self._fills.append({"token": o["token"], "symbol": o["symbol"], "exchange": o["exchange"],
                            "product": o["product"], "qty": o["qty"] if buy else -o["qty"], "price": px,
                            "multiplier": o.get("multiplier", 1), "ts": time.time(), **{k: o[k] for k in DETAILS if k in o}})
        return True

    def _on_ticks(self, ticks: dict[int, dict]) -> None:
        changed = False
        with self._lock:
            for o in self._orders:
                if o["status"] in LIVE and o["token"] in ticks and not self._over(o):
                    if self._try_fill(o, ticks[o["token"]]["ltp"]):
                        changed = True
            if changed:
                self._save()
        if changed:
            self.hub.event({"type": "orders"})

    def orders(self) -> list[dict]:
        with self._lock:
            return [{**{k: v for k, v in o.items() if k not in ("triggered", "multiplier", *DETAILS)},
                     "token": 0 if self._over(o) else o["token"]} for o in self._orders]

    def open_tokens(self) -> list[int]:
        with self._lock:
            return list({o["token"] for o in self._orders if o["status"] in LIVE and not self._over(o)}
                        | {f["token"] for f in self._fills if not self._over(f)})

    def cancel_order(self, order_id: str) -> None:
        with self._lock:
            for o in self._orders:
                if o["id"] == order_id:
                    if o["status"] not in LIVE:
                        raise ProviderError(f"order is {o['status']}")
                    o["status"] = "CANCELLED"
                    self._save()
                    break
            else:
                raise ProviderError("order not found")
        self.hub.event({"type": "orders"})

    def _book(self) -> list[dict]:
        """The positions the fills add up to, each with its contract's details if they are known."""
        book: dict[tuple, dict] = {}
        with self._lock:
            fills = list(self._fills)
        for f in fills:
            # a token can come back as another contract
            k = (f["token"], f["product"], f["symbol"] if f["exchange"] in ("NFO", "BFO", "MCX") else "")
            p = book.setdefault(k, {"symbol": f["symbol"], "exchange": f["exchange"], "token": f["token"],
                                    "product": f["product"], "qty": 0, "avg_price": 0.0, "realised": 0.0,
                                    "multiplier": f.get("multiplier", 1), "settled": None, "since": f.get("ts", 0)})
            if f.get("kind"):
                p.update({x: f[x] for x in DETAILS})
            if f.get("settled"):
                p["settled"] = f["price"]
            q, fq, px = p["qty"], f["qty"], f["price"]
            if q == 0 or (q > 0) == (fq > 0):
                p["avg_price"] = (p["avg_price"] * abs(q) + px * abs(fq)) / (abs(q) + abs(fq))
                p["qty"] = q + fq
            else:
                closed = min(abs(q), abs(fq))
                p["realised"] += closed * (px - p["avg_price"]) * (1 if q > 0 else -1) * p["multiplier"]
                p["qty"] = q + fq
                if p["qty"] == 0:
                    p["avg_price"] = 0.0
                elif (p["qty"] > 0) != (q > 0):
                    p["avg_price"] = px  # flipped side: the remainder opened at this price
        return list(book.values())

    def positions(self) -> list[dict]:
        """ltp and, of an open one, pnl are None while there is no price. over: the contract's expiry day is over;
        settled: the price it was then closed at."""
        out = []
        for p in self._book():
            over = self._over(p)
            ltp = p["settled"] if over else self.hub.ltp(p["token"]) or None
            pnl = p["realised"]
            if p["qty"]:
                pnl = None if ltp is None else pnl + (ltp - p["avg_price"]) * p["qty"] * p["multiplier"]
            out.append({**{k: p[k] for k in ("symbol", "exchange", "product", "qty", "multiplier", "settled")},
                        "token": 0 if over else p["token"], "expiry": p.get("expiry"), "over": over,
                        "avg_price": round(p["avg_price"], 2), "ltp": ltp,
                        "pnl": None if pnl is None else round(pnl, 2), "realised": round(p["realised"], 2)})
        return out
