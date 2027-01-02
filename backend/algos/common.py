"""What every part of the algo engine uses: its limits, and small checks."""
from __future__ import annotations

import logging
import math
import time

log = logging.getLogger("algos")
ACTIVE = ("waiting", "entering", "running", "exiting")
FILLED = ("COMPLETE",)
FAILED = ("REJECTED", "CANCELLED")
MISSING = "MISSING"  # not in the broker's order book for MISS_READS reads in a row: treated as failed
MISS_READS = 5
LATE_WAIT = 10.0  # seconds an exit waits for a rule's order that could not be cancelled
MAX_EXIT_RETRIES = 3
EXIT_WAIT = 10.0     # seconds an exit order may stay unfilled before it is cancelled and sent again
MAX_RULE_TIMES = 100
CHAIN_WAIT = 10.0   # seconds an LTP leg stays as it is while its strikes' first prices come in
FRESH_SECONDS = 5.0  # an entry goes by a tick this recent, else by a quote asked for then
BUSY = "orders for this algo are going out right now; try again in a moment"
# rule lists: key -> (evaluator owner prefix, label, what "then" can be besides orders / basket, join key)
RULE_SETS = {"entry_rules": ("erule", "Entry rule", "enter", "entry_join"),
             "rules": ("rule", "Exit rule", "exit", "exit_join")}
# what a list's rules wait for before they are checked: key -> (field of the algo, label)
TRIGGERS = {"entry_rules": ("entry_trigger", "Entry trigger"), "rules": ("exit_trigger", "Exit trigger")}
SENDS = ("orders", "basket")
FIRES = SENDS + ("alert",)   # fire up to N times; "alert": an alert's plain notification
ORDER_TYPES = ("MARKET", "LIMIT", "SL", "SL-M")


class AlgoError(Exception):
    pass


class _Abandon(Exception):
    """Stop / Square off came in while this step was sending: it sends nothing more."""


def _now() -> float:
    return time.time()


def _whole(v, what: str) -> int:
    """A whole number as typed: 1.9 is refused, never cut to 1."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise AlgoError(f"{what} must be a whole number")
    if isinstance(v, bool) or not math.isfinite(f) or f != int(f):
        raise AlgoError(f"{what} must be a whole number")
    return int(f)


def _price(v, what: str) -> float:
    try:
        f = float(v or 0)
    except (TypeError, ValueError):
        raise AlgoError(f"{what} must be a number")
    if not math.isfinite(f):
        raise AlgoError(f"{what} must be a number")
    return f


def _num(v) -> str:
    return f"{float(v):.10g}"  # plain :g keeps 6 digits: 26150.25 would become 26150.2


def _ids(ref) -> list[str]:
    """An order reference as its ids: one order, or the slices of one above the freeze quantity (state saved
    before slicing holds a single id)."""
    if not ref:
        return []
    return [str(x) for x in ref] if isinstance(ref, (list, tuple)) else [str(ref)]


def _ids_text(ref) -> str:
    ids = _ids(ref)
    return f"order {ids[0]}" if len(ids) == 1 else f"{len(ids)} orders (freeze quantity slices) {', '.join(ids)}"


def _pick_row(rows: list[dict], product: str) -> dict:
    """Of the position rows of one contract (one per product): the one in this product, else the largest."""
    return (next((p for p in rows if str(p.get("product") or "").upper() == product), None)
            or max(rows, key=lambda p: abs(int(p.get("qty") or 0))))


def _order_type(x: dict, what: str, tick: float = 0) -> tuple[str, float, float]:
    """An order's type, price and trigger, checked (price for LIMIT / SL, trigger for SL / SL-M; on the
    instrument's tick when tick is given, as the order path refuses one off it)."""
    otype = str(x.get("order_type") or "MARKET").upper()
    if otype not in ORDER_TYPES:
        raise AlgoError(f"{what}: order type must be MARKET, LIMIT, SL or SL-M")
    price, trig = _price(x.get("price"), f"{what}: price"), _price(x.get("trigger_price"), f"{what}: trigger price")
    if otype in ("LIMIT", "SL") and price <= 0:
        raise AlgoError(f"{what}: enter the price for a {otype} order")
    if otype in ("SL", "SL-M") and trig <= 0:
        raise AlgoError(f"{what}: enter the trigger price for a {otype} order")
    for name, v, used in (("price", price, otype in ("LIMIT", "SL")), ("trigger price", trig, otype in ("SL", "SL-M"))):
        if tick and used and abs(v - round(v / tick) * tick) > 1e-6:
            raise AlgoError(f"{what}: {name} must be a multiple of {tick:g}")
    return otype, price if otype in ("LIMIT", "SL") else 0.0, trig if otype in ("SL", "SL-M") else 0.0


def _type_text(x: dict) -> str:
    t = x.get("order_type") or "MARKET"
    if t == "LIMIT" and not x["price"]:  # an ATM leg's, before its order goes out
        return " LIMIT @ LTP"
    return ("" if t == "MARKET" else f" LIMIT @ {x['price']:.2f}" if t == "LIMIT"
            else f" SL @ {x['price']:.2f} trg {x['trigger_price']:.2f}" if t == "SL" else f" SL-M trg {x['trigger_price']:.2f}")
