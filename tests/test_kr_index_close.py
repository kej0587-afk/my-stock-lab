import pandas as pd

from stock_lab_core.kr_index_close import repair_kr_index_history


def _session(market, day):
    day = pd.Timestamp(day)
    if day.weekday() >= 5:
        return {"known": True, "trading_day": False}
    close = pd.Timestamp(day).tz_localize("Asia/Seoul") + pd.Timedelta(hours=15, minutes=30)
    return {"known": True, "trading_day": True, "close": close.tz_convert("UTC")}


def _frame(rows):
    idx = pd.to_datetime([r[0] for r in rows])
    return pd.DataFrame([r[1:] for r in rows], index=idx,
                        columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"])


NAVER = pd.DataFrame(
    [[5275.4, 5393.06, 5220.55, 5284.58, 249028], [5383.17, 5461.1, 5307.91, 5348.86, 288742],
     [5355.54, 5548.02, 5351.82, 5518.27, 280400], [5619.51, 5682.55, 5226.87, 5241.55, 261714]],
    index=pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]),
    columns=["Open", "High", "Low", "Close", "Volume"])
AFTER_CLOSE = pd.Timestamp("2026-12-04 15:35", tz="UTC")  # 00:35 KST next day


def _yahoo_empty_tail():
    return _frame([
        ("2026-12-01", 5275.4, 5393.06, 5220.55, 5284.58, 5284.58, 249028),
        ("2026-12-02", 5383.17, 5461.1, 5307.91, 5348.86, 5348.86, 288742),
        ("2026-12-03", 5355.54, 5548.02, 5351.82, 5518.27, 5518.27, 280400),
        ("2026-12-04", 5619.51, 5682.55, 5226.87, None, None, 261714),
    ])


def test_empty_close_filled_from_matching_krx_bar_after_close():
    out, repairs = repair_kr_index_history(_yahoo_empty_tail(), NAVER, "^KS11",
                                           now=AFTER_CLOSE, session_on_date=_session)
    assert out.loc["2026-12-04", "Close"] == 5241.55
    assert repairs == [{"date": "2026-12-04", "field": "Close", "kind": "empty_close"}]
    assert out.attrs["kr_index_close_repair"]["symbol"] == "KOSPI"


def test_no_fill_before_session_close():
    during = pd.Timestamp("2026-12-04 05:00", tz="UTC")  # 14:00 KST
    out, repairs = repair_kr_index_history(_yahoo_empty_tail(), NAVER, "^KS11",
                                           now=during, session_on_date=_session)
    assert repairs == [] and pd.isna(out.loc["2026-12-04", "Close"])


def test_no_fill_when_open_high_low_disagree():
    yahoo = _yahoo_empty_tail()
    yahoo.loc["2026-12-04", "Low"] = 5100.0
    out, repairs = repair_kr_index_history(yahoo, NAVER, "^KS11", now=AFTER_CLOSE, session_on_date=_session)
    assert repairs == [] and pd.isna(out.loc["2026-12-04", "Close"])


def test_missing_session_inserted_only_between_agreeing_neighbours():
    yahoo = _yahoo_empty_tail().drop(pd.Timestamp("2026-12-02"))
    out, repairs = repair_kr_index_history(yahoo, NAVER, "^KS11", now=AFTER_CLOSE, session_on_date=_session)
    assert out.loc["2026-12-02", "Close"] == 5348.86
    assert {r["kind"] for r in repairs} == {"missing_session", "empty_close"}
    bad = yahoo.copy()
    bad.loc["2026-12-03", "Close"] = 5600.0
    out2, repairs2 = repair_kr_index_history(bad, NAVER, "^KS11", now=AFTER_CLOSE, session_on_date=_session)
    assert pd.Timestamp("2026-12-02") not in out2.index
    assert all(r["kind"] != "missing_session" for r in repairs2)


def test_other_symbols_and_valid_closes_untouched():
    yahoo = _yahoo_empty_tail()
    out, repairs = repair_kr_index_history(yahoo, NAVER, "^GSPC", now=AFTER_CLOSE, session_on_date=_session)
    assert out is yahoo and repairs == []
    full = yahoo.copy()
    full.loc["2026-12-04", "Close"] = 5241.0
    out, repairs = repair_kr_index_history(full, NAVER, "^KS11", now=AFTER_CLOSE, session_on_date=_session)
    assert out is full and repairs == []


def test_empty_naver_keeps_yahoo():
    yahoo = _yahoo_empty_tail()
    out, repairs = repair_kr_index_history(yahoo, pd.DataFrame(), "^KS11", now=AFTER_CLOSE)
    assert out is yahoo and repairs == []
