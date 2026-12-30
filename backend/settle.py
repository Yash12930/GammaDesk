"""What expired contracts were settled at, so a saved strategy's P&L is still known after its contracts are gone. Looked
up once, then kept on disk.

- NSE and BSE: the exchange's own F&O file of the expiry day. It has the settlement price, which isn't the underlying's
  close (since 7 December 2026: its average over the last half hour of continuous trading), and every contract with its
  lot. A stock's contract that isn't in it as saved was changed by a bonus or split: it has no price here.
- A commodity option: the close of the future it was on, for as long as that is listed. A commodity future: none."""
from __future__ import annotations

import csv
import io
import logging
import re
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from typing import Callable, Optional

import requests

from .config import DATA_DIR
from .files import read_json, write_json
from .greeks import IST
from .instruments import MONTHS

log = logging.getLogger("settle")

FILES = {"NFO": "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{:%Y%m%d}_F_0000.csv.zip",
         "BFO": "https://www.bseindia.com/download/Bhavcopy/Derivative/BhavCopy_BSE_FO_0_0_0_{:%Y%m%d}_F_0000.CSV"}
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bseindia.com/"}
RETRY = 300                # seconds before what couldn't be had is asked for again
LAST = {"NFO": 1, "BFO": 3}  # the weekday (Monday: 0) a month's last contracts expire on
NEAR = timedelta(days=15)  # a commodity option's future expires at most this long after it


def contract(kind: str, strike: Optional[float]) -> str:
    return "FUT" if kind == "FUT" else f"{kind}{strike:.2f}"


def value(kind: str, strike: Optional[float], und: float) -> float:
    """What one unit of a contract was worth at expiry."""
    return max(und - strike, 0.0) if kind == "CE" else max(strike - und, 0.0) if kind == "PE" else und


def from_symbol(symbol: str, names) -> Optional[dict]:
    """An NFO / BFO contract by its Kite trading symbol: NIFTY26D2226000CE (a weekly one), NIFTY26DEC26000CE or
    TCS26DECFUT (a month's last one). names: {underlying: exchange}. None if it isn't clear.
    A month's last expiry is taken for its last Tuesday (BSE: Thursday): only the exchange's file of that day, which
    has the contract or doesn't, tells that it was."""
    found = []
    for n in range(1, len(symbol)):
        name, rest = symbol[:n], symbol[n:]
        if names.get(name) not in LAST:
            continue
        m = re.fullmatch(r"(\d\d)(?:([A-Z]{3})|([1-9OND])(\d\d))(?:FUT|(\d+(?:\.\d+)?)(CE|PE))", rest)
        if not m or (m[2] and m[2] not in MONTHS) or (m[3] and not m[6]):
            continue
        year = 2000 + int(m[1])
        try:
            if m[2]:
                month = MONTHS[m[2]]
                end = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
                expiry = end - timedelta(days=(end.weekday() - LAST[names[name]]) % 7)
            else:
                expiry = date(year, "123456789OND".index(m[3]) + 1, int(m[4]))
        except ValueError:                     # no such day
            continue
        found.append({"name": name, "kind": m[6] or "FUT", "strike": float(m[5]) if m[6] else None,
                      "expiry": expiry.isoformat(), "lot_size": None})
    return found[0] if len(found) == 1 else None


class Settlements:
    def __init__(self, get_data: Callable, path=DATA_DIR / "settlements.json") -> None:
        self._get_data, self.path = get_data, path
        self._lock = threading.Lock()
        # {"und": the price settled at, "lots": {contract: units a lot} (exchange files only)}
        self._known: dict[str, dict] = {k: v for k, v in (read_json(path, dict) or {}).items() if isinstance(v, dict) and v.get("und")}
        self._failed: dict[str, float] = {}    # when it was last asked for in vain
        self._file: tuple = (None, {})         # the last file read: strategies often share an expiry

    def leg(self, name: str, leg: dict, expiry: date) -> Optional[dict]:
        """A saved leg whose expiry day is over: {"und": what the underlying was settled at, "price": what the contract
        was worth, "lot_size": units a lot, None if not known}. None: not known."""
        data = self._get_data()
        x = self._settled(data, name, expiry)
        if not x:
            return None
        kind, lot, lots = leg["kind"], leg.get("lot_size"), x.get("lots")
        spot = data.instruments.spot(name)
        if lots is not None:
            listed = lots.get(contract(kind, leg["strike"]))
            if not listed or (lot and lot != listed and spot and spot.kind == "EQ"):
                return None                    # not that contract any more
            lot = lot or listed
        elif not spot:
            if kind == "FUT":
                return None                    # settled at its own price, not another future's
            lot = lot or 1                     # MCX: quantity is in lots
        return {"und": x["und"], "price": round(value(kind, leg["strike"], x["und"]), 2), "lot_size": lot}

    def _settled(self, data, name: str, expiry: date) -> Optional[dict]:
        if expiry >= datetime.now(IST).date() or not data.ready:
            return None
        key = f"{data.name}|{name}|{expiry}"   # the mock's prices are its own
        with self._lock:
            if key in self._known or time.time() - self._failed.get(key, -RETRY) < RETRY:
                return self._known.get(key)
            try:
                x = self._find(data, name, expiry)
            except Exception as e:
                log.warning("what %s was settled at on %s: %s", name, expiry, e)
                x = None
            if not x:
                self._failed[key] = time.time()
                return None
            self._known[key] = x
            try:
                write_json(self.path, self._known, None)
            except OSError as e:               # still known until a restart
                log.warning("could not save %s: %s", self.path, e)
            return x

    def _find(self, data, name: str, expiry: date) -> Optional[dict]:
        und = data.instruments.spot(name)
        if not und:
            und = next((f for f in data.instruments.futures(name) if expiry <= f.expiry <= expiry + NEAR), None)
            if not und:
                return None
        data.hist_wait()
        start = datetime(expiry.year, expiry.month, expiry.day, tzinfo=IST) - timedelta(days=7)
        rows = [(datetime.fromtimestamp(r["time"], IST).date(), r["close"]) for r in data.candles(und, "1D", start, datetime.now(IST))]
        if not any(d >= expiry for d, _ in rows):
            return None                        # that day's candle isn't there yet
        # expiry turned out a holiday: the contracts ended on the session before
        day, close = next(((d, c) for d, c in reversed(rows) if d <= expiry and c), (None, None))
        exchange = data.instruments._deriv_exchange.get(name)
        if not day or not data.daily_files or exchange not in FILES:
            return {"und": close} if close else None
        if self._file[0] != (exchange, day):
            self._file = ((exchange, day), self._read(exchange, day))
        return self._file[1].get(name)

    @staticmethod
    def _read(exchange: str, day: date) -> dict[str, dict]:
        """{underlying: what _known holds} of the contracts that expired that day."""
        r = requests.get(FILES[exchange].format(day), headers=HEADERS, timeout=25)
        if r.status_code != 200:
            raise RuntimeError(f"{exchange}'s file for {day} is not available (HTTP {r.status_code})")
        raw = r.content
        if raw[:2] == b"PK":
            z = zipfile.ZipFile(io.BytesIO(raw))
            raw = z.read(z.namelist()[0])
        if not raw.startswith(b"TradDt"):      # BSE answers with a page when there is none
            raise RuntimeError(f"{exchange}'s file for {day} is not available")
        out: dict[str, dict] = {}
        for x in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
            if x["XpryDt"] != day.isoformat() or x["TradDt"] != day.isoformat():
                continue
            price, lot = float(x["SttlmPric"] or 0), int(float(x["NewBrdLotQty"] or 0))
            if price > 0 and lot > 0:
                kind = x["OptnTp"] if x["OptnTp"] in ("CE", "PE") else "FUT"
                c = out.setdefault(x["TckrSymb"], {"und": price, "lots": {}})
                c["lots"][contract(kind, float(x["StrkPric"] or 0))] = lot
        return out
