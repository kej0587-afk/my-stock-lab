from copy import deepcopy
from io import BytesIO
import json
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from stock_lab_core import prices
from stock_lab_core.yahoo_history_tail import recover_tail, missing_tail_dates

NOW = "2026-11-29T00:00:00Z"


def fixture():
    days = pd.to_datetime(["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19",
                           "2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27"])
    complete = pd.DataFrame({"Open": 100., "High": 105., "Low": 95., "Close": 101.,
                            "Volume": 1000., "Adj Close": 101.}, index=days)
    raw = {"meta": {"symbol": "TEST", "exchangeTimezoneName": "America/New_York"},
           "timestamp": (days.tz_localize("America/New_York") + pd.Timedelta(hours=9, minutes=30)).as_unit("s").asi8.tolist(),
           "indicators": {"quote": [{k.lower(): complete[k].tolist() for k in ("Open", "High", "Low", "Close", "Volume")}],
                          "adjclose": [{"adjclose": complete["Adj Close"].tolist()}]}}
    broken = complete.copy(deep=True)
    broken.loc[days > "2026-11-19", ["Close", "Adj Close"]] = float("nan")
    return complete, broken, raw


def test_restore_only_existing_missing_rows_without_touching_known_history():
    complete, broken, raw = fixture()
    before, payload = broken.copy(deep=True), deepcopy(raw)
    out = recover_tail(broken, "TEST", raw, now=NOW)
    pd.testing.assert_frame_equal(out, complete)
    pd.testing.assert_frame_equal(broken, before)
    assert raw == payload
    assert len(out.attrs["daily_tail_repair"]["dates"]) == 5


def test_omitted_intermediate_sessions_and_one_null_tail_are_recovered():
    complete, broken, raw = fixture()
    complete["Volume"] = complete.Volume.astype("int64")
    broken["Volume"] = broken.Volume.astype("int64")
    compact = broken.drop(broken.index[4:-1])
    assert len(compact) == 5 and compact.Close.isna().sum() == 1
    before = compact.copy(deep=True)
    out = recover_tail(compact, "TEST", raw, now=NOW)
    pd.testing.assert_frame_equal(out, complete)
    pd.testing.assert_frame_equal(compact, before)
    assert pd.Timestamp("2026-11-26") not in out.index  # Thanksgiving


@pytest.mark.parametrize("case", ["symbol", "zone", "split", "missing", "bad_range", "conflict", "volume", "duplicate", "length"])
def test_uncertain_source_never_overwrites_history(case):
    _, broken, raw = fixture()
    if case == "symbol": raw["meta"]["symbol"] = "OTHER"
    if case == "zone": raw["meta"]["exchangeTimezoneName"] = "UTC"
    if case == "split": raw["indicators"]["quote"][0]["close"][2] *= 8
    if case == "missing": raw["indicators"]["quote"][0]["close"][-1] = None
    if case == "bad_range": raw["indicators"]["quote"][0]["high"][-1] = 99
    if case == "conflict": broken.loc[broken.index[-1], "Open"] = 104
    if case == "volume": raw["indicators"]["quote"][0]["volume"][-1] = None
    if case == "duplicate": raw["timestamp"][-1] = raw["timestamp"][-2]
    if case == "length": raw["indicators"]["quote"][0]["close"].pop()
    assert recover_tail(broken, "TEST", raw, now=NOW) is broken
    assert broken.attrs["daily_tail_attempt"]["validation"]


def test_short_session_requires_real_close_and_never_fills_in_progress():
    _, broken, raw = fixture()
    # Thanksgiving Friday closes at 13:00 ET, not 16:00.
    before = recover_tail(broken, "TEST", raw, now="2026-11-27T17:59:00Z")
    assert pd.isna(before.Close.iloc[-1])
    after = recover_tail(broken, "TEST", raw, now="2026-11-27T18:00:00Z")
    assert after.Close.iloc[-1] == 101.
    assert not missing_tail_dates(broken, now="2026-11-20T14:00:00Z")


def test_normal_history_has_no_additional_query_and_single_gap_keeps_old_path(monkeypatch):
    complete, broken, raw = fixture()
    calls = []
    monkeypatch.setattr(prices, "_fetch_yahoo_daily_tail", lambda *a: calls.append("tail") or raw)
    monkeypatch.setattr(prices, "_fetch_yahoo_regular_close_price", lambda *a: calls.append("quote") or 0.)
    assert prices._repair_missing_us_daily_close("TEST", complete) is complete
    assert calls == []
    one = complete.copy(); one.iloc[-1, one.columns.get_loc("Close")] = float("nan")
    prices._repair_missing_us_daily_close("TEST", one)
    assert calls == ["quote"]
    calls.clear()
    out = prices._repair_missing_us_daily_close("TEST", broken)
    pd.testing.assert_frame_equal(out, complete)
    assert calls == ["tail"]


def test_cached_recovered_result_keeps_same_response_time_and_ttl(monkeypatch):
    complete, broken, raw = fixture()
    calls = []
    monkeypatch.setattr(prices.yf, "download", lambda *a, **kw: broken.copy())
    monkeypatch.setattr(prices, "_fetch_yahoo_daily_tail", lambda *a: calls.append(1) or raw)
    prices.load_price_df.clear()
    try:
        first = prices.load_price_df("TEST", "6mo")
        again = prices.load_price_df("TEST", "6mo")
        pd.testing.assert_frame_equal(first, complete)
        pd.testing.assert_frame_equal(first, again)
        assert first.attrs == again.attrs
        assert calls == [1]
    finally:
        prices.load_price_df.clear()


def test_recovery_transport_is_one_bounded_daily_query_and_failure_keeps_old_path(monkeypatch):
    _, broken, raw = fixture()
    calls = []
    def fetch(request, timeout):
        calls.append((request.full_url, timeout))
        return BytesIO(json.dumps({"chart": {"result": [raw]}}).encode())
    monkeypatch.setattr(prices, "open_yahoo_chart", fetch)
    result = prices._fetch_yahoo_daily_tail("TEST", broken)
    assert result["meta"] == raw["meta"]
    assert len(calls) == 1 and calls[0][1] == 5
    assert urlparse(calls[0][0]).hostname == "query2.finance.yahoo.com"
    query = parse_qs(urlparse(calls[0][0]).query)
    assert query["interval"] == ["1d"] and query["includePrePost"] == ["false"]
    assert int(query["period2"][0]) > int(query["period1"][0])
    def fail(*a, **kw): raise TimeoutError("provider failure")
    monkeypatch.setattr(prices, "open_yahoo_chart", fail)
    monkeypatch.setattr(prices, "_fetch_yahoo_regular_close_price", lambda *a: 0.)
    assert prices._repair_missing_us_daily_close("TEST", broken) is broken
    assert broken.attrs["daily_tail_attempt"]["error_type"] == "TimeoutError"
    older = broken.copy()
    older.index = pd.DatetimeIndex([pd.Timestamp("2025-01-01"), pd.Timestamp("2025-01-02"),
                                    pd.Timestamp("2025-01-03"), *broken.index[3:]])
    # Do not expand a missing-tail query to an unbounded historical interval.
    calls.clear()
    monkeypatch.setattr(prices, "open_yahoo_chart", fetch)
    assert prices._fetch_yahoo_daily_tail("TEST", older) == {}
    assert calls == []
