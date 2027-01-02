"""Algos saved by older versions."""
from __future__ import annotations

from .common import ACTIVE, _num


def _rule(when: str, then: str) -> dict:
    return {"name": "", "when": when, "then": then, "times": 1, "actions": [], "basket": "", "stop": False,
            "fired": 0, "armed": True, "now": None, "error": None}


def _trigger(when: str = "") -> dict:
    """met: it has been TRUE since Start, so its rules are checked. No formula: no trigger."""
    return {"when": when, "met": False, "now": None, "error": None}


def migrate(a: dict) -> list[str]:
    """Old algos: the built-in entry types and exit rules become custom rules (joined by OR, as before).
    Returns what couldn't be carried over, for the log."""
    lost = []
    a.setdefault("rules", [])
    if a.get("mode") == "watch":  # alerts used to be watch-only algos: "exit" was a notification that ended them
        for r in a["rules"]:
            if r.get("then") == "exit":
                r.update(then="alert", times=1, stop=True)
        if a["state"] not in ("running", "draft"):
            if a["state"] in ACTIVE:
                a["state"] = "stopped"
            for l in a.get("legs") or []:
                if l["status"] == "open":
                    l["status"] = "closed"
    a.setdefault("entry_rules", [])
    a.setdefault("orders", [])
    a.setdefault("marks", {})
    a.setdefault("entry_join", "or")
    a.setdefault("exit_join", "or")
    a.setdefault("entry_trigger", _trigger())
    a.setdefault("exit_trigger", _trigger())
    en, ex = a.pop("entry", None) or {}, a.pop("exits", None) or {}
    t = en.get("type")
    if t == "time" and en.get("time"):
        a["entry_rules"].append(_rule(f'TIME() >= "{en["time"]}"', "enter"))
    elif t in ("cross_above", "cross_below") and en.get("level") not in (None, ""):
        fn = "CROSSUP" if t == "cross_above" else "CROSSDOWN"
        a["entry_rules"].append(_rule(f'{fn}(LTP("{en.get("symbol") or "NIFTY"}"), {_num(en["level"])})', "enter"))
    elif t == "expr" and str(en.get("expr") or "").strip():
        a["entry_rules"].append(_rule(en["expr"].strip(), "enter"))
    elif t in ("pnl_above", "pnl_below") and en.get("pnl") not in (None, ""):
        a["entry_rules"].append(_rule(f'ALGOPNL() {">" if t == "pnl_above" else "<"} {_num(en["pnl"])}', "enter"))
        if en.get("scope") in ("A", "B"):
            lost.append(f"the P&L entry used group {en['scope']} only; it now uses every leg")
    on = lambda k: (ex.get(k) or {}).get("on")
    if on("target"):
        a["rules"].append(_rule(f'ALGOPNL() >= {_num(abs(float(ex["target"]["value"] or 0)))}', "exit"))
    if on("stoploss"):
        a["rules"].append(_rule(f'ALGOPNL() <= -{_num(abs(float(ex["stoploss"]["value"] or 0)))}', "exit"))
    if on("floor"):
        a["rules"].append(_rule(f'ALGOPNL() < {_num(ex["floor"]["value"] or 0)}', "exit"))
    if on("trail"):
        act, tr = _num(ex["trail"]["activate"] or 0), _num(abs(float(ex["trail"]["trail"] or 0)))
        a["rules"].append(_rule(f"AND(ALGOPEAK() >= {act}, ALGOPNL() <= ALGOPEAK() - {tr})", "exit"))
    if on("time") and ex["time"].get("at"):
        a["rules"].append(_rule(f'TIME() >= "{ex["time"]["at"]}"', "exit"))
    if on("spot"):
        sym = ex["spot"].get("symbol") or "NIFTY"
        if ex["spot"].get("above") not in (None, ""):
            a["rules"].append(_rule(f'LTP("{sym}") >= {_num(ex["spot"]["above"])}', "exit"))
        if ex["spot"].get("below") not in (None, ""):
            a["rules"].append(_rule(f'LTP("{sym}") <= {_num(ex["spot"]["below"])}', "exit"))
    if on("expr") and str(ex["expr"].get("expr") or "").strip():
        a["rules"].append(_rule(ex["expr"]["expr"].strip(), "exit"))
    if on("leg_sl"):
        lost.append("the per-leg stop loss was removed")
    if on("compare"):
        lost.append("the group A vs B rule was removed")
    for l in a.get("legs") or []:
        l.pop("group", None)
    return lost
