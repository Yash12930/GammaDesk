"""An algo's P&L, its highest and its lowest."""
from __future__ import annotations

from typing import Optional

from .common import ACTIVE


class Pnl:
    def _ltp(self, token: int) -> Optional[float]:
        t = self.hub.latest.get(token)
        return t["ltp"] if t else None

    def _expired(self, l: dict, ask: bool = False) -> Optional[dict]:
        """Of a leg on a paper desk whose contract's expiry day is over: {"price": what it was settled at, None until
        known}. Else None. ask: look for that price."""
        look = getattr(self._get_broker(), "expired", None)
        return look(l, ask) if look else None

    def _leg_ltp(self, l: dict) -> Optional[float]:
        """An expired leg's token has an old price, or another contract's."""
        return None if self._expired(l) else self._ltp(l["token"])

    def _broker_pnl(self, tokens, max_age: float = 3.0) -> dict[int, float]:
        """The broker's P&L column for these contracts (as on Kite's Positions page: today's closed trades in them
        plus what is open), moved on with the live price between position fetches."""
        out = {t: 0.0 for t in tokens}
        for p in self.ev.positions(max_age=max_age):
            t = int(p.get("token") or 0)
            if t not in out:
                continue
            ltp, then = self._ltp(t), p.get("ltp")
            pnl = p.get("pnl")
            if pnl is None:  # paper: it had no price yet
                pnl, then = p.get("realised") or 0.0, p.get("avg_price")
            pnl = float(pnl)
            if ltp is not None and then:
                pnl += (ltp - float(then)) * int(p.get("qty") or 0) * float(p.get("multiplier") or 1)
            out[t] += pnl
        return out

    def _pnl(self, a: dict, max_age: float = 3.0) -> float:
        """Legs adopted from your positions: the broker's P&L column for those contracts. Legs this algo opened:
        from their own fills, at the live price while open."""
        total = a.get("realised", 0.0)
        adopted = {l["token"] for l in a["legs"] if l.get("adopted")}
        for l in a["legs"]:
            if l["status"] in ("open", "exiting") and l["entry_price"] is not None and not l.get("adopted"):
                ltp = self._leg_ltp(l)
                if ltp is not None:
                    total += (ltp - l["entry_price"]) * l["qty"] * l.get("multiplier", 1)
        if adopted:
            total += sum(self._broker_pnl(adopted, max_age).values())
        return round(total, 2)

    def _final_pnl(self, a: dict) -> float:
        """The algo's P&L as it ends, from fresh positions; each adopted leg keeps its broker figure."""
        broker = self._broker_pnl({l["token"] for l in a["legs"] if l.get("adopted")}, max_age=0)
        for l in a["legs"]:
            if l.get("adopted"):
                l["final_pnl"] = round(broker.pop(l["token"], 0.0), 2)
        pnl = self._pnl(a, max_age=0)
        self._mark_low(a, pnl)
        return pnl

    @staticmethod
    def _mark_low(a: dict, pnl: Optional[float]) -> None:
        """The page's Max loss: the lowest P&L since entry, the exit's fills included."""
        if pnl is not None and a.get("low") is not None:
            a["low"] = min(a["low"], pnl)

    def _book(self, a: dict, l: dict, amount: float) -> None:
        """P&L booked on a leg this algo opened (an adopted leg's is in the broker's P&L column already)."""
        if not l.get("adopted"):
            a["realised"] += amount

    def _pnl_complete(self, a: dict) -> Optional[float]:
        """Combined P&L, or None while any open leg has no price yet (a partial sum could trip a rule)."""
        for l in a["legs"]:
            if l["status"] not in ("open", "exiting") or l["entry_price"] is None or self._leg_ltp(l) is not None:
                continue
            if (not l.get("adopted") or self._expired(l)
                    or any(p.get("pnl") is None for p in self.ev.positions() if int(p.get("token") or 0) == l["token"])):
                return None
        return self._pnl(a)

    def _set_vars(self, a: dict) -> None:
        """What ALGOPNL(), TOP(), LEGGAIN() ... see in this algo's formulas (None while a price is missing). What a rule trails
        is followed here too, also while another part of its formula has an error or isn't worked out."""
        pnl = self._pnl_complete(a)
        peak = a.get("peak")
        marks = a.setdefault("marks", {})
        self.ev.algo_vars[a["id"]] = {"pnl": pnl, "peak": None if pnl is None else max(pnl, peak) if peak is not None else pnl,
                                      "legs": self._leg_refs(a["legs"]), "gains": [self._leg_gain(a, l) for l in a["legs"]], "marks": marks}
        if a["state"] not in ACTIVE:
            return
        for k, m in list(marks.items()):
            if m["token"] is not None:
                now = self._ltp(m["token"])
            else:
                r = self.ev.test(k, f"{a['id']}:mark:{k}")
                now = float(r["value"]) if r["ok"] and isinstance(r["value"], (int, float)) else None
            if now is not None:
                m.update(now=now, high=max(m["high"], now), low=min(m["low"], now))

    def _leg_gain(self, a: dict, l: dict) -> Optional[dict]:
        """What a leg has gained since its entry price, in points, and the most it had; pnl: in ₹ for its whole quantity, with
        what was booked as orders cut it, and pnl_peak the most of that. None while it has no price. The best price is kept with the leg."""
        entry, sign = l.get("entry_price"), 1 if l["qty"] > 0 else -1
        if l["status"] not in ("open", "exiting"):
            done = l["status"] == "closed" and entry is not None and l.get("exit_price") is not None
            diff, q = l["exit_price"] - entry if done else 0.0, l.get("exit_qty", l["qty"])
            return {"open": False, "entry": entry or 0.0, "now": diff * (1 if q > 0 else -1), "peak": 0.0, "pnl_peak": 0.0,
                    "pnl": diff * q * l.get("multiplier", 1) + l.get("booked", 0.0) if done else 0.0}
        ltp = self._leg_ltp(l)
        if entry is None or ltp is None:
            return None
        best = l.get("best")
        best = ltp if best is None else max(best, ltp) if sign > 0 else min(best, ltp)
        if a["state"] in ACTIVE:
            l["best"] = best
        rs = lambda px: (px - entry) * l["qty"] * l.get("multiplier", 1) + l.get("booked", 0.0)
        return {"open": l["status"] == "open", "entry": entry, "now": (ltp - entry) * sign, "peak": (best - entry) * sign,
                "pnl": rs(ltp), "pnl_peak": rs(best)}

    @staticmethod
    def _reset_marks(a: dict) -> None:
        """Tops, bottoms and the legs' best prices begin again: at Start, and at entry (the exit rules' are since then)."""
        a["marks"] = {}
        for l in a["legs"]:
            l.pop("best", None)

    def _mark_pnl(self, a: dict) -> None:
        pnl = a["pnl"] = self._pnl(a)
        if self._pnl_complete(a) is not None:
            a["peak"] = pnl if a.get("peak") is None else max(a["peak"], pnl)
            a["low"] = pnl if a.get("low") is None else min(a["low"], pnl)
