"""Present the asset calculation and the last precision review with their own bases."""
import pandas as pd

from stock_lab_core.monthly_execution import STD_TODAY, standard_amounts
from stock_lab_core.portfolio import portfolio_flow_ticker_key
from stock_lab_core.portfolio_holding_review import display_time
from stock_lab_core.precision_final_check_view import final_check_display


def allocation_summary(calc_rows, execution_rows, reviews):
    indexed = {row["ticker"]: row for row in execution_rows}
    result = []
    for calc in calc_rows:
        ticker = calc["ticker"]
        row = indexed.get(ticker)
        review = reviews.get(portfolio_flow_ticker_key(ticker)) or {}
        workflow = review.get("workflow") or {}
        label = "정밀 최종체크 미확인"
        if review.get("final") and workflow:
            final = final_check_display(review["final"], workflow)
            label = f"{final['최종 실행']} · {review.get('entry_amount') or '금액 미확인'}"
        result.append({
            "종목": calc["name"], "기술적 후보(자산 계산)": calc["tap_disp"].replace(": 추매", " · 추가 검토"),
            "월 배분 참고액": calc["alloc_disp"] if calc["multiplier"] > 0 else "—",
            "계획상 수량": calc["rec_shares"], "월적립 오늘 추가 가능액": (
                standard_amounts(row, executed_status="ok" if row["executed"] is not None else "error")[STD_TODAY]
                if row else "미확인"),
            "월적립 게이트": row["gate_text"] if row else "미확인",
            "최근 정밀 최종판정 · 앱 금액": label,
            "정밀 가격 · 기준시각": " · ".join(str(workflow.get(k) or "미확인") for k in ("현재가", "현재가관측시각")) if workflow else "미확인",
            "정밀 계산시각": display_time(review.get("captured_at")),
        })
    return pd.DataFrame(result)


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
