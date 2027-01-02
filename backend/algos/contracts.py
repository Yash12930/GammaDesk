"""Which contract an ATM / LTP leg is, and the price its order goes out at."""
from __future__ import annotations

import re
from typing import Optional

from .atm import _to_tick, atm_chain, atm_pick, atm_text, price_pick
from .common import CHAIN_WAIT, FRESH_SECONDS, RULE_SETS, TRIGGERS, _now, AlgoError, log


class Contracts:
    def atm_contract(self, x: dict):
        """(contract, ATM strike) of an ATM leg's definition now; the underlying's price is asked for if it isn't
        streaming yet. An LTP leg's: (contract, its strike), from the prices of all its strikes."""
        chain, und = atm_chain(self.data.instruments, x)
        if x.get("op"):
            toks = [i.token for i in chain.values()]
            self.data.subscribe(toks)
            new = [t for t in toks if self._ltp(t) is None and _now() - self._chain_at.get(t, 0) > 60]
            if new:
                try:
                    self.data.quotes(new)
                except Exception as e:
                    log.warning("quotes of the %s strikes failed: %s", x["name"], e)
                self._chain_at.update(dict.fromkeys(new, _now()))
            return self._pick_price(x, chain)
        self.data.subscribe([und.token])
        if self._ltp(und.token) is None:
            try:
                self.data.quotes([und.token])
            except Exception as e:
                log.warning("quote of %s failed: %s", und.symbol, e)
        return atm_pick(x, chain, self._ltp(und.token))

    def _pick_price(self, x: dict, chain: dict, ltp: Optional[dict] = None, strict: bool = False):
        ltp = {i.token: self._ltp(i.token) for i in chain.values()} if ltp is None else ltp
        return price_pick(x, chain, ltp, lambda t: self.hub.latest.get(t) or {}, strict)

    def _set_contract(self, a: dict, n: int, inst, strike: float) -> None:
        """Leg n is on this contract now, and with it the rule orders on that leg."""
        l = a["legs"][n]
        units = l["lots"] * inst.lot_size
        l.update(token=inst.token, symbol=inst.symbol, exchange=inst.exchange, kind=inst.kind, lot_size=inst.lot_size,
                 name=inst.name, strike=inst.strike, expiry=inst.expiry.isoformat(),
                 multiplier=inst.multiplier, qty=units if l["side"] == "BUY" else -units, atm_strike=strike)
        for key, (prefix, _, _, _) in RULE_SETS.items():
            for k, r in enumerate(a[key]):
                for x in r["actions"]:
                    if x.get("leg") == n:
                        x.update(token=inst.token, symbol=inst.symbol, exchange=inst.exchange, lot_size=inst.lot_size,
                                 tick_size=getattr(inst, "tick_size", 0) or 0.05)
                if re.search(r"\bLEG\s*\(", r["when"], re.I):  # a crossing of one contract's price to another's isn't one
                    self.ev.reset(f"{a['id']}:{prefix}{k}")
        for field, _ in TRIGGERS.values():
            if re.search(r"\bLEG\s*\(", a[field]["when"], re.I):
                self.ev.reset(f"{a['id']}:{field}")
        for k in [k for k, m in (a.get("marks") or {}).items() if m["token"] is None and re.search(r"\bLEG\s*\(", k, re.I)]:
            del a["marks"][k]  # nor is its top the other one's

    def _follow_atm(self, a: dict) -> None:
        """Until entry, ATM legs follow the underlying and LTP legs their strikes' prices (streamed prices only;
        without them they stay as they are)."""
        if a.get("_busy") or a["state"] not in ("draft", "waiting", "stopped", "done"):
            return
        for n, l in enumerate(a["legs"]):
            if not l.get("atm") or l["status"] != "pending":
                continue
            try:
                chain, und = atm_chain(self.data.instruments, l["atm"])
                if l["atm"].get("op"):
                    toks = [i.token for i in chain.values()]
                    if a["state"] != "waiting" and not self.data.has_room(len(toks)):
                        continue
                    self.data.subscribe(toks)
                    # not by some of the strikes only: the first prices are still coming in
                    if any(self._ltp(t) is None and _now() - self._chain_at.setdefault(t, _now()) < CHAIN_WAIT for t in toks):
                        continue
                    inst, strike = self._pick_price(l["atm"], chain)
                else:
                    self.data.subscribe([und.token])
                    inst, strike = atm_pick(l["atm"], chain, self._ltp(und.token))
            except AlgoError:
                continue
            if inst.token != l["token"] or strike != l.get("atm_strike"):
                self._set_contract(a, n, inst, strike)
                self.data.subscribe([inst.token])

    def _ltp_now(self, a: dict, tokens: list[int]) -> dict[int, float]:
        """LTPs to send orders by: a tick of the last seconds, else a quote asked for now (without holding the
        engine lock), else the last tick if it is streamed and the feed is up. A token without one is left out."""
        streamed = {t for t in tokens if self.data.is_streaming(t)}
        self.data.subscribe(tokens)
        tick = lambda t: self.hub.latest.get(t) or {}
        old = [t for t in dict.fromkeys(tokens) if _now() - tick(t).get("ts", 0) > FRESH_SECONDS]
        got = {}
        a["_quotes_failed"] = False
        if old:
            gen = a.get("_gen", 0)
            a["_busy"] = True
            self.lock.release()
            try:
                got = self.data.quotes(old) or {}
            except Exception as e:
                log.warning("quotes at entry failed: %s", e)
                a["_quotes_failed"] = True
            finally:
                self.lock.acquire()
                a["_busy"] = False
            if a.get("_gen", 0) != gen:
                a["_stale"] = True
            self._check(a)
        out = {}
        for t in tokens:
            p = (got.get(t) or {}).get("ltp") if t in old else None
            if not p and (t not in old or (t in streamed and not self.data.feed_down_since)):
                p = tick(t).get("ltp")
            if p:
                out[t] = float(p)
        return out

    def _settle_atm(self, a: dict) -> bool:
        """Right before entry: every ATM / LTP leg's contract by the prices now, and its LIMIT price.
        False (nothing sent, the algo stopped) if one can't be worked out."""
        todo = [(n, l) for n, l in enumerate(a["legs"]) if l.get("atm") and l["status"] == "pending"]
        if not todo:
            return True
        try:
            chains = {n: atm_chain(self.data.instruments, l["atm"]) for n, l in todo}
            want = {n: [i.token for i in chains[n][0].values()] if l["atm"].get("op") else [chains[n][1].token] for n, l in todo}
            now = self._ltp_now(a, list(dict.fromkeys(t for toks in want.values() for t in toks)))
            for n, l in todo:
                chain, und = chains[n]
                if l["atm"].get("op"):
                    # a strike whose price couldn't be read might be the one (an LTP of 0: never traded)
                    if a["_quotes_failed"] and any(t not in now and self._ltp(t) != 0 for t in want[n]):
                        raise AlgoError(f"{atm_text(l['atm'])}: the prices of its strikes couldn't be read")
                    inst, strike = self._pick_price(l["atm"], chain, now, strict=True)
                    by = f"LTP {now[inst.token]:,.2f}"
                else:
                    inst, strike = atm_pick(l["atm"], chain, now.get(und.token))
                    by = f"{und.symbol} at {now[und.token]:,.2f}"
                self._set_contract(a, n, inst, strike)
                self._log(a, f"Leg {n + 1}: {atm_text(l['atm'])} is {inst.symbol} ({by})", save=False)
            new = [l["symbol"] for l in a["legs"] if not l.get("held")]
            twice = next((s for s in new if new.count(s) > 1), None)
            if twice:
                raise AlgoError(f"{twice} came out as two legs")
            ltp = self._ltp_now(a, [l["token"] for _, l in todo])  # MARKET too: the paper broker fills at the LTP
            for _, l in todo:
                if l["order_type"] == "LIMIT":
                    l["price"] = self._limit_at(l, l["side"], ltp)
        except AlgoError as e:
            self._set_stopped(a, f"Entry not sent: {e}. Algo stopped", "error")
            return False
        return True

    def _limit_at(self, x: dict, side: str, ltp: dict[int, float]) -> float:
        inst = self.data.instruments.get(x["token"])
        p = _to_tick(ltp.get(x["token"]) or 0, getattr(inst, "tick_size", 0) or 0.05, side)
        if p <= 0:
            raise AlgoError(f"no price for {x['symbol']}, for its LIMIT order")
        return p
