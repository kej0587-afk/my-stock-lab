"""Remove only reviewed measurement calls for immutable older app contracts."""
import ast
from copy import deepcopy


def before_report_timing(node):
    from tests.leveraged_view_ast_contract import before_leveraged_product_view
    node = before_leveraged_product_view(node)
    from tests.guard_input_ast_contract import before_guard_input_repair
    node = before_guard_input_repair(node)
    if node.name not in {'render_today_market_memo_panel', '_collect_today_report_context'}:
        return node

    # The top action drives the same generation branch as the original settings button.
    node = deepcopy(node)
    if node.name == "render_today_market_memo_panel":
        top_action = ast.parse('''generate_now = st.button("새 시황 생성", key="today_market_memo_generate_now",
    disabled=report_build["restart_required"], type="primary",
    help="현재 설정으로 자동 뉴스픽을 생성합니다. 오늘 종목 점검은 별도로 계산합니다.")
if generate_now:
    st.info("새 시황 생성 중입니다. 아래 저장본은 직전 생성시각 기준입니다.")''').body
        position = next((i for i, stmt in enumerate(node.body)
                         if ast.dump(stmt) == ast.dump(top_action[0])), None)
        if position is not None:
            assert ast.dump(node.body[position + 1]) == ast.dump(top_action[1])
            board = ast.parse("from stock_lab_core.kr_intraday_board import render_kr_intraday_board\nrender_kr_intraday_board()").body
            if ast.dump(node.body[position + 2]) == ast.dump(board[0]):
                assert ast.dump(node.body[position + 3]) == ast.dump(board[1])
                del node.body[position + 2:position + 4]
            del node.body[position:position + 2]
            branches = [stmt for stmt in ast.walk(node) if isinstance(stmt, ast.If)
                        and ast.unparse(stmt.test) == "auto_generate or generate_now"]
            assert len(branches) == 1
            branches[0].test = ast.Name(id="auto_generate", ctx=ast.Load())

    class Restore(ast.NodeTransformer):
        # Reviewed 2026-11-29 display-only opt-in: the generating-state interim summary.
        # Its imports, placeholder, callback and on_prices_ready keyword never reach decisions.
        INTERIM_STATEMENTS = {"interim_slot = st.empty()",
                              "_previous_label = last_complete_label(st.session_state)"}

        def visit_arguments(self, value):
            if node.name == '_collect_today_report_context' and value.kwonlyargs and value.kwonlyargs[-1].arg == 'on_prices_ready':
                assert ast.unparse(value.kw_defaults[-1]) == 'None'
                value.kwonlyargs.pop()
                value.kw_defaults.pop()
            return value

        def visit_Assign(self, value):
            if ast.unparse(value) in self.INTERIM_STATEMENTS:
                return None
            return self.generic_visit(value)

        def visit_FunctionDef(self, value):
            if value.name == '_show_interim':
                assert ast.unparse(value.body[-1]) == 'interim_slot.markdown(interim_summary_markdown(partial, _previous_label))'
                return None
            return self.generic_visit(value)

        def visit_keyword(self, value):
            if value.arg == 'on_prices_ready':
                assert ast.unparse(value.value) in {'on_prices_ready', '_show_interim'}
                return None
            return value

        def visit_ImportFrom(self, value):
            if value.module in {'stock_lab_core.report_interim', 'stock_lab_core.report_latest'} and \
                    [x.name for x in value.names] in (['interim_summary_markdown'], ['last_complete_label']):
                return None
            if value.module == 'stock_lab_core.report_generation_performance':
                assert all(x.asname is None and x.name in {'render_generation_timing', 'generation_measurement',
                                     'set_report_stage', 'component', 'report_degraded'} for x in value.names)
                return None
            return value

        def visit_Expr(self, value):
            call = value.value
            if isinstance(call, ast.Call) and ast.unparse(call.func) in {'set_report_stage', 'report_degraded', 'render_generation_timing'}:
                allowed = {f"set_report_stage('{stage}')" for stage in ('flow_snapshot', 'macro_official', 'news', 'calculations', 'assembly', 'persistence')}
                allowed |= {f"report_degraded('{reason}')" for reason in ('flow_snapshot_unavailable', 'event_rows_unavailable',
                    'assembly_legacy_arguments', 'assembly_minimal_data', 'assembly_notice_only', 'report_context_unavailable')}
                allowed.add('render_generation_timing(st, st.session_state, saved_report)')
                assert ast.unparse(call) in allowed
                return None
            return self.generic_visit(value)

        def visit_Call(self, value):
            # Reviewed report-only observation opt-in; do not relax decisions or
            # replace the immutable older app baseline.
            if node.name == '_collect_today_report_context' and ast.unparse(value.func) == 'collect_report_context':
                opt_in = [kw for kw in value.keywords if kw.arg == 'include_company_prices']
                assert len(opt_in) <= 1
                for kw in opt_in:
                    assert isinstance(kw.value, ast.Constant) and kw.value.value is True
                    value.keywords.remove(kw)
            if ast.unparse(value.func) == 'component':
                assert ast.unparse(value.args[0]) in {'load_credit_spread', 'load_investor_flow_evidence',
                    'collect_public_flow_backfill', 'load_public_market_evidence', 'update_report_history'}
                value.func, value.args = value.args[0], value.args[1:]
            return self.generic_visit(value)

        def visit_If(self, value):
            if ast.unparse(value.test) == 'auto_generate':
                for i, stmt in enumerate(value.body):
                    if isinstance(stmt, ast.With) and any(isinstance(item.context_expr, ast.Call)
                        and ast.unparse(item.context_expr.func) == 'generation_measurement' for item in stmt.items):
                        assert ast.unparse(value.body[i + 1]) == 'st.rerun()'
                        matching = [item for item in stmt.items if ast.unparse(item.context_expr.func) == 'generation_measurement']
                        assert len(matching) == 1
                        item = matching[0]
                        assert item.optional_vars is None
                        expected = "generation_measurement(st.session_state, entrypoint=__file__, script_started=SCRIPT_RUN_STARTED, options={'include_market_rss': include_market_rss, 'include_watch_rss': include_rss_news, 'categories': list(selected_market_story_categories), 'per_category': market_story_per_category, 'watch_news_limit': max_news_targets, 'summary_count': len(memo_summary_df)})"
                        callback = [kw for kw in item.context_expr.keywords if kw.arg == 'on_failure']
                        if callback:
                            assert len(callback) == 1 and ast.unparse(callback[0].value) == 'st.rerun'
                            item.context_expr.keywords.remove(callback[0])
                        assert ast.dump(item.context_expr) == ast.dump(ast.parse(expected, mode='eval').body)
                        stmt.body.append(value.body.pop(i + 1))
                        stmt.items = [item for item in stmt.items if ast.unparse(item.context_expr.func) != 'generation_measurement']
                        break
            return self.generic_visit(value)

    return Restore().visit(deepcopy(node))
