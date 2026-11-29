"""_render_portfolio_risk_charts figures moved to stock_lab_core.portfolio_risk_figures (2026-11-29).

Whole-screen parity (every Streamlit call, table and Plotly JSON across rich/minimal/healthy/empty
inputs, with and without monthly logs) is in tests/test_portfolio_renderer_refactor.py. Here: the
frozen inline renderer and the current one produce the same calls for the risk charts alone, the
helper module stays pure, and the renderer actually shrank.
"""

import ast
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd
import pytest

from tests.test_portfolio_renderer_refactor import UI, freeze, report

ROOT = Path(__file__).resolve().parents[1]
BASE = "8b0f1d604f28541a28f249d57d026e84dafd2508"
RENDERER = "_render_portfolio_risk_charts"
MODULE = ROOT / "stock_lab_core" / "portfolio_risk_figures.py"


def _node(text):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == RENDERER)


@lru_cache
def base_source():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8-sig")


def current_source():
    return (ROOT / "app.py").read_text(encoding="utf-8-sig")


def _run(source, app_module, kind, monthly):
    metrics, assets, _notes, corr, curve, contrib = report(kind)
    if kind == "rich":
        # Second stress scenario: a gain (green bar, "이익") and one without breakdown rows.
        metrics["stress_results"] = metrics["stress_results"] + [
            {"시나리오": "Rally", "기간": "fixture2", "설명": "gain", "포트 추정 손익(%)": 4.5,
             "추정 손실액(원)": 0, "asset_breakdown": []}]
        contrib = pd.concat([contrib, contrib.assign(리스크기여도=np.nan, 비중대비리스크=np.inf)], ignore_index=True)
    ui = UI(True)
    logs = pd.DataFrame({"month_end": ["2026-01-31", "bad", "2026-03-31"], "relative_return_pct": [0., 1., -3.]})
    env = dict(vars(app_module), st=ui,
               prepare_monthly_performance_df=lambda _: logs if monthly else pd.DataFrame(),
               render_correlation_interpretation=lambda *a, **k: ui.record("render_correlation_interpretation", *a, **k))
    exec(compile(ast.Module(body=[_node(source)], type_ignores=[]), f"<{RENDERER}>", "exec"), env)
    env[RENDERER](metrics, assets if not assets.empty else pd.DataFrame({"자산명": [], "티커": [], "전체비중": []}),
                  corr, curve, contrib, pd.DataFrame())
    return ui.log


@pytest.mark.parametrize("kind", ["rich", "minimal", "healthy"])
@pytest.mark.parametrize("monthly", [False, True])
def test_risk_charts_identical_to_frozen_inline_version(app_module, kind, monthly):
    before = _run(base_source(), app_module, kind, monthly)
    after = _run(current_source(), app_module, kind, monthly)
    assert freeze(after) == freeze(before)
    if kind == "rich":
        assert sum(1 for call in after if call[0] == "plotly_chart") == 7


def test_helper_module_is_pure():
    text = MODULE.read_text(encoding="utf-8")
    assert "streamlit" not in text and "requests" not in text and "supabase" not in text


def test_extraction_actually_shrank_the_renderer():
    base = _node(base_source())
    assert base.end_lineno - base.lineno + 1 == 337
    node = _node(current_source())
    assert node.end_lineno - node.lineno + 1 < 150
