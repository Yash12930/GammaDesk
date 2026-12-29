"""Several contracts as one price: the legs' weighted sum, as candles (Analytics, Strategy chart).

The sum's high and low are not the sum of the legs' highs and lows, which come at different moments. So each candle is
made of finer bars: the sum at every one's open and close. A leg that didn't trade in one keeps its last price of the
day; there is no sum before every leg has traded that day.
"""
from __future__ import annotations

from .greeks import IST
from .pairs import Pairs

# interval -> (made of these bars, asked for this many calendar days, seconds a candle; None: a day)
# (Kite gives at most 60 days of 1m at once, 100 of 5m, 200 of 15m)
PLAN: dict[str, tuple[str, int, int | None]] = {
    "1m": ("1m", 20, 60), "5m": ("1m", 20, 300), "15m": ("5m", 50, 900), "1h": ("15m", 200, 3600), "1D": ("15m", 200, None)}
MAX_1M = 5  # sessions of 1-minute candles sent: more is too fine to look at
MAX_LEGS = 6
IST_S = int(IST.utcoffset(None).total_seconds())


def session_open(exchange: str) -> int:
    """Second of the IST day."""
    return 9 * 3600 if exchange == "MCX" else 9 * 3600 + 15 * 60


def combine(series: list[list[dict]], weights: list[float], step: int | None, opens: int) -> list[list]:
    """[time, the sum's [open, high, low, close] or None, each leg's own or None] per candle that any leg has."""
    legs = [{r["time"]: r for r in rows if r["close"] > 0} for rows in series]
    out: list[list] = []
    before: list[list] = []  # per candle, each leg's price when it began
    day, last = None, [None] * len(legs)
    for t in sorted(set().union(*legs)):
        d, tod = divmod(t + IST_S, 86400)
        if d != day:
            day, last = d, [None] * len(legs)
        at = d * 86400 + opens + ((tod - opens) // step * step if step else 0) - IST_S
        if not out or out[-1][0] != at:
            out.append([at] + [None] * (len(legs) + 1))
            before.append(last)
        row = out[-1]
        bars = [leg.get(t) for leg in legs]
        o = [b["open"] if b else v for b, v in zip(bars, last)]
        last = [b["close"] if b else v for b, v in zip(bars, last)]
        for i, b in enumerate(bars):
            if b:
                row[i + 2] = _join(row[i + 2], b["open"], b["high"], b["low"], b["close"])
        if None in last or None in o:
            continue
        first, end = (sum(w * v for w, v in zip(weights, x)) for x in (o, last))
        seen = [first, end]
        if len(legs) == 1 and bars[0]:  # one leg's own high and low are known
            seen += [weights[0] * bars[0]["high"], weights[0] * bars[0]["low"]]
        row[1] = _join(row[1], first, max(seen), min(seen), end)
    for row, prices in zip(out, before):  # a leg that didn't trade in a candle stays where it was
        row[2:] = [c or (None if v is None else [v] * 4) for c, v in zip(row[2:], prices)]
    return [[r[0], *(None if c is None else [round(v, 4) for v in c] for c in r[1:])] for r in out]


def _join(c, o, h, low, close) -> list:
    return [o, h, low, close] if c is None else [c[0], max(c[1], h), min(c[2], low), close]


class Combo:
    def __init__(self, data) -> None:
        self._rows = Pairs(data)._rows  # candles kept for a minute

    def series(self, legs: list[tuple], interval: str) -> list[list]:
        """legs: (instrument, weight), a weight below 0 taken away."""
        base, days, step = PLAN[interval]
        rows = combine([self._rows(i, base, days) for i, _ in legs], [w for _, w in legs], step, session_open(legs[0][0].exchange))
        if interval == "1m":
            sessions = sorted({(r[0] + IST_S) // 86400 for r in rows})[-MAX_1M:]
            rows = [r for r in rows if (r[0] + IST_S) // 86400 >= sessions[0]] if sessions else rows
        return rows
