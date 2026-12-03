"""KIS-only display OHLCV. No decision inputs or cross-provider bar merging."""
import json

import pandas as pd

from stock_lab_core.kis_chart_probe import probe
from stock_lab_core.result_cache import cache_result


@cache_result(ttl=20, failure_ttl=10, is_success=lambda r: bool(r.get("rows")), trace_name="kis_chart_tail")
def load_live(ticker, exchange, label):
    return probe(ticker, exchange, 0 if label == "일봉" else 5)


@cache_result(ttl=900, failure_ttl=15, is_success=lambda r: bool(r.get("rows")), trace_name="kis_chart_history")
def load_closed(ticker, exchange, label):
    return probe(ticker, exchange, 0 if label == "일봉" else 5)


def to_frame(result, label):
    frame = pd.DataFrame(result.get("rows") or [])
    if frame.empty:
        return frame
    if label == "일봉":
        index = pd.DatetimeIndex(pd.to_datetime(frame["기준일(ET)"])).tz_localize("America/New_York")
    else:
        index = pd.DatetimeIndex(pd.to_datetime(frame["봉 시각(ET)"], utc=True)).tz_convert("America/New_York")
    frame = frame[["Open", "High", "Low", "Close", "Volume"]].copy()
    frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce")
    frame.index = index
    frame.attrs["retrieved_at"] = result.get("requested_at")
    return frame


def select_result(current, previous, label):
    """Whole response wins, avoiding old adjusted prices across split corrections."""
    fresh, old = to_frame(current, label), to_frame(previous or {}, label)
    if fresh.empty:
        return previous or current, f"조회 미수신({current.get('status', 'unknown')}) · 마지막 수신 자료 유지" if not old.empty else ""
    if not old.empty and fresh.index[-1] < old.index[-1]:
        return previous, "공급처 기준일 후퇴 · 마지막 수신 자료 유지"
    return current, ""


def render(st, ticker, prefix, now, periods, *, observation_lines=None, plan_stop=None):
    from stock_lab_core import intraday_chart as ic
    from stock_lab_core.intraday_chart_view import build_figure, chart_session, _shortage_text, volume_readout
    label = st.segmented_control("한국투자 봉 간격", ["5분", "일봉"], default="5분", key=prefix+"_kis_interval") or "5분"
    exchange = st.selectbox("한국투자 차트 거래소", ["NAS", "NYS", "AMS"],
                            index=2 if ticker.upper() in {"SOXL", "SOXS"} else 0, key=prefix+"_kis_chart_exchange")
    live = st.toggle("한국투자 차트 자동 갱신", value=True, key=prefix+"_kis_chart_live")
    # dailyprice's current row changes after 16:00 too. MODP controls adjustments,
    # not the trading session; never present this row as the regular close.
    session = chart_session("US", now, include_extended=True)
    active = session.get("phase") == "intraday"
    saved_key = f"{prefix}_kis_chart_{exchange}_{label}"
    previous = st.session_state.get(saved_key)
    # Timer reruns do not query at all when the user disables live updates.
    if previous and not live:
        current = previous
    else:
        current = (load_live if active and live else load_closed)(ticker, exchange, label)
    selected, note = select_result(current, previous, label)
    frame = to_frame(selected, label)
    if frame.empty:
        st.warning(f"한국투자 {label} 미수신 · {current.get('status', 'unknown')} · 거래소·인증 설정을 확인하세요.")
        return
    st.session_state[saved_key] = selected
    st.caption("한국투자 가격·거래량으로만 표시 · 하단 판정·시나리오는 기존 일봉 기준 유지")
    st.caption("한국투자 일봉은 시간외에도 값이 바뀔 수 있는 공급처 일봉입니다. 정규장 확정 종가와 구분하며, 거래량 집계 범위·체결 지연은 미확인입니다.")
    if note:
        st.warning(note)
    lines, status = ic.moving_averages(frame, periods)
    state = ic.last_bar_state(frame, label, now, session)
    if label == "5분" and state["lag_minutes"] is not None:
        # Sparse after-hours trades may leave the previous interval as the last
        # received bar. A live market does not make that old interval ongoing.
        state["provisional"] = state["provisional"] and 0 <= state["lag_minutes"] < 5
    figure = build_figure(frame, label, "US", lines, {}, provisional=state["provisional"])
    from stock_lab_core.precision_overview import draw_observation_lines
    draw_observation_lines(figure, observation_lines or {}, plan_stop)
    st.caption(volume_readout(frame, label, "한국투자"))
    st.plotly_chart(figure, width="stretch", key=f"{prefix}_kis_chart_figure_{exchange}_{label}", config={"displaylogo":False, "scrollZoom":True})
    row = frame.iloc[-1]
    at = frame.index[-1].strftime("%Y-%m-%d" if label == "일봉" else "%Y-%m-%d %H:%M ET")
    phase = "진행 중·미확정" if state["provisional"] else "공급처 마지막 수신 봉"
    if label == "일봉":
        phase += " · 정규장 종가 미확인"
    queried = pd.Timestamp(selected["requested_at"]).tz_convert("Asia/Seoul").strftime("%m/%d %H:%M:%S KST")
    volume_text = f"거래량 {row.Volume:,.0f}" if pd.notna(row.Volume) else "거래량 미수신"
    st.caption(f"한국투자 {label} · {'기준일' if label == '일봉' else '봉 시작'} {at} · 가격 {row.Close:,.4f} · {volume_text} · {phase} · 조회 {queried}")
    st.caption(f"화면 확인 {pd.Timestamp(now).tz_convert('Asia/Seoul'):%m/%d %H:%M:%S} KST · " +
               ("30초 자동 재조회" if active and live else "자동 갱신 꺼짐" if not live else "지원 거래시간 밖"))
    if state["lag_minutes"] is not None and state["lag_minutes"] > 10:
        st.warning("최근 구간 봉 미수신/지연 · 마지막 확인 자료입니다. 봉 시각은 실제 체결시각이 아닙니다.")
    for line in _shortage_text(status, label):
        st.caption(line)
    with st.expander("한국투자 원자료·기준 확인"):
        st.caption(f"요청 1회 · 연속조회 없음 · 수신 {len(frame)}봉 · 일봉 최대 100 / 분봉 최대 120 · Yahoo 자료 병합 없음")
        st.dataframe(pd.DataFrame(selected["rows"]), hide_index=True, width="stretch")
        st.download_button("한국투자 차트 원자료 JSON", json.dumps(selected, ensure_ascii=False, indent=2),
                           file_name=f"kis_chart_{ticker}_{'daily' if label == '일봉' else '5m'}.json",
                           mime="application/json", key=prefix+"_kis_chart_json")


from stock_lab_core.report_build import register_loaded_source
register_loaded_source(__name__, __file__)
