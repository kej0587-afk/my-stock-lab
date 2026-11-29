"""Pure table preparation for theme flow; input ranking and numeric data stay intact."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from stock_lab_core.formatters import finite_num, format_currency


def prepare_theme_group_display(group_df, state_badges, *, format_pct):
    """Return the existing summary/CSV columns without changing the source frame."""
    show_group = group_df.copy()
    if "상태" in show_group.columns:
        show_group["상태"] = show_group["상태"].map(lambda s: state_badges.get(str(s), str(s)))
    # ── CSV 내보내기까지 올바르게 나오도록 모든 숫자를 문자열로 포맷 ──
    for _col in ["2주수익률", "1개월수익률", "3개월수익률", "이전3개월수익률", "상대3개월수익률",
                 "6개월수익률", "2주상승비율", "1개월상승비율", "상승종목비율"]:
        if _col in show_group.columns:
            show_group[_col] = show_group[_col].apply(format_pct)
    for _col in ["가속도", "단기가속도", "거래량증가", "상위종목쏠림"]:
        if _col in show_group.columns:
            show_group[_col] = show_group[_col].apply(
                lambda v: f"{v:.2f}" if finite_num(v) else "-"
            )
    if "가격수준" in show_group.columns:
        show_group["가격수준"] = show_group["가격수준"].apply(
            lambda v: f"{v*100:.1f}%" if finite_num(v) else "-"
        )
    if "돈흐름점수" in show_group.columns:
        show_group["돈흐름점수"] = show_group["돈흐름점수"].apply(
            lambda v: f"{v:.1f}" if finite_num(v) else "-"
        )
    # 데이터 없는 컬럼 제거
    for _col in ["이전3개월수익률", "상대3개월수익률", "추격위험"]:
        if _col in show_group.columns:
            _vals = show_group[_col].replace("-", pd.NA).dropna()
            if _vals.empty or (_vals.astype(str).str.strip() == "").all():
                show_group.drop(columns=[_col], inplace=True)
    _sg_show_cols = [c for c in [
        "하위테마", "종목수", "대표주",
        "2주수익률", "1개월수익률", "3개월수익률", "이전3개월수익률", "상대3개월수익률", "6개월수익률",
        "가속도", "단기가속도", "2주상승비율", "상승종목비율", "거래량증가", "상위종목쏠림",
        "가격수준", "돈흐름점수", "상태", "구성종목",
    ] if c in show_group.columns]
    return show_group[_sg_show_cols]


def prepare_theme_stock_display(stock_view, state_badges, *, format_pct):
    """Format the already classified/ordered stock table without altering it."""
    show_stock = stock_view.copy()
    # 투자유형은 이미 stock_view에 있음 — 포맷 유지
    if "상태" in show_stock.columns:
        show_stock["상태"] = show_stock["상태"].map(lambda s: state_badges.get(str(s), str(s)))
    # 현재가 포맷 (국내: 정수, 해외: 소수 2자리)
    show_stock["현재가"] = show_stock.apply(
        lambda r: format_currency(r["현재가"], r["Ticker"]) if finite_num(r["현재가"]) else "-",
        axis=1,
    )
    # ── CSV 내보내기까지 올바르게 나오도록 모든 숫자를 문자열로 포맷 ──
    for _col in ["1개월수익률", "3개월수익률", "상대3개월수익률", "6개월수익률"]:
        if _col in show_stock.columns:
            show_stock[_col] = show_stock[_col].apply(format_pct)
    for _col in ["가속도", "거래량증가"]:
        if _col in show_stock.columns:
            show_stock[_col] = show_stock[_col].apply(
                lambda v: f"{v:.2f}" if finite_num(v) else "-"
            )
    if "가격수준" in show_stock.columns:
        show_stock["가격수준"] = show_stock["가격수준"].apply(
            lambda v: f"{v*100:.1f}%" if finite_num(v) else "-"
        )
    if "돈흐름점수" in show_stock.columns:
        show_stock["돈흐름점수"] = show_stock["돈흐름점수"].apply(
            lambda v: f"{v:.1f}" if finite_num(v) else "-"
        )
    # 데이터 없는 컬럼 제거
    for _col in ["상대3개월수익률", "추격위험"]:
        if _col in show_stock.columns:
            _vals = show_stock[_col].replace("-", pd.NA).dropna()
            if _vals.empty or (_vals.astype(str).str.strip() == "").all():
                show_stock.drop(columns=[_col], inplace=True)
    _it_show_cols = [c for c in [
        "투자유형", "하위테마", "종목명", "Ticker", "현재가", "상태",
        "가격수준", "돈흐름점수",
        "1개월수익률", "3개월수익률", "상대3개월수익률", "6개월수익률",
        "가속도", "거래량증가",
    ] if c in show_stock.columns]
    return show_stock[_it_show_cols]


def classify_theme_stock_type(row) -> str:
    """투자유형 라벨 (원래 렌더러 안의 중첩 함수를 그대로 옮김; 기준값 불변)."""
    accel  = row.get("가속도", None)
    ret1m  = row.get("1개월수익률", None)
    ret3m  = row.get("3개월수익률", None)
    pl     = row.get("가격수준", None)
    flow   = row.get("돈흐름점수", None)
    if not finite_num(accel):
        return "데이터부족"
    near_high = finite_num(pl) and float(pl) > 0.85
    # safe_zone 상한을 near_high 기준(0.85)과 맞춤 — 기존 0.80 상한은 0.80~0.85 사각지대 발생
    safe_zone = finite_num(pl) and 0.30 <= float(pl) <= 0.85
    accel_ok  = float(accel) >= 0.05
    ret1m_ok  = finite_num(ret1m) and float(ret1m) > 0
    ret3m_ok  = finite_num(ret3m) and float(ret3m) > 0.05
    # 스윙후보: 돈흐름 최소 20점 이상 (기존 >0은 너무 낮은 점수도 포함됨)
    flow_swing = finite_num(flow) and float(flow) >= 20
    # 장기후보: 돈흐름 최소 10점 이상 + 가속도 급락 제외
    flow_long  = finite_num(flow) and float(flow) >= 10
    accel_ok_long = float(accel) > -0.5
    if near_high:
        return "⚠️ 고점추격"
    if accel_ok and ret1m_ok and flow_swing:
        return "🚀 스윙후보"
    if ret3m_ok and safe_zone and flow_long and accel_ok_long:
        return "🌱 장기후보"
    return "⚪ 관망"


def build_theme_score_bar(group_df):
    """하위테마 돈흐름점수 막대 (입력 프레임은 바꾸지 않음)."""
    chart_df = group_df.sort_values("돈흐름점수", ascending=True).tail(15)
    colors = np.where(chart_df["돈흐름점수"] >= 0, "#22c55e", "#ef4444")
    fig_score = go.Figure(go.Bar(
        x=chart_df["돈흐름점수"],
        y=chart_df["하위테마"],
        orientation="h",
        marker_color=colors,
        customdata=chart_df[["대표주", "2주수익률", "1개월수익률", "3개월수익률", "가속도", "단기가속도", "상태"]],
        hovertemplate=(
            "<b>%{y}</b><br>"
            "대표주: %{customdata[0]}<br>"
            "2주: %{customdata[1]:.1%}<br>"
            "1개월: %{customdata[2]:.1%}<br>"
            "3개월: %{customdata[3]:.1%}<br>"
            "가속도: %{customdata[4]:.1%}<br>"
            "단기가속도: %{customdata[5]:.1%}<br>"
            "상태: %{customdata[6]}<extra></extra>"
        ),
    ))
    fig_score.add_vline(x=0, line_color="#94a3b8")
    fig_score.update_layout(
        template="plotly_dark",
        height=max(420, min(650, 120 + len(chart_df) * 34)),
        title="하위테마 돈흐름점수",
        xaxis_title="점수",
        yaxis=dict(autorange="reversed"),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_score


def build_theme_rotation_scatter(group_df):
    """하위테마 6개월·3개월 로테이션 산점도."""
    fig_quad = go.Figure(go.Scatter(
        x=group_df["6개월수익률"] * 100,
        y=group_df["3개월수익률"] * 100,
        mode="markers+text",
        text=group_df["하위테마"],
        textposition="top center",
        marker=dict(
            size=np.clip(group_df["가격수준"].fillna(0.5) * 28, 12, 34),
            color=group_df["가속도"] * 100,
            colorscale="RdYlGn",
            cmid=0,
            showscale=True,
            colorbar=dict(title="가속도"),
        ),
        customdata=group_df[["대표주", "돈흐름점수", "상태"]],
        hovertemplate=(
            "<b>%{text}</b><br>"
            "대표주: %{customdata[0]}<br>"
            "6개월: %{x:.1f}%<br>"
            "3개월: %{y:.1f}%<br>"
            "점수: %{customdata[1]:.1f}<br>"
            "상태: %{customdata[2]}<extra></extra>"
        ),
    ))
    fig_quad.add_vline(x=0, line_dash="dash", line_color="#94a3b8")
    fig_quad.add_hline(y=0, line_dash="dash", line_color="#94a3b8")
    fig_quad.update_layout(
        template="plotly_dark",
        height=470,
        title="하위테마 로테이션",
        xaxis_title="6개월 수익률 %",
        yaxis_title="3개월 수익률 %",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_quad


def build_theme_stock_bar(stock_view):
    """종목별 돈흐름점수 TOP 20 막대. 점수 있는 종목이 없으면 None."""
    chart_stock_df = stock_view.dropna(subset=["돈흐름점수"]).head(20).sort_values("돈흐름점수", ascending=True)
    if chart_stock_df.empty:
        return None
    stock_colors = np.where(chart_stock_df["돈흐름점수"] >= 0, "#38bdf8", "#f97316")
    fig_stock = go.Figure(go.Bar(
        x=chart_stock_df["돈흐름점수"],
        y=chart_stock_df["종목명"] + " (" + chart_stock_df["Ticker"] + ")",
        orientation="h",
        marker_color=stock_colors,
        customdata=chart_stock_df[["하위테마", "3개월수익률", "6개월수익률", "가속도", "상태"]],
        hovertemplate=(
            "%{y}<br>"
            "하위테마: %{customdata[0]}<br>"
            "3개월: %{customdata[1]:.1%}<br>"
            "6개월: %{customdata[2]:.1%}<br>"
            "가속도: %{customdata[3]:.1%}<br>"
            "상태: %{customdata[4]}<extra></extra>"
        ),
    ))
    fig_stock.add_vline(x=0, line_color="#94a3b8")
    fig_stock.update_layout(
        template="plotly_dark",
        height=max(430, min(720, 130 + len(chart_stock_df) * 30)),
        title="종목별 돈흐름점수 TOP",
        xaxis_title="점수",
        yaxis=dict(autorange="reversed"),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_stock
