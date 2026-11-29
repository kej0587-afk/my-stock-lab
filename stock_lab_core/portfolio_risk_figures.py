"""Figures and display tables for the 보유자산 분석 risk charts (_render_portfolio_risk_charts).

Moved verbatim from app._render_portfolio_risk_charts (2026-11-29): same columns,
colours, thresholds, number formats and hover text. Pure: no Streamlit, no fetches,
no account writes; the app still decides what to render, where, and with which notice.
"""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from stock_lab_core.formatters import clean_float
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def risk_contribution_table(risk_contrib_df):
    """Risk contribution rows with % / x display strings; blank where the value is not finite."""
    contrib_show = risk_contrib_df.copy()
    for col in ["운용비중", "연환산변동성", "리스크기여도"]:
        contrib_show[col] = contrib_show[col].apply(lambda v: "" if not np.isfinite(clean_float(v, np.nan)) else f"{clean_float(v):.1f}%")
    contrib_show["비중대비리스크"] = contrib_show["비중대비리스크"].apply(lambda v: "" if not np.isfinite(clean_float(v, np.nan)) else f"{clean_float(v):.2f}x")
    return contrib_show


def risk_contribution_figure(risk_contrib_df):
    top_contrib = risk_contrib_df.head(12).copy()
    fig_contrib = go.Figure()
    fig_contrib.add_trace(go.Bar(
        x=top_contrib["리스크기여도"],
        y=top_contrib["자산명"].where(top_contrib["자산명"].astype(str).str.strip().ne(""), top_contrib["티커"]),
        orientation="h",
        name="리스크기여도",
        marker_color="#f97316",
    ))
    fig_contrib.add_trace(go.Bar(
        x=top_contrib["운용비중"],
        y=top_contrib["자산명"].where(top_contrib["자산명"].astype(str).str.strip().ne(""), top_contrib["티커"]),
        orientation="h",
        name="운용비중",
        marker_color="#38bdf8",
    ))
    fig_contrib.update_layout(
        template="plotly_dark",
        height=max(360, min(620, 120 + len(top_contrib) * 34)),
        barmode="group",
        xaxis_title="비중/기여도(%)",
        yaxis=dict(autorange="reversed"),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
    return fig_contrib


def cumulative_flow_figure(actual_perf_df, portfolio_curve, has_actual_curve, has_price_curve):
    """Monthly relative-return line plus fixed-weight price curve rebased at the first logged month."""
    fig_curve = go.Figure()

    curve_start_date = None
    if has_actual_curve:
        actual_curve_df = actual_perf_df.copy()
        actual_curve_df["month_end"] = pd.to_datetime(actual_curve_df["month_end"], errors="coerce")
        actual_curve_df = actual_curve_df.dropna(subset=["month_end"])
        curve_start_date = actual_curve_df["month_end"].iloc[0] if not actual_curve_df.empty else None
        fig_curve.add_trace(go.Scatter(
            x=actual_curve_df["month_end"],
            y=actual_curve_df["relative_return_pct"],
            mode="lines+markers",
            name="월별 원금대비 손익률 변화(%p)",
            line=dict(color="#22c55e", width=3),
            marker=dict(size=7),
            hovertemplate="%{x|%Y-%m}<br>첫 기록월 대비 손익률 변화: %{y:.2f}%p<extra></extra>",
        ))

    if has_price_curve:
        pc = portfolio_curve.copy()
        # 초록선 시작 월 이후 데이터만 사용하고, 그 시점 기준 0%로 재기준
        if curve_start_date is not None:
            pc = pc[pc.index >= curve_start_date]
        if not pc.empty:
            pc = (pc / pc.iloc[0] - 1) * 100
            fig_curve.add_trace(go.Scatter(
                x=pc.index,
                y=pc.values,
                mode="lines",
                name="현재 보유 종목 가격 흐름",
                line=dict(color="#38bdf8", width=2, dash="dot"),
                opacity=0.8,
                hovertemplate="%{x|%Y-%m-%d}<br>가격 흐름: %{y:.2f}%<extra></extra>",
            ))

    fig_curve.add_hline(y=0, line_dash="dash", line_color="#64748b", line_width=1)
    fig_curve.update_layout(
        template="plotly_dark",
        height=360,
        yaxis_title="가격 수익률(%) / 손익률 변화(%p)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_curve


def current_weight_figure(asset_df):
    fig_weight = go.Figure(go.Bar(
        x=asset_df["전체비중"],
        y=asset_df["자산명"].where(asset_df["자산명"].astype(str).str.strip().ne(""), asset_df["티커"]),
        orientation="h",
        marker_color="#22c55e",
    ))
    fig_weight.update_layout(
        template="plotly_dark",
        height=360,
        xaxis_title="전체비중(%)",
        yaxis=dict(autorange="reversed"),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_weight


def correlation_figure(corr_df):
    fig_corr = go.Figure(data=go.Heatmap(
        z=corr_df.values,
        x=corr_df.columns,
        y=corr_df.index,
        zmin=-1,
        zmax=1,
        zmid=0,
        colorscale=[
            [0.0, "#2563eb"],
            [0.35, "#93c5fd"],
            [0.5, "#f8fafc"],
            [0.65, "#fecaca"],
            [1.0, "#dc2626"],
        ],
        xgap=1,
        ygap=1,
        hovertemplate="%{y} vs %{x}<br>상관계수: %{z:.2f}<extra></extra>",
        colorbar=dict(
            title="상관",
            tickmode="array",
            tickvals=[-1, -0.3, 0, 0.3, 1],
            ticktext=["반대", "-0.3", "약함", "+0.3", "같이"],
        ),
    ))
    fig_corr.update_layout(
        template="plotly_dark",
        height=max(360, min(720, 80 + len(corr_df.columns) * 38)),
        xaxis=dict(
            title="빨강=같이 움직임 / 흰색=관계 약함 / 파랑=반대 움직임",
            tickangle=-35,
            automargin=True,
        ),
        yaxis=dict(autorange="reversed", automargin=True),
        margin=dict(l=120, r=40, t=30, b=110),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig_corr


def underwater_figure(underwater):
    fig_uw = go.Figure()
    fig_uw.add_trace(go.Scatter(
        x=underwater.index,
        y=underwater.values,
        mode="lines",
        fill="tozeroy",
        fillcolor="rgba(239,68,68,0.25)",
        line=dict(color="#ef4444", width=1.5),
        hovertemplate="%{x|%Y-%m-%d}<br>낙폭: %{y:.2f}%<extra></extra>",
        name="수중(Underwater)",
    ))
    fig_uw.add_hline(y=0, line_color="rgba(255,255,255,0.3)", line_dash="dot")
    fig_uw.update_layout(
        template="plotly_dark",
        height=220,
        yaxis_title="낙폭(%)",
        margin=dict(t=10, b=30),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        showlegend=False,
    )
    return fig_uw


def rolling_figure(rolling_df_local):
    fig_roll = go.Figure()
    if "rolling_vol" in rolling_df_local.columns:
        fig_roll.add_trace(go.Scatter(
            x=rolling_df_local.index,
            y=rolling_df_local["rolling_vol"],
            mode="lines",
            name="롤링 변동성(%)",
            line=dict(color="#f97316", width=2),
            yaxis="y1",
            hovertemplate="%{x|%Y-%m-%d}<br>변동성: %{y:.1f}%<extra></extra>",
        ))
    if "rolling_sharpe" in rolling_df_local.columns:
        fig_roll.add_trace(go.Scatter(
            x=rolling_df_local.index,
            y=rolling_df_local["rolling_sharpe"],
            mode="lines",
            name="롤링 Sharpe",
            line=dict(color="#38bdf8", width=2),
            yaxis="y2",
            hovertemplate="%{x|%Y-%m-%d}<br>Sharpe: %{y:.2f}<extra></extra>",
        ))
    fig_roll.add_hline(y=0, line_color="rgba(255,255,255,0.2)", line_dash="dot", row=1, col=1)
    fig_roll.update_layout(
        template="plotly_dark",
        height=280,
        yaxis=dict(title="변동성(%)", side="left", showgrid=False),
        yaxis2=dict(title="Sharpe", side="right", overlaying="y", showgrid=True, gridcolor="rgba(255,255,255,0.08)"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(t=10, b=30),
    )
    return fig_roll


def stress_table(stress):
    sc_rows = []
    for r in stress:
        pnl = r.get("포트 추정 손익(%)", 0.0)
        loss_krw = r.get("추정 손실액(원)", 0)
        sc_rows.append({
            "시나리오": r["시나리오"],
            "기간": r["기간"],
            "설명": r["설명"],
            "추정 손익(%)": f"{pnl:+.1f}%",
            "추정 손실액": f"{loss_krw:,.0f}원" if loss_krw > 0 else "이익",
        })
    return pd.DataFrame(sc_rows)


def stress_figure(stress):
    fig_stress = go.Figure()
    colors = ["#ef4444" if r.get("포트 추정 손익(%)", 0) < 0 else "#22c55e" for r in stress]
    fig_stress.add_trace(go.Bar(
        x=[r["시나리오"] for r in stress],
        y=[r.get("포트 추정 손익(%)", 0) for r in stress],
        marker_color=colors,
        text=[f"{r.get('포트 추정 손익(%)', 0):+.1f}%" for r in stress],
        textposition="outside",
        hovertemplate="%{x}<br>추정 손익: %{y:.1f}%<extra></extra>",
    ))
    fig_stress.update_layout(
        template="plotly_dark",
        height=280,
        yaxis_title="추정 손익(%)",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        showlegend=False,
        margin=dict(t=30, b=10),
    )
    return fig_stress


def stress_breakdown_table(breakdown):
    bd_df = pd.DataFrame(breakdown).sort_values("기여(%)")
    bd_df["개별충격(%)"] = bd_df["개별충격(%)"].apply(lambda v: f"{v:+.1f}%")
    bd_df["기여(%)"] = bd_df["기여(%)"].apply(lambda v: f"{v:+.2f}%")
    return bd_df
