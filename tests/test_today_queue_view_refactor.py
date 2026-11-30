"""Characterize the detail UI against the retained pre-extraction application."""

import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd
import pytest

from stock_lab_core.backup import dataframe_to_csv_bytes
from stock_lab_core.formatters import normalize_ticker
from stock_lab_core.today_queue import sort_today_queue_detail_table
from tests.test_money_flow_renderer_refactor import UI as BaseUI
from tests.test_portfolio_renderer_refactor import freeze as base_freeze


ROOT = Path(__file__).resolve().parents[1]
BASE = "26da1c00a97afc6d53f52d551e9a069216d25c8d"
MAIN = "_render_today_queue_tab"
MASKS = ("execution", "wait", "overweight", "market_defense", "price_defense",
         "rapid_drop", "structure", "overheat", "data_issue", "other_caution")
CALLBACKS = ("render_today_review_export_download", "render_today_research_links_panel",
             "render_today_flow_shortlist_panel", "render_summary_signal_validation_panel",
             "render_today_candidate_tools")


def freeze(value):
    if isinstance(value, pd.Series):
        return ("series", value.to_json(orient="split", date_format="iso", double_precision=15))
    if isinstance(value, dict):
        return tuple(sorted((key, freeze(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    return base_freeze(value)


@pytest.fixture(scope="module")
def sources():
    old = subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf8")
    return old, (ROOT / "app.py").read_text(encoding="utf-8-sig")


@lru_cache(maxsize=2)
def function(source):
    return next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == MAIN)


def detail_start(fn):
    for i, node in enumerate(fn.body):
        if isinstance(node, ast.If) and "candidate_focus_mask.sum()" in ast.unparse(node.test):
            return i
        if isinstance(node, ast.ImportFrom) and node.module == "stock_lab_core.today_queue_view":
            return i
    raise AssertionError("Detail section boundary not found")


@lru_cache(maxsize=2)
def compiled_section(source):
    fn = deepcopy(function(source))
    # Approved execution-first presentation (already on main before this audit).
    # Keep the retained renderer, values, row ordering, CSV bytes and callbacks;
    # amend only its explicitly superseded column positions.
    for node in ast.walk(fn):
        if isinstance(node, ast.Constant) and node.value == "🧪 오늘점검 신호 과거 검증":
            node.value = "🧪 오늘점검 · 가격조건 참고검증"
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.List)
                and any(isinstance(t, ast.Name) and t.id == "show_cols" for t in node.targets)):
            names = [item.value for item in node.value.elts]
            assert names[:9] == ["종목명", "티커", "유형", "현재가", "기업품질",
                                 "🔥기술적 타점", "게이트상태", "게이트근거", "후보품질"]
            for name in ("현재실행안내", "기업품질", "🔥기술적 타점"):
                names.remove(name)
            names.insert(4, "현재실행안내")
            names.insert(7, "🔥기술적 타점")
            names.insert(9, "기업품질")
            node.value.elts = [ast.Constant(value=name) for name in names]
    # Approved review-ZIP wiring (e8f65f0e): the export callback now always gets
    # original_summary=original_observation_input. That exact wiring is asserted in
    # test_overview_table_reuse; restore the retained expression here so this
    # fragment keeps comparing values, rows, CSV bytes and callback order.
    retained_export = ast.parse(
        "partial(render_today_review_export_download, review_flags_df=briefing_flags) "
        "if isinstance(briefing_flags, pd.DataFrame) else render_today_review_export_download", mode="eval").body
    approved_export = ("partial(render_today_review_export_download, review_flags_df=briefing_flags if "
                       "isinstance(briefing_flags, pd.DataFrame) else None, original_summary=original_observation_input)")
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "render_today_queue_details":
            for keyword in node.keywords:
                if keyword.arg == "render_today_review_export_download" and ast.unparse(keyword.value) == approved_export:
                    keyword.value = deepcopy(retained_export)
    ast.fix_missing_locations(fn)
    # Fragment starts after the briefing; exercise its missing-table fallback.
    # Real producer and shared CSV parity: test_overview_table_reuse.
    return compile(ast.Module(body=ast.parse('briefing_flags = None').body + fn.body[detail_start(fn):], type_ignores=[]), "<queue-detail>", "exec")


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = cls(2026, 11, 2, 14, 30, tzinfo=timezone(timedelta(hours=9)))
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


class UI(BaseUI):
    def __init__(self):
        super().__init__(None)
        self.session_state = {"sentinel": "unchanged"}

    def record(self, name, *args, **kwargs):
        self.log.append((name, freeze(args), freeze(kwargs)))

    def tabs(self, labels):
        self.record("tabs", labels)
        return [self] * len(labels)

    def expander(self, *args, **kwargs):
        self.record("expander", *args, **kwargs)
        return self


def sample(n=30):
    frame = pd.DataFrame({
        "종목명": [f"종목 {i}" for i in range(n)],
        "티커": [f"T{i}" for i in range(n)],
        "유형": "주식", "현재가": "$100.00",
        "게이트상태": [MASKS[i % len(MASKS)] for i in range(n)],
        "게이트근거": [f"기존 근거 {i}" for i in range(n)],
        "🔥기술적 타점": ["분할 매수", "추세방어", "눌림대기"] * (n // 3) + ["관망"] * (n % 3),
        "판정코드": "WAIT", "최종읽기": "관망", "📌후보등급": "A급",
        "Adj점수": np.arange(n) % 4, "R/R": np.arange(n) % 3,
        "안전상태": "GREEN", "매크로상태": "CAUTION", "데이터상태": "OK",
        "실행메모": "원계획", "1차조건": "다음 봉", "현재실행안내": "old", "현재진입조건": "old",
    })
    gates = ["실행가능", "대기/관찰", "방어우선", "데이터확인"]
    frame["게이트상태"] = [gates[i % 4] for i in range(n)]
    frame.attrs = {"portfolio_signal_context": {"owner": "offline"}, "measurement_id": "retained"}
    return frame


def masks_for(frame, *, overlapping=False):
    masks = {key: pd.Series(np.arange(len(frame)) % len(MASKS) == i, index=frame.index)
             for i, key in enumerate(MASKS)}
    if overlapping:
        masks["wait"] = pd.Series(True, index=frame.index)
    return masks


def run(source, frame, *, masks=None, watch_items=None, ui=None):
    ui = ui or UI()
    masks = masks_for(frame) if masks is None else masks
    watch_items = watch_items if watch_items is not None else [
        {"ticker": t, "asset_class": "us_stock"} for t in frame.get("티커", [])]
    shortlist = pd.DataFrame({"티커": ["FLOW"], "점수": [42.]})
    holdings = pd.DataFrame({"티커": ["HELD"], "수량": [12.]})
    guard = {"mode": "위험", "kr_stats": {"mode": "방어"}}
    env = dict(globals(), st=ui, datetime=FixedDateTime, summary_df=frame,
        queue_masks=masks, flow_shortlist_df=shortlist, holdings_table=holdings,
        market_guard=guard, watch_items=watch_items,
        candidate_focus_mask=masks["execution"] | masks["wait"])
    env.update({key + "_mask": mask for key, mask in masks.items()})
    for name in CALLBACKS:
        env[name] = lambda *a, _name=name, **kw: ui.record(_name, *a, **kw)

    def snapshot():
        ui.record("get_cached_today_market_flow_snapshot")
        return {"source": "unchanged snapshot"}

    env["get_cached_today_market_flow_snapshot"] = snapshot
    originals = [deepcopy(v) for v in (frame, masks, watch_items, shortlist, holdings, guard)]
    # Freeze both the old nested renderer and the extracted CSV filename clock.
    from unittest.mock import patch
    try:
        import stock_lab_core.today_queue_view as view
    except ModuleNotFoundError:
        view = None
    if view is None:
        exec(compiled_section(source), env)
    else:
        with patch.object(view, "datetime", FixedDateTime):
            exec(compiled_section(source), env)
    for before, after in zip(originals, (frame, masks, watch_items, shortlist, holdings, guard)):
        if isinstance(before, pd.DataFrame):
            pd.testing.assert_frame_equal(before, after, check_exact=True)
            assert before.attrs == after.attrs
        else:
            assert freeze(before) == freeze(after)
    assert ui.session_state == {"sentinel": "unchanged"}
    # The compact projection has a separate field/value contract. Retain all legacy
    # detail tables, CSV bytes, widget keys and callback order in this comparison.
    import json
    from stock_lab_core.compact_review import review_row
    compact_columns = list(review_row({}))
    comparable = []
    for event, args, kwargs in ui.log:
        if event == "expander" and args[0] in ("상세 분석 · 패턴·기술·재무·업종", "데이터 근거·고급 진단"):
            continue
        if event == "dataframe" and args[0][0] == "frame":
            columns = json.loads(args[0][1])["columns"]
            if columns == compact_columns:
                continue
        comparable.append((event, args, kwargs))
    return comparable


@pytest.mark.parametrize("kind", ["normal", "empty", "minimal", "no_ticker", "states", "noncontiguous",
                                  "duplicate_index", "string_index", "overlap", "wait_only", "no_class", "no_raw_plan"])
def test_ui_tables_order_csv_keys_callbacks_and_inputs_are_unchanged(sources, kind):
    frame = sample()
    if kind == "empty":
        frame = frame.iloc[:0].copy()
    elif kind == "minimal":
        frame = frame[["종목명", "티커"]]
    elif kind == "no_ticker":
        frame = frame.drop(columns="티커")
    elif kind == "states":
        frame.loc[0, ["매크로상태", "데이터상태"]] = ["RISK", "ERROR"]
    elif kind == "noncontiguous":
        frame.index = np.arange(len(frame)) * 3 + 7
    elif kind == "duplicate_index":
        frame.index = np.arange(len(frame)) // 2
    elif kind == "string_index":
        frame.index = [f"row{i}" for i in range(len(frame))]
    elif kind == "no_raw_plan":
        frame = frame.drop(columns=["실행메모", "1차조건"])
    masks = masks_for(frame, overlapping=kind == "overlap")
    if kind == "wait_only":
        masks["wait"] |= masks["execution"]
        masks["execution"][:] = False
    opts = {"masks": masks, "watch_items": [] if kind == "no_class" else None}
    assert run(sources[0], frame, **opts) == run(sources[1], frame, **opts)


@pytest.mark.parametrize("seed", range(20))
def test_random_values_keep_risk_sorting_and_csv_bytes_identical(sources, seed):
    rng = np.random.default_rng(seed)
    frame = sample(int(rng.integers(1, 90)))
    for col in ("Adj점수", "R/R", "RR값"):
        frame[col] = rng.choice(["-", "1.50", "nan", "0", "-2", "상단 $132.05"], len(frame))
    frame["게이트상태"] = rng.choice([None, "실행가능", "대기/관찰", "방어우선", "데이터확인"], len(frame))
    frame["판정코드"] = rng.choice(["WAIT", "HARD_BLOCK_OVERWEIGHT", "DATA_ERROR"], len(frame))
    frame["안전상태"] = rng.choice(["GREEN", "RED", "YELLOW", "DATA"], len(frame))
    assert run(sources[0], frame) == run(sources[1], frame)


def test_post_calculation_gates_and_timing_boundary_are_syntax_unchanged(sources):
    from tests.queue_timing_contract import StripQueueTimers
    old, new = (StripQueueTimers().visit(function(source)) for source in sources)
    # Cache/refresh and display labels have dedicated retained-baseline suites.
    def assignment(fn, name):
        return next(i for i, n in enumerate(fn.body) if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))
    def retained_policy(fn):
        nodes = (fn.body[assignment(fn, "portfolio_signal_attrs"):assignment(fn, "market_guard") + 1]
                 + fn.body[assignment(fn, "risk_df"):detail_start(fn)])
        expanded = []
        observation_nodes = ast.parse('''
from stock_lab_core.today_result_observation import result_metadata, attach_result_metadata, reuse_or_build_market_observation
observation_meta = result_metadata(summary_df, st.session_state, run_summary=run_summary,
    signature=queue_sig, account_context=portfolio_signal_input_context())
original_observation_input = summary_df.copy(deep=True)
from stock_lab_core.today_restore_session import saved_display_for_context, save_completed_display
saved_display = saved_display_for_context(summary_df, observation_meta)
summary_df.attrs = dict(portfolio_signal_attrs)
stored_guard = original_observation_input.attrs.get("today_saved_market_guard") if saved_display is not None else None
if run_summary:
    save_completed_display(st.session_state, original_observation_input, summary_df,
        signature=queue_sig, owner=snapshot_owner, save=save_today_queue_summary_snapshot, market_guard=market_guard)
if run_summary:
    save_completed_display(st.session_state, original_observation_input, summary_df,
        signature=queue_sig, owner=snapshot_owner, save=snapshot_io.save, market_guard=market_guard)
if snapshot_io.notice():
    st.caption(snapshot_io.notice())
summary_df = reuse_or_build_market_observation(summary_df, original_observation_input,
    observation_meta, st.session_state, signature=queue_sig, context=portfolio_signal_input_context())
from stock_lab_core.today_result_observation import render_result_observation
render_result_observation(st, summary_df)
if run_summary and flow_snapshot_for_context:
    try:
        from stock_lab_core.sector_display_snapshot import prepare_sector_display
        prepare_sector_display(flow_snapshot_for_context, market_guard,
            unify=build_today_unified_flow_candidates, prepare=_prepare_flow_command_table,
            build_cards=_flow_sector_ability_cards, allow_prepare=True)
    except Exception as exc:
        st.caption(f"섹터 표시 자료 준비 보류: {type(exc).__name__}")
''').body
        observation_dumps = {ast.dump(node) for node in observation_nodes}
        # Fresh calculations retain the exact policy sequence; only a verified
        # saved display bypasses those calls. The restore contract has fixed-input tests.
        fresh_nodes = []
        for node in nodes:
            if isinstance(node, ast.If) and ast.dump(node.test) == ast.dump(ast.parse('saved_display is None', mode='eval').body):
                assert not node.orelse or ast.dump(ast.Module(body=node.orelse, type_ignores=[])) == ast.dump(
                    ast.parse('summary_df = saved_display'))
                fresh_nodes.extend(node.body)
            else:
                fresh_nodes.append(node)
        nodes = fresh_nodes
        for node in nodes:
            node = deepcopy(node)
            if ast.dump(node) == ast.dump(ast.parse(
                    'flow_shortlist_df = render_shortlist(flow_snapshot_for_context)').body[0]):
                # Only the run-local input reuse adapter; equality/invalidation
                # and actual candidate output are covered in test_flow_shortlist_render.
                node = ast.parse('flow_shortlist_df = build_today_flow_shortlist_df(flow_snapshot_for_context)').body[0]
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == 'briefing_flags'):
                assert isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == 'render_today_unified_briefing_panel'
                shared = [k for k in node.value.keywords if k.arg == 'flow_shortlist_df']
                assert len(shared) == 1 and ast.unparse(shared[0].value) == 'flow_shortlist_df'
                node.value.keywords = [k for k in node.value.keywords if k.arg != 'flow_shortlist_df']
                node = ast.Expr(value=node.value)
            # Read-only metadata/observation has independent fixed-input/no-I/O tests.
            # Whitelist exact wiring, rather than dropping arbitrary new statements.
            if ast.dump(node) in observation_dumps:
                continue
            if ast.dump(node) == ast.dump(ast.parse('''portfolio_signal_attrs = {
                key: value for key, value in summary_df.attrs.items()
                if key not in {"today_restore_inputs", "today_saved_display", "today_observation_inputs", "today_observation_cache", "today_saved_market_guard"}}''').body[0]):
                node = ast.parse('portfolio_signal_attrs = dict(summary_df.attrs)').body[0]
            if ast.dump(node) == ast.dump(ast.parse('market_guard = dict(stored_guard) if isinstance(stored_guard, dict) else build_today_market_guard(get_cached_today_market_flow_snapshot(), summary_df)').body[0]):
                node = ast.parse('market_guard = build_today_market_guard(get_cached_today_market_flow_snapshot(), summary_df)').body[0]
            if ast.dump(node) == ast.dump(ast.parse(
                    'summary_df = attach_result_metadata(summary_df, observation_meta)').body[0]):
                node = ast.parse('summary_df = summary_df.copy()').body[0]
            # Reviewed timer wrapper: callback/result parity is tested separately.
            for child in ast.walk(node):
                if isinstance(child, ast.keyword) and child.arg == 'get_analyst_snapshot':
                    if isinstance(child.value, ast.Name) and child.value.id == '_timed_today_analyst_snapshot':
                        child.value.id = 'get_analyst_snapshot'
            if ast.dump(node) == ast.dump(ast.parse(
                    'attach_today_gate_to_records(summary_df, portfolio_signal_input_context())').body[0]):
                continue  # Read-only frame -> scoped record copy, tested below.
            if isinstance(node, ast.ImportFrom) and node.module == "stock_lab_core.execution_context":
                continue
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and ast.unparse(node.value.func) == "prepare_execution_context"):
                expected = ast.parse('''summary_df = prepare_execution_context(
                    summary_df, snapshot=flow_snapshot_for_context, flow_shortlist=flow_shortlist_df,
                    market_guard=market_guard, attach_flow=attach_today_flow_context,
                    attach_market=attach_market_execution_context, apply_gate=apply_execution_gate_columns,
                    upside_map=_upside_value_map)''').body[0]
                assert ast.dump(node) == ast.dump(expected)
                # Expand only the verified wiring; frozen-input tests check helper behavior.
                expanded.extend(ast.parse('''
summary_df = attach_today_flow_context(summary_df, flow_shortlist_df, snapshot=flow_snapshot_for_context)
summary_df = attach_market_execution_context(summary_df, market_guard)
summary_df = apply_execution_gate_columns(summary_df, upside_value_map=_upside_value_map)
''').body)
            else:
                expanded.append(node)
        return expanded
    assert ast.dump(ast.Module(body=retained_policy(old), type_ignores=[])) == ast.dump(
        ast.Module(body=retained_policy(new), type_ignores=[]))
    assert ast.dump(ast.Module(body=old.decorator_list, type_ignores=[])) == ast.dump(
        ast.Module(body=new.decorator_list, type_ignores=[]))


@pytest.mark.parametrize('scope', ['scope-a', 'scope-b'])
def test_gate_record_copy_preserves_frame_and_engine_and_respects_account(app_module, monkeypatch, scope):
    from stock_lab_core import decision_record as dr
    from tests.test_decision_record import _record
    state = {}
    record = _record(source=dr.SOURCE_TODAY)
    dr.store_record(state, record)
    before = deepcopy(state)
    monkeypatch.setattr(app_module.st, 'session_state', state)
    frame = pd.DataFrame([{'티커': 'QQQ', '게이트상태': '방어우선', '게이트근거': '시장 방어',
                           '최종읽기': '기존 판정', '판정분류': 'caution', '시장실행상태': '차단'}])
    original = frame.copy(deep=True)
    app_module.attach_today_gate_to_records(frame, scope)
    pd.testing.assert_frame_equal(frame, original)
    result = dr.read_record(state, 'QQQ', dr.SOURCE_TODAY, account_scope='scope-a')
    assert result['engine'] == record['engine'] and result['post'] == record['post']
    if scope == 'scope-a':
        assert result['gate']['reason'] == '시장 방어' and result['gate']['final_read'] == '기존 판정'
    else:
        assert state == before


def test_display_guidance_is_computed_once_and_never_written_to_raw_exports(sources, monkeypatch):
    from stock_lab_core import execution_readiness, today_queue_view

    original = execution_readiness.execution_guidance_fields
    calls = []

    def counted(row):
        calls.append(row["티커"])
        return original(row)

    monkeypatch.setattr(execution_readiness, "execution_guidance_fields", counted)
    monkeypatch.setattr(today_queue_view, "execution_guidance_fields", counted)
    frame = sample(85)
    before = run(sources[0], frame)
    assert len(calls) == 170
    calls.clear()
    after = run(sources[1], frame)
    assert len(calls) == 85
    assert before == after
    assert frame["현재실행안내"].eq("old").all()


def test_prepared_view_is_local_to_each_render_not_a_stale_cross_session_cache():
    from stock_lab_core.today_queue_view import prepare_detail_view

    frame = sample(3)
    first = prepare_detail_view(frame)
    frame.loc[0, "게이트상태"] = "방어우선"
    frame.loc[0, "게이트근거"] = "새로운 방어 사유"
    second = prepare_detail_view(frame)
    assert first.loc[0, "현재실행안내"] != second.loc[0, "현재실행안내"]
    assert "새로운 방어 사유" in second.loc[0, "현재실행안내"]
    assert first.attrs == second.attrs == frame.attrs
    assert frame["현재실행안내"].eq("old").all()


def test_extracted_functions_remain_small_and_have_no_io_or_session_storage():
    tree = ast.parse((ROOT / "stock_lab_core/today_queue_view.py").read_text(encoding="utf8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            assert node.end_lineno - node.lineno + 1 < 80, node.name
    assert not any(isinstance(n, ast.Attribute) and n.attr in {"session_state", "cache_data", "cache_resource"}
                   for n in ast.walk(tree))


def test_real_streamlit_tabs_downloads_and_reruns_match_baseline():
    from streamlit.testing.v1 import AppTest

    script = '''
import streamlit as st
from tests.test_today_queue_view_refactor import *
choice = st.radio("Dataset", ["all", "sparse"], key="dataset")
summary_df = sample(30 if choice == "all" else 2)
queue_masks = masks_for(summary_df)
globals().update({key + "_mask": mask for key, mask in queue_masks.items()})
candidate_focus_mask = execution_mask | wait_mask
watch_items = [{"ticker": t, "asset_class": "us_stock"} for t in summary_df["티커"]]
flow_shortlist_df = pd.DataFrame({"티커": ["FLOW"]})
holdings_table = pd.DataFrame({"티커": ["HELD"]})
market_guard = {"mode": "위험"}
st.session_state["callback_order"] = []
def callback(name):
    def record(*args, **kwargs):
        st.session_state["callback_order"].append(name)
    return record
for name in CALLBACKS:
    globals()[name] = callback(name)
def get_cached_today_market_flow_snapshot():
    return {}
source = SOURCE_EXPRESSION
exec(compiled_section(source), globals())
'''
    old_expr = 'subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf8")'
    new_expr = '(ROOT / "app.py").read_text(encoding="utf-8-sig")'
    old, new = [AppTest.from_string(script.replace("SOURCE_EXPRESSION", expr)).run(timeout=30)
                for expr in (old_expr, new_expr)]
    for sparse in (False, True):
        if sparse:
            old.radio(key="dataset").set_value("sparse").run()
            new.radio(key="dataset").set_value("sparse").run()
        assert not old.exception and not new.exception
        assert [t.label for t in old.tabs] == [t.label for t in new.tabs]
        assert len(new.tabs) == 12
        assert [c.value for c in old.caption] == [c.value for c in new.caption]
        from stock_lab_core.compact_review import review_row
        compact = [f for f in new.dataframe if list(f.value) == list(review_row({}))]
        assert len(compact) == (3 if sparse else 11)
        details = [f for f in new.dataframe if list(f.value) != list(review_row({}))]
        assert len(old.dataframe) == len(details) == (6 if sparse else 22)
        for a, b in zip(old.dataframe, details):
            pd.testing.assert_frame_equal(a.value, b.value, check_exact=True)
        assert len(old.get("download_button")) == len(new.get("download_button")) == (3 if sparse else 11)
        assert old.session_state["callback_order"] == new.session_state["callback_order"] == list(CALLBACKS)
