"""Entering the legs, exiting them, and following their orders."""
from __future__ import annotations

from typing import Optional

from .common import EXIT_WAIT, FAILED, FILLED, MAX_EXIT_RETRIES, MISSING, _ids, _now, log


class Legs:
    def _settle_expired(self, a: dict) -> bool:
        """Paper: an open leg whose contract expired is closed at what it was settled at; nothing is sent for it. Until
        that is known it stays open without a P&L. False: the algo was stopped, as it hadn't entered yet."""
        for l in a["legs"]:
            if "expiry" not in l:  # saved before a leg had it
                inst = self.data.instruments.get(l["token"])
                if inst and inst.symbol == l["symbol"]:
                    l.update(name=inst.name, strike=inst.strike, expiry=inst.expiry.isoformat() if inst.expiry else None)
        over = [(l, x) for l in a["legs"] if (l["status"] == "open" or (l["status"] == "pending" and not l.get("atm")))
                and (x := self._expired(l, True))]
        if over and a["state"] == "waiting":
            for l, _ in over:
                l.update(status="unsent" if l["status"] == "pending" else "left", note="expired before entry")
            self._set_stopped(a, f"{', '.join(l['symbol'] for l, _ in over)} expired before entry. Algo stopped", "error")
            return False
        rows = None
        for l, x in over:
            if l["status"] != "open":
                continue
            px, note = x["price"], "expired: its settlement price isn't known yet"
            if px is None:
                if l["note"] != note:
                    l["note"] = note
                    self._log(a, f"{l['symbol']} expired; its settlement price isn't known yet", "warn")
                continue
            q, got = l["qty"], 0.0
            if l["entry_price"] is not None:
                got = (px - l["entry_price"]) * q * l.get("multiplier", 1)
            if l.get("adopted"):  # its P&L was the position's: booked here as that ended
                if rows is None:
                    rows = self.ev.positions(max_age=0)
                whole = sum(p["realised"] for p in rows if p["symbol"] == l["symbol"] and p["exchange"] == l["exchange"])
                l.update(adopted=False, booked=whole - got)
                got = whole
            a["realised"] += got
            l.update(status="closed", exit_price=px, exit_qty=q, exit_wait=False, note="expired")
            self._log(a, f"{l['symbol']} {q:+d} expired, settled at {px:.2f}", notify="fill")
        return True

    def _do_entry(self, a: dict) -> None:
        if not self._settle_atm(a):
            return
        todo = [(l, l["status"] == "open") for l in a["legs"]
                if l["status"] == "pending" or (l["status"] == "open" and l.get("adjust"))]  # held: the order as typed
        if not todo:
            return
        orders = []
        for l, held in todo:
            units = l["adjust"] if held else l["qty"]
            orders.append(self._order_out(l, "BUY" if units > 0 else "SELL", abs(units), self._prod(a, l),
                                          bool(l.get("atm")) and l["order_type"] == "LIMIT"))

        def changed(rows: list[dict]) -> None:
            for (l, held), x in zip(todo, rows):
                if x["order_ids"]:
                    l.update({"adjust_order" if held else "entry_order": x["order_ids"], "status": "entering"})
                    if held:
                        l["adjusting"] = True
        res = self._together(a, orders, "Entry", True, changed)
        out = res["outcome"]
        for (l, held), x in zip(todo, res["rows"]):
            self._entered(a, l, held, x, out == "placed")
        if out == "refused":
            self._mark_unsent(a, "not sent", began=True)
        self._check(a)
        why = a.pop("_exit_why", None)
        if why:
            self._go_exiting(a, why, f"Exit while entering: {why}", notify="condition")
        elif out == "undone":
            self._set_stopped(a, f"Entry taken back: {res['why']}. Algo stopped", "error")
        elif out == "stuck":
            self._set_stopped(a, f"Entry failed: {res['why']}, and not everything could be taken back. Algo stopped; "
                                 "check Orders and Positions", "error")
        elif out == "refused":
            self._set_stopped(a, "Entry not sent. Algo stopped", "error")

    def _entered(self, a: dict, l: dict, held: bool, x: dict, placed: bool) -> None:
        """What a leg is once the entry batch is settled (x: its row). placed: its order is followed until it fills;
        otherwise it is final, and the leg is what is left of it."""
        ids, want = x["order_ids"], x["qty"]
        sign = 1 if x["side"] == "BUY" else -1
        if l["order_type"] == "LIMIT":
            l["price"] = x["price"]
        note = {"not sent": "not sent", "cancelled": "order cancelled", "failed": x["error"] or "order failed",
                "reversed": f"filled @ {x['avg_price'] or 0:.2f}, reversed @ {x['reversed_price'] or 0:.2f}",
                "unknown": "order status unknown: check Orders"}.get(x["status"], x["error"])
        if ids and (placed or x["status"] == "unknown"):
            l.update({"adjust_order" if held else "entry_order": ids, "status": "entering", "adjusting": held})
            if x["sent"] < want:  # a freeze quantity slice failed: the leg is what went out, and counts as failed
                l.update({"part_sent": True, "note": f"only {x['sent']} of {want} sent: {x['error']}",
                          "adjust" if held else "qty": sign * x["sent"]})
            return
        self._book(a, l, self._round_trip(x, sign, l))
        left, px = x["left"], float(x["avg_price"] or self._ltp(l["token"]) or 0)
        if held:
            l.update(status="open", adjusting=False, adjust_order=ids or None, note=note)
            if x["status"] == "not sent":
                l["unsent"] = True
            else:
                l.update(adjusted=left == want, adjust_failed=left != want)
            if left:
                self._apply_delta(a, l, px, sign * left)
        elif left:
            l.update(status="open", entry_order=ids, qty=sign * left, entry_price=px, part_sent=left < want, note=note)
            self._log(a, f"Entry filled: {l['symbol']} {sign * left:+d} @ {px:.2f}", notify="fill")
        else:
            l.update(status="unsent" if x["status"] == "not sent" else "error", entry_order=ids or None, note=note)

    def _apply_delta(self, a: dict, l: dict, fill: float, d: int) -> None:
        """An order of d units (signed) filled on an open leg: work out the new position, its price, and any P&L booked."""
        q0, p0, m = l["qty"], l["entry_price"], l.get("multiplier", 1)
        q1 = q0 + d
        if (d > 0) != (q0 > 0):  # reduces, closes or reverses the position: the closed part is booked
            closed = min(abs(d), abs(q0))
            booked = (fill - p0) * closed * (1 if q0 > 0 else -1) * m
            self._book(a, l, booked)
            if q1:  # a leg left open shows what was booked in its own P&L (a closed one shows it via exit_price)
                l["booked"] = l.get("booked", 0.0) + booked
            p1 = p0 if q1 and (q1 > 0) == (q0 > 0) else fill
        else:  # adds to it: average price
            p1 = (p0 * abs(q0) + fill * abs(d)) / abs(q1)
        if q1 == 0:
            l.update(status="closed", exit_price=fill, exit_qty=q0)
        else:
            l.update(qty=q1, entry_price=round(p1, 4), status="open")
        self._log(a, f"Order filled: {'BUY' if d > 0 else 'SELL'} {abs(d)} {l['symbol']} @ {fill:.2f}. "
                     f"Position now {q1:+d}" + (f" @ {p1:.2f}" if q1 else " (closed)"), notify="fill")

    def _do_exit(self, a: dict, legs: list[dict], why: Optional[str] = None) -> bool:
        """Exit these legs at market, each in its own product, never more than is still held there. False
        (nothing sent, no try used) while positions can't be read: the exiting step calls again."""
        if a.get("mode") == "watch":
            self._watch_close(a, legs)
            return True
        try:  # a stale list could say "already flat" and send nothing
            pos = self.ev.positions(max_age=0, strict=True)
        except Exception as e:
            if not a.get("_pos_failed"):
                self._log(a, f"Could not read positions ({getattr(e, 'detail', None) or e}); exit not sent yet, "
                             "retrying every step", "warn")
            a["_pos_failed"] = True
            return False
        if a.pop("_pos_failed", False):
            self._log(a, "Positions read again; exiting")
        self._refresh_orders(force=True)
        held: dict[tuple, int] = {}
        for p in pos:
            if p.get("token"):
                k = (int(p["token"]), str(p.get("product") or "").upper())
                held[k] = held.get(k, 0) + int(p.get("qty") or 0)
        # exits still open at the broker on the same contracts (other algos', or this one's earlier tries): what
        # they take is not out of the positions yet
        others: dict[tuple, int] = {}
        for b in self.algos:
            for x in b["legs"]:
                if (x["status"] == "exiting" and x.get("exit_order") and not any(x is l for l in legs)
                        and self._open_at_broker(x["exit_order"])):
                    k = (x["token"], self._prod(b, x))
                    others[k] = others.get(k, 0) + x.get("exit_qty", x["qty"])
        # what ALGOPNL() stood at, leg by leg, so the fills can be checked against it
        parts = [f"{l['symbol']} {l['qty']:+d} @ {l['entry_price']:.2f}, LTP {self._ltp(l['token']) or 0:.2f}"
                 for l in legs if l["entry_price"] is not None]
        self._log(a, f"Exit sent at ALGOPNL ₹{self._pnl(a):,.2f} (booked ₹{a.get('realised', 0.0):,.2f}"
                     + (f"; {'; '.join(parts)}" if parts else "") + ")")
        # buy back shorts before selling longs
        for l in sorted(legs, key=lambda x: x["qty"] > 0):
            if self._hedges(a, l):
                l["note"] = "waiting until the short legs are bought back"
                continue
            k = (l["token"], self._prod(a, l))
            h, pend = held.get(k, 0), others.get(k, 0)
            if h == 0 or (h > 0) != (l["qty"] > 0):
                ltp = self._ltp(l["token"])
                l.update(status="closed", exit_price=ltp, exit_wait=False, note=f"already flat in {k[1]} at the broker; nothing sent")
                if ltp is not None and l["entry_price"] is not None:
                    self._book(a, l, (ltp - l["entry_price"]) * l["qty"] * l.get("multiplier", 1))
                self._log(a, f"{l['symbol']} is already flat in {k[1]} at the broker; skipped", "warn")
                continue
            want, free = abs(l["qty"]), h - pend  # free: what is left once the other exits fill
            if pend and ((free > 0) != (l["qty"] > 0) or abs(free) < want):
                # can't tell yet how much is ours to close: wait for those exits (no try used)
                if not l.get("exit_wait"):
                    self._log(a, f"{l['symbol']}: another exit on this {k[1]} position is still open; "
                                 "exiting once it is done", "warn")
                l.update(exit_wait=True, note="waiting for another exit on this contract")
                continue
            qty = min(want, abs(h))
            side = "SELL" if l["qty"] > 0 else "BUY"
            l["exit_wait"] = False
            mkt = {**l, "order_type": "MARKET", "price": 0, "trigger_price": 0, "product": k[1]}  # exits are always at market
            ids, sent = self._send(a, mkt, side, qty, "Exit")
            l["exit_tries"] += 1
            if ids:  # sent < qty: a freeze quantity slice failed; the rest is exited again once these fill
                signed = sent if l["qty"] > 0 else -sent
                l.update(exit_order=ids, status="exiting", exit_qty=signed, exit_short=sent < qty, exit_at=_now(),
                         exit_again=False, note="")
                held[k] = h - signed  # the next leg on this contract only sees what is left
            else:
                l["note"] = "exit order failed"
        self._check(a)
        return True

    def _hedges(self, a: dict, l: dict) -> bool:
        """Whether this long leg still covers a short leg of the algo on the same underlying."""
        name = lambda x: getattr(self.data.instruments.get(x["token"]), "name", None)
        return l["qty"] > 0 and any(x["qty"] < 0 and x["status"] in ("open", "entering", "exiting") and name(x) == name(l)
                                    and not self._expired(x) for x in a["legs"] if x is not l)

    def _hurry_exits(self, a: dict) -> None:
        """An exit order still unfilled after EXIT_WAIT is cancelled, to be sent again; the last try is left to fill."""
        for l in a["legs"]:
            if (l["status"] != "exiting" or l.get("exit_again") or l["exit_tries"] >= MAX_EXIT_RETRIES
                    or _now() - (l.get("exit_at") or _now()) < EXIT_WAIT):
                continue
            l["exit_again"] = True
            self._log(a, f"Exit of {l['symbol']} not filled in {EXIT_WAIT:g} seconds: cancelling it to send it again", "warn")
            for oid in _ids(l["exit_order"]):
                try:
                    self._get_broker().cancel_order(oid)
                    a.setdefault("_cancelled", set()).add(oid)
                except Exception as e:  # filled meanwhile
                    log.warning("cancel %s: %s", oid, e)
            self._orders_at = 0

    def _watch_close(self, a: dict, legs: list[dict]) -> None:
        """An alert: no orders, its legs are no longer followed."""
        for l in legs:
            ltp = self._leg_ltp(l)
            l.update(status="closed", exit_price=ltp, note="followed until the alert ended")
            if ltp is not None and l["entry_price"] is not None:
                self._book(a, l, (ltp - l["entry_price"]) * l["qty"] * l.get("multiplier", 1))

    def _track(self, a: dict) -> None:
        """Move legs along as their orders fill or fail (or go missing from the order book)."""
        self._refresh_orders()
        # cancelled by Stop / Square off: expected, so not an error
        lvl = lambda st: "warn" if st == "CANCELLED" and a["state"] in ("exiting", "stopped") else "error"
        why = lambda st, o: "order not found at broker" if st == MISSING else f"{st.lower()}: {o.get('message', '')}"
        px_of = lambda o, l: float(o.get("avg_price") or self._ltp(l["token"]) or 0)
        # a sliced order (above the freeze quantity) with a failed slice: the slices that did fill
        part = lambda st, o: int(o.get("filled_qty") or 0) if st in FAILED or st == MISSING else 0
        for l in a["legs"]:
            if l["status"] == "entering" and l.get("adjusting"):
                st, o = self._group(a, l["adjust_order"], f"order on held {l['symbol']}")
                if st in FILLED:
                    l.update(adjusting=False, adjusted=True)
                    self._apply_delta(a, l, px_of(o, l), l["adjust"])
                elif st in FAILED or st == MISSING:
                    l.update(status="open", adjusting=False, adjust_failed=True, note=f"order {why(st, o)}")
                    self._log(a, f"Order on held position {st} for {l['symbol']}: {o.get('message', '')}", lvl(st))
                    if part(st, o):
                        self._apply_delta(a, l, px_of(o, l), part(st, o) * (1 if l["adjust"] > 0 else -1))
            elif l["status"] == "entering":
                st, o = self._group(a, l["entry_order"], f"entry {l['symbol']}")
                if st in FILLED or part(st, o):
                    l["entry_price"] = px_of(o, l)
                    l["status"] = "open"
                    if part(st, o):  # what filled is an open position: the leg keeps it, so an exit closes it
                        l.update(qty=part(st, o) * (1 if l["qty"] > 0 else -1), part_sent=True,
                                 note=f"entry {why(st, o)}; {part(st, o)} filled")
                        self._log(a, f"Entry {st} for {l['symbol']}: {o.get('message', '')}; {part(st, o)} filled "
                                     f"@ {l['entry_price']:.2f} and kept as the leg", lvl(st))
                    else:
                        self._log(a, f"Entry filled: {l['symbol']} @ {l['entry_price']:.2f}", notify="fill")
                elif st in FAILED or st == MISSING:
                    l.update(status="error", note=f"entry {why(st, o)}")
                    self._log(a, f"Entry {st} for {l['symbol']}: {o.get('message', '')}", lvl(st))
            elif l["status"] == "exiting":
                st, o = self._group(a, l["exit_order"], f"exit {l['symbol']}")
                xq = l.get("exit_qty", l["qty"])
                short = st in FILLED and l.get("exit_short")  # a slice wasn't sent: the rest is still held
                if st in FILLED and not short:
                    px = px_of(o, l)
                    l.update(exit_price=px, status="closed")
                    got = (px - l["entry_price"]) * xq * l.get("multiplier", 1)
                    self._book(a, l, got)
                    self._log(a, f"Exit filled: {l['symbol']} {xq:+d} @ {px:.2f}"
                                 + ("" if l.get("adopted") else f" (entry {l['entry_price']:.2f}): ₹{got + l.get('booked', 0.0):,.2f}"),
                              notify="fill")
                elif short or part(st, o):
                    # some of the exit filled: that part is booked, the rest stays open and is exited again
                    done = int(o.get("filled_qty") or 0)
                    l.update(status="open", exit_short=False, note=f"exit: {done} filled, the rest not")
                    l.pop("exit_qty", None)
                    if not short:
                        self._log(a, f"Exit {st} for {l['symbol']}: {o.get('message', '')}; {done} filled", lvl(st))
                    self._apply_delta(a, l, px_of(o, l), done * (-1 if xq > 0 else 1))
                elif st in FAILED or st == MISSING:
                    l["status"] = "open"
                    l["note"] = f"exit {why(st, o)}"
                    l.pop("exit_qty", None)  # nothing closed: a later close counts the whole leg
                    self._log(a, f"Exit {st} for {l['symbol']}: {o.get('message', '')}", lvl(st))
