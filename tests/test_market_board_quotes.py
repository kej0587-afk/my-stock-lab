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


def session_frame(ticker="QQQ", kind="basket"):
    return pd.DataFrame([dict(ticker=ticker, name=ticker, sector="tech", group="tech", kind=kind,
                             close=100., return_pct=11.11, close_date="2026-12-01",
                             base_date="2026-11-30", base_close=90., status="완료 일봉")])


@pytest.mark.parametrize("now,field,trade,label", [
    ("2026-12-02 11:02Z", "pre", "2026-12-02 11:00Z", "프리마켓"),
    ("2026-12-01 22:02Z", "post", "2026-12-01 22:00Z", "애프터마켓"),
    ("2026-12-02 02:02Z", "overnight", "2026-12-02 02:00Z", "데이마켓"),
])
def test_heatmap_uses_same_negative_session_price_as_table_not_positive_daily(now,field,trade,label):
    from stock_lab_core.market_board_quotes import build_session_snapshot
    from stock_lab_core.market_board import build_treemap, breadth_counts
    raw=payload(); raw[field+"MarketPrice"]=95; raw[field+"MarketTime"]=pd.Timestamp(trade).timestamp()
    snapshot=session_frame(); before=snapshot.copy(deep=True); raw_before=copy.deepcopy(raw)
    result=build_session_snapshot(snapshot,{}, {"QQQ":raw},"US","1D",now)
    assert result.iloc[0]["return_pct"] == pytest.approx(-5)
    assert result.iloc[0]["close"] == 95 and result.iloc[0]["regular_close"] == 100
    assert result.iloc[0]["base_close"] == 100 and label in result.iloc[0]["status"]
    assert breadth_counts(result)==dict(positive=0,negative=1,neutral=0,missing=0)
    tree=build_treemap(result).data[0]; ix=list(tree.ids).index("QQQ")
    assert tree.customdata[ix][2] == "-5.00%" and tree.customdata[ix][6] == "95.00"
    pd.testing.assert_frame_equal(snapshot,before); assert raw==raw_before


def test_missing_and_delayed_session_cannot_color_heatmap_with_old_gain():
    from stock_lab_core.market_board_quotes import build_session_snapshot
    for quotes, now in [({},"2026-12-02 11:02Z"), ({"QQQ":payload()},"2026-12-02 12:00Z")]:
        result=build_session_snapshot(session_frame(),{},quotes,"US","1D",now).iloc[0]
        assert pd.isna(result["return_pct"])
        assert any(word in result["status"] for word in ("미수신", "미수집", "지연"))


def test_current_regular_quote_and_index_closed_quote_have_different_bases():
    from stock_lab_core.market_board_quotes import build_session_snapshot
    raw=payload(); raw.update(regularMarketPrice=95,regularMarketPreviousClose=100,
        regularMarketTime=pd.Timestamp("2026-12-02 15:00Z").timestamp())
    row=build_session_snapshot(session_frame(),{}, {"QQQ":raw},"US","1D","2026-12-02 15:02Z").iloc[0]
    assert row["return_pct"] == pytest.approx(-5) and row["base_close"]==100
    raw=payload("^GSPC")
    row=build_session_snapshot(session_frame("^GSPC","index"),{}, {"^GSPC":raw},"US","1D","2026-12-02 11:02Z").iloc[0]
    assert row["close"]==100 and row["base_close"]==90 and "확정 종가" in row["status"]


def test_crypto_live_sign_and_long_period_base_without_changing_history():
    from stock_lab_core.market_board_quotes import build_session_snapshot
    raw=payload("BTC-USD"); raw.update(regularMarketPrice=60,regularMarketChange=-2,
        regularMarketChangePercent=-2/62*100, regularMarketTime=pd.Timestamp("2026-12-02 11:00Z").timestamp())
    snapshot=session_frame("BTC-USD")
    frame=pd.DataFrame({"Close":[50.,59.]}, index=pd.to_datetime(["2026-11-25","2026-12-01"]))
    before=frame.copy(deep=True)
    day=build_session_snapshot(snapshot, {"BTC-USD":frame},{"BTC-USD":raw},"CRYPTO","1D","2026-12-02 11:02Z")
    week=build_session_snapshot(snapshot,{"BTC-USD":frame},{"BTC-USD":raw},"CRYPTO","1W","2026-12-02 11:02Z")
    assert day.iloc[0]["return_pct"]<0 and week.iloc[0]["return_pct"]==pytest.approx(20)
    assert week.iloc[0]["base_date"]=="2026-11-25"
    pd.testing.assert_frame_equal(frame,before)


def test_live_render_one_quote_batch_drives_table_tree_and_counts(monkeypatch):
    from tests.test_market_board import FakeStreamlit
    from stock_lab_core import market_board as board, report_quotes
    now=pd.Timestamp("2026-12-02 11:02Z"); raw=payload("XLK"); raw["preMarketPrice"]=95
    calls=[]
    monkeypatch.setattr(board,"_as_utc",lambda value=None: now if value is None else pd.Timestamp(value))
    monkeypatch.setattr(board,"load_market_frames",lambda *args: {})
    monkeypatch.setattr(report_quotes,"load_report_quotes",lambda tickers: calls.append(tickers) or {"US":{"XLK":raw}})
    st=FakeStreamlit(scope="섹터 ETF")
    board.render_market_board(st,key="test")
    assert calls==[board.market_tickers("US")]
    table=st.tables[-1].set_index("티커")
    assert table.loc["XLK","세션 최근가"]==95 and table.loc["XLK","수익률(%)"]==pytest.approx(-5)
    assert "체결시각(KST)" in table and "조회시각(KST)" in table
    assert any("상승 0 · 하락 1 · 보합 0 · 결측 10" in c for c in st.captions)
    tree=st.charts[0][0].data[0]; ix=list(tree.ids).index("XLK")
    assert tree.customdata[ix][2]=="-5.00%"
