"""Pure display assembly for the precision entry plan; no data fetch or gate changes."""
from stock_lab_core.report_build import register_loaded_source


def build_plan_formatters(*, ticker, usdkrw, stop, target, clean_float, is_kr_listed, format_rr_ratio):
    """Bind the original formatting callbacks without changing rounding or R/R rules."""
    def order_text(amount_krw, price):
        if amount_krw <= 0 or price <= 0:
            return "-"
        is_us = not is_kr_listed(ticker)
        if is_us:
            fx = clean_float(usdkrw, 1400.0) or 1400.0
            amount_usd = amount_krw / fx
            shares = amount_usd / price if price > 0 else 0.0
            return f"${amount_usd:,.0f} / {shares:.2f}주"
        shares = amount_krw / price if price > 0 else 0.0
        return f"{amount_krw:,.0f}원 / {shares:.2f}주"

    def rr_text(entry_price):
        entry = clean_float(entry_price, 0.0)
        if entry <= 0 or stop <= 0 or target <= entry or stop >= entry:
            return "-"
        return format_rr_ratio((target - entry) / (entry - stop))

    def tranche_label(label, weight):
        pct = clean_float(weight, 0.0) * 100
        return f"{label} ({pct:.0f}%)" if pct > 0 else label
    return order_text, rr_text, tranche_label


def build_plan_amount_note(*, buy_amt_krw, has_pos, is_core_dca, total_order_text,
                           plan_order_text, leveraged_timing, rr, is_hard_blocked,
                           plan_workflow, target_is_projection, GATE_EXECUTABLE):
    """Explain precomputed amounts; never modify the plan or execution gate."""
    if buy_amt_krw <= 0 and not has_pos:
        amount_note = "목표비중 또는 총자산을 입력하면 단계별 금액/주수가 자동 계산됩니다."
    elif is_core_dca:
        amount_note = (
            f"목표까지 이론상 부족분: {total_order_text}. 이번 회차 적립 기준: {plan_order_text}. "
            "아래 단계별 금액은 전체 부족분이 아니라 이번 회차 적립 기준금액을 나눈 값입니다."
        )
    elif leveraged_timing and has_pos:
        amount_note = (
            f"목표까지 이론상 부족분: {total_order_text}. "
            f"레버리지 회차 배율은 {leveraged_timing.get('dca_multiple', '-')}이며, "
            "전체 부족분을 자동으로 채우는 신호가 아니라 조건을 통과한 회차만 소액으로 봅니다."
        )
    elif has_pos:
        amount_note = f"목표까지 이론상 부족분: {total_order_text}. 이미 보유 중이면 잔여 목표비중 기준 추가 계획으로 해석하세요."
    else:
        amount_note = f"목표까지 이론상 부족분: {total_order_text}. 아래 1~3차 행은 이 금액을 신호/RR에 맞춰 나눈 실행 계획입니다."
    if (buy_amt_krw > 0 and rr < 1.5 and not is_hard_blocked and not leveraged_timing
            and plan_workflow.get("게이트상태") == GATE_EXECUTABLE):
        amount_note += (
            " R/R이 낮아 추가 실행분은 1차 소액만 열어둡니다."
            if has_pos
            else " R/R이 낮아 현재 실행분은 1차 정찰만 열어둡니다."
        )
    if target_is_projection:
        amount_note += " 신고가/가격발견 구간이라 +4ATR은 확정 목표가가 아니라 강세 시나리오 상단이며, 실제 익절은 +1ATR/+2ATR 분할과 추적손절 중심으로 해석하세요."
    if plan_workflow.get("게이트상태") != GATE_EXECUTABLE:
        amount_note = (
            f"실행 보류: {plan_workflow.get('게이트근거') or '실행 게이트 재확인 필요'}. "
            "아래 신규/추가 매수 가격과 금액은 조건 해소 후 재검토할 계획값입니다. " + amount_note
        )
    return amount_note


register_loaded_source(__name__, __file__)
