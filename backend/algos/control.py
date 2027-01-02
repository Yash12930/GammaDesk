"""Start, Stop, Square off, and every way an algo ends."""
from __future__ import annotations

import copy
import re
from typing import Optional

from .. import baskets
from ..expr.evaluator import LOADING, ExprError
from ..expr.formula import rule_bool
from ..models import order_product
from .common import ACTIVE, BUSY, FAILED, FILLED, RULE_SETS, SENDS, TRIGGERS, _Abandon, _ids, _now, _pick_row, AlgoError
from .migrate import _trigger


class Control:
    @staticmethod
    def _halt(a: dict) -> None:
        """A new generation: a step that was already sending for this algo sends nothing more (see _send)."""
        a["_gen"] = a.get("_gen", 0) + 1

    def start(self, algo_id: str) -> dict:
        with self.lock:
            a = self.get(algo_id)
            if a.get("_busy"):
                raise AlgoError(BUSY)
            saved = copy.deepcopy({k: a.get(k) for k in ("legs", "rules", "pnl", "peak", "low", "realised", "state", "orders", "marks", "entry_trigger", "exit_trigger")})
            try:
                return self._start(a)
            except AlgoError:
                a.update(saved)  # a refused start leaves the algo exactly as it was
                raise

    def _start(self, a: dict) -> dict:
        if a["state"] in ACTIVE:
            raise AlgoError("already running")
        if not self.data.ready:
            raise AlgoError("data feed is not ready")
        ers, xrs = a["entry_rules"], a["rules"]
        if a["mode"] == "watch":
            if not xrs:
                raise AlgoError("add a rule")
            if not a["legs"] and any(re.search(r"\b(ALGO(PNL|PEAK)|TAKEPROFIT|STOPLOSS|TRAILSTOP|LOCKPROFIT)\b", r["when"], re.I) for r in [*xrs, a["exit_trigger"]]):
                raise AlgoError("TAKEPROFIT, STOPLOSS, TRAILSTOP and LOCKPROFIT go by the P&L of the alert's legs: add legs, or use PNL() for your positions")
        elif not a["legs"] and not any(r["then"] in SENDS for r in ers + xrs):
            raise AlgoError("add legs, or a rule that sends orders or executes a basket")
        if a["exit_trigger"]["when"] and not xrs:
            raise AlgoError("the exit trigger has no exit rules to start: add one, or remove the trigger")
        open_legs = [l for l in a["legs"] if l["status"] == "open"]
        # resume only if it had entered; an algo stopped while waiting starts over
        entered = any(l.get("entry_order") or l.get("adjust_order") for l in a["legs"])
        resuming = a["mode"] == "enter" and a["state"] == "stopped" and open_legs and entered
        if not resuming:  # ATM legs: from the last run's contract back to ATM now
            self._reset_marks(a)
            for n, l in enumerate(a["legs"]):
                if l.get("atm"):
                    self._set_contract(a, n, *self.atm_contract(l["atm"]))
        self._set_vars(a)
        for key, (_, label, _, _) in RULE_SETS.items():  # a mistake in a formula is refused now, not found later
            field, name = TRIGGERS[key]
            name = "Trigger" if a["mode"] == "watch" else name
            for n, r in enumerate(a[key]):
                if r["then"] == "basket" and not baskets.get(r["basket"]):
                    raise AlgoError(f"{label.lower()} {n + 1}: its basket was deleted; pick another")
            for what, when in [(name, a[field]["when"]), *((f"{label} {n + 1}", r["when"]) for n, r in enumerate(a[key]))]:
                if not when:  # no trigger
                    continue
                try:
                    rule_bool(self.ev.evaluate(when, f"{a['id']}:check"))
                except ExprError as e:
                    if e.code != LOADING:
                        raise AlgoError(f"{what.lower()}: {e.code} {e.message}")
        if not resuming:  # a fresh run: every rule may fire again
            for key, (prefix, _, _, _) in RULE_SETS.items():
                for n, r in enumerate(a[key]):
                    r.update(fired=0, armed=True, now=None, error=None)
                    self.ev.reset(f"{a['id']}:{prefix}{n}")
                field = TRIGGERS[key][0]
                a[field] = _trigger(a[field]["when"])
                self.ev.reset(f"{a['id']}:{field}")
            a["orders"] = []
            self._reset_marks(a)
        if a["mode"] == "watch":
            self._watch_legs(a)
            first = a["pnl"] if self._pnl_complete(a) is not None else None
            a.update(state="running", peak=first, low=first)
        elif resuming:
            self._refuse_if_exit_met(a)
            a["state"] = "running"
            if a["peak"] is None:
                a["peak"] = a["pnl"]
            if a.get("low") is None:
                a["low"] = a["pnl"]
        else:
            held = [l for l in a["legs"] if l.get("held")]
            for l in a["legs"]:
                # back to the leg as defined (an earlier run may have changed it with an order)
                l["qty"] = (1 if l["side"] == "BUY" else -1) * l["lots"] * l["lot_size"]
                l.update(status="pending", entry_price=None, exit_price=None, entry_order=None,
                         exit_order=None, exit_tries=0, note="", adjust=0, adjust_order=None,
                         adjusting=False, adjusted=False, adjust_failed=False, booked=0.0, adopted=False,
                         product=a["product"], unsent=False, exit_wait=False, part_sent=False)
                l.pop("exit_qty", None)
            a.update(state="waiting", pnl=0.0, peak=None, low=None, realised=0.0, exit_reason=None)
            if held:
                self._adopt_positions(a, held)
            legs_send = any(l["status"] == "pending" or l.get("adjust") for l in a["legs"])
            if not legs_send and not ers and not xrs:
                raise AlgoError("nothing to do: no orders to send and no rules")
            if not ers and not a["entry_trigger"]["when"]:
                self._refuse_if_exit_met(a)
        a["_prev"] = {}
        a["started"], a["ended"] = _now(), None
        self.data.subscribe([l["token"] for l in a["legs"] if not self._expired(l)])
        if a["mode"] == "watch":
            how = "waiting for its trigger" if self._untriggered(a, "rules") else "checking its rules"
        elif a["state"] == "running":
            how = "monitoring" + ("; waiting for the exit trigger" if self._untriggered(a, "rules") else "")
        else:
            how = ("waiting for the entry trigger" if self._untriggered(a, "entry_rules") else
                   "waiting for the entry rules" if ers else "entering now")
        n_held = sum(1 for l in a["legs"] if l.get("held") and l["status"] == "open")
        if n_held and a["state"] == "waiting":
            n_adj = sum(1 for l in a["legs"] if l.get("adjust"))
            how += f"; {n_held} held position(s) adopted" + (f", {n_adj} of them get an order at entry" if n_adj else "")
        self._log(a, f"Started ({how})")
        return self.view(a)

    def _refuse_if_exit_met(self, a: dict) -> None:
        vals = self._rule_values(a, "rules", dry=True)
        for r, v in zip(a["rules"], vals):
            if v and r["then"] == "exit":
                raise AlgoError(f"an exit rule is already TRUE: {r['when']}")

    def stop(self, algo_id: str) -> dict:
        """Works in every active state, even mid-send: its unfilled orders are cancelled (entry, rule and, while
        exiting, exit orders), nothing more is sent, and open legs are left as they are."""
        with self.lock:
            a = self.get(algo_id)
            if a["state"] not in ACTIVE:
                raise AlgoError("not running")
            self._halt(a)
            if a["mode"] == "watch":
                self._finish(a, "stopped", state="stopped")
                return self.view(a)
            self._set_stopped(a, "Stopped. Open legs are left as they are", exits=True)
            return self.view(a)

    def _set_stopped(self, a: dict, msg: str, level: str = "info", exits: bool = False) -> None:
        self._cancel_pending(a, exits=exits)
        if not a.get("_busy"):  # else its step does, once what it is sending is settled (_abandoned)
            self._mark_unsent(a, "not sent: the algo stopped")
        a["state"] = "stopped"
        a.pop("_exit_pending", None)
        if not a.get("_busy") and any(l["status"] in ("entering", "exiting") for l in a["legs"]):
            self._orders_at = 0  # one last read: fills that beat the cancels show as open legs
            self._track(a)
        self._log(a, msg, level)

    def _mark_unsent(self, a: dict, why: str, began: bool = False) -> None:
        """Once entry began, legs whose order was never sent say so (a fresh Start sends them again)."""
        if not began and not any(l.get("entry_order") or l.get("adjust_order") or l.get("unsent") for l in a["legs"]):
            return
        for l in a["legs"]:
            if l["status"] == "pending":
                l.update(status="unsent", note=why)
            elif l["status"] == "open" and l.get("adjust") and not (l.get("adjust_order") or l.get("adjusted")
                                                                   or l.get("adjust_failed")):
                l.update(unsent=True, note=why)

    @staticmethod
    def force_options(a: dict) -> list[str]:
        """Which rule lists Square off can set TRUE now: "entry" while waiting for entry, "exit" while waiting
        or running. None (a watch algo, no rules, or not checking them): Square off exits at market instead."""
        if a["mode"] != "enter" or a["state"] not in ("waiting", "running"):
            return []
        out = ["entry"] if a["state"] == "waiting" and (a["entry_rules"] or a["entry_trigger"]["when"]) else []
        return out + (["exit"] if a["rules"] else [])

    def exit_now(self, algo_id: str, which: Optional[str] = None) -> dict:
        """Square off this algo. While it checks its rules, its entry or exit rules are set TRUE (which: "entry" /
        "exit"; needed when both can be). Otherwise at market: its unfilled orders are cancelled, then its open
        legs (and any a finished algo left open) are exited; while entering, whatever fills before the cancel."""
        with self.lock:
            a = self.get(algo_id)
            opts = self.force_options(a)
            if not opts:
                self._square_off(a, "square off", include_left=True)
            else:
                if a.get("_busy"):  # the rules would act twice: once in that step, once here
                    raise AlgoError(BUSY)
                if which is None and len(opts) == 1:
                    which = opts[0]
                if which not in opts:
                    raise AlgoError("choose which rules to set TRUE: " + " or ".join(opts))
                a["_stale"] = False
                try:
                    self._force(a, which)
                except _Abandon:
                    self._abandoned(a)
            return self.view(a)

    def _force(self, a: dict, which: str) -> None:
        """Square off by the rules: every entry (or exit) rule is TRUE now, once: they act as they would."""
        if which == "entry":
            self._log(a, f"Square off: entry {'rules' if a['entry_rules'] else 'trigger'} set TRUE", "warn")
            res = self._fire(a, "entry_rules", [True] * len(a["entry_rules"]), force=True)
            if res and res.startswith("stop: "):
                self._set_stopped(a, f"{res[6:]}. Open legs are left as they are")
                return
            self._log(a, "Entry: square off" + ("; placing the legs' orders" if a["legs"] else ""))
            a["state"] = "entering"
            self._reset_marks(a)
            self._do_entry(a)
            self._orders_at = 0
            return
        self._log(a, "Square off: exit rules set TRUE", "warn")
        if a["state"] == "waiting":  # no longer waits for entry: what it holds now is what the exit rules act on
            pnl = self._pnl(a)
            a.update(state="running", pnl=pnl, peak=pnl, low=pnl)
            self._reset_marks(a)
        res = self._fire(a, "rules", [True] * len(a["rules"]), force=True)
        if res and res.startswith("stop: "):
            self._set_stopped(a, f"{res[6:]}. Open legs are left as they are")
        elif res and res.startswith("exit: "):
            if any(l["status"] == "open" for l in a["legs"]):
                self._go_exiting(a, res[6:], f"Exit: {res[6:]}")
            else:
                a["exit_reason"] = res[6:]
                self._finish(a, res[6:])

    def _square_off(self, a: dict, why: str, include_left: bool = False) -> None:
        if a["state"] == "exiting":
            raise AlgoError("already squaring off")
        entering = a["state"] == "entering"
        left = [l for l in a["legs"] if l["status"] == "left"] if include_left and a["mode"] == "enter" else []
        if not entering and not left and not any(l["status"] == "open" for l in a["legs"]):
            raise AlgoError("no open legs to square off")
        for l in left:
            l.update(status="open", note="")
        self._halt(a)  # a step sending entry or rule orders right now sends nothing more
        # while entering: the unfilled entry orders are cancelled; whatever filled (now or before the cancel
        # lands) is exited by the exiting step
        self._go_exiting(a, why, "Square off requested" + ("; exiting whatever filled" if entering else ""))

    def _go_exiting(self, a: dict, why: str, msg: str, notify: Optional[str] = None) -> None:
        """Exit every open leg at market (next step). Its unfilled entry and rule orders are cancelled first."""
        self._cancel_pending(a)
        if not a.get("_busy"):
            self._mark_unsent(a, "not sent: the algo exited")
        a.pop("_late_at", None)
        a.update(state="exiting", _exit_pending=True, exit_reason=why)
        self._log(a, msg, "warn", notify=notify)

    def _cancel_pending(self, a: dict, exits: bool = False) -> int:
        """Cancel this algo's orders that haven't filled: entry orders, rule orders (not those of a rule that
        stopped the algo: they are its last word) and, with exits, exit orders. Logs them; returns how many."""
        todo = []
        for l in a["legs"]:
            if l["status"] == "entering":
                adj = l.get("adjusting")
                todo.append((l.get("adjust_order") if adj else l.get("entry_order"),
                             f"{'order on held' if adj else 'entry'} {l['symbol']}", None))
            elif exits and l["status"] == "exiting":
                todo.append((l.get("exit_order"), f"exit {l['symbol']}", None))
        for o in a.get("orders") or []:
            if o["status"] == "sent" and not o.get("keep"):
                todo.append((o["id"], f"{o['side']} {o['qty']} {o['symbol']} ({o['rule']})", o))
        done, names = a.setdefault("_cancelled", set()), []
        for ref, what, o in todo:
            gone = True  # every slice cancelled now: a rule order is then marked cancelled
            for oid in _ids(ref):  # each slice of an order above the freeze quantity
                known = self._orders.get(oid)
                if oid in done or (known and str(known.get("status", "")).upper() in FILLED + FAILED):
                    gone = gone and oid in done
                    continue  # already final at the last read: nothing to cancel (a fill is tracked as usual)
                try:
                    self._get_broker().cancel_order(oid)
                    done.add(oid)
                    names.append(f"{what} · order {oid}")
                except Exception as e:  # filled meanwhile (or the broker refused): the fill is tracked as usual
                    gone = False
                    self._log(a, f"Could not cancel order {oid} ({what}): {getattr(e, 'detail', None) or e}", "warn", save=False)
            if o is not None and gone and _ids(ref):
                o["status"] = "cancelled"
        if names:
            self._log(a, f"Cancelled {len(names)} unfilled order(s): {'; '.join(names)}", "warn", save=False)
        self._orders_at = 0
        return len(names)

    def _adopt_positions(self, a: dict, legs: list[dict]) -> None:
        """Held legs: whatever you hold is adopted (its P&L counts), and the leg's side and quantity are sent at
        entry exactly as typed (adjust, signed units). Not held at all -> ordered like a new trade."""
        try:  # never adopt from a stale list
            pos = self.ev.positions(max_age=0, strict=True)
        except Exception as e:
            raise AlgoError(f"could not read your positions, so held legs can't be adopted: {getattr(e, 'detail', None) or e}")
        for l in legs:
            rows = [p for p in pos if int(p.get("qty") or 0)
                    and ((p.get("token") and int(p["token"]) == l["token"]) or p.get("symbol") == l["symbol"])]
            want = l["qty"]
            if not rows:
                l["note"] = "not held at Start: ordered at entry like a new trade"
                continue  # stays pending, in the algo's product
            # held in several products (MIS and NRML): the algo's product, else the largest
            own = order_product(l["exchange"], a["product"])
            p = _pick_row(rows, own)
            prod = str(p.get("product") or own).upper()
            if len(rows) > 1:
                self._log(a, f"{l['symbol']} is held in " + ", ".join(f"{r.get('product')} {int(r['qty']):+d}" for r in rows)
                          + f"; adopted the {prod} position", "warn", save=False)
            # adopted: its P&L is the broker's P&L column for the contract (_broker_pnl), live; its orders and
            # exit go in the product it is held in
            l.update(qty=int(p["qty"]), entry_price=float(p["avg_price"]), status="open", adjust=want, adopted=True,
                     product=prod)
        a["realised"] = 0.0
        a["pnl"] = self._pnl(a)
        a["peak"] = a["low"] = None

    def _watch_legs(self, a: dict) -> None:
        """An alert's legs, to follow their P&L: a position you hold as on Kite's Positions page, any other from
        its price now (filled in once a price arrives)."""
        self.data.subscribe([l["token"] for l in a["legs"]])
        for l in a["legs"]:
            l["qty"] = (1 if l["side"] == "BUY" else -1) * l["lots"] * l["lot_size"]
            l.update(status="open", entry_price=self._ltp(l["token"]), exit_price=None, entry_order=None,
                     exit_order=None, exit_tries=0, note="", adopted=False, adjust=0, booked=0.0)
            l.pop("exit_qty", None)
            l.pop("final_pnl", None)
        a.update(realised=0.0, exit_reason=None, peak=None, low=None)
        held = [l for l in a["legs"] if l.get("held")]
        if held:
            self._adopt_positions(a, held)
            for l in held:  # nothing is ordered
                l.update(adjust=0, note="" if l["adopted"] else "not held at Start: counted from its price then")
        a["pnl"] = self._pnl(a)

    def _finish(self, a: dict, why: str, state: str = "done") -> None:
        """Done; any open legs are still your positions, just no longer managed (and the algo can be edited)."""
        self._cancel_pending(a)
        if a["mode"] == "watch":
            self._watch_close(a, [l for l in a["legs"] if l["status"] == "open"])
        for l in a["legs"]:
            if l["status"] == "open":
                l["status"] = "left"
        a.update(state=state, ended=_now(), pnl=self._final_pnl(a), exit_reason=a.get("exit_reason") or why)
        self._log(a, "Stopped" if state == "stopped" else f"Done: {why}")
