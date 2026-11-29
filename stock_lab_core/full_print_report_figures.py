"""Figures and summary tables for the 자산 현황 인쇄 리포트 (render_full_print_report).

Moved verbatim from app.render_full_print_report (2026-11-29): same columns,
colours, thresholds, sorting and text. Pure: no Streamlit, quotes or account
writes; the app still decides what to render and where.
"""

import pandas as pd
import plotly.graph_objects as go

from stock_lab_core.formatters import format_report_money as _fmt_money, format_report_pct as _fmt_pct, normalize_bucket
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)

BENCHMARK_COLORS = {
    "내 기간수익률": "#ef4444",
    "내 목표비중 벤치": "#facc15",
    "S&P500": "#22d3ee",
    "나스닥100": "#f59e0b",
    "코스피": "#a78bfa",
    "KODEX200": "#a78bfa",
}


def holdings_chart_frame(report_df):
    """Positive-value holdings with numeric chart columns; returns (frame, target-weight column)."""
    chart_df = report_df.copy()
    for col in ["원화환산", "수익률_pct", "현재비중", "비중차이", "평가손익_원화"]:
        if col in chart_df.columns:
            chart_df[col] = pd.to_numeric(chart_df[col], errors="coerce").fillna(0.0)
    chart_df = chart_df[chart_df["원화환산"] > 0].copy()

    if "자산명" not in chart_df.columns:
        chart_df["자산명"] = chart_df.get("티커", "")
    tcol = "리밸런싱목표비중" if "리밸런싱목표비중" in chart_df.columns else "목표비중"
    if tcol not in chart_df.columns:
        chart_df[tcol] = 0.0
    return chart_df, tcol


def holdings_treemap_figure(chart_df, tcol):
    # 트리맵 (수익률 히트맵)
    fig_tree = go.Figure(go.Treemap(
        labels=chart_df["자산명"],
        parents=[""] * len(chart_df),
        values=chart_df["원화환산"],
        marker=dict(
            colors=chart_df["수익률_pct"],
            colorscale=[[0, "#dc2626"], [0.5, "#64748b"], [1, "#16a34a"]],
            cmid=0,
            showscale=True,
            colorbar=dict(title="수익률%", thickness=12),
        ),
        customdata=chart_df[["티커", "현재비중", tcol, "평가손익_원화", "수익률_pct"]],
        hovertemplate=(
            "<b>%{label}</b> (%{customdata[0]})<br>"
            "평가금액: ₩%{value:,.0f}<br>"
            "현재/목표: %{customdata[1]:.2f}% / %{customdata[2]:.2f}%<br>"
            "평가손익: ₩%{customdata[3]:,.0f}<br>"
            "수익률: %{customdata[4]:.2f}%<extra></extra>"
        ),
    ))
    fig_tree.update_layout(
        template="plotly_dark",
        height=360,
        margin=dict(t=36, l=8, r=8, b=8),
        title="포트폴리오 히트맵 (수익률)",
    )
    return fig_tree


def weight_bar_figure(chart_df, tcol):
    """현재비중 vs 목표비중 가로 막대; None when no asset has a target weight."""
    bar_df = chart_df[chart_df[tcol] > 0].copy() if tcol in chart_df.columns else pd.DataFrame()
    if bar_df.empty:
        return None
    bar_df = bar_df.sort_values("현재비중", ascending=True).tail(15)
    fig_bar = go.Figure()
    fig_bar.add_trace(go.Bar(
        y=bar_df["자산명"], x=bar_df["현재비중"],
        name="현재비중", orientation="h",
        marker_color="#22d3ee",
    ))
    fig_bar.add_trace(go.Bar(
        y=bar_df["자산명"], x=bar_df[tcol],
        name="목표비중", orientation="h",
        marker_color="#f59e0b", opacity=0.55,
    ))
    fig_bar.update_layout(
        barmode="overlay",
        template="plotly_dark",
        height=360,
        title="현재비중 vs 목표비중",
        xaxis_title="비중(%)",
        legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center"),
        margin=dict(t=36, l=8, r=8, b=60),
    )
    return fig_bar


def bucket_summary_table(chart_df):
    """버킷별 비중 요약 (reserve/cash 제외); None when nothing remains."""
    inv_df = chart_df[
        ~chart_df["bucket"].apply(lambda b: normalize_bucket(str(b)) in {"reserve", "cash"})
    ].copy()
    if inv_df.empty:
        return None
    bucket_grp = (
        inv_df.groupby("bucket")
        .agg(평가금액=("원화환산", "sum"), 개수=("자산명", "count"), 평균수익률=("수익률_pct", "mean"))
        .reset_index()
    )
    total_val = max(float(bucket_grp["평가금액"].sum()), 1.0)
    bucket_grp["비중"] = (bucket_grp["평가금액"] / total_val * 100).apply(_fmt_pct)
    bucket_grp["평가금액"] = bucket_grp["평가금액"].apply(_fmt_money)
    bucket_grp["평균수익률"] = bucket_grp["평균수익률"].apply(_fmt_pct)
    return bucket_grp.rename(columns={"bucket": "버킷"})


def monthly_chart_frame(monthly_perf_df):
    _c = monthly_perf_df.copy()
    for col in ["evaluated_value", "total_invested", "cum_profit", "cum_return_pct", "dividend"]:
        if col in _c.columns:
            _c[col] = pd.to_numeric(_c[col], errors="coerce").fillna(0.0)
    if "dividend" not in _c.columns:
        _c["dividend"] = 0.0
    return _c


def monthly_asset_figure(_c):
    fig_asset = go.Figure()
    fig_asset.add_trace(go.Scatter(
        x=_c["month_label"], y=_c["evaluated_value"],
        mode="lines+markers", name="평가자산",
        line=dict(color="#ef4444", width=3),
        hovertemplate="%{x}<br>평가자산: ₩%{y:,.0f}<extra></extra>",
    ))
    fig_asset.add_trace(go.Scatter(
        x=_c["month_label"], y=_c["total_invested"],
        mode="lines+markers", name="투입원금",
        line=dict(color="#cbd5e1", width=2),
        hovertemplate="%{x}<br>투입원금: ₩%{y:,.0f}<extra></extra>",
    ))
    fig_asset.update_layout(
        template="plotly_dark", height=320,
        title=dict(text="월별 투자 기록", y=0.97, x=0.5, xanchor="center"),
        yaxis_title="원",
        legend=dict(orientation="h", yanchor="top", y=-0.18, x=0.5, xanchor="center"),
        margin=dict(t=40, l=8, r=8, b=70),
    )
    return fig_asset


def monthly_return_figure(_c):
    fig_ret = go.Figure()
    fig_ret.add_trace(go.Scatter(
        x=_c["month_label"], y=_c["cum_return_pct"],
        mode="lines+markers", name="누적수익률",
        line=dict(color="#22d3ee", width=3),
        hovertemplate="%{x}<br>누적수익률: %{y:.2f}%<extra></extra>",
    ))
    fig_ret.add_hline(y=0, line_color="#94a3b8", line_dash="dash")
    fig_ret.update_layout(
        template="plotly_dark", height=320,
        title=dict(text="누적 수익률 추이", y=0.97, x=0.5, xanchor="center"),
        yaxis_title="수익률(%)",
        legend=dict(orientation="h", yanchor="top", y=-0.18, x=0.5, xanchor="center"),
        margin=dict(t=40, l=8, r=8, b=70),
    )
    return fig_ret


def benchmark_figure(bench_df):
    fig_bench = go.Figure()
    for label in bench_df["구분"].drop_duplicates():
        part = bench_df[bench_df["구분"] == label]
        if part.empty:
            continue
        fig_bench.add_trace(go.Scatter(
            x=part["month_label"], y=part["수익률_pct"],
            mode="lines+markers", name=label,
            line=dict(
                color=BENCHMARK_COLORS.get(label, "#cbd5e1"),
                width=3 if label == "내 기간수익률" else 2,
                dash="solid" if label == "내 기간수익률" else "dot",
            ),
            hovertemplate=f"%{{x}}<br>{label}: %{{y:.2f}}%<extra></extra>",
        ))
    fig_bench.add_hline(y=0, line_color="#94a3b8", line_dash="dash")
    fig_bench.update_layout(
        template="plotly_dark", height=320,
        title=dict(text="첫 기록월 대비 수익률 변화 vs 벤치마크", y=0.97, x=0.5, xanchor="center"),
        yaxis_title="수익률(%)",
        legend=dict(orientation="h", yanchor="top", y=-0.18, x=0.5, xanchor="center"),
        margin=dict(t=40, l=8, r=8, b=70),
    )
    return fig_bench
