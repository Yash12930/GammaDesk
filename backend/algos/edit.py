"""What the page sends, checked; create, update, delete, and trying out a formula."""
from __future__ import annotations

import copy
import uuid
from typing import Optional

from .. import baskets
from ..expr.evaluator import ExprError
from ..expr.formula import rule_bool
from .atm import atm_text, clean_atm
from .common import ACTIVE, BUSY, FIRES, MAX_RULE_TIMES, RULE_SETS, SENDS, TRIGGERS, _now, _order_type, _whole, AlgoError
from .migrate import _rule, _trigger, migrate


class Edit:
    def _clean_legs(self, legs: list[dict], mode: str) -> list[dict]:
        store = self.data.instruments
        out, seen = [], set()
        for l in legs or []:
            atm = clean_atm(store, l["atm"]) if l.get("atm") else None
            if atm and l.get("held"):
                raise AlgoError("a held leg is the contract you hold, not ATM or by LTP")
            strike = None
            if atm:  # its contract now; it follows the underlying until entry
                inst, strike = self.atm_contract(atm)
            else:
                inst = store.get(_whole(l.get("token") or 0, "leg instrument"))
            if not inst:
                raise AlgoError(f"unknown instrument {l.get('symbol') or l.get('token')}")
            if inst.kind == "IDX" and mode != "watch":
                raise AlgoError(f"{inst.symbol} is an index and can't be traded")
            held = bool(l.get("held"))
            # an ATM leg may be on another leg's contract now: only what it is at entry counts (_settle_atm)
            key = tuple(atm.values()) if atm and atm.get("op") else (inst.token, held, bool(atm))
            if key in seen:
                raise AlgoError(f"{atm_text(atm) if atm else inst.symbol} is a{' held' if held else ' new'} leg twice; remove one")
            seen.add(key)
            side = str(l.get("side", "BUY")).upper()
            if side not in ("BUY", "SELL"):
                raise AlgoError("leg side must be BUY or SELL")
            lots = _whole(l.get("lots") or 0, f"{inst.symbol}: lots")
            if lots < 1:
                raise AlgoError(f"{inst.symbol}: lots must be at least 1")
            units = lots * inst.lot_size
            if mode == "enter" and atm:
                otype, price, trig = self._atm_order(l, atm_text(atm)), 0.0, 0.0
            elif mode == "enter":
                otype, price, trig = _order_type(l, inst.symbol, getattr(inst, "tick_size", 0) or 0.05)
            else:  # an alert sends nothing
                otype, price, trig = "MARKET", 0.0, 0.0
            out.append({
                "token": inst.token, "symbol": inst.symbol, "exchange": inst.exchange, "kind": inst.kind,
                "lot_size": inst.lot_size, "multiplier": inst.multiplier, "side": side, "lots": lots,
                "name": inst.name, "strike": inst.strike, "expiry": inst.expiry.isoformat() if inst.expiry else None,
                # the entry order's type (exits are always at market)
                "order_type": otype, "price": price, "trigger_price": trig,
                "qty": units if side == "BUY" else -units,
                "entry_price": None, "exit_price": None, "status": "pending",
                "entry_order": None, "exit_order": None, "exit_tries": 0, "note": "",
                # an existing position (picked from your positions): adopted at Start for P&L; its order is still sent
                # as typed (an alert only follows its P&L)
                "held": held,
                "atm": atm, "atm_strike": strike,
            })
        return out

    @staticmethod
    def _atm_order(x: dict, what: str) -> str:
        """The order type on an ATM leg: its price can't be typed, the contract isn't known yet."""
        otype = str(x.get("order_type") or "MARKET").upper()
        if otype not in ("MARKET", "LIMIT"):
            raise AlgoError(f"{what}: an ATM / LTP leg's order is MARKET, or LIMIT at the LTP when it is sent")
        return otype

    def _clean_rules(self, rules: list[dict], mode: str, key: str, legs: list[dict]) -> list[dict]:
        store, out = self.data.instruments, []
        _, label, act, _ = RULE_SETS[key]
        for n, r in enumerate(rules or [], 1):
            what = f"{label.lower()} {n}"
            when = str(r.get("when") or "").strip()
            if not when:
                raise AlgoError(f"{what}: write its condition")
            act = "alert" if mode == "watch" else act
            then = r.get("then") or act
            if then not in (act, *SENDS):
                raise AlgoError(f"{what}: then must be {act}, orders or basket")
            basket = str(r.get("basket") or "") if then == "basket" else ""
            if then == "basket" and not baskets.get(basket):
                raise AlgoError(f"{what}: pick the basket to execute")
            times = _whole(r.get("times") or 1, f"{what}: times")
            if not 1 <= times <= MAX_RULE_TIMES:
                raise AlgoError(f"{what}: it can fire 1 to {MAX_RULE_TIMES} times")
            actions = []
            for x in (r.get("actions") or []) if then == "orders" else []:
                leg = None if x.get("leg") is None else _whole(x["leg"], f"{what}: leg")  # on that leg, whatever its contract
                if leg is not None and not 0 <= leg < len(legs):
                    raise AlgoError(f"{what}: pick the instrument for each order")
                floats = leg is not None and bool(legs[leg].get("atm"))
                if floats and key == "entry_rules":
                    raise AlgoError(f"{what}: an ATM / LTP leg's contract is only set at entry; pick another instrument")
                inst = store.get(legs[leg]["token"] if leg is not None else _whole(x.get("token") or 0, f"{what}: instrument"))
                if not inst:
                    raise AlgoError(f"{what}: pick the instrument for each order")
                if inst.kind == "IDX":
                    raise AlgoError(f"{what}: {inst.symbol} is an index and can't be traded")
                side = str(x.get("side") or "").upper()
                if side not in ("BUY", "SELL", "CLOSE"):
                    raise AlgoError(f"{what}: an order must be BUY, SELL or CLOSE")
                qty = 0
                if side != "CLOSE":
                    qty = _whole(x.get("qty") or 0, f"{what}: quantity of {side} {inst.symbol}")
                    if qty <= 0:
                        raise AlgoError(f"{what}: enter the quantity for {side} {inst.symbol}")
                    if qty % inst.lot_size:
                        raise AlgoError(f"{what}: {inst.symbol} trades in lots of {inst.lot_size}; "
                                        f"{qty} isn't a whole number of lots")
                if floats:
                    otype, price, trig = self._atm_order(x, f"{what}: leg {leg + 1}"), 0.0, 0.0
                else:
                    otype, price, trig = _order_type(x, f"{what}: {inst.symbol}", getattr(inst, "tick_size", 0) or 0.05)
                actions.append({"leg": leg if floats else None, "token": inst.token, "symbol": inst.symbol, "exchange": inst.exchange,
                                "lot_size": inst.lot_size, "tick_size": getattr(inst, "tick_size", 0) or 0.05,
                                "side": side, "qty": qty,
                                "order_type": otype, "price": price, "trigger_price": trig})
            if then == "orders" and not actions:
                raise AlgoError(f"{what}: add at least one order")
            out.append({**_rule(when, then), "name": str(r.get("name") or "")[:60], "times": times,
                        "actions": actions, "basket": basket, "stop": bool(r.get("stop")) and then in FIRES})
        return out

    @staticmethod
    def _shape(body: dict) -> None:
        """Lists of objects where the page sends them, so that what reads them can rely on it."""
        def objects(v, what: str) -> list[dict]:
            if v is not None and not (isinstance(v, list) and all(isinstance(x, dict) for x in v)):
                raise AlgoError(f"{what} must be a list of objects")
            return v or []
        for l in objects(body.get("legs"), "legs"):
            if l.get("atm") and not isinstance(l["atm"], dict):
                raise AlgoError("a leg's atm must be an object")
        for key in RULE_SETS:
            for r in objects(body.get(key), key):
                objects(r.get("actions"), "a rule's actions")
            field = TRIGGERS[key][0]
            if body.get(field) is not None and not isinstance(body[field], dict):
                raise AlgoError(f"{field} must be an object")

    def _clean(self, body: dict, old: Optional[dict] = None) -> dict:
        self._shape(body)
        a = dict(old) if old else {
            "id": uuid.uuid4().hex[:8], "state": "draft", "created": _now(), "legs": [], "log": [],
            "pnl": 0.0, "peak": None, "low": None, "realised": 0.0, "exit_reason": None, "started": None, "ended": None,
            "marks": {}, "_prev": {},
        }
        migrate(a)
        a["name"] = str(body.get("name") or a.get("name") or "Algo")[:60]
        if body.get("description") is not None or "description" not in a:  # the user's note on it
            a["description"] = str(body.get("description") or "").strip()[:2000]
        if body.get("phone") is not None or "phone" not in a:  # ring the phone when a rule is met or something fails
            a["phone"] = bool(body.get("phone"))
        mode = str(body.get("mode") or a.get("mode") or "enter")
        if mode == "monitor":  # the old mode: held legs of an enter algo
            mode = "enter"
            for l in body.get("legs") or []:
                l["held"] = True
        if mode not in ("enter", "watch"):
            raise AlgoError("mode must be enter or watch")
        if old and mode != a.get("mode"):  # an alert never becomes something that sends orders
            raise AlgoError("an alert can't become an algo, nor an algo an alert")
        product = str(body.get("product") or a.get("product") or "NRML").upper()
        if product not in ("NRML", "MIS", "CNC"):
            raise AlgoError("product must be NRML, MIS or CNC")
        # what its orders and exits go by can't change under it
        busy_legs = any(l["status"] in ("open", "entering", "exiting") for l in a["legs"])
        if old and (a["state"] in ACTIVE or busy_legs):
            if product != a.get("product"):
                raise AlgoError("stop the algo and close its legs before changing its product")
        if "legs" in body and body["legs"] is not None:
            editable = a["state"] in ("draft", "done", "stopped") and not any(l["status"] == "open" for l in a["legs"])
            if old and not editable:
                raise AlgoError("legs can't be changed while the algo holds open legs")
            a["legs"] = self._clean_legs(body["legs"], mode)
        a["mode"], a["product"] = mode, product
        for key, (prefix, _, _, join) in RULE_SETS.items():
            if join in body and body[join] is not None:
                if body[join] not in ("or", "and"):
                    raise AlgoError("rules are joined by and / or")
                if body[join] != a.get(join) and a["state"] in ACTIVE:
                    raise AlgoError("stop the algo before changing its rules")
                a[join] = body[join]
            if key in body and body[key] is not None:
                if a["state"] in ACTIVE:
                    raise AlgoError("stop the algo before changing its rules")
                a[key] = self._clean_rules(body[key], mode, key, a["legs"])
                for n in range(MAX_RULE_TIMES):
                    self.ev.reset(f"{a['id']}:{prefix}{n}")
            field = TRIGGERS[key][0]
            if body.get(field) is not None:
                if a["state"] in ACTIVE:
                    raise AlgoError("stop the algo before changing its rules")
                when = str(body[field].get("when") or "").strip()
                if when != a[field]["when"]:  # the same one, if it has been TRUE, still has (Resume goes on with it)
                    a[field] = _trigger(when)
                    self.ev.reset(f"{a['id']}:{field}")
        if mode == "watch":
            a["entry_rules"], a["entry_trigger"] = [], _trigger()
        for r in a["rules"]:  # legs changed without the rules
            if any(x.get("leg") is not None and not (x["leg"] < len(a["legs"]) and a["legs"][x["leg"]].get("atm")) for x in r["actions"]):
                raise AlgoError("a rule's order is on an ATM / LTP leg that was removed; pick its instrument again")
        return a

    def create(self, body: dict) -> dict:
        with self.lock:
            a = self._clean(body)
            self.algos.append(a)
            self._log(a, "Created")
            return self.view(a)

    def update(self, algo_id: str, body: dict) -> dict:
        with self.lock:
            old = self.get(algo_id)
            if old.get("_busy"):
                raise AlgoError(BUSY)
            if old["state"] in ("entering", "exiting"):
                raise AlgoError("wait for the pending orders to finish before editing")
            new = self._clean(body, old)
            # the same dict, edited: nothing holding it (the engine's step) is left with a stale copy
            old.clear()
            old.update(new)
            self._halt(old)
            self._log(old, "Settings updated")
            return self.view(old)

    def delete(self, algo_id: str) -> int:
        """Its number, as a view's: lists pushed before it still have the algo."""
        with self.lock:
            a = self.get(algo_id)
            if a.get("_busy"):
                raise AlgoError(BUSY)
            if a["state"] in ACTIVE:
                raise AlgoError("stop the algo before deleting it")
            self._halt(a)
            self.algos.remove(a)
            self._save()
            return next(self._seq)

    def test(self, algo_id: Optional[str], expr: str, mode: Optional[str] = None, legs: Optional[list] = None) -> dict:
        """The Test button: a formula's value now. In an algo's rule, ALGOPNL() is the algo's own
        while it holds legs; before that (a draft, even unsaved) what they would be if it started now."""
        with self.lock:
            a = next((x for x in self.algos if x["id"] == algo_id), None) if algo_id else None
            key = a["id"] if a else "preview"
            if a and (a["state"] in ACTIVE or any(l["status"] == "open" for l in a["legs"])):
                self._set_vars(a)
                self.ev.algo_vars[key]["marks"] = copy.deepcopy(a["marks"])  # a test begins no top or bottom of its own
            elif a or legs is not None:
                pnl = self._preview_pnl(legs if legs is not None else a["legs"], mode or (a["mode"] if a else "enter"))
                self.ev.algo_vars[key] = {"pnl": pnl, "peak": pnl, "legs": self._leg_refs(legs if legs is not None else a["legs"]), "marks": {},
                                          "gains": [{"open": False, "entry": 0.0, "now": 0.0, "peak": 0.0, "pnl": 0.0, "pnl_peak": 0.0} for _ in (legs if legs is not None else a["legs"])]}
            else:  # not in an algo: none left over from an earlier test
                self.ev.algo_vars.pop(key, None)
            res = self.ev.test(expr, f"{key}:test")
            if res["ok"]:  # every formula here is a rule: TRUE or FALSE, as the engine reads it
                try:
                    res["value"] = rule_bool(res["value"])
                except ExprError as e:
                    res = {"ok": False, "error": e.code, "message": e.message}
            return res

    def _preview_pnl(self, legs: list, mode: str) -> Optional[float]:
        """ALGOPNL() if the algo started now: held legs count the broker's P&L column for their contracts (as
        adopted at Start); new trades and an alert's other legs start at 0."""
        held = [l for l in legs if l.get("held") and l.get("token")]
        if not held:
            return 0.0
        pos = self.ev.positions(max_age=0)
        self.data.subscribe([int(l["token"]) for l in held])
        toks = {int(l["token"]) for l in held}
        toks = {t for t in toks if any(p.get("token") and int(p["token"]) == t and int(p.get("qty") or 0) for p in pos)}
        return round(sum(self._broker_pnl(toks, max_age=0).values()), 2)
