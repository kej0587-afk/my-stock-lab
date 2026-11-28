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


def build_plan_status(*, leveraged_timing, is_hard_blocked, leveraged_label_block, has_pos, decision_code, is_poor_rr, is_new_core_etf, target_w, current_w, new_core_verification, trend_scout, is_wait, c, is_mtf_overheat_scout, mtf_overheat_scout_roles, target_is_projection, rr, decision_label):
    """Describe an already computed plan without changing gates, prices, or amounts."""
    if leveraged_timing:
        status = leveraged_timing.get("status", "레버리지 조건 확인")
        status_color = leveraged_timing.get("color", "#8b5cf6")
        status_note = leveraged_timing.get("status_note", "")
    elif is_hard_blocked:
        status = "현재가 보류 / 레버리지 회복 대기" if leveraged_label_block else "추매 보류" if has_pos else "진입 보류"
        status_color = "#ef4444"
        if decision_code == "TARGET_ZERO_NO_ADD":
            status_note = "목표비중이 0%라 추가매수 계획을 만들지 않습니다. 보유분은 축소/정리 또는 별도 목표비중 재설정 후 판단합니다."
        elif decision_code == "LEVERAGED_DAILY_DROP_NO_ADD":
            status_note = "레버리지 상품의 큰 일간 급락입니다. 가격이 내려왔다는 이유로 추매하지 않고 종가, 기초지수, 다음 봉 회복을 먼저 확인합니다."
        elif decision_code == "LEVERAGED_RECOVERY_DCA_BLOCK":
            status_note = "레버리지 ETF 회복 체크가 부족합니다. 목표비중이 부족해도 MA50, 기초축 1W, R/R 회복 전에는 DCA 회차를 열지 않습니다."
        elif decision_code in {"TREND_RISK_CAUSE_CHECK", "COST_MINUS_15_CAUSE_CHECK", "COST_MINUS_15_TREND_RISK"}:
            status_note = "평단 대비 손익과 추세 위험을 분리해 본 결과입니다. 보유분은 별도 원칙으로 점검하되, 추가매수는 추세 회복과 종가 안정을 먼저 확인합니다."
        elif leveraged_label_block:
            status_note = "레버리지 상품은 R/R이 좋아도 추세·기초축 회복 전에는 자동 추매하지 않습니다. MA20/MA50, 기초지수 1W, 종가 안정 확인이 먼저입니다."
        else:
            if decision_code in {"PRICE_DRAWDOWN_HOLDING_CHECK", "PRICE_DRAWDOWN_NO_ENTRY"}:
                status_note = "고점대비 낙폭이 커서 새 돈 투입은 보류합니다. 추세가 완전히 깨졌다는 뜻은 아니며, 하락 원인과 종가 안정부터 확인합니다."
            elif decision_code in {"SINGLE_DAY_BREAKDOWN_HOLDING_CHECK", "SINGLE_DAY_BREAKDOWN_NO_ENTRY"}:
                status_note = "RS는 살아 있어도 단일 급락봉과 거래량이 잡힌 구간입니다. 당일 반등 추격보다 종가, 거래량 진정, 다음 봉 회복을 확인합니다."
            else:
                status_note = "추세 조건이 부족합니다. 진입가가 내려오거나 구조가 회복될 때까지 대기합니다."
    elif is_poor_rr:
        status = "현재가 보류 / 눌림 대기"
        status_color = "#d97706"
        if decision_code in {"LEVERAGED_DCA_WAIT_PULLBACK", "LEVERAGED_DCA_OVERHEAT_PASS"}:
            status_note = "레버리지 과열패스/DCA 대기입니다. 목표비중이 부족해도 현재가 추격이 아니라 아래 눌림 가격과 회차별 금액 조건이 맞을 때만 사용하세요."
        elif decision_code == "LEVERAGED_DCA_CONDITIONAL":
            status_note = "레버리지 DCA 조건부 구간입니다. 아래 금액/수량은 전체 부족분이 아니라 정해둔 회차별 소액 계획으로만 해석하세요."
        else:
            status_note = "현재가 기준 R/R이 1 미만입니다. 아래 금액/수량은 목표비중 기준의 대기 계획이며, 조건 확인 후만 사용하세요."
    elif is_new_core_etf:
        initial_cap_w = target_w * 0.33
        verification_code = str(new_core_verification.get("verdict_code", "wait"))
        verification_verdict = str(new_core_verification.get("verdict", "2차 검증 대기"))
        if has_pos and current_w >= initial_cap_w * 0.90 and verification_code in ("pass", "caution", "conditional"):
            status = verification_verdict
        else:
            status = "1차 정찰 완료 / 2차 검증 대기" if has_pos and current_w >= initial_cap_w * 0.90 else "신규 코어 ETF 1차 정찰"
        status_color = "#3b82f6"
        if has_pos and current_w >= initial_cap_w * 0.90 and verification_code in ("pass", "caution", "conditional"):
            status_note = (
                f"{new_core_verification.get('detail', '')} "
                "2차는 하락만 기다리는 규칙이 아니라 검증 통과 후 이번 회차 적립률 안에서 열 수 있고, "
                "120거래일은 풀코어 전환 기준입니다."
            )
        else:
            status_note = (
                "신규상장 코어 ETF는 총 부족분을 바로 채우지 않습니다. "
                "2차는 하락만 기다리는 규칙이 아니라 60거래일 이후 거래대금·괴리율·기초흐름 검증 또는 MA20/FVG 눌림 확인 때 열고, "
                "3차는 120거래일 이상 자료가 쌓인 뒤 정상 코어로 전환할 때 검토합니다."
            )
    elif trend_scout and not (is_wait or is_poor_rr) and is_mtf_overheat_scout(c, has_pos=has_pos):
        status = "정찰 실행(1/3) · 상위과열 예외"
        status_color = "#7c3aed"
        status_note = " / ".join(f"{role}: {text}" for role, text in mtf_overheat_scout_roles()) + (
            ". 일반 실행가능과 달리 목표비중의 1/3 정찰만 허용하고, 최고 종가-3ATR 추적손절로 정리합니다.")
    elif trend_scout and not (is_wait or is_poor_rr):
        status = "1/3 정찰 · 추세추적"
        status_color = "#7c3aed"
        status_note = "예외승인 진입은 목표비중의 1/3만 정찰로 들어가고, 고정 목표가 대신 최고 종가-3ATR 추적손절로 정리합니다."
    elif target_is_projection:
        status = "신고가 추적 / 분할만"
        status_color = "#d97706"
        status_note = "+4ATR은 확정 목표가가 아니라 가격발견 구간의 강세 상단입니다. 신규/추매는 추격보다 눌림 또는 소액 분할, 익절은 +1ATR/+2ATR와 추적손절 중심으로 봅니다."
    elif rr < 1.5:
        status = "추가 정찰만" if has_pos else "정찰만"
        status_color = "#d97706"
        status_note = (
            "이미 보유 중이면 보유분은 유지 판단, 추가는 잔여 목표비중 안에서 소액 정찰만 봅니다."
            if has_pos
            else "R/R이 1.5 미만이라 풀비중보다 1차 정찰 중심이 맞습니다."
        )
    elif decision_code == "MTF_OVERHEAT_SCOUT_ONLY":
        status = "상위과열 / 추가는 1차 정찰만" if has_pos else "상위과열 / 1차 정찰만"
        status_color = "#d97706"
        status_note = (
            "일봉은 눌림이지만 주봉/월봉 가격대가 높습니다. 이미 1차 진입했다면 추가 추격보다 다음 눌림과 R/R 재확인이 먼저입니다."
            if has_pos
            else "일봉은 눌림이지만 주봉/월봉 가격대가 높습니다. 부족분 전체가 아니라 1차 정찰 후 추가 확인이 맞습니다."
        )
    elif is_wait:
        if decision_code.startswith("PREMARKET_REBOUND") and "본장 반등" in decision_label:
            status = "종가/거래량 확인대기"
        elif decision_code.startswith("PREMARKET_REBOUND"):
            status = "정규장 확인대기"
        else:
            status = "눌림 대기"
        if decision_code == "FUND_OVERSOLD_REBALANCE_REVIEW":
            status = "소액 리밸런싱 검토"
        status_color = "#8b5cf6"
        status_note = (
            "TDF/펀드형은 개별주처럼 낙폭과대 추매로 보지 않고, 정해둔 목표비중 안에서만 소액 리밸런싱을 검토합니다."
            if decision_code == "FUND_OVERSOLD_REBALANCE_REVIEW"
            else
            "본장 장중 반등은 참고만 하고 종가, 거래량, MA5/FVG 지지를 확인합니다."
            if decision_code.startswith("PREMARKET_REBOUND") and "본장 반등" in decision_label
            else "프리/애프터 반등은 참고만 하고 정규장 초반 거래량, MA5/FVG 지지를 확인합니다."
            if decision_code.startswith("PREMARKET_REBOUND")
            else "추격보다 MA5/MA20/FVG 눌림 확인 후 분할 진입합니다."
        )
    else:
        status = "분할 진입 가능"
        status_color = "#10b981"
        status_note = "현재 앱 신호 기준으로 1차 정찰 후 눌림에서 추가하는 구간입니다."
    return status, status_color, status_note


register_loaded_source(__name__, __file__)
