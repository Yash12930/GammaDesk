"""Prices to the page, two instruments on the same bars, and NSE's daily price files."""
import asyncio
import datetime as dt
import io
import json
import zipfile

import pytest
from conftest import IST, NOW, _sleep, real_wait

from backend import dayfiles
from backend.hub import Client, TickHub, normalize_tick
from backend.pairs import Pairs


# ------------------------------------------------------------------ ticks
def test_a_tick():
    t = normalize_tick("5", "105", 100, oi=None, volume=0)
    assert t["token"] == 5 and t["change"] == 5 and t["change_pct"] == 5 and "oi" not in t and t["volume"] == 0
    assert "change" not in normalize_tick(5, 105) and "change" not in normalize_tick(5, 105, 0)


def test_ticks_add_to_what_is_known(clock):
    h = TickHub()
    h.push(normalize_tick(1, 100, 80, oi=5, more={"buy_qty": 9}))
    h.push(normalize_tick(1, 120, more={"sell_qty": 4}))
    assert h.latest[1]["change"] == 40 and h.latest[1]["change_pct"] == 50 and h.latest[1]["oi"] == 5 and "more" not in h.latest[1]
    assert h.more[1] == {"buy_qty": 9, "sell_qty": 4} and h.ltp("1") == 120 and h.ltp(2) is None
    h.push(normalize_tick(1, 60, 50))
    assert h.latest[1]["change"] == 10


class Ws:
    def __init__(self, fail=False): self.got, self.fail = [], fail

    async def send_text(self, s):
        if self.fail:
            raise RuntimeError("gone")
        self.got.append(json.loads(s))


def flushed(h, turns=1):
    """The hub's loop, run for a few turns."""
    async def go():
        n, real = 0, asyncio.sleep

        async def nap(_):
            nonlocal n
            if n == turns:
                raise asyncio.CancelledError
            n += 1
            await real(0)
        asyncio.sleep = nap
        try:
            await h.run()
        except asyncio.CancelledError:
            pass
        finally:
            asyncio.sleep = real
    asyncio.run(go())


def test_each_page_gets_its_own_tokens(clock):
    h, a, b, gone = TickHub(), Client(Ws()), Client(Ws()), Client(Ws(fail=True))
    a.tokens, b.tokens, gone.tokens = {1}, {3}, {1}
    h.clients = {a, b, gone}
    seen = []
    h.on_flush = [lambda p: 1 / 0, lambda p: seen.append(set(p))]  # one failing doesn't stop the rest
    h.push_many([normalize_tick(1, 5), normalize_tick(2, 6), normalize_tick(1, 7)])
    h.event({"type": "note"})
    flushed(h, 2)
    assert [m["type"] for m in a.ws.got] == ["ticks", "note"] and [t["ltp"] for t in a.ws.got[0]["data"]] == [7]
    assert b.ws.got == [{"type": "note"}] and h.clients == {a, b} and seen == [{1, 2}]


# ------------------------------------------------------------------ pairs
def bar(t, c):
    return {"time": t, "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1}


def test_only_shared_bars(w, monkeypatch):
    a, b = w.stock("TCS"), w.stock("INFY")
    d = lambda n, h=9: int(dt.datetime(2026, 12, n, h, 15, tzinfo=IST).timestamp())
    rows = {(a.token, "1D"): [bar(d(21), 1), bar(d(22), 2), bar(d(23), 0), bar(d(24), 4)],
            (b.token, "1D"): [bar(d(22, 0), 20), bar(d(23, 0), 30), bar(d(24, 0), 40), bar(d(25, 0), 50)],  # stamped at another hour
            (a.token, "5m"): [bar(d(24), 5), bar(d(24) + 300, 6)], (b.token, "5m"): [bar(d(24) + 300, 60), bar(d(24) + 600, 70)]}
    asked = []
    monkeypatch.setattr(w.feed, "candles", lambda i, iv, s, e: asked.append((i.token, iv)) or rows[(i.token, iv)])
    p = Pairs(w.feed)
    r = p.series(a, b, "5m", 5, None)
    assert r["daily"] == [[d(22), 2, 20], [d(24), 4, 40]] and r["rows"] == [[d(24) + 300, [6, 7, 5, 6], [60, 61, 59, 60]]]
    assert p.series(a, b, "1D", 5, None)["rows"][0] == [d(22), [2, 3, 1, 2], [20, 21, 19, 20]] and len(asked) == 4  # reused
    weeks = []
    p.series(a, b, "1W", 5, lambda x: weeks.append(len(x)) or x[:1])
    assert weeks == [2, 2]
    w.clock.go(61)
    p.series(a, b, "5m", 5, None)
    assert len(asked) == 6  # the 5-minute ones only
    assert p.series(a, a, "1D", 5, None)["daily"] == [[d(21), 1, 1], [d(22), 2, 2], [d(24), 4, 4]]


def test_pairs_that_share_nothing(w, client, monkeypatch):
    monkeypatch.setattr(w.main.pairs, "_cache", type(w.main.pairs._cache)())
    r = client.get("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=5m").json()
    assert r["rows"] and r["daily"] and r["a"]["symbol"] == "TCS"
    assert client.get("/api/pair?a=TCS|EQ&b=NOPE|EQ").status_code == 404 and client.get("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=2m").status_code == 400
    monkeypatch.setattr(w.main.pairs, "_cache", type(w.main.pairs._cache)())
    monkeypatch.setattr(w.feed, "candles", lambda *a: [])
    r = client.get("/api/pair?a=TCS|EQ&b=INFY|EQ&interval=1W").json()
    assert r["rows"] == [] == r["daily"]
    monkeypatch.setattr(w.main.pairs, "_cache", type(w.main.pairs._cache)())
    monkeypatch.setattr(w.feed, "candles", lambda *a: 1 / 0)
    assert client.get("/api/pair?a=TCS|EQ&b=INFY|EQ").status_code == 502


# ------------------------------------------------------------------ NSE's daily files
DAYS = [dt.date(2026, 12, d) for d in (22, 23, 24)]


def nse(day, rows, dated=None, pad=1000):
    lines = ["TradDt,TckrSymb,SctySrs,OpnPric,ClsPric,ISIN"]
    lines += [f"{dated or day},{s},{ser},{o},{c},{isin}" for s, ser, o, c, isin in rows]
    lines += [f"{day},PAD{i},EQ,10,10,P{i}" for i in range(pad)]
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x.csv", "\n".join(lines))
    return b.getvalue()


@pytest.fixture
def files(w, monkeypatch, tmp_path):
    """DayFiles on a fake NSE: web[date] = the price file's zip, acts[date] = the corporate actions' (or an HTTP code)."""
    web, asked, acts, parts = {}, [], {}, []

    def get(url, headers, timeout):
        reply = lambda code, body=b"": type("R", (), {"status_code": code, "content": body})()
        if "/pr/" in url:
            day = next(d for d in DAYS + [NOW.date()] if f"PR{d:%d%m%y}" in url)
            x = acts.get(day, 404)
            if isinstance(x, int):
                return reply(x)
            if acts.get("whole"):
                return reply(200, x)
            a, b = headers["Range"].removeprefix("bytes=").split("-")
            parts.append(headers["Range"])
            return reply(206, x[-int(b):] if not a else x[int(a):int(b) + 1])
        day = next(d for d in DAYS + [NOW.date()] if f"{d:%Y%m%d}" in url)
        asked.append(day)
        x = web.get(day, 404)
        return reply(x if isinstance(x, int) else 200, x)
    monkeypatch.setattr(dayfiles._http, "get", get)
    monkeypatch.setattr(w.feed, "daily_files", True, raising=False)
    stamp = lambda d: int(dt.datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp())
    monkeypatch.setattr(w.feed, "candles", lambda *a: [{"time": stamp(d), "close": 1} for d in DAYS + [NOW.date()]])
    over = []

    class Files(dayfiles.DayFiles):
        def _build(self):  # its thread outlives the test: it then does nothing, or it would ask the next test's NSE
            if not over:
                super()._build()
    monkeypatch.setattr(dayfiles, "DayFiles", Files)
    f = Files(lambda: w.feed, tmp_path / "nse")
    f.web, f.asked_days, f.acts, f.parts = web, asked, acts, parts
    yield f
    over.append(True)


def test_the_table(files):
    files.web.update({DAYS[0]: nse(DAYS[0], [("AAA", "EQ", 9, 10, "I1"), ("BBB", "EQ", 9, 10, "I2"), ("CCC", "EQ", 9, 10, "I3"), ("DDD", "EQ", 9, 10, "I4"), ("EEE", "EQ", 0, 0, "I5")]),
                      DAYS[1]: nse(DAYS[1], [("AAA", "EQ", 10, 11, "I1"), ("BBB", "EQ", 5, 5, "I2"), ("CCC", "BE", 10, 11, "I9"), ("AAA", "BZ", 1, 1, "I1"), ("ZZZ", "N1", 1, 1, "I8")]),
                      DAYS[2]: nse(DAYS[2], [("AAA", "BE", 11, 12, "I1"), ("BBB", "EQ", 5, 6, "I2"), ("CCC", "EQ", 11, 12, "I9"), ("DDD", "EQ", 9, 10, "I4")])})
    assert files.table() is None and files.loading and real_wait(lambda: files.table())
    t = files.table()
    assert t.sessions == ["2026-12-22", "2026-12-23", "2026-12-24"] and not files.loading and files.error is None
    assert list(t.closes["AAA"]) == [10, 11, 12] and t.clean_from["AAA"] == 0 and t.blind == tuple(t.sessions)
    assert t.clean_from["BBB"] == 1 and t.clean_from["CCC"] == 1      # opened at half; another ISIN
    assert list(t.closes["DDD"]) == [10, 0, 10] and t.clean_from["DDD"] == 2 and "ZZZ" not in t.closes and "EEE" not in t.closes


def test_kept_on_disk_and_old_ones_removed(files, w):
    files.web.update({d: nse(d, []) for d in DAYS})
    files.table(), real_wait(lambda: files.table())
    (files.folder / "20200101.json").write_text("{}")
    again = dayfiles.DayFiles(lambda: w.feed, files.folder)
    files.web.clear()
    (files.folder / "20261223.json").write_text("{bad")  # cut short: fetched again
    files.web[DAYS[1]] = nse(DAYS[1], [])
    assert real_wait(lambda: again.table()) and files.asked_days[3:] == [DAYS[1]]
    assert real_wait(lambda: sorted(p.name for p in files.folder.iterdir()) == ["20261222.json", "20261223.json", "20261224.json"])


@pytest.mark.parametrize("last,why", [(404, "HTTP 404"), (nse(DAYS[2], [("AAA", "EQ", 1, 1, "I")], dated="2026-12-23"), "is dated 2026-12-23"), (nse(DAYS[2], [], pad=5), "only 5 stocks"), (b"<html>", "zip")])
def test_a_file_that_is_not_right_means_none_are_used(files, last, why):
    files.web.update({DAYS[0]: nse(DAYS[0], []), DAYS[1]: nse(DAYS[1], []), DAYS[2]: last})
    files.table()
    assert real_wait(lambda: files.error) and why in files.error and files.table() is None and not files.loading
    files.web[DAYS[2]] = nse(DAYS[2], [])
    assert real_wait(lambda: files.table() or _sleep(0.001))  # tried again later


def test_the_older_sessions_follow(files, monkeypatch):
    monkeypatch.setattr(dayfiles, "STAGES", (2,))
    files.web.update({d: nse(d, [("AAA", "EQ", 9, 10, "I1")]) for d in DAYS[1:]})
    files.table()
    assert real_wait(lambda: files.error) and "2026-12-22" in files.error  # the oldest isn't to be had
    t = files.table()
    assert t.sessions == ["2026-12-23", "2026-12-24"] and t.older and not files.loading and set(files.asked_days[:2]) == set(DAYS[1:])
    assert real_wait(lambda: not files.table().older or _sleep(0.001))  # given up, after a few tries: asked of the broker from then on
    files.web[DAYS[0]] = nse(DAYS[0], [("AAA", "EQ", 9, 10, "I1")])
    assert real_wait(lambda: len(files.table().sessions) == 3 or _sleep(0.001))  # tried again later
    assert list(files.table().closes["AAA"]) == [10, 10, 10] and files.asked_days.count(DAYS[1]) == 1


def test_usable_before_the_older_ones_are_there(files, monkeypatch):
    monkeypatch.setattr(dayfiles, "STAGES", (2,))
    files.web.update({d: nse(d, []) for d in DAYS})
    seen, load = [], files._load
    monkeypatch.setattr(files, "_load", lambda d: (seen.append(files._table) if d == DAYS[0] and not seen else None) or load(d))
    files.table()
    assert real_wait(lambda: files.table() and len(files.table().sessions) == 3)
    assert seen[0].older and len(seen[0].sessions) == 2


def actions(rows, name="bc24122026.csv"):
    """PRddmmyy.zip: a big file, then the list."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("an24122026.txt", "\n".join(str(i * 7919) for i in range(20000)))
        z.writestr(name, "\n".join(["SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE"]
                                    + [f"{ser},{s},{s} Ltd,{ex},,,{ex},,,{why}" for ser, s, ex, why in rows]))
    return b.getvalue()


@pytest.mark.parametrize("purpose,close,want", [
    ("BONUS 1:1", 100, 0.5), ("BONUS 1:4", 100, 0.8), ("FVSPLT FRM RS 10 TO RE 1", 100, 0.1), ("FV SPLT FRM RS 10 TO 2", 100, 0.2),
    ("DIV - RS 2 PER SH", 100, 0.98), ("DIV - RS 1.99 PER SH", 100, 1), ("INTDIV-RS11/SPLDIV-RS46", 1000, 0.943), ("INTDIV - RS. 1.50 PER SH", 10, 0.85),
    ("DIVIDEND RS 7.50 PER SH", 100, 0.925), ("INTDVSPDVRS 7.50 & 86.50", 940, 0.9), ("BUY BACK", 100, 1),
    ("DIV - RS 60 PER SH", 100, None), ("DIV - RS PER SH", 100, None), ("RIGHTS 3:10 @PRM RS 50/-", 100, None), ("RGHTS 2:21 @PRM RS 748/-", 100, None),
    ("DEMERGER", 100, None), ("SCH AGMT-BONUS NCRPS 4:1", 100, None), ("CAPITAL REDUCTION", 100, None), ("REDEMPTION", 100, None), ("SOMETHING NEW 1:1", 100, None)])
def test_what_a_corporate_action_does_to_older_prices(purpose, close, want):
    f = dayfiles.factor(purpose, close)
    assert f == want if want is None else abs(f - want) < 1e-9


def test_prices_are_adjusted_by_nse_s_list(files):
    a, b, c = DAYS
    files.web.update({
        a: nse(a, [("SPLIT", "EQ", 100, 100, "I1"), ("BOTH", "EQ", 100, 100, "I2"), ("DIVI", "EQ", 100, 100, "I3"), ("RIGHT", "EQ", 100, 100, "I4"), ("CRASH", "EQ", 100, 100, "I5"),
                   ("ODD", "EQ", 100, 100, "I6"), ("OLD", "EQ", 40, 40, "I7"), ("SLEEPY", "EQ", 100, 100, "I8"), ("ISIN", "EQ", 100, 100, "I9"), ("LATE", "EQ", 100, 100, "Ia"), ("ASLEEP", "EQ", 100, 100, "Ib")]),
        b: nse(b, [("ASLEEP", "EQ", 100, 100, "Ib"), ("SPLIT", "EQ", 21, 20, "J1"), ("BOTH", "EQ", 10, 11, "J2"), ("DIVI", "EQ", 97, 98, "I3"), ("RIGHT", "EQ", 95, 95, "I4"), ("CRASH", "EQ", 80, 80, "I5"),
                   ("ODD", "EQ", 100, 100, "I6"), ("NEWNAME", "EQ", 41, 42, "I7"), ("ISIN", "EQ", 100, 100, "J9"), ("LATE", "EQ", 100, 100, "Ia")]),
        c: nse(c, [("SPLIT", "EQ", 20, 22, "J1"), ("BOTH", "EQ", 11, 12, "J2"), ("DIVI", "EQ", 98, 99, "I3"), ("RIGHT", "EQ", 95, 96, "I4"), ("CRASH", "EQ", 80, 81, "I5"),
                   ("ODD", "EQ", 20, 21, "I6"), ("NEWNAME", "EQ", 21, 22, "I7"), ("SLEEPY", "EQ", 52, 50, "I8"), ("ISIN", "EQ", 99, 98, "J9"), ("LATE", "EQ", 100, 100, "Ia")])})
    B, C, now = b.isoformat(), c.isoformat(), NOW.date().isoformat()
    files.acts.update({
        a: actions([("EQ", "LATE", B, "BONUS 1:1")]),   # put off: the list of the day itself no longer has it
        b: actions([("EQ", "SPLIT", B, "FVSPLT FRM RS 10 TO RS 2"), ("EQ", "BOTH", B, "BONUS 1:1"), ("EQ", "BOTH", B, "FVSPLT FRM RS 10 TO RS 2"), ("N1", "CRASH", B, "BONUS 1:1"),
                    ("EQ", "DIVI", B, "DIV - RS 3 PER SH"), ("BE", "DIVI", B, "DIV - RS 3 PER SH"), ("EQ", "RIGHT", B, "RIGHTS 1:4 @PRM RS 50/-"), ("EQ", "SLEEPY", B, "BONUS 1:1")]),
        c: actions([("EQ", "NEWNAME", C, "BONUS 1:1"), ("EQ", "ASLEEP", C, "DIV - RS 8 PER SH"), ("EQ", "SPLIT", now, "BONUS 1:1"), ("EQ", "DIVI", now, "DIV - RS 1 PER SH"), ("EQ", "RIGHT", now, "DEMERGER"), ("EQ", "ODD", "2027-01-05", "BONUS 1:1")])})
    files.table()
    assert real_wait(lambda: files.table())
    t = files.table()
    closes = lambda s: [round(x, 4) for x in t.closes[s]]
    assert t.blind == () and closes("SPLIT") == [20, 20, 22] and closes("BOTH") == [10, 11, 12] and closes("DIVI") == [97, 98, 99]
    assert closes("CRASH") == [100, 80, 81] and closes("LATE") == [100, 100, 100]  # a fall without an action behind it is a fall
    assert closes("NEWNAME") == [20, 21, 22] and closes("SLEEPY") == [50, 0, 50] and t.at("SLEEPY", 1) == 0
    assert {s: t.clean_from[s] for s in ("SPLIT", "BOTH", "DIVI", "CRASH", "NEWNAME", "SLEEPY", "LATE")} == dict.fromkeys(("SPLIT", "BOTH", "DIVI", "CRASH", "NEWNAME", "SLEEPY", "LATE"), 0)
    assert (t.clean_from["RIGHT"], t.clean_from["ISIN"], t.clean_from["ODD"]) == (1, 1, 2)
    assert (t.changed["SPLIT"], t.changed["NEWNAME"], t.changed["CRASH"]) == (1, 2, 0)
    assert t.today == {"SPLIT": 0.5, "RIGHT": None, "ASLEEP": 0.92}    # ASLEEP hasn't traded since its dividend
    assert closes("ASLEEP") == [100, 100, 0]
    assert all(x.startswith("bytes=") for x in files.parts) and len(files.parts) == 6


def test_a_list_that_comes_later(files, w):
    a, b, c = DAYS
    files.web.update({d: nse(d, [("AAA", "EQ", o, o, i)]) for d, o, i in ((a, 100, "I1"), (b, 50, "J1"), (c, 50, "J1"))})
    files.acts.update({a: actions([("EQ", "X", "2027-01-01", "BUY BACK")]), b: 404, c: b"<html>"})
    files.table()
    assert real_wait(lambda: files.table())
    assert files.table().blind == (b.isoformat(), c.isoformat()) and files.table().clean_from["AAA"] == 1 and files.error is None
    files.acts.update({b: actions([("EQ", "AAA", b.isoformat(), "BONUS 1:1")]), c: actions([("EQ", "AAA", b.isoformat(), "BONUS 1:1")]), "whole": True})  # a server that knows no parts
    files._next = 0
    assert real_wait(lambda: files.table().blind == ())
    assert list(files.table().closes["AAA"]) == [50, 50, 50] and files.table().clean_from["AAA"] == 0
    (files.folder / "20261223.actions.json").write_text("[bad")
    assert files._actions(b) is None and not (files.folder / "20261223.actions.json").exists()


def test_nse_turning_requests_away_is_respected(files, monkeypatch):
    monkeypatch.setattr(dayfiles, "STAGES", (2,))
    files.web.update({d: nse(d, [("AAA", "EQ", 9, 10, "I1")]) for d in DAYS[1:]})
    files.web[DAYS[0]] = 403
    files.acts.update({d: actions([("EQ", "X", "2027-01-01", "BUY BACK")]) for d in DAYS})
    files.table()
    assert real_wait(lambda: files.error) and "refusing" in files.error
    assert len(files.table().sessions) == 2 and files.table().older and files.table().blind == ()
    n = len(files.asked_days) + len(files.parts)
    with pytest.raises(dayfiles.Refused):
        files._get("https://nsearchives.nseindia.com/x")
    assert len(files.asked_days) + len(files.parts) == n     # nothing was sent


def test_no_calendar(files, w, monkeypatch):
    monkeypatch.setattr(w.feed, "candles", lambda *a: [])
    files.table()
    assert real_wait(lambda: files.error == "no session calendar")


def test_not_for_another_feed(files, w, monkeypatch):
    monkeypatch.setattr(w.feed, "daily_files", False)
    assert files.table() is None and not files.loading and not files.asked_days


def test_the_next_day_the_table_is_built_again(files, w):
    files.web.update({d: nse(d, []) for d in DAYS + [NOW.date()]})
    files.table(), real_wait(lambda: files.table())
    w.clock.to(NOW.replace(hour=0) + dt.timedelta(days=1))
    assert files.table() is None and files.loading and real_wait(lambda: files.table()) and files.table().day == dt.date(2026, 12, 29)
