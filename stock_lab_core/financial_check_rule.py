"""Shared existing financial/product rule. No data fetch, scoring or execution override."""
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def build_financial_check_row(*, is_etf, fin_score):
    """Original precision rule, unchanged. Caller validates retained input separately."""
    if is_etf:
        status, detail = "통과", "ETF/ETN류는 개별기업 재무점수 대신 기초자산, 돈흐름, 추세를 봅니다."
    elif int(fin_score) >= 4:
        status, detail = "통과", "재무 4점입니다. 장기 후보로 볼 수 있는 기본 체력은 양호합니다."
    elif int(fin_score) >= 3:
        status, detail = "주의", "재무 3점입니다. 장기보유보다는 실적 개선 지속 여부 확인이 필요합니다."
    else:
        status, detail = "차단", "재무점수가 낮습니다. 기술 신호가 좋아도 장기보유 후보로 보기 어렵습니다."
    return {"점검항목": "재무/상품", "상태": status, "해석": detail}
