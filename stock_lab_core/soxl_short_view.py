"""SOXL-only observation UI; no allocations, execution approvals or orders."""

from datetime import datetime, timezone
import logging

import pandas as pd
import plotly.graph_objects as go

from stock_lab_core.execution_readiness import precision_display_context
from stock_lab_core.report_eventstudy import _exchange_schedule
from stock_lab_core.soxl_short_data import load_short_hours, load_short_five
from stock_lab_core.soxl_five_view import render_five_observation
from stock_lab_core.soxl_short_observation import VERSION, build_short_observation
from stock_lab_core.soxl_trade_view import render_trade_desk, render_research
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def _time(value):
    return "미연결" if value is None else pd.Timestamp(value).tz_convert("America/New_York").strftime("%Y-%m-%d %H:%M ET")


def _price(value):
    return "미연결" if value is None else f"{value:,.2f}"


def short_chart(model):
    frame = model["frame"]
    labels = [t.tz_convert("America/New_York").strftime("%m/%d %H:%M") for t in frame.index]
    fig = go.Figure(go.Candlestick(x=labels, open=frame.Open, high=frame.High,
                                   low=frame.Low, close=frame.Close, name="SOXX 1시간"))
    channel = model["channel"]
    for key, name in (("lower", "하단 · 무효화 참고"), ("middle", "중심선"), ("upper", "상단 · 익절 참고")):
        if channel:
            x = [pd.Timestamp(t).tz_convert("America/New_York").strftime("%m/%d %H:%M") for t in channel["x"]]
            fig.add_trace(go.Scatter(x=x, y=channel[key], name=name, mode="lines",
                                    line=dict(width=1, dash="dot" if key == "middle" else "solid")))
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=20, b=10),
                      xaxis=dict(type="category", rangeslider=dict(visible=False), nticks=6, title="봉 시작 · ET"),
                      yaxis_title="SOXX USD", legend=dict(orientation="h", y=-.25),
                      dragmode="pan")
    return fig


def render_observation_result(st, model):
    st.markdown("**단기 관찰: " + model["status"] + "**")
    st.caption("기준 봉 종료: " + _time(model["as_of"]) + " · 기대 완료봉: " + _time(model["expected_end"]))
    if model["channel"]:
        st.caption("SOXX 채널 하단 " + _price(model["channel"]["lower"][-1])
                   + " / 상단 " + _price(model["channel"]["upper"][-1])
                   + " · 완료봉 종가 " + _price(float(model["frame"].Close.iloc[-1])))
    plan = model["plan"]
    if plan:
        st.table([
            {"단계": "진입 검토 기준가(가정)", "SOXX USD": _price(plan["entry"]),
             "조건": "최근 완료봉 종가 · 지지 재확인 전 진입 확정 아님"},
            {"단계": "손절/가설 무효 참고", "SOXX USD": _price(plan["stop"]),
             "조건": "같은 1시간봉 종가가 기준 하단 아래면 지지 가설 폐기"},
            {"단계": "1R 참고", "SOXX USD": _price(plan["one_r"]),
             "조건": "같은 진입가+손절거리" + ("" if plan["one_r_before_target"] else " · 채널 상단이 먼저, 1R 확보 안 됨")},
            {"단계": "익절 검토 참고", "SOXX USD": _price(plan["target"]),
             "조건": "같은 봉의 채널 상단 · 도달/수익 보장 아님"},
        ])
        st.caption(f"기준가 대비 손절거리 {plan['risk_pct']:.2f}% · 상단까지 R/R {plan['rr']:.2f} · "
                   + ("최근 완료봉 하단 접촉 후 위 마감" if plan["support_reaction"] else "최근 완료봉 하단 지지 반응 미확인"))
        st.caption("위 가격은 SOXX 관찰 가정이며 SOXL 주문가가 아닙니다. 실제 SOXL 진입가·허용손실·수량은 별도입니다. "
                   "3배 단순 환산 없음 · 가격은 조회 시점 기준이며 갭/슬리피지로 손실이 커질 수 있습니다.")
    else:
        st.info("진입·익절·손절 계획 보류 · 자료 또는 유효한 채널 내부 가격을 확인하세요.")
    if not model["frame"].empty:
        st.plotly_chart(short_chart(model), width="stretch", key="soxl_short_chart_v1")
    with st.expander("SOX · SMH · QQQ 참고 흐름", expanded=False):
        st.dataframe([{"종목": row["ticker"], "역할": row["role"], "완료봉 종가": _price(row["close"]),
                       "직전 완료봉 대비": "미연결" if row["change_pct"] is None else f"{row['change_pct']:+.2f}%",
                       "봉 종료": _time(row["end"]), "자료 상태": row["status"]} for row in model["rows"]],
                     width="stretch", hide_index=True)
        st.caption("참고 흐름은 단기 타점이나 기존 중기 회복점수에 합산하지 않습니다. 지수는 포인트, ETF는 USD.")


def _render_status(st, title, status, gate_text):
    met = status.get("met")
    flag = "미판정(규칙 미정)" if met is None and "미정" in str(status.get("next", "")) else (
        "자료 확인 필요" if met is None else ("조건 충족" if met else "조건 미충족"))
    st.markdown(f"**{title}** · {flag}")
    st.caption("마지막 확인: " + status["summary"])
    st.caption("다음 확인: " + status["next"] + " · 현재 보류 이유: " + gate_text)


def render_drop_forward(st, daily, gate_text):
    """Fixed four rules + new-signal mock ledger. Read-only; the app gate stays the operating decision."""
    from stock_lab_core import drop_rebound_forward as fw
    from stock_lab_core import soxl_strategy_select as ss
    for line in ss.DROP_RULE_LINES:
        st.caption(line)
    try:
        ledger = fw.forward_ledger(daily)
    except Exception as exc:
        logging.warning("drop rebound ledger unavailable: %s", type(exc).__name__)
        st.warning("모의 기록 계산 확인 필요: " + type(exc).__name__ + " · 기존 판정은 유지됩니다.")
        return
    if ledger["status"] != "ok":
        st.info("모의 기록 자료 부족 · " + ledger["note"])
        return
    lock = ("재진입 제한 중 · 직전 모의 진입 " + ledger["last_entry"].strftime("%Y-%m-%d")
            + f" 포함 10세션, 남은 {ledger['lockout_left']}세션(마지막 제한 세션 종가 신호는 다음 시가 진입 가능)"
            if ledger["lockout_active"] else "재진입 제한 없음")
    st.markdown("**신규 신호 모의 기록** · " + fw.defense_comparison(ledger)["text"])
    st.caption(f"마지막 완료 일봉 {ledger['last_bar'].strftime('%Y-%m-%d')} · {lock} · 기준 확정 {fw.CRITERIA_FIXED} 이후 신호만 신규")
    rows = fw.display_rows(ledger, current_gate=gate_text)
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    if not ledger["dividends_known"]:
        st.caption("이 화면의 일봉에는 배당 열이 없어 모의 손익에 분배금 미반영 · 연구 기록은 배당 포함 원자료로 별도 계산")
    st.caption(fw.HISTORY_108)


def render_soxl_short_observation(st, ticker, decision, daily=None):
    if str(ticker).upper() != "SOXL":
        return
    from stock_lab_core import soxl_strategy_select as ss
    with st.expander("SOXL 단기 관찰 · 세 전략 · 가격·손실예산·과거 검증", expanded=False):
        workflow = precision_display_context(decision).get("execution_workflow") or {}
        gate_text = str(workflow.get("게이트상태", "미확인")) + " · " + str(workflow.get("게이트근거", "기존 중기 판정·시장방어 유지"))
        st.markdown("**관찰 전용 · 매수 승인 아님**")
        st.caption("기존 실행 제한: " + gate_text)
        choice = st.radio("관찰 전략", ss.STRATEGIES, key="soxl_strategy_choice_v2")
        with st.expander("세 전략의 기준 종목·수치·검증 단계 · 상품군 공통 기록 항목", expanded=False):
            st.dataframe(ss.strategy_rows(), hide_index=True, width="stretch")
            st.dataframe(list(ss.PRODUCT_SCOPE), hide_index=True, width="stretch")
            st.caption("공통 기록 항목: " + " · ".join(ss.RECORD_FIELDS) + ". 상품별 진입·청산 수치는 각각 검증한 뒤 정합니다.")
        if choice == ss.DROP:
            status = ss.drop_rebound_status(daily, gate_text=gate_text)
            _render_status(st, ss.DROP, status, gate_text)
            render_drop_forward(st, daily, gate_text)
            st.caption("2차 분봉 검증: 중첩 16건 중 가격 불일치 12·결측 4 → 체결 순서 확정 0건. 이 검증의 승률은 미산출입니다. "
                       "일봉 연구 결과는 현재 가격의 승률이 아닙니다.")
            with st.expander("가정 진입·손절·익절 (연구 규칙 · 주문가 아님)", expanded=False):
                if status["prices"]:
                    st.table(status["prices"])
                else:
                    st.caption("조건 미충족 · 가정 가격 미산출")
                st.caption("연구 규칙: 진입 " + ss.DROP_RULE["entry"] + " · 손절 −10% · +10%/+20% 비교 · 최대 10거래일. "
                           "운영 판정·시장방어·월적립·L3에 적용하지 않습니다.")
            return
        if choice == ss.VOLUME:
            status = ss.volume_breakout_status(daily, gate_text=gate_text)
            _render_status(st, ss.VOLUME, status, gate_text)
            st.caption("진입·청산 규칙과 성과 검증 전이라 가정 가격을 만들지 않습니다.")
            return
        st.markdown(f"**{ss.SUPPORT}**")
        st.caption("지지 확인은 SOXX 60분 완료봉, 손익 계산은 SOXL 가격. 5분봉은 조기 확인용. "
                   "가정 진입가·손절가·익절가는 아래 계획 상세 안에 있습니다.")
        st.caption("Yahoo 미국 정규장 완료 60분봉 · 수정 OHLC · 프리/애프터/데이마켓 제외. "
                   "개장 시각부터 1시간 단위이며 마지막 30분 및 단축장 잔여 봉 제외. 조회 지연 가능.")
        key = f"soxl_short_hours_v{VERSION}_paired"
        if st.button("SOXX·SOXL 단기 자료 조회", key="soxl_short_load_v1"):
            with st.spinner("SOXX와 참고 흐름 1시간봉 조회 중..."):
                st.session_state[key] = load_short_hours()
                st.session_state[key]["five_minute"] = load_short_five()
        payload = st.session_state.get(key)
        if not payload:
            st.info("단기 자료 미조회 · 기존 판정과 분리된 가격 계획입니다.")
            render_research(st, _time)
            return
        st.caption("수집 시각: " + _time(payload["captured_at"]) + " · 조회 캐시 최대 5분")
        if payload.get("issue"):
            st.warning(payload["issue"])
        try:
            now = datetime.now(timezone.utc)
            schedule = _exchange_schedule("US", (pd.Timestamp(now) - pd.Timedelta(days=65)).date().isoformat(),
                                          (pd.Timestamp(now) + pd.Timedelta(days=1)).date().isoformat())
            model = build_short_observation(payload["frames"], schedule, now)
            st.markdown("**지지 조건: " + str(model.get("status")) + "**")
            st.caption("SOXX 60분 기준봉 종료 " + _time(model.get("as_of")) + " · 기대 완료봉 " + _time(model.get("expected_end"))
                       + " · 자료 수집 " + _time(payload["captured_at"]) + " · 현재 보류 이유: " + gate_text)
            with st.expander("가정 진입·손절·익절 · 5분 확인 · 수량 시나리오 · 과거 검증", expanded=False):
                render_trade_desk(st, payload, model, schedule, now, decision, _time)
            with st.expander("SOXX 1시간 채널 · 5분 이탈 상세", expanded=False):
                render_observation_result(st, model)
                render_five_observation(st, payload.get("five_minute") or {}, model, schedule, now, _time)
        except Exception as exc:
            logging.warning("SOXL short observation unavailable: %s", type(exc).__name__)
            st.warning("단기 관찰 자료 확인 필요: " + type(exc).__name__ + " · 기존 판정은 유지됩니다.")
