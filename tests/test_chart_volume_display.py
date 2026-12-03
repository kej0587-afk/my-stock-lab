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
