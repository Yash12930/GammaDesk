"""Movers: which price is "then", which is "now", and what is left out when either isn't known."""
import datetime as dt
import json
import time
from array import array

import pytest
from conftest import DATA, IST, NOW, real_wait

from backend import scanner as sc
from backend import watchlists
from backend.dayfiles import Table
from backend.instruments import InstrumentStore
from backend.models import Instrument


class Feed:
    """Prices as a test sets them: px[token] = (ltp, open, previous close)."""
    name, ready = "fake", True

    def __init__(self):
        exp, self.instruments = dt.date(2027, 1, 26), InstrumentStore()
        self.instruments.load([
            Instrument(1, "AAA", "NSE", "AAA", "EQ"), Instrument(2, "BBB", "NSE", "BBB", "EQ"), Instrument(3, "CCC", "NSE", "CCC", "EQ"),
            Instrument(11, "AAA27JANFUT", "NFO", "AAA", "FUT", exp), Instrument(12, "BBB27JANFUT", "NFO", "BBB", "FUT", exp),
            Instrument(21, "GOLD27JANFUT", "MCX", "GOLD", "FUT", exp), Instrument(22, "GOLD27FEBFUT", "MCX", "GOLD", "FUT", exp + dt.timedelta(30)),
            *(Instrument(30 + i, s, "NSE", s, "EQ") for i, s in enumerate(["DDD-BE", "EEE-SM", "BAJAJ-AUTO", "NAM-INDIA", "FF", "GOLDBEINAV"])),
            Instrument(40, "AAA", "BSE", "AAA", "EQ")])
        self.px = {t: (100.0, 100.0, 100.0) for t in self.instruments.by_token}
        self.live, self.down, self.hist, self.asked, self.on_price = set(), None, {}, [], None

    daily_files = False

    def stream_prices(self, tokens, on_price): self.streamed, self.on_price = list(tokens), on_price
    def streaming(self): return self.live
    def hist_wait(self, weight=1): pass

    def snapshot(self, tokens):
        if self.down:
            raise self.down
        return {t: dict(zip(("ltp", "open", "close"), self.px[t])) for t in tokens if t in self.px}

    def candles(self, inst, interval, start, end, continuous=False):
        self.asked.append((inst.token, "before" if continuous else interval))
        rows = self.hist.get((inst.token, self.asked[-1][1]), [])
        if isinstance(rows, Exception):
            raise rows
        return [{"time": int(t), "close": c} for t, c in rows]


@pytest.fixture
def s(w):
    f = Feed()
    x = sc.Scanner(lambda: f, 10, 60)
    x.f, x._ahead, x.daily.ahead = f, True, lambda tokens: None   # nothing is fetched ahead, unless a test does
    return x


def go(s, clock, seconds, **px):
    """Time passes, sampled every 10 s, then AAA / BBB / CCC trade at new prices."""
    for _ in range(int(seconds // 10)):
        clock.go(10)
        s.sample()
    clock.go(1)
    for k, v in px.items():
        t = {"AAA": 1, "BBB": 2, "CCC": 3, "GOLD": 21}[k]
        s.f.px[t] = (v,) + s.f.px[t][1:]
    s.sample()


def hits(r):
    return {x["instrument"]["symbol"]: x["change_pct"] for x in r["rows"]}


def until(s, *a, key="loading", **k):
    """Scan as the page does, until the history has come."""
    out = []
    assert real_wait(lambda: out.append(s.scan(*a, **k)) or not out[-1][key]), out[-1]
    return out[-1]


# ------------------------------------------------------------------ minutes
def test_moved_in_the_last_minutes(s, clock):
    s.sample()
    go(s, clock, 300, AAA=103, BBB=95)
    r = s.scan("fno", 5, 2)
    assert hits(r) == {"AAA": 3.0} and r["priced"] == 2 and r["universe_size"] == 2 and r["matches"] == 1 and not r["loading"] and not r["error"]
    assert r["rows"][0]["ref_price"] == 100 and r["rows"][0]["change"] == 3 and r["rows"][0]["day_change_pct"] == 3
    assert hits(s.scan("fno", 5, 2, "down")) == {"BBB": -5.0} and list(hits(s.scan("fno", 5, 2, "both"))) == ["BBB", "AAA"]
    assert list(hits(s.scan("fno", 5, 0, "both"))) == ["BBB", "AAA"] and hits(s.scan("fno", 5, -5)) == {"AAA": 3.0}
    assert hits(s.scan("fno", 5, 3)) == {"AAA": 3.0} and not hits(s.scan("fno", 5, 3.01))


def test_only_the_move_inside_the_window_counts(s, clock):
    s.sample()
    go(s, clock, 120, AAA=110)
    go(s, clock, 300, AAA=111)
    assert hits(s.scan("fno", 5, 0.5)) == {"AAA": 0.91} and hits(s.scan("fno", 7, 0.5)) == {"AAA": 11.0}


def test_the_most_rows_shown(s, clock):
    s.sample()
    go(s, clock, 60, AAA=103, BBB=104)
    r = s.scan("fno", 1, 1, limit=1)
    assert list(hits(r)) == ["BBB"] and r["matches"] == 2


@pytest.mark.parametrize("a", [("nope", 5, 2), ("fno", 5, 2, "sideways"), ("fno", 5, float("nan")), ("fno", float("nan"), 2), ("fno", 5, float("inf"))])
def test_asked_for_what_there_is_not(s, a):
    s.sample()
    with pytest.raises(ValueError):
        s.scan(*a)


def test_the_page_gets_a_400(w, client):
    for q in ("universe=x", "direction=x", "pct=nan", "minutes=nan", "pct=inf"):
        assert client.get(f"/api/scanner?{q}").status_code == 400, q
    assert client.get("/api/scanner/universes").json()["max_days"] == 250


def test_an_old_price_is_not_shown(s, clock):
    s.sample()
    s.f.down = OSError("no network")
    clock.go(44)
    assert s.scan("fno", 1, 0, since_open=True)["priced"] == 2
    clock.go(2)
    s.last_error = "no network"
    r = s.scan("fno", 1, 0, since_open=True)
    assert not r["rows"] and "since 11:00:00: no network" in r["error"]


def test_before_the_first_price(s):
    assert s.scan("fno", 5, 2)["error"] == "no live prices yet" and s.scan("watchlists", 5, 2)["error"] is None


def test_a_streamed_price_stands_until_it_changes(s, clock):
    s.f.live = {1}
    s.sample()
    s.f.on_price(1, 105, 100, 100)
    clock.go(3600)  # AAA hasn't traded for an hour; BBB isn't streamed
    r = s.scan("fno", 5, 1, since_open=True)
    assert hits(r) == {"AAA": 5.0} and r["priced"] == 1 and r["live"]


def test_a_tick_newer_than_the_rest_answer_is_kept(s, monkeypatch):
    snap = s.f.snapshot

    def slow(tokens):
        s.f.on_price(1, 107, 100, 100)
        return snap(tokens)
    monkeypatch.setattr(s.f, "snapshot", slow)
    s.sample()
    assert s.now[1][0] == 107 and s.now[2][0] == 100


def test_rest_down_with_and_without_the_stream(s, clock):
    s.sample()
    s.f.down = OSError("no network")
    clock.go(60)
    with pytest.raises(OSError):
        s.sample()
    s.f.live = {1, 2}
    s.sample()
    assert s.scan("fno", 1, 0, "both")["priced"] == 2


def test_no_prices_at_all(s):
    s.f.px = {}
    with pytest.raises(RuntimeError, match="no prices"):
        s.sample()
    assert s.count == 0


def test_a_gap_is_filled_from_minute_candles(s, clock):
    s.sample()
    clock.go(1800)  # asleep
    s.f.px[1] = (120, 100, 100)
    s.sample()
    t = NOW.timestamp() + 1800 - 600
    s.f.hist = {(1, "1m"): [(t - 7200, 90), (t - 60, 100), (t, 119)], (2, "1m"): [(t + 60, 100)]}  # BBB: first traded since
    r = s.scan("fno", 10, 2)
    assert not r["rows"] and r["loading"] == 2
    r = until(s, "fno", 10, 2)
    assert hits(r) == {"AAA": 20.0} and r["priced"] == 1  # the bar that had ended, not the one that began then


def test_minute_candles_that_cannot_be_read(s, clock):
    s.sample()
    clock.go(1800)
    s.sample()
    s.f.hist = {(1, "1m"): OSError("403"), (2, "1m"): OSError("403")}
    assert real_wait(lambda: "403" in (s.scan("fno", 10, 2)["error"] or ""))
    t = clock_now() - 600
    s.f.hist = {(k, "1m"): [(t - 60, 50)] for k in (1, 2)}
    r = until(s, "fno", 10, 2)
    assert hits(r) == {"AAA": 100.0, "BBB": 100.0} and not r["error"]


def clock_now():
    return time.time()


def test_a_minute_nobody_waits_for_is_not_fetched(s, clock):
    m = s.minutes
    with m._cv:  # asked 21 s ago
        m._want[1] = (time.time() - 600, time.time() - 21)
        m._want[2] = (time.time() - 600, time.time())
        m._cv.notify()
    assert real_wait(lambda: 2 in m.bars) and s.f.asked == [(2, "1m")]


def test_the_earliest_time_asked_for_wins(s):
    m, t = s.minutes, time.time()
    s.f.ready = False
    hold = m._cv
    with hold:  # both asked before the fetch begins
        m.price_at([1], t - 600), m.price_at([1], t - 3600), m.price_at([1], t - 60)
        assert m._want[1][0] == t - 3600
    s.f.hist[(1, "1m")] = [(t - 3660, 1), (t - 660, 2), (t - 120, 3)]
    assert real_wait(lambda: 1 in m.bars)


# ------------------------------------------------------------------ the day's samples on disk
def test_a_restart_keeps_the_samples(s, clock):
    s.sample()
    go(s, clock, 600, AAA=105)
    clock.go(20)
    new = sc.Scanner(lambda: s.f, 10, 60)
    new._ahead, new.daily.ahead = True, lambda tokens: None
    new.sample()
    r = new.scan("fno", 10, 2)
    assert hits(r) == {"AAA": 5.0} and not r["loading"] and not s.f.asked


def test_a_file_cut_short(w, clock):
    import threading
    log, lock = sc.MinuteLog(), threading.Lock()
    for i in range(3):
        log.add("fake", time.time(), {1: 100.0 + i, 2: 50.0}, lock)
        clock.go(60)
    f = next((DATA / "movers").glob("*.bin"))
    raw = f.read_bytes()
    n = len(raw) // 3
    f.write_bytes(raw[:n] + raw[n:n + 20] + raw[2 * n:] + raw[:30])  # the second record broke off, and the last
    new = sc.MinuteLog()
    new.load("fake")
    kept = sorted(p for p in new.px[1] if p == p)
    assert kept == [100, 102] and new.slot_at(time.time() - 60) is not None
    f.write_bytes(b"\0" * 50)
    empty = sc.MinuteLog()
    empty.load("fake")
    assert not empty.px


def test_one_sample_a_minute_for_a_day(w, clock):
    import threading
    log, lock = sc.MinuteLog(), threading.Lock()
    clock.to(NOW.replace(second=0))
    t0 = time.time()
    log.add("fake", t0, {1: 1.0, 9: 9.0}, lock), log.add("fake", t0 + 30, {1: 2.0}, lock)
    assert log.px[1][log.slot_at(t0 + 40)] == 1 and log.slot_at(t0 - 1) is None and log.slot_at(t0 + 91) is None
    later = t0 + sc.SLOTS * 60  # the same slot, a day and an hour on
    log.add("fake", later, {1: 3.0}, lock)
    k = log.slot_at(later)
    assert log.px[1][k] == 3 and log.px[9][k] != log.px[9][k]  # 9 wasn't sampled now: not its price of a day ago


def test_old_files_go_and_a_full_disk_is_survived(w, clock, monkeypatch):
    import threading
    log, lock = sc.MinuteLog(), threading.Lock()
    for _ in range(4):
        log.add("fake", time.time(), {1: 1.0}, lock)
        clock.go(86400)
    assert sorted(p.name for p in log.folder.iterdir()) == ["fake-20261230.bin", "fake-20261231.bin"]
    monkeypatch.setattr("pathlib.Path.open", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    log.add("fake", time.time(), {1: 5.0}, lock)
    assert log.px[1][log.slot_at(time.time())] == 5


def test_another_provider_s_samples_are_not_mixed_in(s, clock):
    s.sample()
    s.f.name = "other"
    clock.go(60)
    s.sample()
    assert {p.name.split("-")[0] for p in (DATA / "movers").iterdir()} == {"fake", "other"}


# ------------------------------------------------------------------ days
D = dt.date.fromisoformat
FRI, THU, WED, TUE = D("2026-12-25"), D("2026-12-24"), D("2026-12-23"), D("2026-12-22")


def day(d):
    return dt.datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()


def daily(*rows):
    return [(day(d), c) for d, c in rows]


def test_since_the_open(s):
    s.f.px[1], s.f.px[2] = (105, 100, 90), (105, None, 90)
    s.sample()
    r = s.scan("fno", 5, 1, since_open=True)
    assert hits(r) == {"AAA": 5.0} and r["since_open"] and "minutes" not in r


def test_one_day_is_the_exchange_s_own_close(s):
    s.f.px[1], s.f.px[2] = (105, 101, 100), (90, 99, 100)
    s.sample()
    assert hits(s.scan("fno", 5, 1, "both", days=1)) == {"BBB": -10.0, "AAA": 5.0} and not s.f.asked


def test_sessions_back(s):
    s.f.px[1] = (110, 101, 100)
    s.f.hist = {(1, "1D"): daily((TUE, 70), (WED, 80), (THU, 88), (FRI, 100), (NOW.date(), 110)), (2, "1D"): daily((FRI, 100), (NOW.date(), 100))}
    s.sample()
    assert s.scan("fno", 5, 1, days=2)["loading"] == 2
    r = until(s, "fno", 5, 1, days=2)
    assert hits(r) == {"AAA": 25.0} and r["rows"][0]["ref_date"] == "2026-12-24" and r["too_new"] == 1
    assert hits(s.scan("fno", 5, 1, days=4)) == {"AAA": 57.14} and s.scan("fno", 5, 1, days=5)["too_new"] == 2
    assert s.scan("fno", 5, 1, days=500)["days"] == 250


@pytest.mark.parametrize("day,n,want", [("2026-12-28", 6, "2026-06-28"), ("2026-12-31", 1, "2026-11-30"), ("2026-03-31", 1, "2026-02-28"), ("2027-01-15", 2, "2026-11-15"), ("2027-01-31", 1, "2026-12-31")])
def test_the_day_months_before(day, n, want):
    assert sc.months_before(D(day), n) == D(want)


def test_months_back(s):
    """The last close on or before that day: 28 November 2026 is a Saturday."""
    s.f.px[1] = s.f.px[2] = (120, 101, 100)
    s.f.hist = {(1, "1D"): daily((D("2026-06-26"), 60), (D("2026-11-27"), 80), (D("2026-11-30"), 90), (FRI, 100), (NOW.date(), 120)), (2, "1D"): daily((D("2026-12-01"), 50), (FRI, 100))}
    s.sample()
    r = until(s, "fno", 5, 1, months=1)
    assert hits(r) == {"AAA": 50.0} and r["rows"][0]["ref_date"] == "2026-11-27" and r["too_new"] == 1 and r["months"] == 1 and "days" not in r
    r = s.scan("fno", 5, 1, months=99)
    assert r["months"] == 12 and not hits(r) and r["too_new"] == 2
    assert hits(s.scan("fno", 5, 1, months=6)) == {"AAA": 100.0}
    assert len(s.f.asked) == 2  # one history call each, however far back


def test_closes_saved_before_they_went_back_a_year(s):
    s.f.px[1] = s.f.px[2] = (110, 101, 100)
    s.f.hist = {(k, "1D"): daily((D("2026-06-26"), 50), (THU, 80), (FRI, 100)) for k in (1, 2)}
    s.sample()
    s.daily.closes = {k: {"at": time.time(), "bars": [["2026-12-24", 80], ["2026-12-25", 100]]} for k in (1, 2)}
    assert hits(s.scan("fno", 5, 1, days=2)) == {"AAA": 37.5, "BBB": 37.5} and not s.f.asked
    assert s.scan("fno", 5, 1, months=6)["loading"] == 2  # not "listed too recently"
    assert hits(until(s, "fno", 5, 1, months=6)) == {"AAA": 120.0, "BBB": 120.0}


def test_on_a_weekend_the_last_session_is_the_one_moving(s, clock):
    clock.to(dt.datetime(2026, 12, 26, 12, 0, tzinfo=IST))
    s.f.px[1] = (100, 95, 88)
    s.f.hist = {(k, "1D"): daily((WED, 80), (THU, 88), (FRI, 100)) for k in (1, 2)}
    s.sample()
    r = until(s, "fno", 5, 1, days=1)
    assert hits(r)["AAA"] == 13.64 and r["rows"][0]["ref_date"] == "2026-12-24"
    assert hits(s.scan("fno", 5, 1, days=2))["AAA"] == 25.0


def test_mcx_before_the_nse_open(s, clock):
    clock.to(NOW.replace(hour=9, minute=5))
    s.f.px[21], s.f.px[1] = (105, 101, 100), (100, 100, 88)
    s.f.hist = {(k, "1D"): daily((THU, 88), (FRI, 100)) for k in (1, 2)}
    s.sample()
    assert hits(s.scan("mcx", 5, 1, days=1)) == {"GOLD27JANFUT": 5.0}  # in session: against Friday
    assert hits(until(s, "fno", 5, 1, days=1))["AAA"] == 13.64           # not yet: Friday against Thursday


def test_a_split_since_the_history_was_fetched(s, clock):
    s.f.px[1], s.f.px[2] = (100, 100, 100), (100, 100, 100)
    s.f.hist = {(k, "1D"): daily((WED, 80), (THU, 90), (FRI, 100)) for k in (1, 2)}
    clock.to(NOW.replace(hour=0, minute=5))
    s.sample()
    until(s, "fno", 5, 1, days=2)
    clock.to(NOW)
    s.f.px[1] = (52, 51, 50)  # 1:2; the candles are adjusted for it only when fetched again
    s.sample()
    s.f.asked.clear()
    assert s.scan("fno", 5, 1, days=2)["loading"] == 1
    s.f.hist[(1, "1D")] = daily((WED, 40), (THU, 45), (FRI, 50))
    r = s.scan("fno", 5, 1, days=2)
    assert real_wait(lambda: s.f.asked == [(1, "1D")]) and "AAA" not in hits(r)


def test_history_that_cannot_be_read(s):
    s.f.hist = {(k, "1D"): OSError("429") for k in (1, 2)}
    s.sample()
    assert real_wait(lambda: "429" in (s.scan("fno", 5, 1, days=3)["error"] or ""))
    s.f.hist = {(k, "1D"): daily((WED, 80), (THU, 90), (FRI, 100)) for k in (1, 2)}
    assert len(until(s, "fno", 5, 1, days=3)["rows"]) == 2


def readable(path):
    """Saved, and Windows is done putting it in place (it refuses a read in that instant)."""
    try:
        return bool(path.read_text())
    except OSError:
        return False


def test_daily_closes_are_kept_on_disk(s, clock, tmp_path):
    s.f.hist = {(1, "1D"): daily((THU, 90), (FRI, 100), (NOW.date(), 0))}  # a day without a close is no session
    d = s.daily
    d.path = tmp_path / "closes.json"
    assert d.get([1]) == {} and real_wait(lambda: readable(d.path)) and d.pending() == 0
    new = sc.DailyCloses(lambda: s.f, d.path)
    assert new.get([1]) == {1: [["2026-12-24", 90], ["2026-12-25", 100]]}
    clock.to(NOW + dt.timedelta(days=1))  # a session has closed since
    assert new.get([1]) == {} and real_wait(lambda: new.get([1]))
    clock.go(31 * 86400)
    new._save()
    assert json.loads(new.path.read_text()) == {}
    d.path.write_text("[{")
    assert sc.DailyCloses(lambda: s.f, d.path).closes == {}


def test_a_failing_save_does_not_end_the_fetching(s, monkeypatch):
    s.f.hist = {(k, "1D"): daily((FRI, 100)) for k in (1, 2)}
    path, s.daily.path = s.daily.path, DATA / "no" / "such" / "folder.json"
    s.daily.get([1])
    assert real_wait(lambda: 1 in s.daily.closes)
    time.sleep(1)
    s.daily.path = path
    assert real_wait(lambda: s.daily.get([2]))


class Files:
    """NSE's daily files, as built."""
    loading = False

    def __init__(self, closes, clean=None):
        self.t = Table(NOW.date(), ["2026-12-23", "2026-12-24", "2026-12-25"], closes, clean or {k: 0 for k in closes})

    def table(self):
        return self.t


def test_days_from_nse_s_files(s):
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100], "CCC": [80, None, 100]}, {"AAA": 0, "BBB": 2, "CCC": 2})
    s.f.px[1] = s.f.px[2] = s.f.px[3] = (110, 101, 100)
    s.sample()
    s._on_demand["nse"] = time.time()
    s.sample()
    r = s.scan("nse", 5, 1, days=2)
    got = {x["instrument"]["symbol"]: (x["ref_price"], x["ref_date"]) for x in r["rows"]}
    assert got == {"AAA": (90, "2026-12-24")}  # BBB, CCC: a gap or another ISIN between; from the candles instead
    assert real_wait(lambda: {t for t, _ in s.f.asked} >= {2, 3}) and 1 not in {t for t, _ in s.f.asked}


@pytest.mark.parametrize("q,blind", [((52, 51, 50), ()), ((110, 74, 100), ()), ((110, 134, 100), ()), ((110, 93, 100), ("2026-12-25",))])
def test_a_file_that_may_not_be_adjusted_is_not_used(s, q, blind):
    """Another previous close, an open far from it, or not even that far when NSE's list of actions isn't known."""
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100]})
    s.files.t = s.files.t._replace(blind=blind)
    s.f.px[1] = q
    s.sample()
    r = s.scan("fno", 5, 1, days=2)
    assert r["loading"] == 1 and "AAA" not in hits(r)


def test_a_holiday(s):
    """A weekday, but prices still compare with Thursday's close: Friday is the session that is moving."""
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100]})
    s.f.px[1] = s.f.px[2] = (100, 95, 90)
    s.sample()
    r = s.scan("fno", 5, 1, days=1)
    assert hits(r) == {"AAA": 11.11, "BBB": 11.11} and r["rows"][0]["ref_date"] == "2026-12-24"
    assert hits(s.scan("fno", 5, 1, days=2))["AAA"] == 25.0


def test_months_from_nse_s_files(s):
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100]})
    s.files.t = s.files.t._replace(sessions=["2026-11-27", "2026-11-30", "2026-12-25"])
    s.f.px[1] = s.f.px[2] = (120, 101, 100)
    s.sample()
    r = s.scan("fno", 5, 1, months=1)
    assert hits(r) == {"AAA": 50.0, "BBB": 50.0} and r["rows"][0]["ref_date"] == "2026-11-27" and not r["loading"]
    # the older files are on their way: waited for, not asked of the broker
    s.files.t = s.files.t._replace(older=True)
    assert s.scan("fno", 5, 1, months=2)["loading"] == 2 and not s.daily.pending() and not s.f.asked
    s.files.t = s.files.t._replace(older=False)
    s.scan("fno", 5, 1, months=2)
    assert real_wait(lambda: {t for t, _ in s.f.asked} == {1, 2})


def test_the_candles_of_a_stock_with_a_gap_are_kept(s, clock):
    """BBB opened far lower on the 24th. Its candles, fetched days ago, do for as long as the files show nothing since."""
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 50, 100], "CCC": [80, 50, 100]}, {"AAA": 0, "BBB": 1, "CCC": 1})
    s.f.px[1] = s.f.px[2] = (120, 101, 100)
    s.sample()
    at = lambda d: dt.datetime(d.year, d.month, d.day, 20, tzinfo=IST).timestamp()
    s.daily.closes = {2: {"at": at(FRI), "span": 230, "bars": [["2026-12-23", 40], ["2026-12-24", 50], ["2026-12-25", 100]]}}
    r = s.scan("fno", 5, 1, days=3)
    assert hits(r) == {"AAA": 50.0, "BBB": 200.0} and not s.f.asked and not r["loading"]
    s.daily.closes[2]["bars"].pop(0)  # listed since
    r = s.scan("fno", 5, 1, days=3)
    assert "BBB" not in hits(r) and r["too_new"] == 1 and not s.f.asked
    s.daily.closes[2]["at"] = at(THU)  # on the day of the gap itself: not sure to be adjusted for it
    s.scan("fno", 5, 1, days=3)
    assert real_wait(lambda: s.f.asked == [(2, "1D")])


def test_a_fall_without_an_action_is_a_fall(s):
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100]})
    s.f.px[1] = (81, 80, 100)
    s.sample()
    assert hits(s.scan("fno", 5, 1, "down", days=2)) == {"AAA": -10.0} and not s.f.asked


@pytest.mark.parametrize("close", [100, 50])  # Kite's previous close on the day of a 1:1 bonus, adjusted or not
def test_an_action_today(s, clock, close):
    s.files = Files({"AAA": [80, 90, 100], "BBB": [80, 90, 100]})
    s.files.t = s.files.t._replace(today={"AAA": 0.5, "BBB": None})
    s.f.px[1], s.f.px[2] = (54, 51, close), (54, 99, 100)
    s.f.hist = {(2, "1D"): daily((WED, 40), (THU, 45), (FRI, 50))}
    s.daily.closes = {2: {"at": NOW.replace(hour=1).timestamp(), "span": 425, "bars": [["2026-12-24", 90], ["2026-12-25", 100]]}}  # from before it
    s.sample()
    r = s.scan("fno", 5, 1, days=2)
    assert hits(r) == {"AAA": 20.0} and r["loading"] == 1    # BBB: a demerger; its candles, fetched today
    assert hits(until(s, "fno", 5, 1, days=2)) == {"AAA": 20.0, "BBB": 20.0} and s.f.asked == [(2, "1D")]
    s.f.px[1] = (100, 0, close)     # no trade yet today: its price is from before the bonus
    clock.go(60), s.sample()
    assert hits(s.scan("fno", 5, 1, days=2))["AAA"] == 11.11
    clock.to(NOW.replace(hour=9, minute=5))    # not trading yet: Friday's prices, nothing to adjust
    s.f.px[1] = s.f.px[2] = (100, 95, 90)
    s.now.clear(), s.sample()
    assert hits(s.scan("fno", 5, 1, days=2)) == {"AAA": 25.0, "BBB": 25.0}


def test_a_stock_that_does_not_trade_every_day(s):
    s.files = Files({"AAA": [80, 0, 0], "BBB": [0, 0, 100]}, {"AAA": 0, "BBB": 2})
    s.f.px[1], s.f.px[2] = (100, 80, 80), (110, 100, 100)
    s.sample()
    r = s.scan("fno", 5, 1, days=2)
    assert hits(r) == {"AAA": 25.0} and r["rows"][0]["ref_date"] == "2026-12-23"   # its last close before then
    assert r["too_new"] == 1 and not s.f.asked      # no trade before then: nothing to ask the broker for


def test_the_files_do_not_hold_up_commodities(s):
    s.files = Files({"AAA": [80, 90, 100]})
    s.files.t, s.files.loading = None, True
    s.f.hist = {(21, "1D"): daily((D("2025-01-01"), 1), (WED, 80), (THU, 90), (FRI, 100))}
    s.sample()
    assert hits(until(s, "mcx", 5, 1, days=2)) == {"GOLD27JANFUT": 11.11}


def test_a_contract_younger_than_that(s, tmp_path):
    """Compared with the contract that was the near one then, and marked."""
    s.f.px[21] = (120, 101, 100)
    s.f.hist = {(21, "1D"): daily((D("2026-11-30"), 90), (FRI, 100)), (21, "before"): daily((D("2025-12-26"), 60), (D("2026-11-27"), 80), (D("2026-11-30"), 85))}
    s.daily.closes = {21: {"at": time.time(), "span": 425, "bars": [["2026-11-30", 90], ["2026-12-25", 100]]}}   # saved before they went on
    s.sample()
    r = until(s, "mcx", 5, 1, months=12)
    assert hits(r) == {"GOLD27JANFUT": 100.0} and r["rows"][0]["rolled"] and r["rolled"] == 1 and r["rows"][0]["ref_date"] == "2025-12-26"
    assert s.f.asked == [(21, "1D"), (21, "before")]
    r = s.scan("mcx", 5, 1, days=2)
    assert hits(r) == {"GOLD27JANFUT": 33.33} and not r["rows"][0]["rolled"] and r["rolled"] == 0      # its own bar where there is one
    assert not s.scan("mcx", 5, 1, since_open=True)["rows"][0]["rolled"]


def test_earlier_contracts_that_cannot_be_read(s, clock):
    s.f.hist = {(21, "1D"): daily((THU, 90), (FRI, 100)), (21, "before"): OSError("400")}
    s.sample()
    assert hits(until(s, "mcx", 5, 1, days=2)) == {"GOLD27JANFUT": 11.11}
    r = s.scan("mcx", 5, 1, months=3)
    assert r["too_new"] == 1 and not r["error"] and len(s.f.asked) == 2
    s.f.hist[(21, "before")] = daily((D("2026-09-25"), 50), (D("2026-11-27"), 80))
    clock.go(sc.AHEAD_RETRY + 1)      # tried again in a while, its own bars in use meanwhile
    s.sample()
    assert hits(s.scan("mcx", 5, 1, days=2)) == {"GOLD27JANFUT": 11.11}
    assert real_wait(lambda: hits(s.scan("mcx", 5, 1, months=3)) == {"GOLD27JANFUT": 100.0}) and len(s.f.asked) == 4


def test_the_list_asked_for_last_is_first(s, clock):
    """Not after the thousands of another list, and what nobody waits for any more is dropped."""
    d = s.daily
    with d._cv:
        d.get([1, 2]), clock.go(1), d.get([3, 11]), clock.go(1), d.get([1])
        d.get([12, 1], asked=sc.AHEAD)
        assert list(d._want) == [1, 2, 3, 11, 12]
    assert real_wait(lambda: len(s.f.asked) == 5) and [t for t, _ in s.f.asked] == [1, 3, 11, 2, 12]
    s.f.asked.clear()
    with d._cv:
        d.closes.clear()
        d.get([1]), clock.go(21), d.get([2]), d.get([12], asked=sc.AHEAD)
    assert real_wait(lambda: len(s.f.asked) == 2) and [t for t, _ in s.f.asked] == [2, 12]


def test_what_is_being_fetched_is_not_fetched_again(s, monkeypatch):
    """The page asks every second, a fetch takes about half of one."""
    candles = s.f.candles

    def slow(inst, *a, **k):
        for _ in range(3):
            s.daily.get([1, 2]), s.minutes.price_at([1, 2], time.time() - 600)
        return candles(inst, *a, **k)
    monkeypatch.setattr(s.f, "candles", slow)
    s.f.hist = {(k, iv): [(time.time() - 700, 5)] for k in (1, 2) for iv in ("1D", "1m")}
    s.daily.get([1, 2]), s.minutes.price_at([1, 2], time.time() - 600)
    assert real_wait(lambda: len(s.daily.closes) == 2 == len(s.minutes.bars))
    time.sleep(0)
    assert sorted(s.f.asked) == [(1, "1D"), (1, "1m"), (2, "1D"), (2, "1m")] and not s.daily.pending() and not s.minutes.pending()


def test_commodities_are_fetched_ahead(s, clock):
    del s.daily.ahead
    s._ahead = False
    s.f.hist = {(21, "1D"): OSError("no login")}
    s.sample()
    assert real_wait(lambda: s.daily._failed and 21 in s.minutes.bars)
    n = len(s.f.asked)
    s.sample()
    assert not s.daily.pending() and len(s.f.asked) == n      # not again and again
    s.f.hist = {(21, "1D"): daily((D("2025-01-01"), 1), (THU, 80), (FRI, 100))}
    clock.go(sc.AHEAD_RETRY + 1)
    s.sample()
    assert real_wait(lambda: 21 in s.daily.closes)
    r = s.scan("mcx", 5, 1, days=2)
    assert hits(r) == {"GOLD27JANFUT": 25.0} and not r["loading"]


# ------------------------------------------------------------------ many at once
@pytest.fixture
def bulk(s, clock, monkeypatch):
    """Yahoo, as {symbol: [(time, close)]} or an exception; asked: the symbols of each call."""
    answer, asked = {}, []

    def closes(symbols):
        asked.append(sorted(symbols))
        return known(symbols), True

    def known(symbols):
        if "down" in answer:
            raise RuntimeError("HTTP 429")
        return {k: (array("q", [int(t) for t, _ in v]), array("f", [c for _, c in v])) for k, v in answer.items() if k in symbols}
    monkeypatch.setattr(sc.yahoo, "minute_closes", closes)
    s.f.daily_files = True
    s.files = Files({"AAA": [80, 90, 100]})
    s.sample()
    clock.go(1800)
    s.f.px[1], s.f.px[2] = (120, 100, 100), (110, 100, 100)
    s.sample()
    s.answer, s.bulk = answer, asked
    return s


def test_a_gap_is_filled_many_at_once(bulk):
    s, t = bulk, time.time()
    s.answer.update(AAA=[(t - 3600, 90), (t - 660, 100), (t - 60, 120.5)], BBB=[(t - 660, 100), (t - 60, 105)])
    s.f.hist = {(2, "1m"): [(t - 660, 88)]}
    r = until(s, "fno", 10, 2)
    assert hits(r) == {"BBB": 25.0, "AAA": 20.0} and s.bulk == [["AAA", "BBB"]] and s.f.asked == [(2, "1m")]   # BBB's latest there isn't the live price
    assert hits(s.scan("fno", 40, 2))["AAA"] == 33.33 and len(s.bulk) == 1    # further back: already there
    assert until(s, "mcx", 10, 2)["priced"] == 0 and s.f.asked[-1] == (21, "1m")


@pytest.mark.parametrize("last,ago,used", [(110, 3000, True), (110.5, 3000, False), (110.5, 100, True), (112, 10, False)])
def test_yahoo_s_latest_must_be_the_live_price(bulk, last, ago, used):
    """BBB is at 110. Without a candle for minutes it hasn't traded, so its price is still that one, or Yahoo is behind."""
    s, t = bulk, time.time()
    s.answer.update(AAA=[(t - 60, 120)], BBB=[(t - 7000, 100), (t - ago, last)])
    s.f.hist = {(2, "1m"): [(t - 7000, 50)]}
    until(s, "fno", 60, 2)
    assert s.f.asked == ([] if used else [(2, "1m")])


def test_without_yahoo(bulk, clock):
    s, t = bulk, time.time()
    s.answer["down"] = 1
    s.f.hist = {(k, "1m"): [(t - 660, 100)] for k in (1, 2)}
    r = until(s, "fno", 10, 2)
    assert hits(r) == {"AAA": 20.0, "BBB": 10.0} and not r["error"] and len(s.bulk) == 1 and len(s.f.asked) == 2


def test_yahoo_s_answer(clock, monkeypatch):
    from backend import yahoo
    t, asked, reply = int(time.time()), [], {}

    def get(url, params, headers, timeout):
        asked.append(params["symbols"].split(","))
        body = {x: {"timestamp": [t - 120, t - 60, t - reply.get("age", 0)], "close": [1.5, None, 2]} for x in asked[-1] if not x.startswith("NO")}
        return type("R", (), {"status_code": reply.get("code", 200), "json": lambda self: {**body, "EMPTY.NS": {"symbol": "EMPTY.NS"}}})()
    monkeypatch.setattr(yahoo._http, "get", get)
    got, trading = yahoo.minute_closes(["NONE", "M&M"] + [f"S{i}" for i in range(30)])
    assert trading and sorted(len(a) for a in asked) == [15, 20] and len(got) == 31 and "NONE" not in got and "EMPTY" not in got
    assert list(got["M&M"][0]) == [t - 120, t] and list(got["M&M"][1]) == [1.5, 2]
    assert yahoo.minute_closes([]) == ({}, True)
    reply["age"] = 900
    with pytest.raises(RuntimeError, match="delayed"):
        yahoo.minute_closes(["AAA"])
    clock.to(NOW.replace(hour=20))    # closed: the last candle is hours old
    assert yahoo.minute_closes(["AAA"])[0] and not yahoo.minute_closes(["AAA"])[1]
    reply["code"] = 429
    with pytest.raises(RuntimeError, match="429"):
        yahoo.minute_closes(["AAA"])


def test_files_still_loading(s):
    s.files = Files({"AAA": [80, 90, 100]})
    s.files.t, s.files.loading = None, True
    s.sample()
    r = s.scan("fno", 5, 1, days=2)
    assert r["loading"] == 2 and not s.f.asked and not s.daily.pending()


# ------------------------------------------------------------------ lists
def test_universes(s):
    names = lambda u: [i.symbol for i in s.universe(u)]
    assert names("fno") == ["AAA", "BBB"] and names("mcx") == ["GOLD27JANFUT"]
    assert names("nse") == ["AAA", "BBB", "CCC", "BAJAJ-AUTO", "NAM-INDIA", "FF"]
    a, b = watchlists.create("x")["id"], watchlists.create("y")["id"]
    for lst, key in ((a, "AAA|EQ"), (b, "AAA|EQ"), (b, "CCC|EQ"), (b, "GONE|EQ")):
        watchlists.add_key(lst, key)
    assert names("watchlists") == ["AAA", "CCC"]


def test_a_list_nobody_uses_is_not_sampled(s, clock):
    s.sample()
    assert 3 not in s.now
    assert s.scan("nse", 5, 1, since_open=True)["priced"] == 2 and s._wake.is_set()
    s.sample()
    assert 3 in s.now and 40 not in s.now
    clock.go(sc.ON_DEMAND_TTL + 1)
    assert 3 not in s._sample_tokens()


def test_a_watchlist_edit_is_seen_within_a_minute(s, clock):
    s.sample()
    watchlists.add_key(watchlists.create("x")["id"], "CCC|EQ")
    clock.go(61)
    s.sample()
    assert 3 in s.now


# ------------------------------------------------------------------ dates
@pytest.mark.parametrize("ex,at,want", [
    ("NSE", "2026-12-28T11:00", "2026-12-25T16:15"), ("NSE", "2026-12-29T00:01", "2026-12-28T16:15"), ("NSE", "2026-12-27T11:00", "2026-12-25T16:15"),
    ("NSE", "2026-12-26T11:00", "2026-12-25T16:15"), ("MCX", "2026-12-28T11:00", "2026-12-25T23:45"),
])
def test_when_the_last_session_closed(ex, at, want):
    t = lambda x: dt.datetime.fromisoformat(x).replace(tzinfo=IST)
    assert sc.last_close(ex, t(at)) == t(want).timestamp()


def test_has_the_session_begun():
    at = lambda h, m, d=28: dt.datetime(2026, 12, d, h, m, tzinfo=IST)
    assert not sc.begun("NSE", at(9, 14)) and sc.begun("NSE", at(9, 15)) and sc.begun("NSE", at(23, 0))
    assert not sc.begun("MCX", at(8, 59)) and sc.begun("MCX", at(9, 0)) and not sc.begun("NSE", at(12, 0, 27))


def test_the_sessions_before():
    bars = [["2026-12-24", 1], ["2026-12-25", 2], ["2026-12-28", 3], ["2026-12-29", 9]]
    assert sc.prior_closes(bars, NOW, True) == bars[:2] and sc.prior_closes(bars[:2], NOW, False) == bars[:1]
    assert sc.prior_closes(bars, NOW, False) == bars[:2] and sc.prior_closes([], NOW, True) == [] == sc.prior_closes([], NOW, False)


def test_the_last_at_or_before():
    assert [sc._last_le([1, 3, 3, 5], x) for x in (0, 1, 3, 4, 9)] == [-1, 0, 2, 2, 3] and sc._last_le([], 1) == -1
