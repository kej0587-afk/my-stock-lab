"""상세 종합 포트폴리오 평가 text moved to stock_lab_core.portfolio_evaluation_text (2026-11-29).

The frozen inline renderer (git show BASE) and the current one run with the same metrics and a
recording ``st``; every call (warning / info / html markdown / caption, in order) must be identical.
Inputs cover very short / short / long analysis periods, missing volatility, MDD and benchmarks,
leverage on and off, concentration bands, and stress results with a gain and a loss.
"""

import ast
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
import pytest

from tests.test_portfolio_renderer_refactor import UI, freeze, report

ROOT = Path(__file__).resolve().parents[1]
BASE = "d612bba6c98d84159c59adde89e3cf5a714fa8b5"
NAME = "_render_portfolio_detailed_evaluation"


def _node(text):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == NAME)


@lru_cache
def base_source():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")


def _metrics(kind, variant):
    metrics = deepcopy(report(kind)[0])
    if variant == "very_short":
        metrics["portfolio_observation_count"] = 60
        metrics.update(portfolio_annual_return=45., portfolio_vol=15., sharpe_ratio=3.1)
    elif variant == "short":
        metrics["portfolio_observation_count"] = 200
        metrics.update(top1_weight=28., portfolio_mdd=-10.)
    elif variant == "long":
        metrics["portfolio_observation_count"] = 800
        metrics.update(top1_weight=12., top3_weight=30., leverage_summary={}, portfolio_mdd=-35.)
        metrics["stress_results"] = metrics.get("stress_results", []) + [
            {"시나리오": "Rally", "기간": "f2", "설명": "gain", "포트 추정 손익(%)": 3., "추정 손실액(원)": 0}]
    elif variant == "boundary":  # every threshold hit exactly
        metrics["portfolio_observation_count"] = 126
        metrics.update(top1_weight=35., top3_weight=60., portfolio_vol=22., portfolio_mdd=-15., sharpe_ratio=2.5,
                       portfolio_annual_return=30., avg_corr=.5)
    elif variant == "no_total":
        metrics.update(total_asset=0.0, avg_corr=np.nan, benchmark_blended={}, benchmark_voo={}, benchmark_kr={})
    return metrics


def _run(source, app_module, metrics, reserve):
    ui = UI(True)
    env = dict(vars(app_module), st=ui)
    exec(compile(ast.Module(body=[_node(source)], type_ignores=[]), f"<{NAME}>", "exec"), env)
    env[NAME](deepcopy(metrics), reserve)
    return ui.log


@pytest.mark.parametrize("kind", ["rich", "minimal", "healthy"])
@pytest.mark.parametrize("variant", ["base", "very_short", "short", "long", "boundary", "no_total"])
@pytest.mark.parametrize("reserve", [5., 20.])
def test_blocks_identical_to_frozen_inline_renderer(app_module, kind, variant, reserve):
    metrics = _metrics(kind, variant)
    before = _run(base_source(), app_module, metrics, reserve)
    after = _run((ROOT / "app.py").read_text(encoding="utf-8"), app_module, metrics, reserve)
    assert freeze(after) == freeze(before)
    assert len(after) >= 4


def test_toggle_off_renders_only_the_hint(app_module):
    ui = UI(False)
    env = dict(vars(app_module), st=ui)
    exec(compile(ast.Module(body=[_node((ROOT / "app.py").read_text(encoding="utf-8"))], type_ignores=[]), NAME, "exec"), env)
    env[NAME](report("rich")[0], 10.)
    assert [call[0] for call in ui.log] == ["markdown", "toggle", "caption"]


def test_text_module_is_pure_and_renderer_shrank():
    text = (ROOT / "stock_lab_core" / "portfolio_evaluation_text.py").read_text(encoding="utf-8")
    code = ast.parse(text)
    imported = {alias.name for node in ast.walk(code) if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names} | {node.module for node in ast.walk(code) if isinstance(node, ast.ImportFrom)}
    assert not any("streamlit" in str(name) for name in imported)
    assert not any(isinstance(node, ast.Name) and node.id == "st" for node in ast.walk(code))
    old, new = _node(base_source()), _node((ROOT / "app.py").read_text(encoding="utf-8"))
    assert old.end_lineno - old.lineno + 1 == 319
    assert new.end_lineno - new.lineno + 1 < 30
