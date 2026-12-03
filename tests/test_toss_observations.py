from datetime import date, timedelta

import pandas as pd
import pytest

from stock_lab_core.toss_chart import chart_frame
from stock_lab_core.toss_observations import complete_us_day, flow_rows, issuer_articles, relative_rows, session_at


def candle(ts, price="10.125", volume="100", currency="USD"):
    return dict(timestamp=ts, openPrice=price, highPrice=price, lowPrice=price, closePrice=price,
                volume=volume, currency=currency)


def test_minute_bounds_and_volume():
    bars = [candle("2026-07-01T09:01:00+09:00", volume="0", currency="KRW"),
            candle("2026-07-01T09:02:00+09:00", volume=None, currency="KRW")]
    f, market = chart_frame(bars, "005930", "1m")
    assert market == "KR" and f.index[0].minute == 0 and f.Volume.iloc[0] == 0 and pd.isna(f.Volume.iloc[1])
    with pytest.raises(ValueError):
        chart_frame(bars, "OKTA", "1m")
    with pytest.raises(ValueError):
        chart_frame(bars + bars, "005930", "1m")


@pytest.mark.parametrize("stamp", ["2026-07-01T13:00:00+09:00", "2026-12-01T14:00:00+09:00"])
def test_exchange_day_in_summer_and_winter(stamp):
    f, _ = chart_frame([candle(stamp)], "OKTA", "1d")
    assert f.index[0].date().isoformat() == stamp[:10]


def test_separate_regular_close_and_extended_session():
    calendar = {"today": {"date": "2026-12-02", "regularMarket": {"startTime": "2026-12-02T09:30:00-05:00",
                 "endTime": "2026-12-02T16:00:00-05:00"}, "afterMarket": {"startTime": "2026-12-02T16:00:00-05:00",
                 "endTime": "2026-12-02T20:00:00-05:00"}}}
    assert session_at(calendar, "2026-12-02T15:59:59-05:00") == "정규"
    assert session_at(calendar, "2026-12-02T16:00:00-05:00") == "애프터"
    assert complete_us_day(calendar, "2026-12-02T15:59:59-05:00") is None
    assert complete_us_day(calendar, "2026-12-02T16:00:01-05:00") == "2026-12-02"


def test_relative_returns_require_identical_dates():
    bars = [candle((date(2026, 6, 1)+timedelta(days=i)).isoformat()+"T00:00:00-04:00", str(i+1)) for i in range(65)]
    rows = relative_rows({"SPY": bars, "A": bars, "B": bars[:58]+bars[59:]}, bars[-1]["timestamp"][:10])
    assert rows[0]["63일 SPY 대비(%p)"] == 0
    assert rows[1]["63일 SPY 대비(%p)"] is None and rows[1]["5일 SPY 대비(%p)"] == 0


def test_flow_separates_units_and_missing():
    row = dict(date="2026-12-02", foreigner=dict(buyAmount="140", sellAmount="100"))
    amounts = flow_rows(row, "KOSPI")
    assert amounts[0]["순매수"] == 40 and amounts[0]["단위"] == "원"
    shares = flow_rows(row, "005930")
    assert shares[0]["순매수"] is None and shares[0]["단위"] == "주"
    assert all(r["순매수"] is None for r in flow_rows({}, "005930", program=True))


def test_news_requires_issuer_not_just_mention():
    articles = [{"제목": "OKTA 주가", "종목": "XX"}, {"제목": "실적 발표", "종목": "옥타(OKTA)", "시간":"게시일"}]
    rows = issuer_articles(articles, {"OKTA"})
    assert len(rows) == 1 and rows[0]["기업"] == "OKTA" and rows[0]["사건일"] is None
