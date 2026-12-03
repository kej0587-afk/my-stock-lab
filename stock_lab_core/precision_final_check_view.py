"""Final-check presentation aligned with the existing execution restriction."""

from stock_lab_core.execution_readiness import build_execution_readiness
from stock_lab_core.formatters import escape_html_value
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def leverage_return_basis(decision):
    """Report the two comparisons and the already-selected inputs to each check."""
    from math import isfinite

    def percent(key):
        value = decision.get(key)
        return f"{value:+.2%}" if isinstance(value, (int, float)) and isfinite(value) else "미확인"

    basis = decision.get("input_basis") or {}
    return {
        "정규장 전일등락": percent("regular_day_ret"),
        "최신가 / 직전 종가": percent("live_ref_ret"),
        "일간 판정 선택값": f"{percent('day_ret')} ({decision.get('day_ret_label') or '기준 미확인'})",
        "레버리지 급락 위험 기준": percent("leveraged_drop_ret"),
        "정규장 비교": basis.get("등락비교기준") or "미확인",
        "최신가 비교": basis.get("최신가비교기준") or "미확인",
    }


def final_check_display(summary, workflow):
    """Keep the computed summary intact; show account restrictions before timing."""
    ready = build_execution_readiness(workflow, summary)
    restricted = not ready["execution_allowed"]
    blocks = summary.get("block_count", 0)
    blocked = restricted and blocks >= 2
    label = "매수 금지" if blocked else ready["label"]
    reason = ready["reason"]
    if blocked:
        reason = f"독립 차단 {blocks}건"
        if (workflow or {}).get("게이트근거"):
            reason += " · " + workflow["게이트근거"]
    return {"최종 실행": label, "실행 근거": reason, "개별 점검": summary.get("final_label", "미확인")}


def row_status_note(summary, rows):
    """Explain when table rows outnumber independent-evidence counts (duplicates share one ID)."""
    if not rows:
        return ""
    parts = []
    for status, key in (("통과", "pass_count"), ("주의", "caution_count"), ("차단", "block_count")):
        shown = sum(1 for row in rows if row.get("상태") == status)
        counted = int(summary.get(key, 0) or 0)
        if shown != counted:
            parts.append(f"{status} 표 {shown}행 · 독립 근거 {counted}개")
    if not parts:
        return ""
    return ("표 행 수와 위 개수 차이: " + " / ".join(parts)
            + " (위 개수는 독립 근거 기준입니다. 같은 근거를 다시 보여 주는 행은 한 번만 세고, "
              "'시스템 타점' 요약 행처럼 한 행에 근거가 여러 개면 각각 셉니다. 표의 '집계' 열 참고)")


def render_final_check_heading(st, name, summary, workflow, rows=None):
    display = final_check_display(summary, workflow)
    label, reason = display["최종 실행"], display["실행 근거"]
    restricted = not build_execution_readiness(workflow, summary)["execution_allowed"]
    blocks = summary["block_count"]
    blocked = restricted and blocks >= 2
    if restricted:
        st.markdown("**현재 실행: " + escape_html_value(label) + "** · " + escape_html_value(reason))
    k1, k2, k3, k4 = st.columns(4)
    if blocked or not restricted:
        k1.metric("최종 실행", label)
    else:
        k1.metric("개별 점검 판정", summary["final_label"])
    k2.metric("통과", f"{summary['pass_count']}개")
    k3.metric("주의", f"{summary['caution_count']}개")
    k4.metric("차단", f"{summary['block_count']}개")
    st.caption(f"독립 근거 기준 · 중복 제외 {summary.get('duplicate_count', 0)}건 · 미확인 {summary.get('unknown_count', 0)}건 · 핵심자료 미확인 {len(summary.get('core_missing_ids', []))}종류")
    note = row_status_note(summary, rows)
    if note:
        st.caption(note)

    st.markdown(
        f"<div class='info-panel' style='border-left: 5px solid {summary['final_color']};'>"
        f"<b>{escape_html_value(name)} {'개별 점검 해석 (실행 제한 우선)' if restricted else '최종 액션'}</b><br>"
        f"<span class='highlight' style='font-size:1.08em;'>{summary['final_label']}</span><br>"
        f"{escape_html_value(reason if restricted else summary['action'])}<br>"
        f"<span style='color:#cbd5e1;'>투자 권유가 아니라, 현재 앱 지표를 한 번에 묶은 의사결정 보조 체크입니다.</span>"
        f"</div>",
        unsafe_allow_html=True,
    )
    return display

