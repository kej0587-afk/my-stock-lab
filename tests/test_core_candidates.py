import math

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from stock_lab_core import core_candidates as cc
from stock_lab_core import core_candidates_view as view


def _frame(n, drift=0.0003, vol=0.01, seed=0, volume=5_000_000, price=100.0, end="2026-12-02"):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n)
    close = price * np.exp(np.cumsum(rng.normal(drift, vol, n)))
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Adj Close": close, "Volume": volume}, index=idx)


def _frames():
    return {
        "SPY": _frame(1300, seed=1), "QQQ": _frame(1300, seed=2), "XLV": _frame(1300, seed=3),
        "RSP": _frame(1300, seed=4), "IBB": _frame(1300, seed=5, vol=0.02),
        "NEWETF": _frame(300, seed=6), "VTV": _frame(1300, seed=7, drift=0.004),
    }


TARGET = {"SPY": 50.0, "QQQ": 40.0, "XLV": 10.0}


def test_short_history_is_unconfirmed_not_zero():
    df, _, _ = cc.build_core_candidate_table(_frames(), target_weights=TARGET, candidates=("NEWETF",))
    row = df.iloc[0]
    assert row["적합성"] == "판정 보류"
    assert row["수익률3Y"] is None and row["MDD3Y"] is None
    assert "3년 이력 부족" in row["적합성근거"]


def test_mandate_tiers_and_expense():
    expense = {"RSP": 0.20, "IBB": 0.44}
    df, _, _ = cc.build_core_candidate_table(_frames(), target_weights=TARGET, candidates=("RSP", "IBB", "VTV"),
                                             expense=expense)
    tiers = dict(zip(df["티커"], df["적합성"]))
    assert tiers["IBB"] == "위성 후보"
    assert tiers["VTV"] == "코어 후보 · 추가 확인"  # expense unknown
    assert tiers["RSP"] in {"장기 코어 후보", "코어 후보 · 추가 확인"}


def test_recent_return_never_sets_rank():
    # VTV has a much higher drift but unknown expense; a confirmed core candidate ranks first.
    df, _, _ = cc.build_core_candidate_table(_frames(), target_weights=TARGET, candidates=("VTV", "RSP"),
                                             expense={"RSP": 0.20})
    if df.set_index("티커").loc["RSP", "적합성"] == "장기 코어 후보":
        assert list(df["티커"])[0] == "RSP"
    assert df.set_index("티커").loc["VTV", "수익률1Y"] > df.set_index("티커").loc["RSP", "수익률1Y"]


def test_leveraged_excluded():
    tier, reasons, _ = cc.classify_suitability("SOXL", "Direxion Semiconductor Bull 3X", {"이력일수": 2000, "MDD3Y": -0.5}, {}, 0.9)
    assert tier == "코어 제외"


def test_simulation_moves_weight_without_cash():
    weekly = cc.weekly_returns(_frames())
    base, rows = cc.simulate_addition(weekly, TARGET, "RSP", 5.0)
    assert base["pro_rata"]["vol"] > 0
    assert {r["줄일 자산"] for r in rows} == {"SPY", "QQQ", "XLV"}
    xlv = next(r for r in rows if r["줄일 자산"] == "XLV")
    assert xlv["줄인 뒤 목표비중"] == 5.0
    assert all(math.isfinite(r["변동성 변화"]) for r in rows)
    # Funding source with less target weight than the add amount is skipped.
    _, rows10 = cc.simulate_addition(weekly, {"SPY": 95.0, "XLV": 5.0}, "RSP", 10.0)
    assert {r["줄일 자산"] for r in rows10} == {"SPY"}


def test_held_candidate_not_simulated_and_overlap_tags():
    df, sims, _ = cc.build_core_candidate_table(_frames(), target_weights=TARGET, candidates=("XLV", "IBB"))
    row = df.set_index("티커").loc["XLV"]
    assert row["보유여부"] == "목표비중만(현재 미보유)" and sims["XLV"]["rows"] == []
    ibb = df.set_index("티커").loc["IBB"]
    assert "XLV" in ibb["업종중복"]
    assert ibb["기업중복"].startswith("미확인")


def test_company_overlap_from_holdings():
    snap_c = {"status": "ok", "scope": "all_reported", "rows": [{"ticker": "AAA", "weight_pct": 5.0}, {"ticker": "BBB", "weight_pct": 3.0}]}
    snap_h = {"status": "partial", "scope": "top10", "rows": [{"ticker": "AAA", "weight_pct": 2.0}]}
    out = cc.overlap_summary("RSP", {"SPY": 50.0, "BBB": 5.0}, snap_c, {"SPY": snap_h})
    assert "BBB 직접보유" in out["기업중복"] and "SPY 공통 1종목 · 겹침 2.0%(상위 10)" in out["기업중복"]


def test_expense_units():
    assert view.expense_from_info({"netExpenseRatio": 0.2}) == 0.2
    assert abs(view.expense_from_info({"annualReportExpenseRatio": 0.0059}) - 0.59) < 1e-9
    assert view.expense_from_info({}) is None


def test_three_questions_separate_concepts():
    row = pd.Series({"적합성": "위성 후보", "적합성근거": "업종 집중", "RS5": np.nan, "RS20": 0.01, "RS63": 0.02, "중기추세": "상승"})
    q = cc.three_questions(row, pd.Series({"게이트상태": "관망", "게이트근거": "R/R 부족", "후보등급": "A"}))
    assert q["1. 장기 코어 적합성"].startswith("위성 후보")
    assert "미확인 / +1.0%p / +2.0%p" in q["2. 현재 상대강도"]
    assert q["3. 오늘 신규매수 조건"].startswith("관망")


def test_precision_rows_split_hold_trim_add():
    rows = view.precision_question_rows(
        "XLV", held=True, values={"최종": "실행 보류", "금액": "0원", "품질": "보통"},
        hold={"decision": "✅ 조건부 장기보유"}, decision={"current_w": 7.0, "target_w": 6.0})
    got = {r["구분"]: r["결과"] for r in rows}
    assert got["1. 장기 코어 적합성"].startswith("미계산")
    assert got["보유 유지"] == "✅ 조건부 장기보유"
    assert got["일부 매도"].startswith("목표비중 초과")
    assert got["추가매수"].startswith("실행 보류 · 오늘 추가매수 가능액 0원")


def _script():
    import numpy as np
    import pandas as pd
    import streamlit as st
    from stock_lab_core import core_candidates_view as view

    def frame(n, seed):
        rng = np.random.default_rng(seed)
        idx = pd.bdate_range(end="2026-12-02", periods=n)
        c = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n)))
        return pd.DataFrame({"Close": c, "Adj Close": c, "High": c, "Low": c, "Open": c, "Volume": 1e6}, index=idx)

    holdings = pd.DataFrame([{"티커": "SPY", "자산명": "S&P", "목표비중": 60, "원화환산": 1.0},
                             {"티커": "XLV", "자산명": "XLV", "목표비중": 40, "원화환산": 1.0}])
    view.render(st, holdings_table=holdings,
                load_histories=lambda ts: {t: frame(1300, i) for i, t in enumerate(ts)},
                read_info=lambda t: {"netExpenseRatio": 0.2} if t == "RSP" else {},
                load_holdings=lambda t: None, today_signal_df=None,
                open_precision=lambda t: None, add_watch=lambda r: (True, "ok"))


def test_view_renders_with_fake_loaders():
    at = AppTest.from_function(_script)
    at.run(timeout=60)
    at.button(key="core_cand_run").click().run(timeout=60)
    assert not at.exception
    assert len(at.dataframe) >= 2
    assert any("장기 코어 후보" in e.label or "위성" in e.label for e in at.expander)


def test_expense_missing_reason_never_substitutes():
    assert view.expense_missing_reason({"__fetch_status": "rate_limited"}) == "Yahoo 요청 제한"
    assert view.expense_missing_reason({}) == "정보 미수신"
    assert view.expense_missing_reason({"longName": "X"}) == "보수 항목 없음"
    assert view.expense_from_info({"__fetch_status": "rate_limited"}) is None


def test_compute_records_expense_status():
    frames = {t: _frame(1300, seed=i) for i, t in enumerate(["SPY", "XLV", "RSP"])}
    holdings = pd.DataFrame([{"티커": "SPY", "자산명": "S&P", "목표비중": 100, "원화환산": 1.0}])
    frames["NOFEE"] = _frame(1300, seed=9)
    out = view.compute(("RSP", "XLV", "NOFEE"), holdings_table=holdings, load_histories=lambda ts: frames,
                       read_info=lambda t: {"netExpenseRatio": 0.2} if t == "RSP" else {"__fetch_status": "rate_limited"},
                       load_holdings=lambda t: None, add_pct=5.0, with_holdings=False)
    assert out["meta"]["expense_status"] == {"NOFEE": "Yahoo 요청 제한 · 운용사 공시값 미등록"}
    rows = out["df"].set_index("티커")
    assert rows.loc["NOFEE", "운용보수"] is None or pd.isna(rows.loc["NOFEE", "운용보수"])
    # Yahoo blocked → issuer disclosure, labelled; Yahoo value wins when present.
    assert rows.loc["XLV", "운용보수"] == 0.08 and rows.loc["XLV", "보수출처"].startswith("운용사 공시")
    assert rows.loc["RSP", "운용보수"] == 0.2 and rows.loc["RSP", "보수출처"] == "Yahoo"
    shown = view.table_view(out["df"]).set_index("티커")["운용보수"]
    assert shown["XLV"] == "0.08% (공시)" and shown["RSP"] == "0.20%" and shown["NOFEE"] == "미확인"


def test_issuer_table_has_sources():
    from stock_lab_core.etf_expense_disclosures import ISSUER_EXPENSE_RATIOS
    for t, e in ISSUER_EXPENSE_RATIOS.items():
        assert e["source"].startswith("https://") and e["as_of"] and 0 < e["pct"] < 2, t


def test_expense_reason_separates_cooldown_from_new_429():
    paused = view.expense_missing_reason({"__fetch_status": "rate_limited", "__cooldown_remaining": 1500})
    assert paused == "Yahoo 요청 제한(앞선 429로 앱이 요청을 멈춘 상태 · 약 25분 남음)"
    fresh = view.expense_missing_reason({"__fetch_status": "rate_limited", "__cooldown_remaining": 180,
                                         "__provider_called": True})
    assert fresh == "Yahoo 요청 제한(이번 요청 429 응답 · 앱이 약 3분 대기)"


def test_metadata_reader_reports_cooldown_remaining():
    from yfinance.exceptions import YFRateLimitError
    from stock_lab_core.yahoo_metadata import YahooMetadataReader
    clock = [1000.0]
    reader = YahooMetadataReader(clock=lambda: clock[0], sleep=lambda s: None, cooldown=180)

    def boom(_):
        raise YFRateLimitError()
    first = reader.read("info", "RSP", boom, allow_stale=False)
    assert first["status"] == "rate_limited" and first["provider_called"] and first["cooldown_remaining"] == 180
    clock[0] += 60
    second = reader.read("info", "VTV", lambda s: {"x": 1}, allow_stale=False)
    assert second["status"] == "rate_limited" and second["cooldown_remaining"] == 120 and "provider_called" not in second


def test_stale_yahoo_fee_is_labelled():
    frames = {t: _frame(1300, seed=i) for i, t in enumerate(["SPY", "RSP"])}
    holdings = pd.DataFrame([{"티커": "SPY", "자산명": "S&P", "목표비중": 100, "원화환산": 1.0}])
    out = view.compute(("RSP",), holdings_table=holdings, load_histories=lambda ts: frames,
                       read_info=lambda t: {"netExpenseRatio": 0.2, "__stale_fetched_at": "2026-12-04T01:00:00+00:00"},
                       load_holdings=lambda t: None, add_pct=5.0, with_holdings=False)
    row = out["df"].set_index("티커").loc["RSP"]
    assert row["보수출처"] == "Yahoo 이전 자료 · 2026-12-04 01:00 UTC"
    assert view.table_view(out["df"]).iloc[0]["운용보수"] == "0.20% (이전 자료)"
