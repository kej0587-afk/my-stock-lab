import pandas as pd
import pytest

from stock_lab_core.kr_etf_data import (
    standardize_kr_etf_lab_dataframe, save_kr_etf_lab_dataframe, load_kr_etf_lab_dataframe,
    apply_kr_etf_partial_updates,
)


OLD = "2026-11-01 10:00:00"
FETCHED = "2026-11-28 18:00:00"
CHECKED = "2026-11-29 01:00:00"


def sample():
    return standardize_kr_etf_lab_dataframe(pd.DataFrame([
        {"code": code, "ticker": f"{code}.KS", "name": f"ETF {code}",
         "monthly_dividend": "Y", "data_generated_at": OLD,
         "source_files": "fixed fixture", "annual_distribution_rate_pct": "5.0",
         "distribution_per_share_krw": "80"}
        for code in ["111111", "222222", "333333"]
    ]))


def snapshot():
    return {"ok": True, "latest_date": "2026-11-20", "latest_amount": 100,
            "latest_rate": 1, "annual_total": 1200, "annual_count": 12,
            "annual_rate": 12, "price": 10000, "fetched_at": FETCHED}


@pytest.fixture
def refresh(app_module, monkeypatch):
    calls = []
    def fetch(ticker):
        calls.append(ticker)
        return snapshot() if ticker == "111111.KS" else {"ok": False, "reason": "timeout"}
    monkeypatch.setattr(app_module, "fetch_yfinance_distribution_snapshot", fetch)
    monkeypatch.setattr(app_module, "format_kst_now", lambda: CHECKED)
    return app_module.build_kr_etf_distribution_refresh_preview, calls


def test_mixed_success_failure_and_unqueried_keep_original_freshness(refresh, tmp_path):
    run, calls = refresh
    original = sample()
    before = original.copy(deep=True)
    preview, changed, failed, _ = run(original, max_items=2)
    pd.testing.assert_frame_equal(original, before)
    assert calls == ["111111.KS", "222222.KS"]
    assert len(changed) == len(failed) == 1
    assert preview.data_generated_at.tolist() == [FETCHED, OLD, OLD]
    assert preview.distribution_per_share_krw.tolist() == ["100", "80", "80"]
    assert preview.distribution_fetched_at.tolist() == [FETCHED, "", ""]
    assert preview.distribution_checked_at.tolist() == [CHECKED, CHECKED, ""]
    assert preview.distribution_refresh_status.tolist() == ["수신 자료 반영", "조회 실패 · 기존값 유지", ""]
    path = tmp_path / "etf.csv"
    save_kr_etf_lab_dataframe(preview, path)
    pd.testing.assert_frame_equal(load_kr_etf_lab_dataframe(path), preview)


def test_cached_snapshot_does_not_advance_success_time_or_duplicate_source(refresh):
    run, _ = refresh
    first, *_ = run(sample(), max_items=1)
    second, *_ = run(first, max_items=1)
    pd.testing.assert_frame_equal(first, second)
    assert second.at[0, "data_generated_at"] == FETCHED


def test_all_failed_preserves_values_and_last_success(app_module, monkeypatch):
    original = sample()
    original["distribution_fetched_at"] = OLD
    monkeypatch.setattr(app_module, "fetch_yfinance_distribution_snapshot", lambda t: {"ok": False, "reason": "no history"})
    monkeypatch.setattr(app_module, "format_kst_now", lambda: CHECKED)
    preview, changed, failed, _ = app_module.build_kr_etf_distribution_refresh_preview(original)
    assert changed.empty and len(failed) == 3
    assert preview.data_generated_at.tolist() == [OLD] * 3
    assert preview.distribution_fetched_at.tolist() == [OLD] * 3
    assert preview.distribution_per_share_krw.tolist() == ["80"] * 3


def test_legacy_snapshot_without_fetch_time_is_not_stamped_now(app_module, monkeypatch):
    value = snapshot()
    value.pop("fetched_at")
    monkeypatch.setattr(app_module, "fetch_yfinance_distribution_snapshot", lambda t: value)
    monkeypatch.setattr(app_module, "format_kst_now", lambda: CHECKED)
    preview, *_ = app_module.build_kr_etf_distribution_refresh_preview(sample(), max_items=1)
    assert preview.at[0, "data_generated_at"] == OLD
    assert preview.at[0, "distribution_fetched_at"] == ""
    assert preview.at[0, "distribution_refresh_status"] == "수신시각 미확인"


def test_provider_timestamp_is_created_inside_cached_fetch(app_module, monkeypatch):
    calls = []
    times = iter([FETCHED, CHECKED])
    class Ticker:
        @property
        def dividends(self):
            calls.append("dividends")
            return pd.Series([100.0], index=pd.DatetimeIndex(["2026-11-20"]))
    monkeypatch.setattr(app_module.yf, "Ticker", lambda *a, **k: Ticker())
    monkeypatch.setattr(app_module, "load_display_live_price", lambda t: 10000.0)
    monkeypatch.setattr(app_module, "format_kst_now", lambda: next(times))
    app_module.fetch_yfinance_distribution_snapshot.clear()
    try:
        one = app_module.fetch_yfinance_distribution_snapshot("111111.KS")
        two = app_module.fetch_yfinance_distribution_snapshot("111111.KS")
        assert one == two and one["fetched_at"] == FETCHED
        assert calls == ["dividends"]
    finally:
        app_module.fetch_yfinance_distribution_snapshot.clear()


def test_partial_upload_preserves_untouched_rows_and_clears_old_provider_stamp():
    original = sample()
    original["distribution_fetched_at"] = FETCHED
    preview = apply_kr_etf_partial_updates(original, payment_df=pd.DataFrame([
        {"상품코드": "111111", "주당 분배금(원)": "110"},
    ]), source_files="payment.xlsx")
    assert preview.at[0, "distribution_per_share_krw"] == "110"
    assert preview.at[0, "distribution_fetched_at"] == ""
    assert preview.at[0, "distribution_refresh_status"] == "업로드 자료 · 수신시각 미확인"
    assert preview.loc[1:, "data_generated_at"].tolist() == [OLD, OLD]
    assert preview.loc[1:, "source_files"].tolist() == ["fixed fixture"] * 2
    assert preview.loc[1:, "distribution_fetched_at"].tolist() == [FETCHED] * 2


def test_monthly_list_update_marks_only_list_members_or_changed_flags():
    original = sample()
    original.loc[1:, "monthly_dividend"] = ""
    preview = apply_kr_etf_partial_updates(original, monthly_df=pd.DataFrame([
        {"ETF 단축코드": "111111"},
    ]), source_files="monthly.xlsx")
    assert preview.at[0, "data_generated_at"] != OLD
    assert preview.loc[1:, "data_generated_at"].tolist() == [OLD, OLD]
