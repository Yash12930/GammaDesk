"""Candle intervals of any length."""
import datetime as dt
from itertools import groupby

import pytest
from conftest import IST

from backend.expr import bars

P = bars.parse


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=IST).timestamp()


def start(iv, t, ex="NFO"):
    return dt.datetime.fromtimestamp(bars.start_of(P(iv), T(t), ex), IST).strftime("%a %d %b %H:%M")


@pytest.mark.parametrize("text,base,n", [("1m", "1m", 1), ("7m", "1m", 7), ("45m", "15m", 45), ("2h", "1h", 120), ("90 min", "30m", 90), ("5", "5m", 5), ("1H", "1h", 60),
                                         ("1M", "1m", 1), ("1D", "1D", 1), ("d", "1D", 1), ("3D", "1D", 3), ("2W", "1D", 2), ("1mo", "1D", 1), ("6m", "3m", 6), ("20m", "10m", 20)])
def test_what_is_asked_of_the_broker(text, base, n):
    assert (P(text).base, P(text).n) == (base, n)


@pytest.mark.parametrize("text", ["", "5s", "0m", "1.5h", "abc", "-5m", "1441m", "25h", "m5", "251D", "53W", "25mo", None])
def test_not_an_interval(text):
    with pytest.raises(ValueError):
        P(text)


def test_where_a_bar_starts():
    assert [start("2h", f"2026-12-23T{t}")[-5:] for t in ("09:15", "11:14", "11:15", "15:29")] == ["09:15", "09:15", "11:15", "15:15"]
    assert start("45m", "2026-12-23T09:50", "MCX")[-5:] == "09:45" and start("1h", "2026-12-23T09:14:59") == "Wed 23 Dec 08:15"
    assert start("1W", "2026-12-25T10:00") == "Mon 21 Dec 00:00" == start("5D", "2026-12-25T10:00") and start("1mo", "2026-12-25T10:00") == "Tue 01 Dec 00:00"
    assert start("3mo", "2026-12-25T10:00") == "Thu 01 Oct 00:00" and start("12mo", "2026-12-25T10:00") == "Thu 01 Jan 00:00"


def test_three_day_bars_hold_three_weekdays():
    days = [d for d in (dt.date(2026, 11, 2) + dt.timedelta(days=i) for i in range(120)) if d.weekday() < 5]
    seq = [bars.start_of(P("3D"), T(f"{d}T10:00"), "NFO") for d in days]
    sizes = [len(list(v)) for _, v in groupby(seq)]
    assert sizes[1:-1] == [3] * (len(sizes) - 2) and seq == sorted(seq)
    assert bars.start_of(P("3D"), T("2026-12-26T10:00"), "NFO") == bars.start_of(P("3D"), T("2026-12-25T10:00"), "NFO")  # a Saturday session


def test_joining():
    rows = [{"time": T("2026-12-23T09:15") + 60 * i, "open": i, "high": i + .5, "low": i - .5, "close": i + .1, "volume": 2} for i in range(375)]
    j = bars.join(rows, P("7m"), "NFO")
    assert len(j) == 54 and j[1] == {"open": 7, "high": 13.5, "low": 6.5, "close": 13.1, "volume": 14, "time": T("2026-12-23T09:22")} and j[-1]["volume"] == 8
    assert bars.join(rows, P("1m"), "NFO") is rows and bars.join([], P("7m"), "NFO") == []
    assert bars.join([{**rows[0], "volume": None}, rows[1]], P("7m"), "NFO")[0]["volume"] == 2


def test_the_session():
    assert bars.session("NFO", dt.date(2026, 12, 28)) == (555, 930) and bars.session("MCX", dt.date(2026, 12, 28)) == (540, 1435)
    assert bars.session("MCX", dt.date(2026, 7, 1))[1] == 1410


def test_how_far_back_to_read():
    for iv in ("1m", "5m", "59m", "4h", "1D", "1W", "1mo"):
        a, b = bars.lookback_days(P(iv), 1, "NFO"), bars.lookback_days(P(iv), 2000, "NFO")
        assert 0 < a <= b <= bars.MAX_DAYS[P(iv).base] * bars.MAX_REQUESTS
    assert bars.lookback_days(P("1h"), 1500, "NFO") >= 1500 / 7 * 7 / 5
