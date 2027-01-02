"""Checking the entry and exit rules, and what they do once TRUE."""
from __future__ import annotations

from typing import Optional

from .. import baskets
from ..expr.evaluator import LOADING, ExprError
from ..expr.formula import rule_bool
from .common import FIRES, RULE_SETS, SENDS, TRIGGERS, _pick_row, _type_text, AlgoError


class Rules:
    def _leg_refs(self, legs: list) -> list[Optional[str]]:
        """What LEG(1), LEG(2) ... are: each leg's contract now."""
        insts = [None if self._expired(l) else self.data.instruments.get(int(l.get("token") or 0)) for l in legs]
        return [f"{i.exchange}:{i.symbol}" if i else None for i in insts]

    def _rule_value(self, a: dict, owner: str, label: str, r: dict, dry: bool = False) -> Optional[bool]:
        """A rule's (or trigger's) own condition now: True / False, or None while it can't be worked out (reason in
        r['error']). A result that isn't TRUE / FALSE (a number) is an error, never "non-zero is TRUE"."""
        try:
            v = rule_bool(self.ev.evaluate(r["when"], f"{a['id']}:{'check' if dry else ''}{owner}"))
            r.update(now=v, error=None)
            return v
        except ExprError as e:
            err = "waiting for prices" if e.code == LOADING else f"{e.code} {e.message}"
            if err != r.get("error") and e.code != LOADING and not dry:
                self._log(a, f"{label}: {err}", "warn")
            r.update(now=None, error=err)
            return None

    @staticmethod
    def _untriggered(a: dict, key: str) -> bool:
        """Whether a list has a trigger that hasn't been TRUE yet."""
        t = a[TRIGGERS[key][0]]
        return bool(t["when"]) and not t["met"]

    def _triggered(self, a: dict, key: str, dry: bool = False) -> bool:
        """Whether a list's rules are checked now: it has no trigger, or the trigger is TRUE or has been (once is enough).
        What its rules trail (TOP() ...) begins at that moment."""
        if not self._untriggered(a, key):
            return True
        field, label = TRIGGERS[key]
        t, label = a[field], "Trigger" if a["mode"] == "watch" else label
        self._set_vars(a)
        if not self._rule_value(a, field, label, t, dry):
            return False
        if not dry:
            t["met"] = True
            a["marks"] = {}
            self._log(a, f"{label} is TRUE: {t['when']}" + ("; checking the rules" if a[key] else ""))
        return True

    def _rule_values(self, a: dict, key: str, dry: bool = False) -> list[Optional[bool]]:
        """Every rule of a list, each evaluated once; None, and not evaluated, until its trigger has been TRUE. Joined by
        AND, each rule's value is the AND of all of them (None while any can't be worked out); by OR, each is its own."""
        if not self._triggered(a, key, dry):
            return [None] * len(a[key])
        self._set_vars(a)
        prefix, label, _, _ = RULE_SETS[key]
        vals = [self._rule_value(a, f"{prefix}{n}", f"{label} {n + 1}", r, dry) for n, r in enumerate(a[key])]
        if a.get(RULE_SETS[key][3]) == "and" and vals:
            v = None if any(x is None for x in vals) else all(vals)
            vals = [v] * len(vals)
        return vals

    def _exit_hit(self, a: dict) -> Optional[str]:
        """While entering: why a rule that exits is TRUE now, else None (order / basket rules wait for entry)."""
        if not self._triggered(a, "rules") or not any(r["then"] == "exit" for r in a["rules"]):
            return None
        vals = self._rule_values(a, "rules")
        every = a.get("exit_join") == "and" and len(a["rules"]) > 1
        for n, (r, v) in enumerate(zip(a["rules"], vals)):
            if v and r["then"] == "exit":
                return f"all {len(vals)} exit rules are TRUE" if every else f"Exit rule {n + 1} is TRUE: {r['when']}"
        return None

    def _fire(self, a: dict, key: str, vals: list[Optional[bool]], force: bool = False) -> Optional[str]:
        """Act on the rules that are TRUE: send their orders / baskets (armed ones, up to N times). Returns
        "stop: <why>" to stop the algo, or "<enter|exit>: <why>" when a rule that enters / exits is TRUE.
        force (Square off): every rule is TRUE now and fires once more, armed or not, even past N times."""
        _, rule_label, act, join = RULE_SETS[key]
        if a["mode"] == "watch":
            return self._alert(a, vals)
        every = a.get(join) == "and" and len(a[key]) > 1
        hit = None
        exits = any(v and r["then"] == act for r, v in zip(a[key], vals))
        for n, (r, v) in enumerate(zip(a[key], vals)):
            label = f"{rule_label} {n + 1}" + (f" ({r['name']})" if r.get("name") else "")
            if r["then"] == act:
                if v and not hit:
                    hit = (f"{act}: {rule_label.lower()}s set TRUE by square off" if force else
                           f"{act}: all {len(a[key])} {rule_label.lower()}s are TRUE" if every else f"{act}: {label} is TRUE: {r['when']}")
                continue
            if not force:
                if r["fired"] >= r["times"] or v is None:
                    continue
                if not v:
                    r["armed"] = True  # FALSE again: it may fire again, if it has times left
                    continue
                if not r["armed"]:
                    continue
            r["armed"] = False
            r["fired"] += 1
            times = f" (time {r['fired']} of {r['times']})" if r["times"] > 1 else ""
            self._log(a, f"{label} set TRUE by square off{times}" if force else f"{label} is TRUE: {r['when']}{times}",
                      "warn", notify="condition")
            self._send_rule(a, r, label, watch=act == "exit" and not (force or exits or r.get("stop")))
            self._check(a)
            why = a.pop("_exit_why", None)
            if why:
                return f"exit: {why}"
            if r.get("stop"):
                return f"stop: {label} stops the algo"
        return hit

    def _alert(self, a: dict, vals: list[Optional[bool]]) -> Optional[str]:
        """An alert's rules that are TRUE: one notification each, or one for all when they are joined by AND.
        Never sends an order. Returns "stop: <why>" when a rule that ends the alert fired."""
        every = a.get("exit_join") == "and" and len(a["rules"]) > 1
        fired = []
        for n, (r, v) in enumerate(zip(a["rules"], vals)):
            if r["fired"] >= r["times"] or v is None:
                continue
            if not v:
                r["armed"] = True  # FALSE again: it may notify again, if it has times left
            elif r["armed"]:
                r["armed"] = False
                r["fired"] += 1
                fired.append((n, r))
        if not fired:
            return None
        texts = []
        for n, r in fired:
            label = f"Rule {n + 1}" + (f" ({r['name']})" if r.get("name") else "")
            times = f" (time {r['fired']} of {r['times']})" if r["times"] > 1 else ""
            names = f". Not sent: {self._names_orders(r)}" if r["then"] in SENDS else ""
            texts.append((label if every else f"{label} is TRUE") + f": {r['when']}{times}{names}")
        for t in [f"All {len(a['rules'])} rules are TRUE. " + "; ".join(texts)] if every else texts:
            self._log(a, t, "alert", notify="condition")
        return "stop: the alert has fired" if any(r.get("stop") for _, r in fired) else None

    def _send_rule(self, a: dict, r: dict, label: str, watch: bool = False) -> None:
        """A TRUE rule's orders or basket, as one batch. A basket with an item no longer listed sends nothing. watch: a
        rule that exits, TRUE meanwhile, ends it.
        Product: a basket's item its own; an order on one of the legs that leg's; any other order the algo's."""
        actions = r["actions"] if r["then"] == "orders" else self._basket_actions(a, r, label)
        if not actions:
            return
        gone = [x["symbol"] for x in actions if r["then"] == "orders" and self._expired(x)]
        if gone:
            self._log(a, f"{label}: nothing sent: {', '.join(gone)} expired", "error")
            return
        todo, pos = [], None
        for x in actions:
            leg = self._leg_for(a, x["token"])
            prod = (self._prod(a, leg) if leg is not None and r["then"] == "orders"
                    else self._prod(a, x))
            side, qty = x["side"], x["qty"]
            if side == "CLOSE":  # whatever is held of it now (in that product)
                if pos is None:
                    try:
                        pos = self.ev.positions(max_age=0, strict=True)
                    except Exception as e:
                        self._log(a, f"{label}: could not read positions ({getattr(e, 'detail', None) or e}); "
                                     "none of its orders sent", "error")
                        return
                rows = [p for p in pos if p.get("token") and int(p["token"]) == x["token"] and int(p.get("qty") or 0)]
                if leg is None and rows:  # not a leg: the row in the algo's product, else the largest
                    prod = str(_pick_row(rows, prod).get("product") or prod).upper()
                held = sum(int(p["qty"]) for p in rows if str(p.get("product") or prod).upper() == prod)
                if not held:
                    self._log(a, f"{label}: no open {prod} position in {x['symbol']} to close; skipped", "warn")
                    continue
                side, qty = ("SELL" if held > 0 else "BUY"), abs(held)
            # it updates the leg when it fills only if it is in the leg's product (else it isn't that position)
            link = leg if leg is not None and leg["status"] == "open" and self._prod(a, leg) == prod else None
            todo.append(({**x, "product": prod}, side, qty, link))
        if not todo:
            return
        orders, rows = [], []
        for x, side, qty, link in todo:
            at_ltp = x.get("leg") is not None and x["order_type"] == "LIMIT"  # on an ATM leg: at the LTP as it is sent
            if at_ltp:
                try:
                    x["price"] = self._limit_at(x, side, self._ltp_now(a, [x["token"]]))
                except AlgoError as e:
                    self._log(a, f"{label}: nothing sent: {e}", "error")
                    return
            orders.append(self._order_out(x, side, qty, x["product"], at_ltp))
            rows.append({"id": [], "rule": label, "side": side, "qty": qty, "symbol": x["symbol"], "token": x["token"],
                         "product": x["product"], "leg": next((k for k, l in enumerate(a["legs"]) if l is link), None),
                         "status": "sending", "keep": bool(r.get("stop"))})  # a stopping rule's orders aren't cancelled
        a["orders"] = (a.get("orders") or [])[-200 + len(rows):] + rows

        def changed(now: list[dict]) -> None:
            for o, x in zip(rows, now):
                o["id"] = x["order_ids"]
        res = self._together(a, orders, label, watch, changed)
        gone = []
        for (x, side, qty, link), o, got in zip(todo, rows, res["rows"] or [None] * len(rows)):
            ids = got["order_ids"] if got else []
            if not ids and not (got and got["left"]):
                gone.append(o)
            elif res["outcome"] == "placed" or got["status"] == "unknown":
                o.update(id=ids, qty=got["sent"], status="sent")  # followed until it fills (_track_rule_orders)
            else:
                sign = 1 if side == "BUY" else -1
                o.update(id=ids, qty=got["left"] or qty, price=got["avg_price"],
                         status="filled" if got["left"] else "reversed" if got["reversed"] else "cancelled")
                if link is not None and link["entry_price"] is not None:
                    self._book(a, link, self._round_trip(got, sign, link))
                    if got["left"] and link["status"] == "open":
                        self._apply_delta(a, link, float(got["avg_price"] or self._ltp(x["token"]) or 0), sign * got["left"])
        a["orders"] = [o for o in a["orders"] if not any(o is g for g in gone)]

    def _names_orders(self, r: dict) -> str:
        """What a rule's orders / basket are, in words, for an alert."""
        if r["then"] == "orders":
            return ", ".join((f"close {x['symbol']}" if x["side"] == "CLOSE" else f"{x['side']} {x['qty']} {x['symbol']}")
                                        + _type_text(x) for x in r["actions"])
        b = baskets.get(r.get("basket") or "")
        if not b:
            return "a basket that was deleted"
        name = lambda k: getattr(self.data.instruments.by_key.get(k), "symbol", None) or k
        items = [f"{it['side']} {it['qty']} {name(it['key'])}" for it in sorted(b["items"], key=lambda x: x["side"] != "BUY")]
        return f"basket {b['name']}: " + (", ".join(items) or "no orders")

    @staticmethod
    def _sends_left(rules: list[dict]) -> bool:
        return any(r["then"] in FIRES and r["fired"] < r["times"] for r in rules)

    def _basket_actions(self, a: dict, r: dict, label: str) -> list[dict]:
        """The orders of a rule's basket as it is now (buys first), as rule actions with their own order details.
        All or nothing: if any of its instruments is no longer listed, none is sent."""
        try:
            b = baskets.get(r.get("basket") or "")
        except OSError as e:
            self._log(a, f"{label}: could not read the baskets ({e}); nothing sent", "error")
            return []
        if not b:
            self._log(a, f"{label}: its basket was deleted; nothing sent", "error")
            return []
        gone = [it["key"] for it in b["items"] if not self.data.instruments.by_key.get(it["key"])]
        if gone:
            self._log(a, f"{label}: basket {b['name']} not sent: {', '.join(gone)} not listed any more", "error")
            return []
        self._log(a, f"{label}: executing basket {b['name']} ({len(b['items'])} order(s))")
        out = []
        for it in sorted(b["items"], key=lambda x: x["side"] != "BUY"):
            inst = self.data.instruments.by_key.get(it["key"])
            out.append({"token": inst.token, "symbol": inst.symbol, "exchange": inst.exchange, "lot_size": inst.lot_size,
                        "side": it["side"], "qty": it["qty"], "order_type": it["order_type"], "price": it["price"],
                        "trigger_price": it["trigger_price"], "product": it["product"]})
        return out
