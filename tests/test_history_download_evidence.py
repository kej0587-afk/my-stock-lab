import pandas as pd

from stock_lab_core import prices
from stock_lab_core.short_trend_state import reconcile_short_trend
from stock_lab_core.ta_engine import build_indicators


def frame():
    dates = pd.bdate_range("2026-09-01", "2026-11-27")
    return pd.DataFrame({"Open": 100., "High": 103., "Low": 99., "Close": 101.,
                         "Volume": 1000., "Adj Close": 101.}, index=dates)


def test_provider_tail_and_cleaning_are_distinguished_without_filling(monkeypatch):
    raw = frame()
    raw.loc[raw.index > "2026-11-19", "Close"] = float("nan")
    original = raw.copy(deep=True)
    calls = []
    monkeypatch.setattr(prices.yf, "download", lambda *a, **k: calls.append(k) or raw.copy())
    monkeypatch.setattr(prices, "_fetch_yahoo_regular_close_price", lambda *a: 0.)
    monkeypatch.setattr(prices, "_fetch_yahoo_daily_tail", lambda *a: {})
    out = prices._fetch_yfinance_ohlcv("TEST", "6mo")
    expected = prices._clean_ohlcv_frame(raw, keep_adj_close=True)
    pd.testing.assert_frame_equal(out, expected)
    pd.testing.assert_frame_equal(raw, original)
    evidence = out.attrs["history_download"]
    assert evidence["last_index"].startswith("2026-11-27")
    assert evidence["last_positive_close_index"].startswith("2026-11-19")
    assert str(out.index[-1]).startswith("2026-11-19")
    assert len(calls) == 1 and calls[0]["auto_adjust"] is False
    assert calls[0]["timeout"] == 5


def test_success_survives_indicators_cache_copy_and_display_without_retimestamping(monkeypatch):
    raw = frame()
    monkeypatch.setattr(prices.yf, "download", lambda *a, **k: raw.copy())
    out = prices._fetch_yfinance_ohlcv("TEST", "6mo")
    df = build_indicators(out.copy(deep=True))
    assert df.attrs["history_download"] == out.attrs["history_download"]
    rows = pd.DataFrame([{"티커": "TEST", "단기전망": "중립", "점수": 0, "현재가": 101.}])
    for clock in ("t1", "t2"):
        result = reconcile_short_trend(rows, {"TEST": df}, {}, input_key="fixed", attempted_at=clock)
        row = result["rows"].iloc[0]
        assert row["조회결과반환시각(UTC)"] == out.attrs["history_download"]["returned_at"]
        assert row["일봉기준일"] == "2026-11-27"
        pd.testing.assert_frame_equal(result["rows"][rows.columns], rows)


def test_batch_and_single_keep_same_numeric_history(monkeypatch):
    raw = frame()
    monkeypatch.setattr(prices.yf, "download", lambda *a, **k: raw.copy())
    single = prices._fetch_yfinance_ohlcv("TEST", "6mo")
    prices.load_price_frames_batch.clear()
    batch = prices.load_price_frames_batch(("TEST",), "6mo")["TEST"]
    pd.testing.assert_frame_equal(single, batch)
    assert single.attrs["history_download"]["mode"] == "single"
    assert batch.attrs["history_download"]["mode"] == "batch"
    assert batch.attrs["history_download"]["last_index"] == single.attrs["history_download"]["last_index"]
    prices.load_price_frames_batch.clear()
