"""The engine: one step of every active algo a second, and what the page sees of them."""
from __future__ import annotations

import itertools
import threading
import time
from typing import Callable

from ..config import DATA_DIR
from ..expr.evaluator import Evaluator
from ..models import max_order_qty
from .common import ACTIVE, MAX_EXIT_RETRIES, _Abandon, _now, log
from .contracts import Contracts
from .control import Control
from .edit import Edit
from .legs import Legs
from .orders import Orders
from .pnl import Pnl
from .rules import Rules
from .store import Store

STATE_FILE = DATA_DIR / "algos.json"


class AlgoEngine(Store, Edit, Contracts, Control, Pnl, Rules, Orders, Legs):
    def __init__(self, get_data: Callable, get_broker: Callable, place: Callable, batch: Callable, hub, evaluator: Evaluator,
                 interval: float = 1.0, state_file=STATE_FILE, desk: str = "main") -> None:
        self._get_data = get_data
        self._get_broker = get_broker
        self._place = place   # (token, side, qty, order_type, price, product, trigger_price=0) -> order id; raises on rejection
        self._batch = batch  # (orders, go=, say=, changed=) -> Batch.run()'s result; raises NothingSent
        self.hub = hub
        self.ev = evaluator
        self.interval = max(0.5, interval)
        self.state_file = state_file
        self.desk = desk  # "main" or "paper": tags websocket events so each page only shows its own algos
        self.lock = threading.RLock()
        self.algos: list[dict] = []
        self._orders_at = 0.0
        self._orders: dict[str, dict] = {}
        self._misses: dict[str, int] = {}  # order id -> order book reads in a row it was missing from
        self._gone: dict[str, tuple] = {}  # slice id -> (MISSING, row) while its order's other slices settle
        self._dirty_at = 0.0
        self._chain_at: dict[int, float] = {}  # token of an LTP leg's strikes -> when its price was first asked for
        self._steps: dict[str, threading.Event] = {}  # algo id -> its step is running; set once the loop may go on
        self._bak = self.state_file.with_name(self.state_file.name + ".bak")
        self.closing = False   # the server is stopping: nothing new is started (see close)
        self._loop_over = threading.Event()
        self._loop_over.set()
        self._seq = itertools.count(int(time.time() * 1000) * 1000)  # past what an engine before a restart gave out
        self._no_save = False  # a corrupt file couldn't be set aside: never write over it
        self._load()

    @property
    def data(self):
        return self._get_data()

    def list(self) -> list[dict]:
        with self.lock:
            return [self.view(a) for a in self.algos]

    def get(self, algo_id: str) -> dict:
        a = next((x for x in self.algos if x["id"] == algo_id), None)
        if not a:
            raise KeyError(algo_id)
        return a

    def step(self, states: tuple = ACTIVE) -> None:
        with self.lock:
            work = [a for a in self.algos if a["state"] in states]
        for a in work:  # one after another, but one that is sending a batch doesn't hold up the rest
            if a["id"] in self._steps:
                continue
            go_on = self._steps[a["id"]] = threading.Event()
            threading.Thread(target=self._step_one, args=(a, go_on), daemon=True, name=f"algo-{a['id']}").start()
            go_on.wait()
        with self.lock:
            self.hub.event({"type": "algos", "desk": self.desk, "algos": self.list(), "seq": next(self._seq)})
        if work and _now() - self._dirty_at > 5:
            self._dirty_at = _now()
            self._save()

    def _step_one(self, a: dict, go_on: threading.Event) -> None:
        try:
            with self.lock:  # API actions (stop / exit / edit) wait for this algo's step, except while it sends
                if a["state"] not in ACTIVE or a.get("_busy") or not any(x is a for x in self.algos):
                    return  # stopped or deleted since the list was taken, or Square off is sending for it
                a.update(_stale=False, _detached=False)
                try:
                    self._step_algo(a)
                except _Abandon:
                    self._abandoned(a)
        except Exception:
            log.exception("algo %s step failed", a.get("name"))
        finally:
            self._steps.pop(a["id"], None)
            go_on.set()

    def _step_algo(self, a: dict) -> None:
        self._follow_atm(a)
        if not self._settle_expired(a):
            return
        self.data.subscribe([l["token"] for l in a["legs"] if not self._expired(l)])
        st = a["state"]

        if st == "waiting":
            self._track_rule_orders(a)
            ers = a["entry_rules"]
            res = self._fire(a, "entry_rules", self._rule_values(a, "entry_rules")) if ers else None
            if res and res.startswith("stop: "):
                self._set_stopped(a, f"{res[6:]}. Open legs are left as they are")
                return
            why = res[7:] if res and res.startswith("enter: ") else None
            if (not why and not any(r["then"] == "enter" for r in ers) and not self._sends_left(ers) and not self._orders_pending(a)
                    and self._triggered(a, "entry_rules")):
                why = ("every entry rule has fired" if ers else "its trigger is TRUE" if a["entry_trigger"]["when"]
                       else "no entry rules")
            if why:
                self._log(a, f"Entry: {why}" + ("; placing the legs' orders" if a["legs"] else ""),
                          notify="condition" if ers or a["entry_trigger"]["when"] else None)
                a["state"] = "entering"
                self._reset_marks(a)
                self._do_entry(a)
                self._orders_at = 0
            return

        if st == "entering":
            self._track(a)
            self._track_rule_orders(a)
            legs = a["legs"]
            if any(l["status"] == "entering" for l in legs):
                # an unfilled LIMIT / SL entry doesn't hold up the exit rules: they act on the legs that are open
                why = self._exit_hit(a)
                if not any(l["status"] == "open" for l in legs):  # nothing filled yet: a price's top is since the first fill
                    self._reset_marks(a)
                if why:
                    self._go_exiting(a, why, f"Exit while entering: {why}", notify="condition")
                return
            bad = [l for l in legs if l["status"] in ("error", "unsent") or l.get("adjust_failed") or l.get("unsent")
                   or l.get("part_sent")]
            if bad:
                self._set_stopped(a, f"{len(bad)} leg(s) failed to enter. Algo stopped; filled legs are still open. "
                                     "Exit them or restart the algo to monitor them.", "error")
            elif not a["rules"]:
                if self._orders_pending(a):  # an entry rule's orders: their fills are logged first
                    return
                self._finish(a, "entered; no exit rules, so positions are left as they are" if legs else "every rule has fired")
            else:
                pnl = self._pnl(a)
                a.update(state="running", pnl=pnl, peak=pnl, low=pnl)
                what = "waiting for the exit trigger" if self._untriggered(a, "rules") else "checking the exit rules"
                self._log(a, f"Entered; {what}" if legs else what.capitalize())
            return

        if st == "running":
            self._track_rule_orders(a)
            if a["mode"] == "watch":  # a leg with no price at Start is priced from its first tick
                for l in a["legs"]:
                    if l["status"] == "open" and l["entry_price"] is None:
                        l["entry_price"] = self._leg_ltp(l)
            self._mark_pnl(a)
            res = self._fire(a, "rules", self._rule_values(a, "rules"))
            if res and a["mode"] == "watch":
                self._finish(a, res[6:])
                return
            if res and res.startswith("stop: "):
                self._set_stopped(a, f"{res[6:]}. Open legs are left as they are")
                return
            if res and res.startswith("exit: "):
                if any(l["status"] == "open" for l in a["legs"]):
                    self._go_exiting(a, res[6:], f"Exit: {res[6:]}", notify="condition")
                else:
                    a["exit_reason"] = res[6:]
                    self._finish(a, res[6:])
                    return
            else:
                self._track(a)
                if self._orders_pending(a) or any(l["status"] == "exiting" for l in a["legs"]):
                    return
                has_open = any(l["status"] == "open" for l in a["legs"])
                can_exit = has_open and any(r["then"] == "exit" for r in a["rules"])
                if not self._sends_left(a["rules"]) and not can_exit:
                    self._finish(a, "all legs closed" if a["legs"] and not has_open else
                                 "every rule has fired" if a["mode"] == "watch" else "every exit rule has fired")
                return

        if a["state"] == "exiting":
            if a.get("_detached"):  # other algos' steps are running: exits are worked out one algo at a time
                return
            self._track_rule_orders(a)  # a rule's order that filled just before (or during) the exit is exited too
            if a.pop("_exit_pending", False):
                todo = [l for l in a["legs"] if l["status"] == "open" and not self._expired(l)]
                if todo and not self._do_exit(a, todo):
                    a["_exit_pending"] = True  # positions couldn't be read: again next step, no try used
                self._orders_at = 0
                return
            self._track(a)
            self._mark_low(a, self._pnl_complete(a))
            over = [l for l in a["legs"] if l["status"] == "open" and self._expired(l)]  # wait for their price
            open_legs = [l for l in a["legs"] if l["status"] == "open" and l not in over]
            self._hurry_exits(a)
            retry = [l for l in open_legs if l["exit_tries"] < MAX_EXIT_RETRIES and not self._hedges(a, l)]
            if retry:
                again = [l["symbol"] for l in retry if l["exit_tries"] and not l.get("exit_wait")]
                late = [l["symbol"] for l in retry if not l["exit_tries"] and not l.get("exit_wait")]
                if not a.get("_pos_failed"):
                    if again:
                        self._log(a, f"Retrying exit for {len(again)} leg(s): {', '.join(again)}", "warn")
                    if late:  # held back until now, or filled after the exit began
                        self._log(a, f"Exiting {', '.join(late)}", "warn")
                self._do_exit(a, retry)
                self._orders_at = 0
                return
            if over or any(l["status"] in ("exiting", "entering") for l in a["legs"]):
                return
            if not open_legs and self._late_orders(a):
                return
            a["pnl"] = self._pnl(a)
            if open_legs:
                kept = [l["symbol"] for l in open_legs if self._hedges(a, l)]
                self._set_stopped(a, f"EXIT FAILED for {len(open_legs) - len(kept)} leg(s) after {MAX_EXIT_RETRIES} tries. "
                                     + (f"{', '.join(kept)} kept as the hedge. " if kept else "") + "Close them manually.", "error")
            else:
                self._cancel_pending(a)
                a.update(state="done", ended=_now(), pnl=self._final_pnl(a))
                self._log(a, f"Exited ({a['exit_reason']}). Realised ₹{a['pnl']:,.2f}")

    def view(self, a: dict) -> dict:
        self._follow_atm(a)
        v = {k: val for k, val in a.items() if not k.startswith("_")}
        legs = []
        live = a["state"] in ACTIVE or a["state"] == "stopped"
        broker = self._broker_pnl({l["token"] for l in a["legs"] if l.get("adopted")}) if live else {}
        for l in a["legs"]:
            over = self._expired(l)
            ltp = None if over else self._ltp(l["token"])
            pnl = None
            if l.get("adopted"):
                pnl = broker.pop(l["token"], None) if live and not over else l.get("final_pnl")
            elif l["entry_price"] is not None:
                if l["status"] == "closed" and l["exit_price"] is not None:
                    pnl = (l["exit_price"] - l["entry_price"]) * l.get("exit_qty", l["qty"]) * l.get("multiplier", 1)
                elif ltp is not None:
                    pnl = (ltp - l["entry_price"]) * l["qty"] * l.get("multiplier", 1)
                if pnl is not None:
                    pnl += l.get("booked", 0.0)  # booked earlier, when an order cut this leg's size
            inst = None if over else self.data.instruments.get(l["token"])
            legs.append({**l, "ltp": ltp, "pnl": round(pnl, 2) if pnl is not None else None,
                         # for the page's own pickers
                         "name": inst.name if inst else None, "strike": inst.strike if inst else None,
                         "expiry": inst.expiry.isoformat() if inst and inst.expiry else None,
                         "max_qty": max_order_qty(inst) if inst else None,  # above it: sent in slices
                         "tick_size": (getattr(inst, "tick_size", 0) or 0.05) if inst else None})  # the page checks prices by it
        v["marks"] = {k: dict(m) for k, m in (a.get("marks") or {}).items()}
        v["legs"], v["seq"] = legs, next(self._seq)  # the page drops a pushed list older than an answer it has had since
        if a["state"] in ("running", "stopped", "exiting") or (a["state"] == "waiting" and any(l["status"] == "open" for l in a["legs"])):
            unknown = any(l["status"] in ("open", "exiting") and self._expired(l) for l in a["legs"])
            v["pnl"] = None if unknown else self._pnl(a)
        return v

    def start_loop(self) -> None:
        self._loop_over.clear()
        threading.Thread(target=self._loop, daemon=True, name=f"algo-engine-{self.desk}").start()

    def _loop(self) -> None:
        while True:
            t0 = _now()
            ready = self.data.ready
            if self.closing and not self._steps and not (ready and any(a["state"] == "exiting" for a in self.algos)):
                break  # a step still under way may turn into an exit, so it's waited for
            try:
                if ready:  # stopping: only the exits already under way go on
                    self.step(("exiting",) if self.closing else ACTIVE)
            except Exception:
                log.exception("algo loop failed")
            time.sleep(max(0.1, self.interval - (_now() - t0)))
        self._loop_over.set()

    def close(self, until: float) -> list[dict]:
        """The server is stopping. Rules are no longer checked; orders already being sent, and exits under way, are
        finished (until then at most). No order is sent or cancelled for it: active algos stay active and go on at the
        next start. Returns those."""
        self.closing = True
        said = False
        while (self._steps or not self._loop_over.is_set()) and _now() < until:
            busy = [a["name"] for a in list(self.algos) if a.get("_busy") or a["state"] == "exiting"]
            if busy and not said:
                said = True
                log.warning("waiting for orders being sent: %s", ", ".join(busy))
            time.sleep(0.05)
        if self.lock.acquire(timeout=3):  # held only by a broker call that hangs
            try:
                self._save()
            finally:
                self.lock.release()
        else:
            log.error("%s algos: a broker call didn't end, so the last changes may not be saved", self.desk)
        return [a for a in self.algos if a["state"] in ACTIVE]
