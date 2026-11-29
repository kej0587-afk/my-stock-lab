"""One wide exchange_calendars build per market serves every window with identical rows (2026-11-29).

Prod diagnostic: 21 XKRX/XNYS builds for distinct (start, end) windows cost 22 s in one report
(16 s inside the history public-flow merge). Slicing a single wide build must not change any
session, open or close, nor the KRX 2026-11-19 exception.
"""

from datetime import date

import exchange_calendars as xc
import pandas as pd
import pytest

from stock_lab_core import report_eventstudy as ev
from stock_lab_core.market_observation import _schedule


def direct(market, start, end):
    raw = xc.get_calendar(ev.CALENDARS[market], start=start, end=end).schedule
    frame = raw.loc[start:end, ["open", "close"]].rename(columns={"open": "market_open", "close": "market_close"})
    checked = _schedule(frame)
    if market == "KR" and pd.Timestamp("2026-11-19") in checked.index:
        checked.loc[pd.Timestamp("2026-11-19"), "market_open"] = pd.Timestamp("2026-11-19T01:00Z")
        checked.loc[pd.Timestamp("2026-11-19"), "market_close"] = pd.Timestamp("2026-11-19T07:30Z")
    return checked


WINDOWS = [("KR", "2026-01-01", "2026-12-31"), ("US", "2026-01-01", "2026-12-31"),
           ("KR", "2025-07-27", "2026-11-25"), ("KR", "2026-08-01", "2026-11-29"),
           ("US", "2025-10-25", "2027-01-08"), ("US", "2026-11-15", "2026-11-29"),
           ("KR", "2025-01-01", "2025-12-31")]


@pytest.mark.parametrize("market,start,end", WINDOWS)
def test_slice_of_wide_build_equals_direct_build(market, start, end):
    ev._exchange_schedule.cache_clear()
    sliced = ev._exchange_schedule(market, start, end)
    pd.testing.assert_frame_equal(sliced, direct(market, start, end), check_freq=False)
    assert sliced.attrs["source"] == "exchange_calendars " + ev.CALENDARS[market]


def test_many_windows_share_one_build_per_market():
    ev._exchange_schedule.cache_clear()
    for market, start, end in WINDOWS:
        ev._exchange_schedule(market, start, end)
    assert ev._wide_calendar_schedule.cache_info().currsize == 2


def test_krx_exception_patch_does_not_leak_into_shared_build():
    ev._exchange_schedule.cache_clear()
    ev._exchange_schedule("KR", "2026-11-01", "2026-11-29")
    wide = ev._wide_calendar_schedule("KR", *ev._covering_bounds("2026-11-01", "2026-11-29"))
    raw = xc.get_calendar("XKRX", start="2026-11-01", end="2026-11-29").schedule
    assert wide.loc["2026-11-19", "open"] == raw.loc["2026-11-19", "open"]


def test_covering_bounds_extend_only_when_requested_outside_default_span():
    today = date(2026, 11, 29)
    assert ev._covering_bounds("2026-01-01", "2026-12-31", today) == ("2024-01-01", "2027-12-31")
    assert ev._covering_bounds("2021-03-01", "2026-11-29", today) == ("2021-01-01", "2027-12-31")
