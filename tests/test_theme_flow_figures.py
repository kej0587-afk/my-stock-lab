"""Theme flow charts and stock-type labels moved to pure helpers; frozen inline code is the reference."""

import ast
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest

from stock_lab_core.formatters import finite_num
from tests.decision_observation_ast_contract import OUTCOME_HELPERS, STAGES

ROOT = Path(__file__).resolve().parents[1]
BASE = "294a93e96e0696f45d6b8dd26ea01e1a6bef965e"
RENDERER = "render_image_theme_flow_section"


@lru_cache
def base_source():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8-sig")


def _renderer(text):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == RENDERER)


def _with(body, name):
    return next(n for n in body if isinstance(n, ast.With) and ast.unparse(n.items[0].context_expr) == name)


@lru_cache
def base_blocks():
    node = _renderer(base_source())
    summary = _with(node.body, "summary_tab")
    cols = [n for n in summary.body if isinstance(n, ast.With)]
    left, right = _with(cols, "left"), _with(cols, "right")
    stocks = _with(node.body, "stocks_tab")
    classify = next(n for n in stocks.body if isinstance(n, ast.FunctionDef) and n.name == "_classify_stock_type")
    start = next(i for i, n in enumerate(stocks.body) if isinstance(n, ast.Assign)
                 and ast.unparse(n.targets[0]) == "chart_stock_df")
    return {
        "score": left.body[:-1],
        "quad": right.body[:-1],
        "classify": classify,
        "stock": stocks.body[start:start + 2],
    }


NEW_SCORE = "fig_score = build_theme_score_bar(group_df)"
NEW_QUAD = "fig_quad = build_theme_rotation_scatter(group_df)"
NEW_STOCK = "fig_stock = build_theme_stock_bar(stock_view)"
NEW_APPLY = "stock_view['투자유형'] = stock_view.apply(classify_theme_stock_type, axis=1)"


def restore_theme_flow_figures(node):
    """Put the frozen inline statements back; a no-op for renderers older than this extraction."""
    blocks = base_blocks()

    def visit(body):
        out, i = [], 0
        while i < len(body):
            st = body[i]
            text = ast.unparse(st) if not isinstance(st, (ast.With, ast.If, ast.For, ast.FunctionDef)) else None
            if text == NEW_SCORE:
                out.extend(deepcopy(blocks["score"]))
            elif text == NEW_QUAD:
                out.extend(deepcopy(blocks["quad"]))
            elif text == NEW_STOCK:
                follow = body[i + 1]
                assert ast.unparse(follow.test) == "fig_stock is not None"
                out.extend(deepcopy(blocks["stock"]))
                i += 1
            elif text == NEW_APPLY:
                # The nested definition stood right before the copy statement.
                copy_at = max(k for k, s in enumerate(out) if ast.unparse(s) == "stock_view = stock_view.copy()")
                out.insert(copy_at, deepcopy(blocks["classify"]))
                st = ast.parse(NEW_APPLY.replace("classify_theme_stock_type", "_classify_stock_type")).body[0]
                out.append(st)
            else:
                for field in ("body", "orelse"):
                    if isinstance(getattr(st, field, None), list) and not isinstance(st, ast.FunctionDef):
                        setattr(st, field, visit(getattr(st, field)))
                out.append(st)
            i += 1
        return out

    node = deepcopy(node)
    node.body = visit(node.body)
    return node


def current_source():
    return (ROOT / "app.py").read_text(encoding="utf-8-sig")


def test_renderer_changes_only_the_moved_statements():
    old, new = _renderer(base_source()), _renderer(current_source())
    assert ast.dump(old) != ast.dump(new)
    assert ast.dump(restore_theme_flow_figures(new), include_attributes=False) == ast.dump(old, include_attributes=False)
    # Old renderers are left alone.
    assert ast.dump(restore_theme_flow_figures(old)) == ast.dump(old)


# Later reviewed changes with their own equivalence contracts (2026-11-29):
# render_full_print_report -> tests/test_full_print_report_figures.py (whole-screen output parity);
# _render_portfolio_risk_charts -> tests/test_portfolio_renderer_refactor.py (runtime UI/figure parity) and tests/test_portfolio_risk_figures.py;
# build_fin_judgements (+ _apply_financial_business_overrides) -> tests/test_fin_judgements_split.py (4,000 seeded statements, outputs and score identical);
# _render_portfolio_detailed_evaluation -> tests/test_portfolio_evaluation_text.py (frozen inline renderer, identical calls);
# report panel interim summary -> tests/report_timing_ast_contract.py (normalised on both sides);
# cluster list extraction -> tests/test_cluster_list_split.py (frozen results, order and provider calls).
LATER_REVIEWED = {"render_full_print_report", "_render_portfolio_risk_charts",
                  "build_fin_judgements", "_apply_financial_business_overrides", "_build_quarter_fin_judgements",
                  "_build_annual_fin_judgements", "_render_portfolio_detailed_evaluation",
                  "build_pre_buy_final_checks", "_leveraged_final_check_row", "_select_pre_buy_final_verdict",
                  "calc_scores_and_decision", "get_precision_build_info",
                  "_build_cluster_list", "_cluster_number", "_index_cluster_members", "_build_cluster_row",
                  # Price event study and its display are checked by test_signal_validation_mapping.
                  "build_signal_backtest", "format_signal_validation_summary_for_display",
                  "render_signal_validation_controls", "render_inline_signal_validation_panel",
                  "render_summary_signal_validation_panel", "render_signal_backtest_tab",
                  # Today queue wrapper/body: checked against the retained baseline by
                  # test_today_queue_session_refactor and test_today_queue_loading_ui (2026-12-05 caption redraw).
                  "render_today_queue_tab", "_render_today_queue_tab",
                  *STAGES, *OUTCOME_HELPERS}


# Keep these functions under exact AST comparison, using only their reviewed
# revisions rather than exempting them or refreshing the whole app baseline.
# UI: docs/maintenance/20261202_precision_workspace.md; precision_overview,
# scorecard_review, precision_chart_execution_display, macro_missing_a5_a6 tests.
# Evidence: docs/maintenance/20261202_regime_evidence_capture.md;
# market_regime_evidence, today_mtf_snapshot and precision_plan_panel tests.
REVIEWED_APP_REVISIONS = {
    "e1f20fbca7d8a720cb7d2c5d5080248cbd5ea89e": (
        "precision_entry_selected", "render_macro_entry_header", "render_macro_entry_panel",
        "render_data_basis_caption", "render_precision_scorecard", "render_precision_candlestick_chart",
    ),
    "08b1839ef329919ca6e4da63d8796ec007755945": (
        "_benchmark_market_regime", "apply_precision_mtf_decision_guard", "render_entry_execution_plan",
    ),
    # Watchlist identity no longer treats generic name words (ETF, SPDR, TIGER) as tickers:
    # tests/test_security_identity_match.py.
    "0d408eed577a80dabce229ab9a07494118bec086": ("_security_identity_keys",),
    # #193 monthly plan / actual-buy ledger context (docs/maintenance/20261203_*monthly*).
    "db14a5ffa67f32345e6fffe4d4169b53e2329daf": (
        "monthly_execution_context",
    ),
    # #200 precision market raw-input diagnostics and account-context fingerprint.
    "adda9cd4877f62c06f8bc9dd1646d42752827688": (
        "get_precision_market_snapshot", "portfolio_signal_input_context",
    ),
    # #214 long-term core candidates view and precision three-question split (20261204_core_candidates.md).
    "fb2970991b0f6134c37b26810d26b7673268ff7c": (
        "_render_today_market_flow_send_to_watchlist", "render_money_flow_tab", "_core_candidate_open_precision", "_core_candidate_radar_top", "render_core_candidate_section", "registered_status_caption",
    ),
    # #215 stale-module compatibility in the final-check panel (20261204_prod_check_fixes.md).
    "ccd98c962967dde5baa0b8ef988acaaa05e683e4": (
        "render_pre_buy_final_check_panel",
    ),
    # #226 Yahoo metadata snapshot restore for fund fees (20261204_yahoo_429_options.md).
    "fa56ffcd4027fc0fbfd359fe6bae3db93b1eb95b": (
        "_core_candidate_read_info",
    ),
    # #229 AMZN pilot preview, inactive by default (20261204_core_stock_dca_design.md).
    "cc6bb4036d6f7efb4b76be582fb0c98c398472c0": (
        "attach_today_gate_to_records", "monthly_today_gate", "_core_stock_pilot_gate_for",
    ),
    # #235 missing flow input => market guard unknown (20261205_market_guard_raw_input.md).
    "6542d7e40f0962e2703c1704d11e10b423e07429": (
        "build_today_market_guard",
    ),
    # #236 '매크로 지수(이벤트 제외)' label (20261205_market_guard_raw_input.md).
    "39670bcb56d83f7ec25cdef0f023f8c0826c0a99": (
        "render_today_market_guard_panel", "render_today_unified_briefing_panel",
    ),
}


@lru_cache
def reviewed_app_source(revision):
    return subprocess.check_output(["git", "show", revision + ":app.py"], cwd=ROOT, encoding="utf-8-sig")


def test_no_other_app_function_changed():
    from tests.report_timing_ast_contract import before_report_timing

    def funcs(text):
        return {n.name: ast.dump(before_report_timing(n) if isinstance(n, ast.FunctionDef) else n)
                for n in ast.parse(text).body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and n.name != RENDERER and n.name not in LATER_REVIEWED}
    expected = funcs(base_source())
    reviewed = funcs(subprocess.check_output(["git", "show", "500fd596:app.py"], cwd=ROOT, encoding="utf-8"))
    for name in ("resolve_display_name_for_ticker", "save_holdings_db", "render_pre_buy_final_check_panel"):
        expected[name] = reviewed[name]  # Merged listing fixes (#177) and final-check presentation (#175).
    for revision, names in REVIEWED_APP_REVISIONS.items():
        approved = funcs(reviewed_app_source(revision))
        for name in names:
            expected[name] = approved[name]
    # Only the sector loader body changed; retain the original signature and docstring.
    loader = next(n for n in ast.parse(base_source()).body if getattr(n, "name", "") == "_load_sector_map")
    loader.body[1:] = ast.parse("from stock_lab_core.security_master import sector_benchmarks\nreturn dict(sector_benchmarks())").body
    expected[loader.name] = ast.dump(loader)
    # Restore only the reviewed demo layout changes; keep every calculation and
    # widget in the rest of the historical renderer under its original AST check.
    source = current_source()
    demo = next(n for n in ast.parse(source).body if getattr(n, "name", "") == "render_public_demo_fast_shell")
    old = ast.get_source_segment(source, demo)
    normalized = old.replace(
        '        st.subheader("정밀관측소")\n        precision_execution_slot = st.empty()\n        precision_facts_slot = st.empty()',
        '        st.subheader("정밀관측소")',
    ).replace('        with precision_execution_slot.container():', '        precision_execution_slot = st.empty()\n        with precision_execution_slot.container():', 1)
    helpers = '''        from stock_lab_core.compact_review import render_precision_summary
        from stock_lab_core.decision_governance import role_rows
        precision_quality = role_rows(c, c.get("execution_workflow"), fin_score, fin_meta, is_etf=is_etf)[0]["평가"]
        with st.expander("후보·기업품질·선별 게이트 상세"):
            render_decision_roles(c, c.get("execution_workflow"), fin_score, fin_meta, is_etf)'''
    normalized = normalized.replace(helpers, '        render_decision_roles(c, c.get("execution_workflow"), fin_score, fin_meta, is_etf)')
    normalized = normalized.replace('''        with precision_facts_slot.container():
            render_precision_summary(st, c, c["chart_final_check"], name=name, ticker=tkr,
                                     is_etf=is_etf, quality=precision_quality)
''', '')
    assert funcs(source.replace(old, normalized)) == expected


@pytest.mark.parametrize("name", [
    "render_precision_candlestick_chart", "apply_precision_mtf_decision_guard",
    "precision_entry_selected", "resolve_display_name_for_ticker",
])
def test_app_guard_still_rejects_changes_to_reviewed_functions(monkeypatch, name):
    source = current_source()
    node = next(n for n in ast.parse(source).body if getattr(n, "name", "") == name)
    original = ast.get_source_segment(source, node)
    changed = deepcopy(node)
    changed.body.append(ast.Return(value=ast.Constant(value="unexpected change")))
    monkeypatch.setattr(__import__(__name__, fromlist=["current_source"]), "current_source",
                        lambda: source.replace(original, ast.unparse(changed), 1))
    with pytest.raises(AssertionError):
        test_no_other_app_function_changed()


def _exec_frozen(stmts, **env):
    env = dict(np=np, go=go, finite_num=finite_num, **env)
    exec(compile(ast.Module(body=deepcopy(list(stmts)), type_ignores=[]), "<frozen-theme-flow>", "exec"), env)
    return env


def group_sample(kind):
    rng = np.random.default_rng(907)
    n = 22 if kind != "small" else 3
    frame = pd.DataFrame({
        "하위테마": [f"하위{i}" for i in range(n)],
        "대표주": [f"대표{i}" for i in range(n)],
        "상태": (["강세 가속", "관찰", None, "둔화 경고"] * n)[:n],
    })
    for col in ["2주수익률", "1개월수익률", "3개월수익률", "6개월수익률", "가속도", "단기가속도", "돈흐름점수", "가격수준"]:
        frame[col] = rng.normal(scale=0.3 if col != "돈흐름점수" else 30, size=n)
    frame.loc[0, ["가격수준", "가속도"]] = np.nan
    if kind == "ties":
        frame["돈흐름점수"] = 0.0
    if kind == "empty":
        frame = frame.iloc[:0]
    return frame


@pytest.mark.parametrize("kind", ["normal", "small", "ties", "empty"])
def test_group_figures_match_frozen_inline_code(kind):
    from stock_lab_core.theme_flow_view import build_theme_rotation_scatter, build_theme_score_bar

    frame = group_sample(kind)
    before = frame.copy(deep=True)
    blocks = base_blocks()
    score = _exec_frozen(blocks["score"], group_df=frame)["fig_score"]
    quad = _exec_frozen(blocks["quad"], group_df=frame)["fig_quad"]
    assert build_theme_score_bar(frame).to_json() == score.to_json()
    assert build_theme_rotation_scatter(frame).to_json() == quad.to_json()
    pd.testing.assert_frame_equal(frame, before, check_exact=True)


def stock_sample(kind):
    rng = np.random.default_rng(911)
    n = 30
    frame = pd.DataFrame({
        "종목명": [f"종목{i}" for i in range(n)],
        "Ticker": [("%06d.KS" % i) if i % 2 else f"T{i}" for i in range(n)],
        "하위테마": (["가", "나", "다"] * n)[:n],
        "상태": (["주도 유지", "가격부족", "관찰"] * n)[:n],
    })
    for col in ["1개월수익률", "3개월수익률", "6개월수익률", "가속도"]:
        frame[col] = rng.normal(scale=0.2, size=n)
    frame["가격수준"] = rng.uniform(0, 1, size=n)
    frame["돈흐름점수"] = rng.normal(scale=25, size=n)
    # 경계값과 결측
    frame.loc[0:6, "가격수준"] = [0.85, 0.8500001, 0.30, 0.2999, np.nan, 1.0, 0.0]
    frame.loc[0:6, "가속도"] = [0.05, 0.0499, -0.5, -0.5001, np.nan, np.inf, 0.2]
    frame.loc[7:12, "돈흐름점수"] = [20, 19.999, 10, 9.999, np.nan, -np.inf]
    frame.loc[13:16, "3개월수익률"] = [0.05, 0.0500001, np.nan, np.nan]
    frame.loc[17:18, "1개월수익률"] = [0.0, np.nan]
    if kind == "all_missing_score":
        frame["돈흐름점수"] = np.nan
    elif kind == "empty":
        frame = frame.iloc[:0]
    elif kind == "few":
        frame = frame.iloc[:4]
    return frame.sort_values("돈흐름점수", ascending=False, na_position="last")


@pytest.mark.parametrize("kind", ["normal", "all_missing_score", "empty", "few"])
def test_stock_type_and_figure_match_frozen_inline_code(kind):
    from stock_lab_core.theme_flow_view import build_theme_stock_bar, classify_theme_stock_type

    frame = stock_sample(kind)
    before = frame.copy(deep=True)
    blocks = base_blocks()
    frozen = _exec_frozen([blocks["classify"]])["_classify_stock_type"]
    if not frame.empty:
        expected = frame.apply(frozen, axis=1)
        actual = frame.apply(classify_theme_stock_type, axis=1)
        pd.testing.assert_series_equal(actual, expected, check_exact=True)
    for row in frame.to_dict("records") + [{}, {"가속도": "x"}, {"가속도": 0.1, "가격수준": None}]:
        try:
            want = frozen(row)
        except Exception as exc:  # 같은 예외도 동일해야 함
            with pytest.raises(type(exc)):
                classify_theme_stock_type(row)
        else:
            assert classify_theme_stock_type(row) == want

    env = _exec_frozen(blocks["stock"], stock_view=frame, st=_Recorder())
    fig = build_theme_stock_bar(frame)
    if env["chart_stock_df"].empty:
        assert fig is None and env["st"].charts == []
    else:
        assert [c.to_json() for c in env["st"].charts] == [fig.to_json()]
    pd.testing.assert_frame_equal(frame, before, check_exact=True)


class _Recorder:
    def __init__(self):
        self.charts = []

    def plotly_chart(self, fig, **kwargs):
        assert kwargs == {"width": "stretch"}
        self.charts.append(fig)
