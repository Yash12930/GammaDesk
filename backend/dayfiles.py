"""NSE's daily files: one small public price file (bhavcopy) per session with every stock's open and close, and the
day's list of corporate actions, so a days scan of all NSE stocks needs next to no per-stock history calls.

The prices are raw. They are adjusted here for splits, bonuses and dividends of 2% or more, which is what Kite's own
daily candles are adjusted for. What the list doesn't give a factor for (rights, demergers, mergers) or can't explain
(a very different open, another ISIN) ends the sessions a stock is priced from; the scanner takes earlier ones from the
provider's adjusted candles. A session whose list isn't to be had is judged by its prices alone, strictly: same ISIN,
traded every session, not opened far below the last close. The provider's NIFTY candles say which days were sessions:
if a session's price file isn't out yet, none of this is used until it is.

The latest sessions are fetched first and are usable at once; the older ones (HISTORY_DAYS back) follow in STAGES.
Files are kept, so later only the new session's are fetched. NSE turns a client away (403) that asks too fast, so
requests are PACE apart, and after a refusal none is sent for RETRY seconds.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import struct
import threading
import time
import zipfile
import zlib
from array import array
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Callable, NamedTuple, Optional

import requests

from .config import DATA_DIR
from .greeks import IST

log = logging.getLogger("dayfiles")

URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{:%Y%m%d}_F_0000.csv.zip"
ACTIONS_URL = "https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{:%d%m%y}.zip"
SERIES = ("EQ", "BE", "BZ")   # a stock moves between these and keeps its symbol
GAP = 0.95                    # without the list: opened under this much of the last close, maybe a bonus / split / demerger
ODD = 0.75                    # with it: opened this far from where the listed actions put it, up or down
DIVIDEND = 0.02               # the smallest dividend, as a part of the price, that prices are adjusted for
HISTORY_DAYS = 390            # calendar days of sessions: twelve months and a margin
STAGES = (32, 135)            # the latest sessions first, then six months, then all
RECHECK = 3600                # seconds between looks at the session calendar
RETRY = 300                   # after a failure (a file not out yet, no network)
TRIES = 3                     # for the older files without getting any further, before they are done without
PACE = 0.15                   # seconds between requests
WORKERS = 4

_http = requests.Session()
_http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=WORKERS))


class Refused(RuntimeError):
    """NSE wants no more requests for now."""


class Table(NamedTuple):
    day: date                      # the date it was built on
    sessions: list[str]            # ISO dates, all before `day`
    closes: dict                   # symbol -> close per session (0 or None: not traded), as of the last session
    clean_from: dict[str, int]     # symbol -> first session its later closes compare fairly with
    older: bool = False            # the sessions before these are still being fetched
    changed: dict[str, int] = {}   # symbol -> first session since which nothing happened that adjusts older prices
    today: dict = {}               # symbol -> what an action since it last traded adjusts older prices by (None: not known)
    blind: tuple = ()              # the sessions without a list of corporate actions

    def at(self, symbol: str, i: int) -> int:
        """The last session up to number i in which it traded, -1 if none."""
        c = self.closes[symbol]
        while i >= 0 and not c[i]:
            i -= 1
        return i


def factor(purpose: str, close: float) -> Optional[float]:
    """What a corporate action multiplies the prices before it by. close: the last one before it. None: not known."""
    p = purpose.upper()
    n = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", p)]
    if re.search(r"BUY ?BACK", p):
        return 1.0
    if re.search(r"SPL(I)?T", p):
        return n[1] / n[0] if len(n) == 2 and n[0] > n[1] > 0 else None
    if re.fullmatch(r"BONUS \d+:\d+", p):
        return n[1] / (n[0] + n[1])
    if re.search(r"DIV|DV", p) and not re.search(r"RIGHT|RGHT|RHT|BONUS|MERG|SCH|RED", p) and n:
        part = sum(n) / close
        return None if part >= 0.5 else 1 - part if part >= DIVIDEND else 1.0
    return None


class DayFiles:
    def __init__(self, get_data: Callable, folder=DATA_DIR / "nse_daily") -> None:
        self._get_data = get_data
        self.folder = folder
        self._cv = threading.Condition()
        self._asked = False
        self._next = 0.0
        self._table: Optional[Table] = None
        self._tries = 0                      # failures in a row to get any more of the older files
        self._reach = 0                      # how many sessions back they were had
        self._gate = threading.Lock()
        self._turn = 0.0                     # when the next request may go out
        self._refused = 0.0                  # turned away by NSE then
        self.error: Optional[str] = None
        threading.Thread(target=self._run, daemon=True, name="day-files").start()

    def _today(self) -> Optional[Table]:
        t = self._table
        return t if t and t.day == datetime.now(IST).date() else None

    def table(self) -> Optional[Table]:
        """Today's table, else None (and it is being fetched)."""
        if not self._get_data().daily_files:
            return None
        with self._cv:
            self._asked = True
            self._cv.notify()
        return self._today()

    @property
    def loading(self) -> bool:
        return self._get_data().daily_files and self.error is None and self._today() is None

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._asked:
                    self._cv.wait()
                self._asked = False
                due = time.time() >= self._next or (self._today() is None and self.error is None)
            if not due:
                time.sleep(1)
                continue
            try:
                self._build()
                self.error = None
                self._next = time.time() + (RETRY if time.time() - self._refused < RETRY else RECHECK)
            except Exception as e:
                self.error, self._next = str(e), time.time() + RETRY
                log.warning("NSE daily files not used: %s", e)

    def _build(self) -> None:
        data, now = self._get_data(), datetime.now(IST)
        today = now.date()
        data.hist_wait()
        rows = data.candles(data.instruments.spot("NIFTY"), "1D", now - timedelta(days=HISTORY_DAYS), now)
        days = sorted({datetime.fromtimestamp(r["time"], IST).date() for r in rows})
        days = [d for d in days if d < today]
        if len(days) < 2:
            raise RuntimeError("no session calendar")
        t = self._today()
        if t and not t.older and not t.blind and t.sessions == [d.isoformat() for d in days]:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        for most in (*(n for n in STAGES if n < len(days)), len(days)):
            if t and len(t.sessions) >= most < len(days):
                continue
            n, failed = self._fetch(days[-most:])
            if failed and n < min(STAGES[0], len(days)):
                raise failed
            if failed:
                self._tries = 0 if n > self._reach else self._tries + 1
            self._reach = n
            older = n < len(days) and not (failed and self._tries >= TRIES)
            use = days[len(days) - n:]
            if t and t.sessions == [d.isoformat() for d in use] and t.blind == self._blind(use):
                t = t._replace(older=older)
            else:
                t = self._build_table(today, use, older)
            self._table = t
            if failed:
                raise failed
        names = {p.name for d in days for p in (self._path(d), self._path(d, ".actions"))}
        for old in self.folder.glob("*.json"):
            if old.name not in names:
                old.unlink(missing_ok=True)

    def _fetch(self, days: list[date]) -> tuple[int, Optional[Exception]]:
        """Get the files not on disk yet, the newest first. (how many of the latest days are there without a gap, what
        went wrong with the next one)"""
        pool = ThreadPoolExecutor(WORKERS)
        try:
            n = 0
            for job in [pool.submit(self._have, d) for d in reversed(days)]:
                try:
                    job.result()
                except Exception as e:
                    return n, e
                n += 1
            return n, None
        finally:
            pool.shutdown(cancel_futures=True)

    def _have(self, d: date) -> None:
        if not self._path(d).exists():
            self._load(d)
        if not self._path(d, ".actions").exists():
            try:
                self._load_actions(d)
            except Refused:         # said once, by _get
                pass
            except Exception as e:  # done without for now, and tried again with the next look at the calendar
                log.warning("NSE's corporate actions of %s not read: %s", d, e)

    def _get(self, url: str, **headers):
        with self._gate:
            now = time.time()
            if now - self._refused < RETRY:
                raise Refused("NSE is refusing requests for now")
            at = self._turn = max(now, self._turn + PACE)
        if at > now:
            time.sleep(at - now)
        r = _http.get(url, headers={"User-Agent": "Mozilla/5.0", **headers}, timeout=20)
        if r.status_code in (403, 429):
            with self._gate:
                if time.time() - self._refused >= RETRY:
                    log.warning("NSE refuses requests for now (HTTP %d); its older daily files follow later", r.status_code)
                self._refused = time.time()
            raise Refused(f"NSE is refusing requests for now (HTTP {r.status_code})")
        return r

    def _blind(self, days: list[date]) -> tuple:
        return tuple(d.isoformat() for d in days if not self._path(d, ".actions").exists())

    def _build_table(self, today: date, days: list[date], older: bool = False) -> Table:
        iso = [d.isoformat() for d in days]
        closes: dict[str, array] = {}
        clean: dict[str, int] = {}
        changed: dict[str, int] = {}
        prev: dict[str, tuple] = {}               # symbol -> (session index, close, ISIN)
        named: dict[str, str] = {}                # ISIN -> the symbol it last traded as
        due: dict[str, list] = {}                 # symbol -> its corporate actions since it last traded
        blind, unseen, acts = [], -1, None        # unseen: the last session without a list
        for i, d in enumerate(days):              # one file in memory at a time
            acts = self._actions(d)
            if acts is None:
                blind.append(iso[i])
                unseen = i
            elif i:
                for sym, rows in acts.items():
                    due.setdefault(sym, []).extend(p for ex, p in rows if iso[i - 1] < ex <= iso[i])
            day = self._load(d)
            for sym, (o, c, isin) in day.items():
                was = named.get(isin)
                if sym not in closes and was and was not in day:   # renamed: the same shares
                    closes[sym], prev[sym], clean[sym], changed[sym] = closes[was][:], prev[was], clean[was], changed[was]
                    due.setdefault(sym, []).extend(due.pop(was, ()))
                named[isin] = sym
                mine = closes.get(sym)
                if mine is None:
                    mine = closes[sym] = array("d", bytes(8 * len(days)))
                mine[i] = c
                p, listed = prev.get(sym), due.pop(sym, ())
                prev[sym] = (i, c, isin)
                if not p:
                    clean[sym] = changed[sym] = i
                    continue
                if unseen > p[0]:
                    if p[0] != i - 1 or p[2] != isin or o < p[1] * GAP:
                        clean[sym] = changed[sym] = i
                    continue
                step = 1.0
                for purpose in listed:
                    f = factor(purpose, p[1])
                    step = step * f if step and f else 0.0
                if not step or not ODD <= o / (p[1] * step) <= 1 / ODD or (p[2] != isin and step == 1):
                    clean[sym] = changed[sym] = i
                elif step != 1:
                    changed[sym] = i
                    for k in range(clean[sym], i):
                        mine[k] *= step
        now: dict[str, Optional[float]] = {}
        for sym, rows in (acts or {}).items():
            due.setdefault(sym, []).extend(p for ex, p in rows if iso[-1] < ex <= today.isoformat())
        for sym, purposes in due.items():
            for purpose in purposes:
                f = factor(purpose, prev[sym][1]) if sym in prev else None
                now[sym] = now.get(sym, 1.0) * f if f and now.get(sym, 1.0) else None
        return Table(today, iso, closes, clean, older, changed, {s: f for s, f in now.items() if f != 1}, tuple(blind))

    def _path(self, d: date, kind: str = ""):
        return self.folder / f"{d:%Y%m%d}{kind}.json"

    def _load(self, d: date) -> dict:
        """{symbol: [open, close, ISIN]} of one session, from disk or NSE."""
        path = self._path(d)
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            pass
        r = self._get(URL.format(d))
        if r.status_code != 200:
            raise RuntimeError(f"NSE's file for {d} is not available (HTTP {r.status_code})")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        out: dict[str, list] = {}
        with z.open(z.namelist()[0]) as f:
            for x in csv.DictReader(io.TextIOWrapper(f, "utf-8")):
                if x["TradDt"] != d.isoformat():
                    raise RuntimeError(f"NSE's file for {d} is dated {x['TradDt']}")
                if x["SctySrs"] in SERIES and (x["SctySrs"] == "EQ" or x["TckrSymb"] not in out):
                    o, c = float(x["OpnPric"] or 0), float(x["ClsPric"] or 0)
                    if o > 0 and c > 0:
                        out[x["TckrSymb"]] = [o, c, x["ISIN"]]
        if len(out) < 1000:
            raise RuntimeError(f"NSE's file for {d} has only {len(out)} stocks")
        self._keep(path, out)
        return out

    def _actions(self, d: date) -> Optional[dict]:
        """{symbol: [[ex-date, purpose]]} as listed on a session, None if there is no such list."""
        path = self._path(d, ".actions")
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            path.unlink(missing_ok=True)   # cut short: fetched again
            return None

    def _load_actions(self, d: date) -> None:
        text = _member(self._get, ACTIONS_URL.format(d), "bc").decode("utf-8", "replace")
        rows = list(csv.DictReader(io.StringIO(text)))
        if not rows or not {"SERIES", "SYMBOL", "EX_DT", "PURPOSE"} <= rows[0].keys():
            raise RuntimeError("not a list of corporate actions")
        out: dict[str, list] = {}
        for x in rows:
            if x["SERIES"] in SERIES and x["EX_DT"]:
                row = [date.fromisoformat(x["EX_DT"].strip()).isoformat(), " ".join((x["PURPOSE"] or "").split())]
                if row not in out.setdefault(x["SYMBOL"], []):   # listed once per series
                    out[x["SYMBOL"]].append(row)
        self._keep(self._path(d, ".actions"), out)

    @staticmethod
    def _keep(path, body: dict) -> None:
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(body))
        tmp.replace(path)


def _member(get: Callable, url: str, prefix: str) -> bytes:
    """One small file out of a zip on NSE's server, without downloading the rest (a hundred times its size)."""
    r = get(url, Range="bytes=-4000")
    if r.status_code == 200:                          # the whole zip
        z = zipfile.ZipFile(io.BytesIO(r.content))
        name = next((n for n in z.namelist() if n.lower().startswith(prefix)), None)
        if name is None:
            raise RuntimeError(f"no {prefix} file in it")
        return z.read(name)
    if r.status_code != 206:
        raise RuntimeError(f"HTTP {r.status_code}")
    end, at = r.content, r.content.find(b"PK\x01\x02")
    while at >= 0:                                    # the zip's own directory
        how, = struct.unpack_from("<H", end, at + 10)
        crc, size = struct.unpack_from("<II", end, at + 16)
        n, = struct.unpack_from("<H", end, at + 28)
        start, = struct.unpack_from("<I", end, at + 42)
        if end[at + 46:at + 46 + n].decode("latin-1").lower().startswith(prefix):
            b = get(url, Range=f"bytes={start}-{start + 30 + n + 300 + size}")
            if b.status_code != 206:
                raise RuntimeError(f"HTTP {b.status_code}")
            skip = 30 + sum(struct.unpack_from("<HH", b.content, 26))
            raw = b.content[skip:skip + size]
            raw = zlib.decompressobj(-15).decompress(raw) if how else raw
            if zlib.crc32(raw) != crc:
                raise RuntimeError(f"the {prefix} file is damaged")
            return raw
        at = end.find(b"PK\x01\x02", at + 46)
    raise RuntimeError(f"no {prefix} file in it")
