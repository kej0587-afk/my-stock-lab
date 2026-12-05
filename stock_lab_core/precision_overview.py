"""Presentation of the completed precision review, shared with snapshot replay tests."""
from datetime import date
from math import isfinite

from stock_lab_core.formatters import format_currency
from stock_lab_core.decision_brief import text
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def positive(value):
    try:
        if not isinstance(value, bool) and isfinite(float(value)) and float(value) > 0:
            return float(value)
    except (TypeError, ValueError):
        pass
    return None


def scenario_levels(model):
    """Use completed structure evidence, independently of the parallel channel."""
    ev = model.get("completed_evidence") or {}
    asof = ev.get("asof")
    close = positive(ev.get("close"))
    if not (ev.get("available") and ev.get("fresh") and close and asof):
        return "판정 미확인", {}
    try:
        session = date.fromisoformat(str(asof))
    except ValueError:
        return "판정 미확인", {}
    levels = {}
    for key in ("support", "recovery", "target", "next_lower"):
        item = ev.get(key) or {}
        price = positive(item.get("price"))
        try:
            known = date.fromisoformat(str(item.get("known_at")))
        except ValueError:
            continue
        if price and known <= session:
            levels[key] = price
    low, high = levels.get("support"), levels.get("recovery")
    if not low or not high or low >= high:
        return "판정 미확인", {}
    if levels.get("target", 0) <= high:
        levels.pop("target", None)
    if levels.get("next_lower", low) >= low:
        levels.pop("next_lower", None)
    return ("하단 이탈" if close < low else "상단 회복" if close > high else "범위 내부"), levels


def overview_values(decision, final, plan, scenario, *, ticker, is_etf, held):
    workflow = decision.get("execution_workflow") or {}
    from stock_lab_core.precision_final_check_view import final_check_display
    display = final.get("display") or {}
    if not display.get("최종 실행") and final.get("summary"):
        display = final_check_display(final["summary"], workflow)
    amounts = {r.get("구분"):r.get("값") for r in plan.get("amount_split", [])}
    amount = text(amounts.get("오늘 실행가능액"), "미확인")
    if amount == "0" or amount.startswith("0 ·"):
        amount = "0원"
    raw = scenario.get("completed_evidence") or {}
    close = positive(raw.get("close")) if raw.get("available") else None
    basis = (f"{format_currency(close,ticker)} · {raw['asof']}" if close and raw.get("asof") else "미확인")
    if close and raw.get("fresh") is not True:
        basis += " · 최신 완료일 미확인"
    product = {"SOXL":"반도체 일일 상승 3배 ETF", "SOXS":"반도체 일일 하락 3배 ETF"}.get(
        ticker.upper(), "ETF/ETN" if is_etf else "개별주")
    timing = text(workflow.get("🔥기술적 타점"))
    if decision.get("decision_code") == "EXCEPTION_ENTRY":
        timing = "정찰 조건 관찰 · 예외진입 기술 후보"
    return {"상품": product, "보유": "보유" if held else "미보유", "종가": basis,
            "관측가": text(workflow.get("현재가")), "시각": text(workflow.get("현재가관측시각")),
            "세션": text(workflow.get("현재가세션")), "시세출처": text(workflow.get("현재가출처"), ""),
            "최종": text(display.get("최종 실행")), "금액": amount,
            "근거": text(display.get("실행 근거")), "품질": text(workflow.get("후보품질")),
            "타점": timing, "손익비": text(workflow.get("R/R")),
            "시장 원입력": workflow.get("시장맥락상태"), "원입력 차이": workflow.get("시장맥락차이항목"), "재무점수 차이": workflow.get("시장맥락재무점수차이"),
            "회복": decision.get("leveraged_recovery_label"), "배율": decision.get("leveraged_dca_multiple")}


def literal(value):
    return str(value).replace("$", r"\$")


def render_overview(st, values, *, name, ticker):
    v = values
    st.subheader(f"{ticker.upper()} · {name}")
    st.caption(f"{v['상품']} · {v['보유']}")
    st.markdown(literal(f"**기준 종가** {v['종가']}　 **판정 기준 관측가** {v['관측가']} · {v['세션']} · {v['시각']}"))
    st.caption("판정·금액은 위 관측가로 계산한 값이며 차트 실시간 갱신과 함께 바뀌지 않습니다. 새 가격으로 판정하려면 종목을 다시 열거나 오늘점검을 새로 계산하세요.")
    action = "추가매수" if v["보유"] == "보유" else "신규 진입"
    st.markdown(literal(f"### {v['최종']} · 오늘 {action} 가능액 {v['금액']}"))
    facts = [f"후보 품질 {v['품질']}", f"기술적 타점 {v['타점']}", f"진입 R/R {v['손익비']}"]
    if v["회복"]:
        facts.append(f"회복 {v['회복']}")
    if v["배율"]:
        facts.append(f"DCA {v['배율']}")
    st.write(" · ".join(facts))
    st.caption(v["근거"])
    status = v.get("시장 원입력")
    if status and status not in {"연결", "계좌·입력·유효기간 일치"}:
        detail = f" · 차이 항목 {v['원입력 차이']}" if v.get("원입력 차이") else ""
        if v.get("재무점수 차이"):
            detail += f" ({v['재무점수 차이']})"
        st.caption(f"시장방어 원입력 확인 필요 · {status}{detail}. 오늘점검을 새로 계산해 확인하세요.")
    st.caption("표시 금액은 앱의 조건부 진입계획 기준입니다. 증권사 주문가능액은 조회하지 않습니다.")


def render_paths(st, model):
    state, levels = scenario_levels(model)
    ticker = model.get("ticker") or ""
    def price(k):
        return format_currency(levels[k],ticker) if k in levels else "미확인"
    ev = model.get("completed_evidence") or {}
    st.markdown(literal(f"**완료 종가 위치 · {state}**　{price('support')} ~ {price('recovery')}"))
    st.caption(f"{ev.get('asof') or '날짜 미확인'} · 우선 감시 {model.get('focus') or '미확인'}")
    if not levels:
        st.caption("완료 종가·두 구조 경계의 같은 기준일 확인이 필요합니다.")
        return
    st.write(literal(f"상승 확인　{price('recovery')} 위 종가 회복·재확인 → 다음 관찰 {price('target')} · "
                     f"{price('support')} 아래 종가 이탈 시 무효"))
    st.write(literal(f"하락 확인　{price('support')} 아래 종가 이탈 → 다음 관찰 {price('next_lower')} · "
                     f"{price('recovery')} 위 종가 회복 시 무효"))
    st.caption("다음 완료 종가와 거래량을 확인하세요. 두 경계 안에서는 횡보·매집을 확정할 수 없습니다.")


def render_ratio_basis(st, decision, scenario, ticker):
    ev = scenario.get("completed_evidence") or {}
    _, levels = scenario_levels(scenario)
    target, stop, entry = [positive(decision.get(k)) for k in ("rr_target","rr_stop","cur_p")]
    if entry and stop and target and entry > stop:
        st.write(literal(f"진입 R/R · (목표 {format_currency(target,ticker)} − 판정가 {format_currency(entry,ticker)}) / "
                         f"(판정가 − 손절 {format_currency(stop,ticker)}) · 기록 {text((decision.get('execution_workflow') or {}).get('R/R'))}"))
    if all(k in levels for k in ("recovery","target","support")) and positive(ev.get("rr")):
        hi, goal, lo = (format_currency(levels[k],ticker) for k in ("recovery","target","support"))
        st.write(literal(f"A안 가격 관찰비율 · (다음 {goal} − 회복 {hi}) / (회복 {hi} − 하단 {lo}) "
                         f"= {ev['rr']:.2f}R"))
    st.caption("관찰 가격 도달 뒤에도 현재 손익비·밸류·비중·계좌 게이트를 따로 확인합니다.")


def draw_observation_lines(fig, levels, stop=None):
    for key, label in (("recovery","상단 회복"),("support","하단 이탈"),("target","상승 다음"),("next_lower","하락 다음")):
        if key in levels:
            fig.add_hline(y=levels[key], line_dash="dot", line_color="#6497b1", row=1, col=1,
                          annotation_text=f"관찰 · {label} {levels[key]:,.2f}", annotation_position="top left")
    if positive(stop):
        fig.add_hline(y=float(stop), line_dash="dash", line_color="#d38962", row=1, col=1,
                      annotation_text=f"계획 손절 참고 {stop:,.2f}", annotation_position="bottom right")
