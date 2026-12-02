import copy
import pandas as pd
import pytest

from stock_lab_core.market_board_quotes import quote_row


def payload(ticker="QQQ"):
    return {"symbol": ticker, "regularMarketPrice": 100, "regularMarketPreviousClose": 90,
            "regularMarketTime": pd.Timestamp("2026-12-01 21:00Z").timestamp(),
            "preMarketPrice": 105, "preMarketTime": pd.Timestamp("2026-12-02 11:00Z").timestamp(),
            "_retrieved_at": "2026-12-02 11:01Z"}


def test_premarket_has_separate_price_clocks_and_no_mutation():
    raw=payload(); before=copy.deepcopy(raw)
    row=quote_row("QQQ", "QQQ", raw, "2026-12-02 11:02Z")
    assert (row["직전 정규장 종가"],row["세션 최근가"]) == (100,105)
    assert row["등락률(%)"] == pytest.approx(5)
    assert row["상태"] == "프리마켓"
    assert row["체결시각(KST)"] != row["공급처 조회시각(KST)"]
    assert raw == before


def test_missing_stale_wrong_symbol_and_future():
    raw=payload()
    assert "지연" in quote_row("QQQ","Q",raw,"2026-12-02 12:00Z")["상태"]
    assert quote_row("SPY","S",raw,"2026-12-02 11:02Z")["세션 최근가"] is None
    raw.pop("preMarketTime")
    row=quote_row("QQQ","Q",raw,"2026-12-02 11:02Z")
    assert row["직전 정규장 종가"] == 100 and row["세션 최근가"] is None


def test_crypto_uses_own_change_basis_not_daily_previous_close():
    raw=payload("BTC-USD")
    raw.update(regularMarketPrice=60,regularMarketPreviousClose=59,
               regularMarketChange=-2,regularMarketChangePercent=-2/62*100,
               regularMarketTime=pd.Timestamp("2026-12-02 11:00Z").timestamp())
    row=quote_row("BTC-USD","BTC",raw,"2026-12-02 11:02Z",crypto=True)
    assert row["직전 정규장 종가"] is None
    assert row["등락률(%)"] < 0 and row["세션 최근가"] == 60
    assert "24시간" in row["상태"]
    assert quote_row("BTC-USD","BTC",raw,"2026-12-02 10:59Z",crypto=True)["세션 최근가"] is None
    assert "지연" in quote_row("BTC-USD","BTC",raw,"2026-12-02 12:00Z",crypto=True)["상태"]
    raw["regularMarketChangePercent"] = 99
    assert quote_row("BTC-USD","BTC",raw,"2026-12-02 11:02Z",crypto=True)["등락률(%)"] is None


@pytest.mark.parametrize("at,field,trade,label", [
    ("2026-12-01 22:02Z","post","2026-12-01 22:00Z","애프터마켓"),
    ("2026-12-02 02:02Z","overnight","2026-12-02 02:00Z","데이마켓"),
])
def test_extended_session(at,field,trade,label):
    raw=payload(); raw[field+"MarketPrice"]=105; raw[field+"MarketTime"]=pd.Timestamp(trade).timestamp()
    row=quote_row("QQQ","Q",raw,at)
    assert row["세션 최근가"]==105 and label in row["상태"]


def test_bio_expansion_is_prospective_and_already_fetched():
    from stock_lab_core.report_strength_watch import sample, member_reading
    from stock_lab_core.report_company_prices import company_catalog
    before,after=sample("2026-12-01"),sample("2026-12-02")
    assert len(before["바이오·제약"]["members"])==1
    assert len(after["바이오·제약"]["members"])==3
    assert all(before[k]==after[k] for k in before if k!="바이오·제약")
    assert set(after["바이오·제약"]["members"]) - set(before["바이오·제약"]["members"]) <= company_catalog().keys()
    assert member_reading("196170.KQ",{},pd.date_range("2026-11-27",periods=4))==(None,None,None,None)
