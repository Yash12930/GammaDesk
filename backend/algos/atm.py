"""ATM and LTP legs: from what was picked to the contract it means right now."""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Callable, Optional

from ..greeks import IST, expiry_close
from .common import _num, _price, _whole, AlgoError

MAX_STEPS = 200     # an ATM leg's strikes away from ATM
PRICE_OPS = {">": lambda p, x: p > x, ">=": lambda p, x: p >= x, "<": lambda p, x: p < x, "<=": lambda p, x: p <= x}
FAR = 0.1           # an LTP this much below the bid or above the ask is an old trade


def _to_tick(price: float, tick: float, side: str) -> float:
    """A price put on the tick, never worse than it: a BUY down, a SELL up."""
    n = math.ceil(price / tick - 1e-9) if side == "SELL" else math.floor(price / tick + 1e-9)
    return round(n * tick, 4)


def live_expiries(store, name: str) -> list[date]:
    """The option expiries still trading (today's until its close)."""
    now = datetime.now(IST)
    exch = store._deriv_exchange.get(name, "NFO")
    return [e for e in store.expiries(name)
            if e > now.date() or (e == now.date() and now.time() < expiry_close(e, exch))]


def clean_atm(store, x: dict) -> dict:
    """An ATM leg's definition, checked: name, kind (CE / PE), steps (strikes above ATM; negative: below), expiry
    (YYYY-MM-DD, or "" for the nearest one at that time). An LTP leg's: op and price too, no steps."""
    name, kind = str(x.get("name") or "").strip().upper(), str(x.get("kind") or "").upper()
    if not store.expiries(name):
        raise AlgoError(f"no options listed for {name or '?'}")
    if kind not in ("CE", "PE"):
        raise AlgoError("an ATM / LTP leg must be CE or PE")
    steps = _whole(x.get("steps") or 0, f"{name} ATM: steps")
    if abs(steps) > MAX_STEPS:
        raise AlgoError(f"{name} ATM: at most {MAX_STEPS} steps")
    expiry = str(x.get("expiry") or "")
    if expiry:
        try:
            expiry = date.fromisoformat(expiry).isoformat()
        except ValueError:
            raise AlgoError(f"{name}: expiry must be YYYY-MM-DD")
    out = {"name": name, "kind": kind, "steps": steps, "expiry": expiry}
    if x.get("op"):
        if x["op"] not in PRICE_OPS:
            raise AlgoError(f"{name} {kind} LTP: pick >, >=, < or <=")
        price = _price(x.get("price"), f"{name} {kind} LTP: price")
        if price <= 0:
            raise AlgoError(f"{name} {kind} LTP: enter the price")
        out.update(steps=0, op=x["op"], price=price)
    return out


def atm_text(x: dict) -> str:
    if x.get("op"):
        return f"{x['name']} {x['kind']} LTP {x['op']} {_num(x['price'])}"
    return f"{x['name']} ATM{x['steps']:+d} {x['kind']}" if x["steps"] else f"{x['name']} ATM {x['kind']}"


def atm_chain(store, x: dict):
    """An ATM leg's strikes now, {strike: instrument}, and what gives its ATM: the index / stock, or for a commodity
    the future its options are on."""
    exps = live_expiries(store, x["name"])
    exp = date.fromisoformat(x["expiry"]) if x["expiry"] else (exps[0] if exps else None)
    if exp not in exps:
        raise AlgoError(f"{atm_text(x)}: " + (f"its expiry {exp} is over or not listed" if exp else "no expiry listed"))
    chain = {k: v[x["kind"]] for k, v in store.chain(x["name"], exp).items() if x["kind"] in v}
    und = store.option_underlying(next(iter(chain.values())))[0] if chain else None
    if not und:
        raise AlgoError(f"{atm_text(x)}: nothing gives the price of {x['name']}")
    return chain, und


def atm_pick(x: dict, chain: dict, spot: Optional[float]):
    """(the contract, the ATM strike) with the underlying at spot."""
    if not spot:
        raise AlgoError(f"{atm_text(x)}: no price for {x['name']}")
    strikes = sorted(chain)
    k = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
    if not 0 <= k + x["steps"] < len(strikes):
        raise AlgoError(f"{atm_text(x)}: that strike isn't listed")
    return chain[strikes[k + x["steps"]]], strikes[k]


def price_pick(x: dict, chain: dict, ltp: dict[int, float], tick: Callable[[int], dict], strict: bool = False):
    """(the contract, its strike) of an LTP leg: of the options whose LTP meets its condition, the closest to its price
    (a tie: the strike nearest the money). ltp: token -> LTP; tick: the rest of its quote. Options not traded today are
    passed over; not strict (the page, before the open): only if others have traded."""
    rows = []
    for k, i in chain.items():
        p, t = round(ltp.get(i.token) or 0, 4), tick(i.token)
        if not p or (t.get("bid") and p < t["bid"] * (1 - FAR) - 0.05) or (t.get("ask") and p > t["ask"] * (1 + FAR) + 0.05):
            continue
        rows.append((p, k, i, bool(t.get("volume"))))
    if strict or any(r[3] for r in rows):
        rows = [r for r in rows if r[3]]
    if not rows:
        raise AlgoError(f"{atm_text(x)}: no {x['name']} {x['kind']} of that expiry has {'traded today' if strict else 'a price yet'}")
    ok = PRICE_OPS[x["op"]]
    rows = [r for r in rows if ok(r[0], x["price"])]
    if not rows:
        raise AlgoError(f"{atm_text(x)}: no option is at that price")
    _, k, inst, _ = min(rows, key=lambda r: (round(abs(r[0] - x["price"]), 4), r[1] if x["kind"] == "CE" else -r[1]))
    return inst, k
