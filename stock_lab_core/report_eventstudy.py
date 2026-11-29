"""Bounded official-result/event-calendar bridge; never fetch prices or results."""

from datetime import date
from functools import lru_cache
import threading

import pandas as pd

from stock_lab_core.market_observation import (
    _clock, _records, _schedule, build_event_study, historical_earnings_events,
)
from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.performance import timed_call

register_loaded_source(__name__, __file__)

CALENDARS = {"US": "XNYS", "KR": "XKRX"}
CALENDAR_SOURCE = "https://github.com/gerrymanoim/exchange_calendars"
MAX_EVENTS = 128
HISTORY_DAYS = 400


_CALENDAR_LOCK = threading.Lock()


def _exchange_schedule(market, start, end):
    """Serialized: concurrent first builds of exchange_calendars XKRX raise ValueError (index length
    mismatch), which made Today's first parallel run after a reboot show 거래소 달력 조회불가 (2026-11-26)."""
    with _CALENDAR_LOCK:
        return _exchange_schedule_cached(market, start, end)


@lru_cache(maxsize=4)
@timed_call("report_calendar", "exchange_calendar_build")
def _wide_calendar_schedule(market, start, end):
    """One exchange_calendars build per market and year span (each XKRX build took ~1 s on Cloud).

    2026-11-29 prod: 21 builds for distinct (start, end) windows cost 22 s in one report.
    Sessions do not depend on the requested bounds, so slicing one wide build returns the
    same rows; tests compare slices with direct builds.
    """
    import exchange_calendars as calendars

    return calendars.get_calendar(CALENDARS[market], start=start, end=end).schedule


def _covering_bounds(start, end, today=None):
    year = (today or date.today()).year
    return f"{min(int(start[:4]), year - 2)}-01-01", f"{max(int(end[:4]), year + 1)}-12-31"


@lru_cache(maxsize=64)
def _exchange_schedule_cached(market, start, end):
    import exchange_calendars as calendars

    raw = _wide_calendar_schedule(market, *_covering_bounds(start, end))
    frame = raw.loc[start:end, ["open", "close"]].copy().rename(
        columns={"open": "market_open", "close": "market_close"})
    checked = _schedule(frame)
    if checked is None:
        raise ValueError("invalid_exchange_calendar")
    checked.attrs.update(source="exchange_calendars " + CALENDARS[market],
                         source_url=CALENDAR_SOURCE, version=calendars.__version__)
    # Published exchange exception missing from the bundled calendar version.
    if market == "KR" and pd.Timestamp("2026-11-19") in checked.index:
        checked.loc[pd.Timestamp("2026-11-19"), "market_open"] = pd.Timestamp("2026-11-19T01:00Z")
        checked.loc[pd.Timestamp("2026-11-19"), "market_close"] = pd.Timestamp("2026-11-19T07:30Z")
        checked.attrs["exception_source"] = "https://kind.krx.co.kr/external/2026/11/05/000141/20261105000216/99303.htm"
    return checked


def _clear_exchange_schedules():
    _exchange_schedule_cached.cache_clear()
    _wide_calendar_schedule.cache_clear()


_exchange_schedule.cache_clear = _clear_exchange_schedules


def collect_event_study_context(context, now, *, window=5):
    """Return events/schedules/diagnostics for the existing observation panel.

    Read only existing earnings_results/calendar_events/price_frames. At most
    two local exchange calendars and 128 evidence rows are inspected; cached
    calendars cover 400 past days plus 40 calendar days for window validation.
    Only complete N-session windows are returned as events. Date-only official
    results explicitly assume their actual session close; build_event_study
    keeps these out of confirmed counts. Missing dependencies, calendars,
    dates, prices or completed windows remain diagnostics, never invented data.
    This does not modify the input context, fetch prices, or change any gate.
    """
    now = _clock(now)
    if isinstance(window, bool) or not isinstance(window, int) or window < 1:
        raise ValueError("window must be a positive integer number of sessions")
    output = {"events": [], "schedules": {}, "diagnostics": []}
    results = _records(context.get("earnings_results"))
    calendar = _records(context.get("calendar_events"))
    supplied = results + calendar
    if not supplied:
        output["diagnostics"].append({"status": "unavailable", "reason": "no_connected_official_results"})
        return output
    if len(supplied) > MAX_EVENTS:
        output["diagnostics"].append({"status": "partial", "reason": "event_limit", "limit": MAX_EVENTS})
    selected = {"earnings_results": results[:MAX_EVENTS],
                "calendar_events": calendar[:max(0, MAX_EVENTS - len(results))]}
    tickers = {str(row.get("ticker") or "").upper() for row in supplied[:MAX_EVENTS] if row.get("ticker")}
    markets = {"KR" if ticker.endswith((".KS", ".KQ")) else "US" for ticker in tickers}
    start = (now - pd.Timedelta(days=HISTORY_DAYS)).date().isoformat()
    end = (now + pd.Timedelta(days=40)).date().isoformat()
    for market in sorted(markets):
        try:
            frame = _exchange_schedule(market, start, end).copy(deep=True)
        except (ImportError, ModuleNotFoundError):
            output["diagnostics"].append({"market": market, "status": "unavailable",
                                          "reason": "exchange_calendars_not_installed"})
        except Exception:
            # Calendar coverage/schema failures must not fabricate weekdays.
            output["diagnostics"].append({"market": market, "status": "unavailable",
                                          "reason": "exchange_calendar_unavailable"})
        else:
            output["schedules"][market] = frame
            output["diagnostics"].append({"market": market, "status": "connected",
                "calendar": CALENDARS[market], "source_url": CALENDAR_SOURCE,
                "version": frame.attrs.get("version"), "start": start, "end": end})
    mapped = historical_earnings_events(selected, as_of=now,
        session_schedules=output["schedules"], allow_conventional=True)
    study = build_event_study(mapped["events"], context.get("price_frames") or {},
        as_of=now, window=window, session_schedules=output["schedules"])
    accepted = {row["event_id"] for key in ("observations", "assumption_observations") for row in study[key]}
    output["events"] = [row for row in mapped["events"] if row["event_id"] in accepted]
    output["diagnostics"].extend(dict(row, status="deferred") for row in mapped["skipped"] + study["skipped"])
    output["diagnostics"].append({"status": "checked", "window": window,
        "confirmed_sample_count": study["sample_count"], "assumption_sample_count": study["assumption_sample_count"],
        "timing_note": "Date-only results use a separate exchange-close assumption, not a verified publication time."})
    return output
