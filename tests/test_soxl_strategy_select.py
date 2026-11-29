"""2026-11-27 request 4: three SOXL strategies stay separate; phase-2 win rate stays 미산출."""

import numpy as np
import pandas as pd

from stock_lab_core import soxl_strategy_select as ss


def daily(last):
    idx = pd.bdate_range(end="2026-11-25", periods=30)
    close = np.full(30, 40.0)
    close[-10] = 50.0
    close[-1] = last
    return pd.DataFrame({"Close": close, "Volume": np.r_[np.full(29, 100.0), 250.0]}, index=idx)


def test_drop_rebound_unmet_has_no_prices():
    s = ss.drop_rebound_status(daily(42.0), gate_text="방어우선 · 레버리지 시장방어")
    assert s["met"] is False and s["prices"] == []
    assert "직전 20일 최고 종가 $50.00" in s["summary"] and "−20% 기준선 $40.00" in s["summary"]
    assert "미충족" in s["summary"]


def test_drop_rebound_met_shows_research_prices_only():
    s = ss.drop_rebound_status(daily(39.0), gate_text="g")
    assert s["met"] is True
    names = [p["항목"] for p in s["prices"]]
    # 2026-11-29 user rule: entry is the next open, so targets/stop are formulas until it fills.
    assert names == ["모의 진입가", "손절가 −10%", "익절가 +10%", "익절가 +20%", "최대 보유"]
    assert s["prices"][0]["가격"] == "다음 정규장 시가 대기"
    assert s["prices"][1]["가격"] == "진입가×0.90" and "$35.10" in s["prices"][1]["근거"]


def test_short_history_is_not_a_signal():
    s = ss.drop_rebound_status(daily(39.0).tail(10), gate_text="g")
    assert s["met"] is None and s["prices"] == []


def test_volume_candidate_reports_facts_without_a_rule():
    s = ss.volume_breakout_status(daily(42.0), gate_text="g")
    assert s["met"] is None and "2.50배" in s["summary"] and "미정" in s["next"]


def test_phase2_win_rate_stays_uncomputed():
    rows = {r["전략"]: r for r in ss.strategy_rows()}
    assert "순서 확정 0건" in rows[ss.DROP]["검증 단계"] and "2차 승률 미산출" in rows[ss.DROP]["검증 단계"]
    assert rows[ss.VOLUME]["검증 단계"] == "진입·청산 규칙 및 성과 검증 전"


def test_three_strategies_named_apart_and_numbers_only_on_drop():
    assert ss.STRATEGIES == ("SOXX 1시간 지지 반응", "급락 반등 단기 스윙", "거래량 돌파")
    rows = {r["전략"]: r for r in ss.strategy_rows()}
    assert "사용자 확정 2026-11-29" in rows[ss.DROP]["수치"]
    assert rows[ss.SUPPORT]["수치"].startswith("미확정") and rows[ss.VOLUME]["수치"].startswith("미확정")
    scope = {r["상품군"]: r for r in ss.PRODUCT_SCOPE}
    assert scope["SOXL"]["급락 반등 단기 스윙"].startswith("수치 확정")
    assert all("미검증" in r["급락 반등 단기 스윙"] for k, r in scope.items() if k != "SOXL")
    assert "당시 앱 허용/보류와 이유" in ss.RECORD_FIELDS
    assert ss.DROP_PHASE2["confirmed"] == 0
