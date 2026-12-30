"""1-minute closes of many NSE stocks at once, from Yahoo Finance: 20 stocks a request where Kite's history takes one
request a stock. Unofficial and without any promise, so only Movers uses it, only for the price some time ago, and only
for a stock whose latest price there is the live one (scanner.MinuteCloses); any other is asked of the provider.
"""
from __future__ import annotations

import time
from array import array
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

from .greeks import IST

URL = "https://query1.finance.yahoo.com/v8/finance/spark"
BATCH = 20       # the most it takes
WORKERS = 4
LATE = 90        # seconds: newest candle older than this while NSE trades means delayed prices
BUSY = ("RELIANCE", "HDFCBANK", "SBIN")   # trade every minute: asked for too, so that the newest candle says something

_http = requests.Session()
_http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=WORKERS))


def _batch(symbols: list[str]) -> dict[str, tuple[array, array]]:
    r = _http.get(URL, params={"symbols": ",".join(f"{s}.NS" for s in symbols), "range": "5d", "interval": "1m"},
                  headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"Yahoo answered HTTP {r.status_code}")
    out = {}
    for name, d in r.json().items():
        rows = [(int(t), c) for t, c in zip(d.get("timestamp") or (), d.get("close") or ()) if c]
        if rows:
            out[name.removesuffix(".NS")] = (array("q", (t for t, _ in rows)), array("f", (c for _, c in rows)))
    return out


def minute_closes(symbols: list[str]) -> tuple[dict[str, tuple[array, array]], bool]:
    """({symbol: (candle start times, closes)} of the last five sessions, whether NSE is trading now). Raises when it
    can't be had or is delayed."""
    out: dict[str, tuple[array, array]] = {}
    ask = list(dict.fromkeys((*symbols, *BUSY)))
    with ThreadPoolExecutor(WORKERS) as pool:
        for got in pool.map(_batch, [ask[i:i + BATCH] for i in range(0, len(ask), BATCH)]):
            out.update(got)
    trading = False
    now = datetime.now(IST)
    if out and now.weekday() < 5 and (9, 20) <= (now.hour, now.minute) < (15, 30):
        newest = max(t[-1] for t, _ in out.values())
        # nothing at all from today is a holiday
        trading = datetime.fromtimestamp(newest, IST).date() == now.date()
        if trading and time.time() - newest > LATE:
            raise RuntimeError("Yahoo's prices are delayed")
    wanted = set(symbols)
    return {s: v for s, v in out.items() if s in wanted}, trading
