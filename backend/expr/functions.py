"""Built-in functions for custom conditions. Each takes (ctx, args) with args already evaluated (ranges arrive as lists).

ctx gives access to live data: ctx.inst(x), ctx.tick(inst), ctx.candles(inst, interval),
ctx.position(inst), ctx.state (per call-site memory for CROSSUP / LATCH / PREV).
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Callable

from .. import config
from ..greeks import IST, greeks, implied_vol, now_ist, years_to_expiry
from ..forward import current_rate, forward, parity_tokens
from . import bars
from .formula import SheetError, to_bool, to_num, to_str

FUNCS: dict[str, dict] = {}


def fn(name: str, sig: str, desc: str, cat: str, nargs: tuple[int, int]):
    def deco(f: Callable):
        FUNCS[name] = {"f": f, "sig": sig, "desc": desc, "cat": cat, "min": nargs[0], "max": nargs[1]}
        return f
    return deco


def params(sig: str) -> list[dict]:
    """What a function takes, from its signature: name, kind (inst | underlying | interval | choice | any | num | formula;
    any: an instrument or a formula),
    choices, whether it is optional, its default, and whether it repeats."""
    out = []
    for p in filter(None, (x.strip() for x in sig[sig.index("(") + 1:-1].split(","))):
        name, _, default = p.strip("[]").partition("=")
        kind = ("inst" if name in ("symbol", "option_symbol") else "any" if name == "anything" else name if name in ("underlying", "interval")
                else "choice" if "|" in name else "num" if name in NUMBERS else "formula")
        out.append({"name": name.rstrip("."), "kind": kind, "choices": name.split("|") if kind == "choice" else [],
                    "optional": p[0] == "[", "default": default, "repeats": name.endswith("...")})
    return out


NUMBERS = ("strike", "period", "steps", "expiry_n", "n", "back", "seconds", "digits", "decimals", "step", "level",
           "amount", "trail", "after_profit", "reach", "lock", "every", "raise_by", "leg", "gain", "loss",
           "fall", "rise", "after_rise", "after_fall", "up", "down")


def text_kind(name: str, n: int) -> str:
    """The kind of a function's n-th argument when it can be a name, an interval or a choice, which need no quotes; else ""."""
    spec = FUNCS.get(name)
    if not spec:
        return ""
    if "params" not in spec:
        spec["params"] = params(spec["sig"])
    kind = spec["params"][n]["kind"] if n < len(spec["params"]) else ""
    return kind if kind in ("inst", "underlying", "interval", "choice", "any") else ""


def flat(args: list) -> list:
    out = []
    for a in args:
        if isinstance(a, list):
            out.extend(flat(a))
        else:
            out.append(a)
    return out


def nums(args: list) -> list[float]:
    """Numbers among the arguments; blanks and text inside ranges are skipped, as in Excel."""
    out = []
    for a in args:
        if isinstance(a, list):
            out.extend(to_num(v) for v in flat(a) if v is not None and not isinstance(v, str))
        else:
            out.append(to_num(a))
    return out


def _interval(v: Any) -> bars.Interval:
    try:
        return bars.parse(f"{v:g}" if isinstance(v, float) else to_str(v))
    except ValueError as e:
        raise SheetError("#VALUE!", f"{e} (got {to_str(v)})")


def _period(v: Any, lo: int = 1, hi: int = 2000) -> int:
    n = int(to_num(v))
    if not lo <= n <= hi:
        raise SheetError("#VALUE!", f"period must be between {lo} and {hi}")
    return n


# ---------------------------------------------------------------- market data
def _tick_field(field: str):
    def f(ctx, a):
        t = ctx.tick(ctx.inst(a[0]))
        v = t.get(field)
        if v is None:
            raise SheetError("#N/A", f"no {field} for this instrument")
        if not v and field in ("open", "high", "low"):  # sent as 0 until the first trade
            raise SheetError("#N/A", "no trade today")
        return float(v)
    return f


for _name, _field, _desc in [
    ("LTP", "ltp", "Last traded price"), ("OPEN", "open", "Today's open"), ("HIGH", "high", "Today's high"),
    ("LOW", "low", "Today's low"), ("CLOSE", "close", "Previous day's close"), ("VOLUME", "volume", "Today's volume"),
    ("OI", "oi", "Open interest"),
    ("CHG", "change", "Change vs previous close (points)"), ("CHGPCT", "change_pct", "Change vs previous close (%)"),
]:
    fn(_name, f'{_name}(symbol)', _desc, "Market data", (1, 1))(_tick_field(_field))


def _since_open(pct: bool):
    def f(ctx, a):
        t = ctx.tick(ctx.inst(a[0]))
        if not t.get("open"):
            raise SheetError("#N/A", "no trade today")
        d = t["ltp"] - t["open"]
        return d / t["open"] * 100 if pct else d
    return f


fn("INTRACHG", "INTRACHG(symbol)", "Change from today's open (points)", "Market data", (1, 1))(_since_open(False))
fn("INTRACHGPCT", "INTRACHGPCT(symbol)", "Change from today's open (%)", "Market data", (1, 1))(_since_open(True))


# the rest of Kite's quote. A price or an OI of 0 means there is none; a quantity of 0 is a quantity
def _more_field(key: str, none: str):
    def f(ctx, a):
        v = ctx.more(ctx.inst(a[0]), key)
        if v is None or (not v and not key.endswith("_qty")):
            raise SheetError("#N/A", none)
        return float(v)
    return f


for _name, _field, _desc, _none in [
    ("TOTALBUY", "buy_qty", "Total buy quantity: every pending buy order in the market", "no total buy quantity"),
    ("TOTALSELL", "sell_qty", "Total sell quantity: every pending sell order in the market", "no total sell quantity"),
    ("LTQ", "ltq", "Quantity of the last trade", "no trade today"),
    ("ATP", "atp", "Average traded price today (VWAP), from the exchange", "no trade today"),
    ("OIHIGH", "oi_high", "Highest open interest today", "no open interest"),
    ("OILOW", "oi_low", "Lowest open interest today", "no open interest"),
    ("UPPERCIRCUIT", "circuit_high", "Upper circuit limit", "no circuit limit"),
    ("LOWERCIRCUIT", "circuit_low", "Lower circuit limit", "no circuit limit"),
]:
    fn(_name, f"{_name}(symbol)", _desc, "Market data", (1, 1))(_more_field(_field, _none))


@fn("LTT", "LTT(symbol)", "Time of the last trade today (IST); compared with H:MM or H:MM:SS", "Market data", (1, 1))
def _ltt(ctx, a):
    at = datetime.fromtimestamp(ctx.more(ctx.inst(a[0]), "ltt") or 0, IST)
    if at.date() != now_ist().date():
        raise SheetError("#N/A", "no trade today")
    return at.strftime("%H:%M:%S")


def _depth(side: str, part: int):
    def f(ctx, a):
        n = int(to_num(a[1])) if len(a) > 1 else 1
        if not 1 <= n <= 5:
            raise SheetError("#VALUE!", "level must be 1 to 5")
        rows = ctx.more(ctx.inst(a[0]), side) or []
        v = rows[n - 1][part] if n <= len(rows) else 0
        if not v and part == 0:
            raise SheetError("#N/A", f"no {'buyer' if side == 'bids' else 'seller'} at level {n}")
        return float(v)
    return f


for _name, _side, _part, _desc in [
    ("BID", "bids", 0, "Buy price in the market depth"), ("ASK", "asks", 0, "Sell price in the market depth"),
    ("BIDQTY", "bids", 1, "Quantity at that buy price"), ("ASKQTY", "asks", 1, "Quantity at that sell price"),
    ("BIDORDERS", "bids", 2, "Number of orders at that buy price"), ("ASKORDERS", "asks", 2, "Number of orders at that sell price"),
]:
    fn(_name, f"{_name}(symbol, [level=1])", f"{_desc}; level 1 = best, to 5", "Market data", (1, 2))(_depth(_side, _part))


@fn("LOTSIZE", "LOTSIZE(symbol)", "Lot size of an instrument", "Market data", (1, 1))
def _lotsize(ctx, a):
    return float(ctx.inst(a[0]).lot_size)


# ---------------------------------------------------------------- options & futures
def _expiry(ctx, und: str, n: int):
    exps = ctx.store.expiries(und)
    if not exps:
        raise SheetError("#N/A", f"no options listed for {und}")
    if not 0 <= n < len(exps):
        raise SheetError("#N/A", f"{und} has {len(exps)} expiries")
    return exps[n]


def _und(v) -> str:
    return to_str(v).strip().upper()


@fn("ATM", "ATM(underlying, [steps=0], [expiry_n=0])",
    "At-the-money strike; steps moves up/down the strike ladder", "Options", (1, 3))
def _atm(ctx, a):
    und = _und(a[0])
    steps = int(to_num(a[1])) if len(a) > 1 else 0
    exp = _expiry(ctx, und, int(to_num(a[2])) if len(a) > 2 else 0)
    spot_inst = ctx.store.spot(und) or (ctx.store.futures(und) or [None])[0]
    if not spot_inst:
        raise SheetError("#N/A", f"no spot price for {und}")
    spot = ctx.tick(spot_inst)["ltp"]
    strikes = sorted(ctx.store.chain(und, exp))
    i = min(range(len(strikes)), key=lambda k: abs(strikes[k] - spot)) + steps
    if not 0 <= i < len(strikes):
        raise SheetError("#N/A", "strike outside the listed range")
    return strikes[i]


@fn("OPT", "OPT(underlying, strike, CE|PE, [expiry_n=0])",
    "Trading symbol of an option. expiry_n 0 = nearest expiry, 1 = next ...", "Options", (3, 4))
def _opt(ctx, a):
    und, strike, kind = _und(a[0]), to_num(a[1]), to_str(a[2]).upper()
    if kind not in ("CE", "PE"):
        raise SheetError("#VALUE!", "option type must be CE or PE")
    exp = _expiry(ctx, und, int(to_num(a[3])) if len(a) > 3 else 0)
    leg = ctx.store.chain(und, exp).get(strike, {}).get(kind)
    if not leg:
        raise SheetError("#N/A", f"{und} {strike:g} {kind} not listed for {exp}")
    return f"{leg.exchange}:{leg.symbol}"


@fn("FUT", "FUT(underlying, [n=0])", "Trading symbol of the n-th future (0 = near month)", "Options", (1, 2))
def _fut(ctx, a):
    und = _und(a[0])
    n = int(to_num(a[1])) if len(a) > 1 else 0
    futs = ctx.store.futures(und)
    if not 0 <= n < len(futs):
        raise SheetError("#N/A", f"no future #{n} for {und}")
    return f"{futs[n].exchange}:{futs[n].symbol}"


@fn("EXPIRY", "EXPIRY(underlying, [n=0])", "Option expiry date (YYYY-MM-DD); n 0 = nearest", "Options", (1, 2))
def _expiry_fn(ctx, a):
    return _expiry(ctx, _und(a[0]), int(to_num(a[1])) if len(a) > 1 else 0).isoformat()


@fn("DTE", "DTE(symbol)", "Days to expiry of an option or future (fractional, to 15:30 IST)", "Options", (1, 1))
def _dte(ctx, a):
    inst = ctx.inst(a[0])
    if not inst.expiry:
        raise SheetError("#VALUE!", "instrument has no expiry")
    return years_to_expiry(inst.expiry, exchange=inst.exchange) * 365


def _greek(name: str):
    def f(ctx, a):
        inst = ctx.inst(a[0])
        if inst.kind not in ("CE", "PE"):
            raise SheetError("#VALUE!", f"{name} needs an option")
        und, is_fut = ctx.store.option_underlying(inst)
        if not und:
            raise SheetError("#N/A", f"no underlying price for {inst.name}")
        q = ctx.tick(inst)
        bid, ask = q.get("bid"), q.get("ask")
        ref = (bid + ask) / 2 if bid and ask and ask >= bid else q["ltp"]
        t = years_to_expiry(inst.expiry, exchange=inst.exchange)
        r = current_rate()
        s = ctx.tick(und)["ltp"]
        if not is_fut:  # priced off the market's forward for that expiry, like the option chain (forward.py)
            chain = ctx.store.chain(inst.name, inst.expiry)
            ctx.ev.data.subscribe(parity_tokens(chain, s, t, r))
            s, _ = forward(ctx.store, lambda x: ctx.ev.hub.latest.get(x.token), inst.name, inst.expiry, s, t, r, chain)
        spot = s * math.exp(-r * t)  # Black-76: Black-Scholes on the discounted forward
        iv = implied_vol(ref, spot, inst.strike, t, r, inst.kind == "CE")
        if iv is None:
            raise SheetError("#N/A", "implied volatility not solvable at this price")
        if name == "IV":
            return iv * 100
        return greeks(spot, inst.strike, t, r, iv, inst.kind == "CE")[name.lower()]
    return f


for _g, _d in [("IV", "Implied volatility (%)"), ("DELTA", "Delta"), ("GAMMA", "Gamma"),
               ("THETA", "Theta per day (premium points)"), ("VEGA", "Vega per 1 vol point")]:
    fn(_g, f"{_g}(option_symbol)", _d, "Options", (1, 1))(_greek(_g))


# ---------------------------------------------------------------- indicators
@fn("SMA", "SMA(symbol, interval, period)", "Simple moving average of closes. interval: any number of m, h, D, W or mo (minutes, hours, days, weeks, months)", "Indicators", (3, 3))
def _sma(ctx, a):
    n = _period(a[2])
    closes = [c["close"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), n)]
    if len(closes) < n:
        raise SheetError("#N/A", f"need {n} candles, have {len(closes)}")
    return sum(closes[-n:]) / n


def ema_series(values: list[float], n: int) -> list[float]:
    k = 2 / (n + 1)
    out = [sum(values[:n]) / n]
    for v in values[n:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


@fn("EMA", "EMA(symbol, interval, period)", "Exponential moving average of closes", "Indicators", (3, 3))
def _ema(ctx, a):
    n = _period(a[2])
    closes = [c["close"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), 4 * n)]
    if len(closes) < n:
        raise SheetError("#N/A", f"need {n} candles, have {len(closes)}")
    return ema_series(closes, n)[-1]


@fn("RSI", "RSI(symbol, interval, [period=14])", "Wilder's RSI of closes (0-100)", "Indicators", (2, 3))
def _rsi(ctx, a):
    n = _period(a[2]) if len(a) > 2 else 14
    closes = [c["close"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), 4 * n)]
    if len(closes) <= n:
        raise SheetError("#N/A", f"need {n + 1} candles, have {len(closes)}")
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


@fn("ROC", "ROC(symbol, interval, [period=9])", "Rate of change (%): the close against the close period candles earlier", "Indicators", (2, 3))
def _roc(ctx, a):
    n = _period(a[2]) if len(a) > 2 else 9
    closes = [c["close"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), n + 1)]
    if len(closes) <= n:
        raise SheetError("#N/A", f"need {n + 1} candles, have {len(closes)}")
    if not closes[-1 - n]:
        raise SheetError("#DIV/0!", "the earlier close is 0")
    return (closes[-1] / closes[-1 - n] - 1) * 100


@fn("ATR", "ATR(symbol, interval, [period=14])", "Wilder's Average True Range", "Indicators", (2, 3))
def _atr(ctx, a):
    n = _period(a[2]) if len(a) > 2 else 14
    cs = ctx.candles(ctx.inst(a[0]), _interval(a[1]), 4 * n)
    if len(cs) <= n:
        raise SheetError("#N/A", f"need {n + 1} candles, have {len(cs)}")
    trs = [max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"])) for p, c in zip(cs, cs[1:])]
    atr = sum(trs[:n]) / n
    for tr in trs[n:]:
        atr = (atr * (n - 1) + tr) / n
    return atr


@fn("VWAP", "VWAP(symbol, [interval=1m])", "Today's volume-weighted average price (needs volume, so not for indices)", "Indicators", (1, 2))
def _vwap(ctx, a):
    cs = ctx.candles(ctx.inst(a[0]), _interval(a[1] if len(a) > 1 else "1m"))
    today = now_ist().date()
    pv = vol = 0.0
    for c in cs:
        if datetime.fromtimestamp(c["time"], IST).date() == today and c.get("volume"):
            pv += (c["high"] + c["low"] + c["close"]) / 3 * c["volume"]
            vol += c["volume"]
    if not vol:
        raise SheetError("#N/A", "no volume today for this instrument")
    return pv / vol


@fn("HHV", "HHV(symbol, interval, period)", "Highest high of the last N candles (including the current one)", "Indicators", (3, 3))
def _hhv(ctx, a):
    n = _period(a[2])
    return max(c["high"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), n)[-n:])


@fn("LLV", "LLV(symbol, interval, period)", "Lowest low of the last N candles (including the current one)", "Indicators", (3, 3))
def _llv(ctx, a):
    n = _period(a[2])
    return min(c["low"] for c in ctx.candles(ctx.inst(a[0]), _interval(a[1]), n)[-n:])


@fn("CANDLE", "CANDLE(symbol, interval, open|high|low|close|volume, [back=0])",
    "A field of a candle; back 0 = current (forming) candle, 1 = previous",
    "Indicators", (3, 4))
def _candle(ctx, a):
    field = to_str(a[2]).lower()
    if field not in ("open", "high", "low", "close", "volume"):
        raise SheetError("#VALUE!", "field must be open, high, low, close or volume")
    back = int(to_num(a[3])) if len(a) > 3 else 0
    cs = ctx.candles(ctx.inst(a[0]), _interval(a[1]), max(back, 0) + 1)
    if not 0 <= back < len(cs):
        raise SheetError("#N/A", f"only {len(cs)} candles available")
    return float(cs[-1 - back].get(field) or 0)


# ---------------------------------------------------------------- positions
@fn("POS", "POS(symbol)", "Net position quantity in that instrument (+ long / - short / 0 flat)", "Positions", (1, 1))
def _pos(ctx, a):
    p = ctx.position(ctx.inst(a[0]))
    return float(p["qty"]) if p else 0.0


@fn("AVGPRICE", "AVGPRICE(symbol)", "Average price of the open position (0 if flat)", "Positions", (1, 1))
def _avg(ctx, a):
    p = ctx.position(ctx.inst(a[0]))
    return float(p["avg_price"]) if p and p["qty"] else 0.0


@fn("PNL", "PNL([symbol])", "P&L of one position, or of all positions when no symbol is given", "Positions", (0, 1))
def _pnl(ctx, a):
    return ctx.pnl(ctx.inst(a[0]) if a else None)


@fn("ALGOPNL", "ALGOPNL()", "This algo's (or alert's) combined P&L: held legs at Kite's P&L column for the contract, its own legs from their fills. Only in an algo's or alert's rules",
    "Target & stop", (0, 0))
def _algopnl(ctx, a):
    return ctx.algo("pnl")


@fn("ALGOPEAK", "ALGOPEAK()", "Highest ALGOPNL() since entry (an alert: since Start). Only in an algo's or alert's rules", "Target & stop", (0, 0))
def _algopeak(ctx, a):
    return ctx.algo("peak")


@fn("LEG", "LEG(n)", "The contract leg n of this algo (or alert) is on now; an ATM / LTP leg's changes until entry. Only in an algo's or alert's rules",
    "Target & stop", (1, 1))
def _leg(ctx, a):
    return ctx.leg(int(to_num(a[0])))


# ---------------------------------------------------------------- targets, stop losses, trailing
STOPS = "Target & stop"
NEAR = 1e-6  # prices' differences are not exact: 26250.05 - 26150.05 is a hair under 100


def _amount(a: list, i: int, what: str, zero: bool = False) -> float:
    """The i-th input as an amount; one left out is 0. Typed with a minus sign it is refused: which way it goes is the function's."""
    v = to_num(a[i]) if len(a) > i else 0.0
    if v < 0 or (not v and not zero):
        raise SheetError("#VALUE!", f"{what} must be {'0 or more' if zero else 'more than 0'}, without a minus sign")
    return v


def _unit(a: list, i: int, *units: str) -> str:
    """The i-th input as one of these units; the first when it is left out."""
    unit = to_str(a[i]).strip().lower() if len(a) > i else units[0]
    if unit not in units:
        raise SheetError("#VALUE!", f"it must be {' or '.join(units)}")
    return unit


def _percent(a: list, i: int) -> bool:
    return _unit(a, i, "points", "percent") == "percent"


def _trailed(peak: float, now: float, trail: float, after: float, pct: bool) -> bool:
    """Down by trail (pct: that percent of the peak) from the peak. after: only once the peak has reached it (0: at once, also if it never was in profit)."""
    if pct:
        if peak <= 0:  # no profit yet to give a part of back
            return False
        trail *= peak / 100
    return (not after or peak >= after - NEAR) and peak - now >= trail - NEAR


@fn("TAKEPROFIT", "TAKEPROFIT(amount)", "Target: TRUE when this algo's P&L is at this profit (₹) or more", STOPS, (1, 1))
def _takeprofit(ctx, a):
    return ctx.algo("pnl") >= _amount(a, 0, "the profit") - NEAR


@fn("STOPLOSS", "STOPLOSS(amount)", "Stop loss: TRUE when this algo's loss is this much (₹) or more", STOPS, (1, 1))
def _stoploss(ctx, a):
    return -ctx.algo("pnl") >= _amount(a, 0, "the loss") - NEAR


@fn("TRAILSTOP", "TRAILSTOP(trail, [after_profit=0], [rupees|percent=rupees])",
    "Trailing stop / trailing profit: TRUE when this algo's P&L is down this much from its peak since entry, in ₹ or percent of "
    "the peak; after_profit: only once the P&L has reached it (₹)", STOPS, (1, 3))
def _trailstop(ctx, a):
    trail, after = _amount(a, 0, "the trail"), _amount(a, 1, "the profit it starts at", True)
    return _trailed(ctx.algo("peak"), ctx.algo("pnl"), trail, after, _unit(a, 2, "rupees", "percent") == "percent")


@fn("LOCKPROFIT", "LOCKPROFIT(reach, [lock=0], [every], [raise_by])",
    "Lock profit: once this algo's P&L has reached the first amount (₹), TRUE when it is back at lock (0 = no loss, stop at cost). "
    "every, raise_by: each further profit of every raises the lock by raise_by", STOPS, (1, 4))
def _lockprofit(ctx, a):
    reach, lock = _amount(a, 0, "the profit it starts at"), _amount(a, 1, "the profit to lock", True)
    every = _amount(a, 2, "every") if len(a) > 2 else 0.0
    by = _amount(a, 3, "what it is raised by") if len(a) > 3 else every
    if lock >= reach or by > every:  # it would be TRUE at once
        raise SheetError("#VALUE!", "the lock must be less than the profit it starts at" if lock >= reach else "the lock can't be raised by more than every")
    peak, pnl = ctx.algo("peak"), ctx.algo("pnl")
    if peak < reach - NEAR:
        return False
    return pnl <= lock + (math.floor((peak - reach + NEAR) / every) * by if every else 0) + NEAR


# anything: an instrument (its LTP) or any formula that gives a number (PNL(), LTP(A) + LTP(B), RSI(NIFTY, 15m) ...)
SINCE = "since the algo began checking these rules (entry rules, an alert: Start; exit rules: entry)"
OF = "of an instrument's price or of any formula"


@fn("TOP", "TOP(anything)", f"Highest value {OF} {SINCE}", STOPS, (1, 1))
def _top(ctx, a):
    return ctx.mark(a[0])["high"]


@fn("BOTTOM", "BOTTOM(anything)", f"Lowest value {OF} {SINCE}", STOPS, (1, 1))
def _bottom(ctx, a):
    return ctx.mark(a[0])["low"]


@fn("STARTVALUE", "STARTVALUE(anything)", f"First value {OF} {SINCE}", STOPS, (1, 1))
def _startvalue(ctx, a):
    return ctx.mark(a[0])["start"]


def _part(amount: float, of: float, pct: bool) -> float:
    """An amount, or that percent of a value. A percent of 0 or less (a P&L can be) has no meaning."""
    if not pct or not amount:
        return amount
    if of <= 0:
        raise SheetError("#NUM!", "percent of a value that is 0 or less: use points")
    return amount / 100 * of


def _moved(ctx, a: list, up: bool) -> bool:
    """The value is a[1] above (up) or below its first one."""
    by, pct = _amount(a, 1, "the rise" if up else "the fall"), _percent(a, 2)
    m = ctx.mark(a[0])
    return (m["now"] - m["start"]) * (1 if up else -1) >= _part(by, m["start"], pct) - NEAR


def _turned(ctx, a: list, up: bool) -> bool:
    """The value is back by a[1] from its top (up) or bottom, which was at least a[2] away from the first one."""
    back = _amount(a, 1, "the fall" if up else "the rise")
    after, pct = _amount(a, 2, "the rise before it" if up else "the fall before it", True), _percent(a, 3)
    m = ctx.mark(a[0])
    end, sign = (m["high"], 1) if up else (m["low"], -1)
    return (end - m["start"]) * sign >= _part(after, m["start"], pct) - NEAR and (end - m["now"]) * sign >= _part(back, end, pct) - NEAR


@fn("RISEFROMSTART", "RISEFROMSTART(anything, up, [points|percent=points])",
    "Target of anything: TRUE when it is up this much from its first value since Start (exit rules: since entry)", STOPS, (2, 3))
def _risefromstart(ctx, a):
    return _moved(ctx, a, True)


@fn("FALLFROMSTART", "FALLFROMSTART(anything, down, [points|percent=points])",
    "Stop loss of anything: TRUE when it is down this much from its first value since Start (exit rules: since entry)", STOPS, (2, 3))
def _fallfromstart(ctx, a):
    return _moved(ctx, a, False)


@fn("FALLFROMTOP", "FALLFROMTOP(anything, fall, [after_rise=0], [points|percent=points])",
    "Trails anything that rises: TRUE when it is down this much from its top; after_rise: only once the top is that far above the "
    "first value. The top is the highest since Start (exit rules: since entry)", STOPS, (2, 4))
def _fallfromtop(ctx, a):
    return _turned(ctx, a, True)


@fn("RISEFROMBOTTOM", "RISEFROMBOTTOM(anything, rise, [after_fall=0], [points|percent=points])",
    "Trails anything that falls: TRUE when it is up this much from its bottom; after_fall: only once the bottom is that far below "
    "the first value. The bottom is the lowest since Start (exit rules: since entry)", STOPS, (2, 4))
def _risefrombottom(ctx, a):
    return _turned(ctx, a, False)


# one leg: in ₹ for its whole quantity, as the algo's own target and stops, or in points, or percent of its entry price
LEG_UNITS = ("rupees", "points", "percent")


def _leg_gain(g: dict, unit: str) -> float:
    return g["pnl"] if unit == "rupees" else g["now"] if unit == "points" else g["now"] * 100 / g["entry"] if g["entry"] else 0.0


@fn("LEGGAIN", "LEGGAIN(leg, [rupees|points|percent=rupees])",
    "What leg n has gained since its entry price: in ₹ for its whole quantity, in points or in percent; a sold leg gains as its "
    "price falls. 0 before entry, its last value once closed", STOPS, (1, 2))
def _leggain(ctx, a):
    return _leg_gain(ctx.gain(int(to_num(a[0]))), _unit(a, 1, *LEG_UNITS))


@fn("LEGTAKEPROFIT", "LEGTAKEPROFIT(leg, gain, [rupees|points|percent=rupees])",
    "Target of one leg: TRUE when it has gained this much since its entry price: in ₹ for its whole quantity, in points or in "
    "percent. FALSE while the leg isn't open", STOPS, (2, 3))
def _legtakeprofit(ctx, a):
    want, unit, g = _amount(a, 1, "the gain"), _unit(a, 2, *LEG_UNITS), ctx.gain(int(to_num(a[0])))
    return g["open"] and _leg_gain(g, unit) >= want - NEAR


@fn("LEGSTOPLOSS", "LEGSTOPLOSS(leg, loss, [rupees|points|percent=rupees])",
    "Stop loss of one leg: TRUE when it has lost this much since its entry price: in ₹ for its whole quantity, in points or in "
    "percent. FALSE while the leg isn't open", STOPS, (2, 3))
def _legstoploss(ctx, a):
    want, unit, g = _amount(a, 1, "the loss"), _unit(a, 2, *LEG_UNITS), ctx.gain(int(to_num(a[0])))
    return g["open"] and -_leg_gain(g, unit) >= want - NEAR


@fn("LEGTRAILSTOP", "LEGTRAILSTOP(leg, trail, [after_profit=0], [rupees|points|percent=rupees])",
    "Trailing stop of one leg: TRUE when its gain is down this much from its highest since entry: in ₹ for its whole quantity, in "
    "points or in percent of that highest gain; after_profit: only once it has gained that (₹; with points, points). FALSE while "
    "the leg isn't open", STOPS, (2, 4))
def _legtrailstop(ctx, a):
    trail, after = _amount(a, 1, "the trail"), _amount(a, 2, "the profit it starts at", True)
    unit, g = _unit(a, 3, *LEG_UNITS), ctx.gain(int(to_num(a[0])))
    if not g["open"]:
        return False
    peak, now = (g["peak"], g["now"]) if unit == "points" else (g["pnl_peak"], g["pnl"])
    return _trailed(peak, now, trail, after, unit == "percent")


# ---------------------------------------------------------------- time
@fn("TIME", "TIME()", "Current IST time; compared with H:MM or H:MM:SS (24-hour)", "Time", (0, 0))
def _time(ctx, a):
    return now_ist().strftime("%H:%M:%S")


@fn("TODAY", "TODAY()", "Today's date, as YYYY-MM-DD", "Time", (0, 0))
def _today(ctx, a):
    return now_ist().date().isoformat()


@fn("WEEKDAY", "WEEKDAY()", "Day of week, 1 = Monday ... 7 = Sunday", "Time", (0, 0))
def _weekday(ctx, a):
    return float(now_ist().isoweekday())


@fn("MARKETOPEN", "MARKETOPEN()", "TRUE on weekdays between 09:15 and 15:30 IST (exchange holidays not included)", "Time", (0, 0))
def _mkt(ctx, a):
    n = now_ist()
    return n.weekday() < 5 and "09:15" <= n.strftime("%H:%M") < "15:30"


# ---------------------------------------------------------------- stateful signals
@fn("CROSSUP", "CROSSUP(a, b)", "TRUE on the check where a crosses above b", "Signals", (2, 2))
def _crossup(ctx, a):
    d = to_num(a[0]) - to_num(a[1])
    prev = ctx.state.get("d")
    ctx.state["d"] = d
    return prev is not None and prev <= 0 < d


@fn("CROSSDOWN", "CROSSDOWN(a, b)", "TRUE on the check where a crosses below b", "Signals", (2, 2))
def _crossdown(ctx, a):
    d = to_num(a[0]) - to_num(a[1])
    prev = ctx.state.get("d")
    ctx.state["d"] = d
    return prev is not None and prev >= 0 > d


@fn("ABOVE", "ABOVE(a, b)", "TRUE while a > b (level, not an edge)", "Signals", (2, 2))
def _above(ctx, a):
    return to_num(a[0]) > to_num(a[1])


@fn("BELOW", "BELOW(a, b)", "TRUE while a < b", "Signals", (2, 2))
def _below(ctx, a):
    return to_num(a[0]) < to_num(a[1])


@fn("LATCH", "LATCH(set, reset)", "Turns TRUE when set is TRUE and stays TRUE until reset is TRUE", "Signals", (2, 2))
def _latch(ctx, a):
    on = ctx.state.get("on", False)
    if to_bool(a[1]):
        on = False
    elif to_bool(a[0]):
        on = True
    ctx.state["on"] = on
    return on


@fn("PREV", "PREV(value)", "The value this expression had on the previous check", "Signals", (1, 1))
def _prev(ctx, a):
    prev = ctx.state.get("v")
    ctx.state["v"] = a[0]
    if prev is None:
        raise SheetError("#N/A", "no previous value yet")
    return prev


@fn("HOLD", "HOLD(value, seconds)", "TRUE once value has stayed TRUE for at least this many seconds", "Signals", (2, 2))
def _hold(ctx, a):
    import time as _t
    if not to_bool(a[0]):
        ctx.state.pop("since", None)
        return False
    since = ctx.state.setdefault("since", _t.time())
    return _t.time() - since >= to_num(a[1])


# ---------------------------------------------------------------- maths & logic
@fn("SUM", "SUM(values...)", "Sum", "Math", (1, 255))
def _sum(ctx, a):
    return sum(nums(a))


@fn("AVERAGE", "AVERAGE(values...)", "Mean", "Math", (1, 255))
def _average(ctx, a):
    v = nums(a)
    if not v:
        raise SheetError("#DIV/0!", "no numbers to average")
    return sum(v) / len(v)


FUNCS["AVG"] = {**FUNCS["AVERAGE"], "sig": "AVG(values...)", "desc": "Same as AVERAGE"}


@fn("MIN", "MIN(values...)", "Smallest value", "Math", (1, 255))
def _min(ctx, a):
    v = nums(a)
    return min(v) if v else 0.0


@fn("MAX", "MAX(values...)", "Largest value", "Math", (1, 255))
def _max(ctx, a):
    v = nums(a)
    return max(v) if v else 0.0


@fn("COUNT", "COUNT(values...)", "How many numbers", "Math", (1, 255))
def _count(ctx, a):
    return float(len(nums(a)))


@fn("ABS", "ABS(x)", "Absolute value", "Math", (1, 1))
def _abs(ctx, a):
    return abs(to_num(a[0]))


@fn("ROUND", "ROUND(x, [digits=0])", "Round to digits", "Math", (1, 2))
def _round(ctx, a):
    return round(to_num(a[0]), int(to_num(a[1])) if len(a) > 1 else 0)


@fn("MROUND", "MROUND(x, step)", "Round to the nearest multiple of step", "Math", (2, 2))
def _mround(ctx, a):
    step = to_num(a[1])
    if step == 0:
        raise SheetError("#DIV/0!", "step is 0")
    return round(to_num(a[0]) / step) * step


@fn("FLOOR", "FLOOR(x, [step=1])", "Round down to a multiple of step", "Math", (1, 2))
def _floor(ctx, a):
    step = to_num(a[1]) if len(a) > 1 else 1
    if step == 0:
        raise SheetError("#DIV/0!", "step is 0")
    return math.floor(to_num(a[0]) / step) * step


@fn("CEILING", "CEILING(x, [step=1])", "Round up to a multiple of step", "Math", (1, 2))
def _ceiling(ctx, a):
    step = to_num(a[1]) if len(a) > 1 else 1
    if step == 0:
        raise SheetError("#DIV/0!", "step is 0")
    return math.ceil(to_num(a[0]) / step) * step


@fn("MOD", "MOD(x, y)", "Remainder", "Math", (2, 2))
def _mod(ctx, a):
    y = to_num(a[1])
    if y == 0:
        raise SheetError("#DIV/0!", "division by zero")
    return to_num(a[0]) % y


@fn("SQRT", "SQRT(x)", "Square root", "Math", (1, 1))
def _sqrt(ctx, a):
    x = to_num(a[0])
    if x < 0:
        raise SheetError("#NUM!", "square root of a negative number")
    return math.sqrt(x)


@fn("LN", "LN(x)", "Natural log", "Math", (1, 1))
def _ln(ctx, a):
    x = to_num(a[0])
    if x <= 0:
        raise SheetError("#NUM!", "log of a non-positive number")
    return math.log(x)


@fn("EXP", "EXP(x)", "e to the power x", "Math", (1, 1))
def _exp(ctx, a):
    return math.exp(to_num(a[0]))


@fn("AND", "AND(conditions...)", "TRUE if all are TRUE", "Logic", (1, 255))
def _and(ctx, a):
    return all(to_bool(v) for v in flat(a))


@fn("OR", "OR(conditions...)", "TRUE if any is TRUE", "Logic", (1, 255))
def _or(ctx, a):
    return any(to_bool(v) for v in flat(a))


@fn("NOT", "NOT(condition)", "Logical not", "Logic", (1, 1))
def _not(ctx, a):
    return not to_bool(a[0])


@fn("ISERROR", "ISERROR(value)", "TRUE if the value is an error", "Logic", (1, 1))
def _iserror(ctx, a):  # evaluated lazily by the engine
    return False


@fn("CONCAT", "CONCAT(values...)", "Join as text (same as the & operator)", "Text", (1, 255))
def _concat(ctx, a):
    return "".join(to_str(v) for v in flat(a))


@fn("TEXT", "TEXT(x, [decimals=2])", "Number as text with fixed decimals", "Text", (1, 2))
def _text(ctx, a):
    return f"{to_num(a[0]):.{int(to_num(a[1])) if len(a) > 1 else 2}f}"


# IF / IFERROR / ISERROR are evaluated lazily by the engine; listed here for the reference panel.
FUNCS["IF"] = {"f": None, "sig": "IF(condition, then, [else=FALSE])", "desc": "Choose a value", "cat": "Logic", "min": 2, "max": 3}
FUNCS["IFERROR"] = {"f": None, "sig": "IFERROR(value, fallback)", "desc": "fallback if value is an error (#N/A, #LOADING ...)",
                    "cat": "Logic", "min": 2, "max": 2}
LAZY = {"IF", "IFERROR", "ISERROR"}


# no longer offered, as others do the same: > < & +, AVERAGE, ATP; for the algo's P&L TAKEPROFIT, STOPLOSS and TRAILSTOP.
# Rules saved with them still work
RETIRED = {"ABOVE", "BELOW", "CONCAT", "TEXT", "SUM", "COUNT", "AVG", "VWAP", "ALGOPNL", "ALGOPEAK"}


def reference() -> list[dict]:
    """The functions offered, by group."""
    order = ["Market data", STOPS, "Options", "Indicators", "Signals", "Positions", "Time", "Logic", "Math"]
    rows = [{"name": k, "sig": v["sig"], "desc": v["desc"], "cat": v["cat"], "params": params(v["sig"])}
            for k, v in FUNCS.items() if k not in RETIRED]
    rows.sort(key=lambda r: (order.index(r["cat"]) if r["cat"] in order else 99, r["name"] != "LTP", r["name"]))
    return rows
