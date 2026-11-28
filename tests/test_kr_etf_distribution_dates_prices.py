import numpy as np
import pandas as pd
import pytest

from stock_lab_core.kr_etf_data import standardize_kr_etf_lab_dataframe, save_kr_etf_lab_dataframe, load_kr_etf_lab_dataframe, apply_kr_etf_partial_updates


def frame(ex="2026-11-20", base="2026-11-23", flag="Y"):
    return standardize_kr_etf_lab_dataframe(pd.DataFrame([{
        "ticker": "111111.KS", "code": "111111", "name": "고정 ETF", "monthly_dividend": "Y",
        "distribution_ex_date": ex, "distribution_base_date": base, "raw_monthly_dividend_flag": flag,
        "current_price_krw": "10000", "latest_distribution_rate_pct": "0.80",
        "annual_distribution_rate_pct": "5.00", "distribution_per_share_krw": "80",
    }]))


def payload(price=12000):
    return {"ok": True, "latest_date": "2026-11-20", "latest_amount": 100,
            "annual_total": 1200, "annual_count": 12, "price": price,
            "latest_rate": 0.83, "annual_rate": 10, "fetched_at": "2026-11-29 02:00:00"}


def run(app, monkeypatch, source, value):
    monkeypatch.setattr(app, "fetch_yfinance_distribution_snapshot", lambda ticker: value)
    return app.build_kr_etf_distribution_refresh_preview(source)[0]


def test_same_event_record_date_survives_repeated_online_refresh(app_module, monkeypatch):
    first = run(app_module, monkeypatch, frame(), payload())
    second = run(app_module, monkeypatch, first, payload())
    assert first.at[0, "distribution_ex_date"] == "2026-11-20"
    assert first.at[0, "distribution_base_date"] == second.at[0, "distribution_base_date"] == "2026-11-23"
    assert second.at[0, "distribution_base_ex_date"] == "2026-11-20"


@pytest.mark.parametrize("source", [frame("2026-10-20", "2026-10-23"), frame(base="2026-11-20", flag="YF"), frame(base="")])
def test_new_event_or_legacy_yahoo_record_date_is_not_invented(app_module, monkeypatch, source):
    preview = run(app_module, monkeypatch, source, payload())
    assert preview.at[0, "distribution_ex_date"] == "2026-11-20"
    assert preview.at[0, "distribution_base_date"] == ""


@pytest.mark.parametrize("price", [0, -1, None, float("nan"), float("inf")])
def test_invalid_price_preserves_previous_price_and_both_rates(app_module, monkeypatch, tmp_path, price):
    value = payload(price)
    value.update(latest_rate=np.nan, annual_rate=np.nan)
    original = frame()
    preview = run(app_module, monkeypatch, original, value)
    for col in ["current_price_krw", "latest_distribution_rate_pct", "annual_distribution_rate_pct"]:
        assert preview.at[0, col] == original.at[0, col]
    assert preview.at[0, "distribution_per_share_krw"] == "100"
    assert "기존 가격·분배율 유지" in preview.at[0, "distribution_price_status"]
    path = tmp_path / "saved.csv"
    save_kr_etf_lab_dataframe(preview, path)
    pd.testing.assert_frame_equal(preview, load_kr_etf_lab_dataframe(path))


def test_valid_price_updates_rates_and_missing_old_values_stay_missing(app_module, monkeypatch):
    preview = run(app_module, monkeypatch, frame(), payload())
    assert preview.at[0, "current_price_krw"] == "12000"
    assert preview.at[0, "latest_distribution_rate_pct"] == "0.83"
    assert preview.at[0, "annual_distribution_rate_pct"] == "10.00"
    source = frame()
    source[["current_price_krw", "latest_distribution_rate_pct", "annual_distribution_rate_pct"]] = ""
    preview = run(app_module, monkeypatch, source, payload(0))
    assert preview.at[0, "current_price_krw"] == ""


def test_one_missing_rate_does_not_erase_previous_rate(app_module, monkeypatch):
    value = payload()
    value["latest_rate"] = np.nan
    preview = run(app_module, monkeypatch, frame(), value)
    assert preview.at[0, "current_price_krw"] == "12000"
    assert preview.at[0, "latest_distribution_rate_pct"] == "0.80"
    assert preview.at[0, "annual_distribution_rate_pct"] == "10.00"
    assert "미산출" in preview.at[0, "distribution_price_status"]


def test_uploaded_record_date_remains_linked_after_save_reload(app_module, monkeypatch, tmp_path):
    source = apply_kr_etf_partial_updates(frame(flag="YF"), payment_df=pd.DataFrame([
        {"상품코드": "111111", "분배부일": "2026-11-20", "지급기준일": "2026-11-23", "주당 분배금(원)": "100"},
    ]))
    path = tmp_path / "upload.csv"
    save_kr_etf_lab_dataframe(source, path)
    preview = run(app_module, monkeypatch, load_kr_etf_lab_dataframe(path), payload())
    assert preview.at[0, "distribution_base_date"] == "2026-11-23"
    assert preview.at[0, "distribution_base_ex_date"] == "2026-11-20"


@pytest.mark.parametrize("live,history,expected", [(RuntimeError("offline"), None, 0), (np.nan, 12345, 12345), (0, None, 0)])
def test_price_failure_does_not_discard_received_dividends(app_module, monkeypatch, live, history, expected):
    class Ticker:
        dividends = pd.Series([100.0], index=pd.DatetimeIndex(["2026-11-20"]))
    def quote(ticker):
        if isinstance(live, Exception):
            raise live
        return live
    monkeypatch.setattr(app_module.yf, "Ticker", lambda *a, **k: Ticker())
    monkeypatch.setattr(app_module, "load_display_live_price", quote)
    monkeypatch.setattr(app_module.yf, "download", lambda *a, **k: pd.DataFrame() if history is None else pd.DataFrame({"Close": [history]}))
    app_module.fetch_yfinance_distribution_snapshot.clear()
    try:
        value = app_module.fetch_yfinance_distribution_snapshot("111111.KS")
        assert value["ok"] and value["latest_amount"] == 100
        assert value["latest_ex_date"] == "2026-11-20"
        assert value["price"] == expected
    finally:
        app_module.fetch_yfinance_distribution_snapshot.clear()
