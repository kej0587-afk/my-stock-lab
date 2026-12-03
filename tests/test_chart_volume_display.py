import pandas as pd
import pytest

from stock_lab_core.intraday_chart_view import build_figure, volume_readout
from stock_lab_core.kis_chart_probe import parse_daily


@pytest.mark.parametrize("source, expected", [(None, None), ("", None), ("0", 0), ("312", 312)])
def test_daily_volume_with_verified_prices(source, expected):
    row = dict(xymd="20261202", open="101", high="103", low="99", clos="102", tvol=source)
    result = parse_daily(dict(rt_cd="0", output1={"rsym": "DNASOKTA"}, output2=[row]),
                         "OKTA", "NAS", pd.Timestamp("2026-12-02 22:00Z"))
    assert result["rows"][0]["Close"] == 102
    assert result["rows"][0]["Volume"] == expected


def test_single_provider_volume_and_moving_average_reach_chart():
    index = pd.date_range("2026-12-01", periods=51, freq="5min", tz="America/New_York")
    frame = pd.DataFrame({"Open": 19, "High": 22, "Low": 18, "Close": 21, "Volume": range(51)}, index=index)
    def figure():
        return {t.name: t for t in build_figure(frame, "5분", "US", {}, {}).data}
    traces = figure()
    assert traces["거래량"].y[-1] == 50
    assert traces["거래량 MA"].y[-1] == 25.5
    frame.loc[index[-1], "Volume"] = float("nan")
    assert "거래량 미수신" in volume_readout(frame, "5분", "한국투자")
    assert pd.isna(figure()["거래량"].y[-1]) and pd.isna(figure()["거래량 MA"].y[-1])


def test_korean_five_minute_bar_excludes_the_separate_live_quote_and_daily_total(monkeypatch):
    from stock_lab_core import intraday_chart as ic
    from yfinance.data import YfData
    stamps = pd.DatetimeIndex(["2026-12-03 11:25", "2026-12-03 11:30", "2026-12-03 11:32:19"],
                              tz="Asia/Seoul").as_unit("s").asi8.tolist()
    quote = {"open": [20, 21, 22], "high": [23]*3, "low": [19]*3, "close": [21, 21, 22],
             "volume": [75475, 63089, 6186687]}
    result = {"meta": {"symbol": "005930.KS", "exchangeTimezoneName": "Asia/Seoul", "dataGranularity": "5m",
                       "regularMarketTime": stamps[-1], "regularMarketVolume": 6186687},
              "timestamp": stamps, "indicators": {"quote": [quote]}}
    calls = []
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"chart": {"result": [result]}}
    def get(self, url, *, params, timeout):
        calls.append(params)
        return Response()
    monkeypatch.setattr(YfData, "get", get)
    frame = ic.fetch_yahoo("005930.KS", "5m", "1d")
    assert calls == [{"interval": "5m", "range": "1d", "includePrePost": "false"}]
    assert list(frame.Volume) == [75475, 63089] and list(frame.Close) == [21, 21]
    quote["volume"][1] = 6186687
    invalid = ic._kr_five_minute_bars(result, "005930.KS")
    assert invalid.SourceVolume.iloc[-1] == 6186687 and pd.isna(invalid.Volume.iloc[-1])
    assert "집계 범위 미확인" in invalid.attrs["volume_basis_note"]
    # A discrepant day total alone cannot identify an ordinary last bar as erroneous.
    quote["volume"] = [6186687, 63089, 0]
    earlier = ic._kr_five_minute_bars(result, "005930.KS")
    assert pd.isna(earlier.Volume.iloc[0]) and earlier.Volume.iloc[-1] == 63089
    quote["volume"] = [6100000, 90000, 0]
    mixed = ic._kr_five_minute_bars(result, "005930.KS")
    assert list(mixed.Volume) == [6100000, 90000] and "집계 범위 미확인" in mixed.attrs["volume_basis_note"]
    quote.pop("volume")
    missing = ic._kr_five_minute_bars(result, "005930.KS")
    assert len(missing) == 2 and missing.Volume.isna().all()
    assert ic._kr_five_minute_bars(result, "000660.KS").empty


def test_disputed_kr_volume_survives_cache_merge_and_leaves_normal_bars_intact():
    from stock_lab_core import intraday_chart as ic, precision_chart_view as precision

    # The saved frame follows the same index and raw/display columns as both Yahoo fetches.
    index = pd.date_range("2026-12-02 12:00", periods=50, freq="5min", tz="Asia/Seoul")
    index = index.append(pd.date_range("2026-12-03 11:25", periods=4, freq="5min", tz="Asia/Seoul"))
    history = pd.DataFrame({"Open": 199600, "High": 200000, "Low": 198800, "Close": 198900,
                            "Volume": [10000] * 50 + [75475, 6249811, 20100, 37968]}, index=index)
    history["SourceVolume"] = history.Volume
    original = history.copy()
    suspect = index[-3]
    for label, ticker in (("5분", "000660.KS"), ("1분", "005930.KS")):
        other = ic.build_frame(history, None, label, "KR", ticker=ticker)
        pd.testing.assert_frame_equal(other, history)

    displayed = ic.build_frame(history, None, "5분", "KR", ticker="005930.KS")
    pd.testing.assert_frame_equal(history, original)
    pd.testing.assert_frame_equal(displayed[["Open", "High", "Low", "Close", "SourceVolume"]],
                                  history[["Open", "High", "Low", "Close", "SourceVolume"]])
    pd.testing.assert_series_equal(displayed.Volume.dropna(), history.Volume.drop(suspect), check_dtype=False)
    assert displayed.index[displayed.VolumeUnverified].tolist() == [suspect]
    signals = precision.intraday_volume_signals(displayed)
    assert signals.loc[suspect, ["volume", "volume_ma", "rvol"]].isna().all()
    for when in index[-2:]:
        mean = history.Volume.drop(suspect).loc[:when].tail(50).mean()
        assert signals.at[when, "volume_ma"] == mean
        assert signals.at[when, "rvol"] == pytest.approx(history.at[when, "Volume"] / mean)
    traces = {t.name: t for t in build_figure(displayed, "5분", "KR", {}, {}).data}
    assert pd.isna(traces["거래량"].y[-3]) and traces["거래량 MA"].y[-1] == signals.volume_ma.iloc[-1]
    assert "유효 50봉 평균" in volume_readout(displayed, "5분", "Yahoo")
    assert "구간 거래량 미확인" in volume_readout(displayed.loc[:suspect], "5분", "Yahoo")
    fig = precision.build_price_figure(displayed)
    precision.intraday_display_axis(fig, displayed)
    assert "구간 거래량 미확인" in fig.data[0].hovertext[-3]
    assert "구간 거래량 미확인" not in fig.data[0].hovertext[-2]

    revised = history.loc[[suspect]].copy()
    revised[["SourceVolume", "Volume"]] = 133188
    restored = ic.build_frame(history, revised, "5분", "KR", ticker="005930.KS")
    assert restored.at[suspect, "Volume"] == 133188 and not restored.get("VolumeUnverified", pd.Series(False, index=index)).any()
