import pandas as pd
import pytest

from stock_lab_core.distribution_window import summarize_distribution_window
from stock_lab_core.kr_etf_data import (
    standardize_kr_etf_lab_dataframe, save_kr_etf_lab_dataframe,
    load_kr_etf_lab_dataframe, apply_kr_etf_partial_updates,
)


def series(dates, values=None, tz=None):
    return pd.Series(values or [100.] * len(dates), index=pd.DatetimeIndex(dates, tz=tz))


@pytest.mark.parametrize("tz", [None, "Asia/Seoul", "America/New_York"])
def test_date_window_excludes_anniversary_and_future_includes_same_day(tz):
    data = series(["2025-11-25", "2025-11-29", "2025-11-30", "2026-11-29", "2026-11-30"], tz=tz)
    out = summarize_distribution_window(data, "2026-11-29 00:01:00")
    assert out["annual_total"] == 200 and out["annual_count"] == 2
    assert out["latest_date"] == "2026-11-29"
    assert "2025-11-30 ~ 2026-11-29" in out["distribution_window"]


def test_leap_year_window_uses_calendar_year_and_no_twelve_item_cap():
    dates = pd.date_range("2023-03-01", "2024-02-29", freq="14D")
    out = summarize_distribution_window(pd.Series(10., index=dates), "2024-02-29")
    assert out["annual_count"] == len(dates) > 12
    assert "2023-03-01 ~ 2024-02-29" in out["distribution_window"]


@pytest.mark.parametrize("dates", [["2024-01-01", "2024-12-31"], ["2026-12-01"]])
def test_no_received_history_never_relabels_old_or_future_events(dates):
    out = summarize_distribution_window(series(dates), "2026-11-29")
    assert not out["ok"] and "지급 없음 확정 아님" in out["reason"]
    assert "annual_total" not in out


def test_cached_snapshot_preserves_window_and_future_events_not_used(app_module, monkeypatch):
    app = app_module
    class Ticker:
        dividends = series(["2025-11-25", "2026-11-20", "2026-12-01"], [900., 100., 500.])
    monkeypatch.setattr(app.yf, "Ticker", lambda *a, **k: Ticker())
    monkeypatch.setattr(app, "load_display_live_price", lambda t: 10000.)
    times = iter(["2026-11-29 10:00:00", "2026-11-30 10:00:00"])
    monkeypatch.setattr(app, "format_kst_now", lambda: next(times))
    app.fetch_yfinance_distribution_snapshot.clear()
    try:
        first = app.fetch_yfinance_distribution_snapshot("111111.KS")
        again = app.fetch_yfinance_distribution_snapshot("111111.KS")
        assert first == again
        assert (first["annual_total"], first["annual_rate"], first["latest_amount"]) == (100, 1, 100)
        assert first["latest_date"] == "2026-11-20"
    finally:
        app.fetch_yfinance_distribution_snapshot.clear()


def test_old_only_history_preserves_previous_values_and_skips_price_query(app_module, monkeypatch):
    app = app_module
    class Ticker:
        dividends = series(["2024-01-01", "2024-12-31"])
    monkeypatch.setattr(app.yf, "Ticker", lambda *a, **k: Ticker())
    monkeypatch.setattr(app, "format_kst_now", lambda: "2026-11-29 10:00:00")
    monkeypatch.setattr(app, "load_display_live_price", lambda t: pytest.fail("No price query for absent period history"))
    original = standardize_kr_etf_lab_dataframe(pd.DataFrame([{
        "ticker": "111111.KS", "code": "111111", "monthly_dividend": "Y",
        "annual_distribution_total_krw": "1234", "annual_distribution_rate_pct": "5.00",
        "distribution_window": "old period", "distribution_fetched_at": "old time",
    }]))
    app.fetch_yfinance_distribution_snapshot.clear()
    try:
        result, changed, failed, _ = app.build_kr_etf_distribution_refresh_preview(original)
        assert changed.empty and len(failed) == 1
        assert "최근1년 수신 이력 없음" in failed.iloc[0]["reason"]
        cols = [c for c in original if c not in ("distribution_checked_at", "distribution_refresh_status")]
        pd.testing.assert_frame_equal(result[cols], original[cols])
    finally:
        app.fetch_yfinance_distribution_snapshot.clear()


def test_window_survives_csv_and_upload_clears_provider_period(tmp_path):
    original = standardize_kr_etf_lab_dataframe(pd.DataFrame([{
        "code": "111111", "distribution_window": "2025-11-30 ~ 2026-11-29",
    }]))
    path = tmp_path / "etf.csv"
    save_kr_etf_lab_dataframe(original, path)
    restored = load_kr_etf_lab_dataframe(path)
    pd.testing.assert_frame_equal(restored, original)
    uploaded = apply_kr_etf_partial_updates(restored, payment_df=pd.DataFrame([
        {"상품코드": "111111", "주당 분배금(원)": "100"},
    ]))
    assert uploaded.at[0, "distribution_window"] == "업로드 자료 · 집계기간 별도 확인"
