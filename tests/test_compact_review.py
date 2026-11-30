from copy import deepcopy

from stock_lab_core.compact_review import review_row


def test_independent_grade_timing_permission_and_fill_evidence():
    row = {"📌후보등급": "A", "기업품질": "우량", "🔥기술적 타점": "타점 대기",
           "게이트상태": "방어우선", "게이트근거": "시장방어", "부족액": "100만원",
           "현재가": "$50", "현재가세션": "오버나이트", "현재가관측시각": "17:12 KST",
           "가격자료기준일": "2026-11-27", "가격입력ID": "private", "현재가관측UTC": "08:12Z"}
    before = deepcopy(row)
    data = review_row(row)
    assert (data["후보등급"], data["기업품질"], data["기술적 타점"]) == ("A", "우량", "타점 대기")
    assert "시장방어" in data["현재 실행"] and "오버나이트" in data["자료 주의"]
    assert data["오늘 실행가능액"] == "정밀계획 미산출"
    assert {"가격입력ID", "현재가관측UTC", "부족액"}.isdisjoint(data)
    assert row == before
    plan = {"amount_split": [{"구분": "오늘 실행가능액", "값": "0 · 오늘 신규·추가 실행 보류(시장방어)"}]}
    assert review_row(row, plan=plan)["오늘 실행가능액"] == "0"


def test_price_time_never_substitutes_calculation_and_pending_never_allows():
    row = {"게이트상태": "실행가능", "계산시각": "18:00", "자료주의": "가격 누락"}
    compact = review_row(row)
    assert "시세시각 미확인" in compact["현재가·시세시각"]
    assert "18:00" not in str(compact)
    assert "최종 체크 전" in compact["현재 실행"] and "가격 누락" in compact["자료 주의"]


def test_precision_summary_uses_checked_plan_and_displays_missing_evidence():
    from streamlit.testing.v1 import AppTest

    script = '''
import streamlit as st
from stock_lab_core.compact_review import render_precision_summary
workflow = {"게이트상태": "방어우선", "게이트근거": "시장방어", "🔥기술적 타점": "타점 대기"}
decision = {"cur_p": 1000, "grade": "A", "execution_workflow": workflow}
render_precision_summary(st, decision, {"block_count": 2}, name="안랩", ticker="053800.KQ",
                         is_etf=False, quality="미확인",
                         plan={"amount_split": [{"구분": "오늘 실행가능액", "값": "0 · 실행 보류"}]})
'''
    view = AppTest.from_string(script).run()
    assert not view.exception
    assert "안랩" in view.text[0].value
    assert view.table[0].value.iloc[-1]["결과"] == "0"
    assert "기준일 미확인" in view.warning[0].value

