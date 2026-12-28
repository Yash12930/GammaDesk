"""Orders on their way: sending, the broker's order book, rule orders followed until they fill."""
from __future__ import annotations

from typing import Callable, Optional

from ..batch import NothingSent
from ..models import order_product
from .common import (
    FAILED, FILLED, FRESH_SECONDS, LATE_WAIT, MISS_READS, MISSING, _Abandon, _ids, _ids_text, _now,
    _type_text, AlgoError, log,
)


class Orders:
    def _order_out(self, x: dict, side: str, qty: int, product: str, at_ltp: bool) -> dict:
        """One order of a batch. at_ltp: its LIMIT is worked out again as it is sent (streamed price; else as it was)."""
        def reprice() -> Optional[float]:
            tick = self.hub.latest.get(x["token"]) or {}
            if _now() - tick.get("ts", 0) > FRESH_SECONDS:
                return None
            try:
                return self._limit_at(x, side, {x["token"]: tick.get("ltp")})
            except AlgoError:
                return None
        return {"token": x["token"], "side": side, "qty": qty, "order_type": x.get("order_type") or "MARKET",
                "price": float(x.get("price") or 0), "trigger_price": float(x.get("trigger_price") or 0),
                "product": product, "reprice": reprice if at_ltp else None}

    @staticmethod
    def _round_trip(got: dict, sign: int, l: dict) -> float:
        """The P&L of what a batch filled and reversed."""
        if not got["reversed"] or not got["avg_price"] or not got["reversed_price"]:
            return 0.0
        return (got["reversed_price"] - got["avg_price"]) * got["reversed"] * sign * l.get("multiplier", 1)

    def _together(self, a: dict, orders: list[dict], what: str, watch: bool, changed: Callable) -> dict:
        """Send these orders as one batch, without holding the engine lock: its result, "refused" if nothing could be
        sent. Stop / Square off end it, and with watch an exit rule that becomes TRUE (then in _exit_why)."""
        self._check(a)
        gen, at = a.get("_gen", 0), [_now()]
        a.update(_busy=True, sending=what, _exit_why=None)
        self._save()
        step = self._steps.get(a["id"])
        if step:  # the loop goes on with the other algos
            a["_detached"] = True
            step.set()

        def go() -> bool:
            if a.get("_gen", 0) != gen or a["_exit_why"]:
                return False
            if watch and _now() - at[0] >= self.interval:
                at[0] = _now()
                with self.lock:
                    if a["state"] == "running":
                        self._mark_pnl(a)
                    a["_exit_why"] = self._exit_hit(a)
            return a.get("_gen", 0) == gen and not a["_exit_why"]

        def say(msg: str, level: str = "info", kind: Optional[str] = None) -> None:
            with self.lock:
                self._log(a, f"{what}: {msg}", level, notify=kind)

        def on_change(rows: list[dict]) -> None:
            with self.lock:
                changed(rows)
                self._save()

        self.lock.release()
        try:
            res = self._batch(orders, go=go, say=say, changed=on_change)
        except Exception as e:
            if not isinstance(e, NothingSent):
                log.exception("batch of %s", a.get("name"))
            res = {"outcome": "refused", "why": getattr(e, "detail", None) or str(e), "rows": []}
        finally:
            self.lock.acquire()
            a.update(_busy=False, sending="")
        if a.get("_gen", 0) != gen:
            a["_stale"] = True
        if res["outcome"] == "refused":
            self._log(a, f"{what}: nothing sent: {res['why']}", "error")
        self._orders_at = 0
        return res

    def _leg_for(self, a: dict, token: int) -> Optional[dict]:
        """The algo's leg on this contract: an open one first."""
        legs = [l for l in a["legs"] if l["token"] == token]
        return next((l for l in legs if l["status"] == "open"), legs[0] if legs else None)

    @staticmethod
    def _prod(a: dict, l: dict) -> str:
        """The product its orders go in, so also the one its position is in (a stock in an NRML algo: CNC)."""
        return order_product(l["exchange"], l.get("product") or a["product"])

    @staticmethod
    def _orders_pending(a: dict) -> bool:
        return any(o["status"] == "sent" for o in a.get("orders") or [])

    def _track_rule_orders(self, a: dict) -> None:
        if not self._orders_pending(a):
            return
        self._refresh_orders()
        for o in a["orders"]:
            if o["status"] != "sent":
                continue
            l = a["legs"][o["leg"]] if o.get("leg") is not None and o["leg"] < len(a["legs"]) else None
            if l is not None and l["status"] == "exiting":
                continue  # counted once that exit is done: what it closes is the leg without this order
            st, b = self._group(a, o["id"], f"{o['side']} {o['qty']} {o['symbol']} ({o['rule']})")
            # the slices of an order above the freeze quantity that filled, when another failed
            part = int(b.get("filled_qty") or 0) if st in FAILED or st == MISSING else 0
            if st in FILLED or part:
                if part:
                    o.update(status=st.lower(), filled=part)
                    self._log(a, f"Order {st} for {o['side']} {o['qty']} {o['symbol']} ({o['rule']}): {b.get('message', '')}; "
                                 f"{part} of {o['qty']} filled", "error")
                else:
                    o["status"] = "filled"
                o["price"] = float(b.get("avg_price") or self._ltp(o.get("token") or 0) or 0)
                q = part or o["qty"]
                if l is not None and l["status"] == "closed" and a["state"] == "exiting":
                    self._reopen(a, l, o["price"], q if o["side"] == "BUY" else -q)
                elif l is not None and l["status"] == "open" and l["entry_price"] is not None:
                    self._apply_delta(a, l, o["price"], q if o["side"] == "BUY" else -q)
                elif not part:
                    self._log(a, f"Filled: {o['side']} {o['qty']} {o['symbol']} @ {o['price']:.2f} ({o['rule']})", notify="fill")
            elif st in FAILED or st == MISSING:
                o["status"] = st.lower()
                self._log(a, f"Order {st} for {o['side']} {o['qty']} {o['symbol']} ({o['rule']}): {b.get('message', '')}", "error")

    def _reopen(self, a: dict, l: dict, fill: float, d: int) -> None:
        """A rule's order filled after its leg was exited: those units are the leg now, and are exited too."""
        if l.get("exit_price") is not None and l["entry_price"] is not None:  # already in realised; kept in the leg's P&L
            l["booked"] = l.get("booked", 0.0) + ((l["exit_price"] - l["entry_price"]) * l.get("exit_qty", l["qty"])
                                                  * l.get("multiplier", 1))
        l.pop("exit_qty", None)
        l.update(status="open", qty=d, entry_price=fill, exit_price=None, exit_order=None, exit_tries=0, exit_wait=False, note="")
        self._log(a, f"Order filled: {'BUY' if d > 0 else 'SELL'} {abs(d)} {l['symbol']} @ {fill:.2f}, after its exit", "warn",
                  notify="fill")

    def _late_orders(self, a: dict) -> bool:
        """Whether to wait, before an exit counts as done, for a rule's order on a leg that may still fill (its
        cancel didn't go through). It is cancelled again; after LATE_WAIT seconds the algo ends with a warning."""
        late = [o for o in a.get("orders") or [] if o["status"] == "sent" and o.get("leg") is not None and not o.get("keep")]
        if not late:
            return False
        if "_late_at" not in a:
            a["_late_at"] = _now()
            self._cancel_pending(a)
            return True
        if _now() - a["_late_at"] < LATE_WAIT:
            return True
        self._log(a, "Could not confirm these orders are filled or cancelled; check them at the broker: "
                     + "; ".join(f"{o['side']} {o['qty']} {o['symbol']} · {_ids_text(o['id'])}" for o in late), "error")
        return False

    def _refresh_orders(self, force: bool = False) -> None:
        if not force and _now() - self._orders_at < 1.5:
            return
        try:
            book = {str(o["id"]): o for o in self._get_broker().orders()}
        except Exception as e:
            log.warning("order refresh: %s", e)
        else:
            self._orders = book
            for oid in list(self._misses):  # a read that worked: found, or missing once more
                if oid in book or self._misses[oid] > 100:
                    del self._misses[oid]
                else:
                    self._misses[oid] += 1
        self._orders_at = _now()

    def _order(self, oid) -> tuple[str, dict]:
        """An order's status (upper case) and row in the last order book read. MISSING once it was absent from
        MISS_READS reads in a row (an id from another day, or lost): the caller treats it as failed."""
        oid = str(oid)
        o = self._orders.get(oid)
        if o:
            self._misses.pop(oid, None)
            return str(o.get("status", "")).upper(), o
        if self._misses.setdefault(oid, 1) >= MISS_READS:
            del self._misses[oid]
            return MISSING, {"message": "order not found at broker"}
        return "", {}

    def _open_at_broker(self, ref) -> bool:
        """Whether an order (any of its slices) may still fill, from the last read (no side effects): unknown
        counts as open."""
        for oid in _ids(ref):
            o = self._orders.get(oid)
            if o:
                st = str(o.get("status", "")).upper()
                if st not in FILLED and st not in FAILED:
                    return True
            elif self._misses.get(oid, 0) < MISS_READS and oid not in self._gone:
                return True
        return False

    def _group(self, a: dict, ref, what: str) -> tuple[str, dict]:
        """Status of an order kept as a list of ids (the slices of one order; a list of one when not sliced), as
        _order gives for one id. COMPLETE once every slice is, with avg_price weighted by quantity and
        filled_qty. If a slice failed (or went missing), the slices still open are cancelled (logged) and, once
        none is open, the failed status is returned with what did fill (filled_qty, avg_price). A single id (state
        saved before slicing) is just _order, as before (a part fill of a failed order isn't counted)."""
        if not isinstance(ref, (list, tuple)):
            st, o = self._order(ref)
            return st, {k: v for k, v in o.items() if k != "filled_qty"}
        rows = []
        for oid in _ids(ref):
            st, o = self._gone.get(oid) or self._order(oid)
            if st == MISSING:  # _order says so once; remembered while the other slices settle
                self._gone[oid] = (st, o)
            rows.append((oid, st, o))
        bad = [(oid, st, o) for oid, st, o in rows if st in FAILED or st == MISSING]
        live = [oid for oid, st, o in rows if st not in FILLED and st not in FAILED and st != MISSING]
        if bad and live:
            done = a.setdefault("_cancelled", set())
            todo = [oid for oid in live if oid not in done]
            if todo:
                self._log(a, f"{what}: slice {bad[0][0]} {bad[0][1].lower()}; cancelling the {len(todo)} other "
                             f"slice(s) still open: {', '.join(todo)}", "error", save=False)
            for oid in todo:
                done.add(oid)
                try:
                    self._get_broker().cancel_order(oid)
                except Exception as e:  # filled meanwhile: counted as filled
                    self._log(a, f"Could not cancel order {oid} ({what}): {getattr(e, 'detail', None) or e}", "warn", save=False)
            self._orders_at = 0
        if live:
            return "", {}
        fills = [(int(o.get("filled_qty") or o.get("qty") or 0), float(o.get("avg_price") or 0))
                 for _, st, o in rows if st in FILLED or (st in FAILED and int(o.get("filled_qty") or 0))]
        qty = sum(q for q, _ in fills)
        avg = sum(q * px for q, px in fills) / qty if qty and all(px for _, px in fills) else None
        for oid, _, _ in rows:
            self._gone.pop(oid, None)
        if not bad:
            return FILLED[0], {"avg_price": avg, "filled_qty": qty}
        # the cause: a slice that failed by itself, not one cancelled because of it
        mine = a.get("_cancelled") or set()
        oid, st, o = next((b for b in bad if b[0] not in mine), bad[0])
        msg = o.get("message", "") if len(rows) == 1 else f"slice {oid}: {o.get('message', '')}"
        return st, {"message": msg, "avg_price": avg, "filled_qty": qty}

    def _send(self, a: dict, l: dict, side: str, qty: int, what: str) -> tuple[Optional[list[str]], int]:
        """One order, placed without holding the engine lock: (its ids, units sent), (None, 0) if nothing went
        out. Above the freeze quantity it is several orders (slices); if a slice fails, the ones before it stand
        and units sent is less than qty. If Stop / Square off came in meanwhile (a new generation), no further
        slice goes out, what was in flight is still returned for the caller to record, and the algo is marked
        stale: the next _send or _check raises _Abandon, so nothing more goes out."""
        self._check(a)
        gen, msg = a.get("_gen", 0), ""
        a["_busy"] = True  # Edit / Delete / Start / rule Square off are refused until it is back
        self.lock.release()  # don't block the API while the broker call is in flight
        try:
            # a leg's entry and a basket's order keep their own type and price; everything else is a market order
            ids = _ids(self._place(l["token"], side, qty, l.get("order_type") or "MARKET", float(l.get("price") or 0),
                                   self._prod(a, l), float(l.get("trigger_price") or 0),
                                   go=lambda: a.get("_gen", 0) == gen))
            sent = qty
        except Exception as e:
            msg = getattr(e, "detail", None) or str(e)
            ids, sent = _ids(getattr(e, "order_ids", None)) or None, int(getattr(e, "sent_qty", 0) or 0)
        finally:
            self.lock.acquire()
            a["_busy"] = False
        if a.get("_gen", 0) != gen:
            a["_stale"] = True
        if ids:
            self._log(a, f"{what}: {side} {sent} {l['symbol']}{_type_text(l)} · {self._prod(a, l)} · "
                         f"{_ids_text(ids)}", notify="order")
        if sent < qty:
            self._log(a, f"{what} FAILED for {l['symbol']}: {msg}", "error")
        return ids, sent

    @staticmethod
    def _check(a: dict) -> None:
        if a.get("_stale"):
            raise _Abandon()

    def _abandoned(self, a: dict) -> None:
        """Stop or Square off came in while this algo's step was sending: what went out meanwhile is cancelled
        if unfilled (as Stop / Square off did for the rest), and nothing more was sent."""
        a["_stale"] = False
        self._cancel_pending(a, exits=a["state"] == "stopped")
        self._mark_unsent(a, "not sent: stopped or squared off meanwhile")
        if a["state"] == "stopped" and any(l["status"] in ("entering", "exiting") for l in a["legs"]):
            self._orders_at = 0  # stopped: no step tracks it any more, so one last read
            self._track(a)
        self._log(a, f"{'Stop' if a['state'] == 'stopped' else 'Square off'} came in while orders were going out: "
                     "nothing more was sent", "warn")
