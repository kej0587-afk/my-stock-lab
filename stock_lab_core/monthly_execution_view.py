"""Monthly plan / executed / executable panel (C-6/C-11 step 3, 2026-11-26).

Rendered under the monthly calculator. Nothing is written without an explicit click: "이번 달 계획 확정" inserts
a new plan version, "집행 기록" inserts one execution record. Showing ③ never changes ②.
"""

import pandas as pd

from stock_lab_core.formatters import clean_float
from stock_lab_core.monthly_execution import (STD_APP_RATE, STD_EXCESS, STD_EXECUTED, STD_OPEN, STD_PLAN,
                                              STD_TODAY, STD_WAIT, TYPE_LABELS, active_confirmed_plan,
                                              executed_by_ticker, four_amounts, holding_type,
                                              kst_month_key, monthly_gate, standard_amounts)
from stock_lab_core.monthly_execution import TYPE_STOCK
try:  # pilot symbols; an older loaded module (auto-deploy before Reboot) simply keeps C1
    from stock_lab_core.monthly_execution import CORE_STOCK_PILOT_TICKERS, TYPE_CORE_STOCK
except ImportError:
    CORE_STOCK_PILOT_TICKERS, TYPE_CORE_STOCK = frozenset(), "core_stock"
try:
    from stock_lab_core.monthly_execution import CORE_STOCK_PREVIEW_TICKERS
except ImportError:
    CORE_STOCK_PREVIEW_TICKERS = frozenset()
PREVIEW_COLUMN = "시범 ③ 미리보기(미적용)"
from stock_lab_core import monthly_store
from stock_lab_core.rebalance_multiplier import PROFIT_TAKE_EXCLUSION_TEXT, core_storm_share_note


def _fmt(value):
    return "미확인" if value is None else f"{value:,.0f}원"


def _shortfall_krw(row, total_asset):
    target = clean_float(row.get("목표비중"), float("nan"))
    current = clean_float(row.get("현재비중"), float("nan"))
    total = clean_float(total_asset, float("nan"))
    if not all(map(lambda v: v == v, (target, current, total))) or total <= 0:
        return None
    return max(0.0, (target - current) / 100.0 * total)


def build_execution_rows(calc_rows, holdings_table, *, total_asset, cash_krw, gate_reader, decisions,
                         confirmed, executed, executed_status):
    """Pure assembly of the four amounts per ticker (also used by tests)."""
    by_ticker = {}
    if isinstance(holdings_table, pd.DataFrame) and "티커" in holdings_table:
        by_ticker = {str(r.get("티커", "")).upper(): r for _, r in holdings_table.iterrows()}
    cash_left = cash_krw
    out = []
    for r in calc_rows:
        ticker = str(r.get("ticker", "")).upper()
        htype = holding_type(r.get("bucket"), r.get("is_etf"))
        conf = confirmed.get(ticker)
        if conf is not None:
            plan_krw, plan_src, version = float(conf.get("plan_krw") or 0.0), f"확정 v{conf.get('plan_version')}", conf.get("plan_version")
        elif r.get("signal_unknown"):
            plan_krw, plan_src, version = None, "신호 미확인", None
        else:
            plan_krw, plan_src, version = float(r.get("final_alloc") or 0.0), "임시(미확정)", None
        gate = (gate_reader(ticker) if gate_reader else None) or {}
        allowed, gate_text = monthly_gate(htype, gate.get("state"), gate.get("reason"), gate.get("core_exception"))
        pilot = gate.get("core_stock")
        if htype == TYPE_STOCK and ticker in CORE_STOCK_PILOT_TICKERS and isinstance(pilot, dict) and gate.get("state"):
            # Core-stock pilot (AMZN only): replaces C1 for the monthly ③; the Today gate itself is unchanged.
            htype, allowed, gate_text = TYPE_CORE_STOCK, pilot.get("allowed"), f"정기적립 시범 · {pilot.get('reason')}"
        if r.get("signal_unknown") and conf is not None:
            allowed, gate_text = False, "신호 미확인 · 데이터확인 (확정 계획은 보존, 신호 복구 후 재평가)"
        exec_amt = executed.get(ticker, 0.0) if executed_status == "ok" else None
        shortfall = _shortfall_krw(by_ticker.get(ticker, {}), total_asset)
        amounts = four_amounts(plan_krw=plan_krw, executed_krw=exec_amt,
                               shortfall_krw=shortfall,
                               gate_allowed=allowed, sizing=gate.get("sizing"), cash_krw=cash_left)
        preview = None
        if htype == TYPE_STOCK and ticker in CORE_STOCK_PREVIEW_TICKERS and ticker not in CORE_STOCK_PILOT_TICKERS:
            # Display only: the same inputs with the pilot gate; ③, cash_left and records are untouched.
            if isinstance(pilot, dict) and gate.get("state") and not (r.get("signal_unknown") and conf is not None):
                p_amounts = four_amounts(plan_krw=plan_krw, executed_krw=exec_amt, shortfall_krw=shortfall,
                                         gate_allowed=pilot.get("allowed"), sizing=gate.get("sizing"),
                                         cash_krw=cash_left)
                preview = {"executable": p_amounts["executable"], "limit": p_amounts["limit"],
                           "reason": pilot.get("reason")}
            else:
                preview = {"executable": None, "limit": "시범 게이트 미확인", "reason": "오늘점검 시범 게이트 없음"}
        if amounts["executable"] is not None and cash_left is not None:
            cash_left = max(0.0, cash_left - amounts["executable"])
        if r.get("profit_take_excluded"):
            plan_note = PROFIT_TAKE_EXCLUSION_TEXT
        else:
            plan_note = core_storm_share_note(decisions.get(ticker)) if float(r.get("multiplier") or 0.0) > 0 else ""
        out.append({"ticker": ticker, "name": r.get("name", ticker), "type": htype, "plan_src": plan_src,
                    "plan_note": plan_note, "shortfall": shortfall,
                    "plan_version": version, "gate_text": gate_text, "signal_key": gate.get("signal_key"),
                    "decision_code": (decisions.get(ticker) or {}).get("decision_code"), "pilot_preview": preview,
                    **amounts})
    return out


SUMMARY_SLOT_KEY = "_monthly_summary_slot"


def _fill_top_summary(st, rows, *, executed_status, month_key, scope):
    """Phones first (2026-11-27): the key monthly amounts also appear at the top of 자산 현황 in the same run."""
    slot = st.session_state.pop(SUMMARY_SLOT_KEY, None)
    if slot is None:
        return
    from stock_lab_core.monthly_execution import STD_EXECUTED, STD_OPEN, STD_PLAN, STD_TODAY, monthly_totals
    totals = monthly_totals(rows, executed_status=executed_status)
    if not totals:
        return
    parts = " · ".join(f"{name} {totals[name]}" for name in (STD_PLAN, STD_EXECUTED, STD_OPEN, STD_TODAY))
    try:  # a slot left from another page's run must never break the calculator
        slot.markdown(f"**이번 달 월적립** ({month_key} · 계좌 범위 {scope}) · {parts}  \n"
                      "종목별 금액과 게이트는 아래 ‘💰 월 적립 리밸런싱 계산기’에 있습니다.")
    except Exception:
        pass


def render_monthly_execution_panel(st, plan, holdings_table, *, total_asset, cash_krw, gate_reader, decisions,
                                   store):
    """store: {"client", "owner_email", "accounts"} or None (demo / no client: plan 임시, executed 미확인)."""
    month_key = kst_month_key()
    scope = monthly_store.storage_scope((store or {}).get("accounts"))
    client = (store or {}).get("client")
    owner = (store or {}).get("owner_email")
    if client is not None and owner:
        plan_rows, plan_status = monthly_store.load_month(client, monthly_store.PLANS, owner_email=owner,
                                                          account_scope=scope, month_key=month_key)
        exec_rows, exec_status = monthly_store.load_month(client, monthly_store.EXECUTIONS, owner_email=owner,
                                                          account_scope=scope, month_key=month_key)
    else:
        plan_rows, plan_status, exec_rows, exec_status = [], "no_client", [], "no_client"
    confirmed = active_confirmed_plan(plan_rows, account_scope=scope, month_key=month_key) if plan_status == "ok" else {}
    executed = executed_by_ticker(exec_rows, account_scope=scope, month_key=month_key)
    rows = build_execution_rows(plan["rows"], holdings_table, total_asset=total_asset, cash_krw=cash_krw,
                                gate_reader=gate_reader, decisions=decisions, confirmed=confirmed,
                                executed=executed, executed_status=exec_status)

    if plan_status == "error":
        for row in rows:
            row.update(plan=None, executable=None, remaining=None, limit="승인 계획 조회 미확인")
    _fill_top_summary(st, rows, executed_status=exec_status, month_key=month_key, scope=scope)
    st.markdown("#### 🧾 이번 달 월계획액 · 누적 집행기록액 · 오늘 추가 가능액")
    flash = st.session_state.pop("_monthly_execution_flash", None)
    if flash:
        (st.success if flash[0] == "ok" else st.warning)(flash[1])
    st.caption(f"{month_key} (KST) · 계좌 범위 {scope} · 계획 차감 집행액은 승인 계획 집행과 기존 임시계획 기록의 합계입니다.")
    if plan_status == "table_missing" or exec_status == "table_missing":
        st.warning("월적립 계획·집행 저장 테이블이 아직 없습니다. 계획은 임시 계산이고 집행은 미확인입니다.")
        with st.expander("월적립 계획·집행 저장 테이블 SQL (Supabase SQL Editor에서 한 번 실행)"):
            from stock_lab_core.db_schema import get_monthly_dca_create_sql
            st.code(get_monthly_dca_create_sql(), language="sql")
    elif plan_status == "error" or exec_status == "error":
        st.warning("저장된 계획·집행 기록을 읽지 못했습니다. 집행은 미확인으로 표시합니다.")
    table = []
    for r in rows:
        std = standard_amounts(r, executed_status=exec_status)
        table.append({"자산명": r["name"], "유형": TYPE_LABELS.get(r["type"], r["type"]),
                      STD_PLAN: std[STD_PLAN], STD_EXECUTED: std[STD_EXECUTED], STD_OPEN: std[STD_OPEN],
                      STD_TODAY: std[STD_TODAY], STD_WAIT: std[STD_WAIT], STD_EXCESS: std[STD_EXCESS],
                      STD_APP_RATE: std[STD_APP_RATE], "월적립 게이트": r["gate_text"],
                      "계획 메모": r.get("plan_note") or "-"})
        if r.get("pilot_preview") is not None:
            pv = r["pilot_preview"]
            table[-1][PREVIEW_COLUMN] = f"{_fmt(pv.get('executable'))} · {pv.get('limit') or '-'} · {pv.get('reason') or '-'}"
    if any(PREVIEW_COLUMN in row for row in table):
        for row in table:
            row.setdefault(PREVIEW_COLUMN, "-")
        st.caption(f"‘{PREVIEW_COLUMN}’은 코어 개별주 정기적립 시범(AMZN) 기준으로 같은 입력을 계산한 참고값입니다. "
                   f"‘{STD_TODAY}’과 집행 기록에는 반영되지 않습니다(활성화는 별도 승인).")
    with st.expander("월계획·대기·초과·집행률 전체 근거", expanded=not bool(client and owner)):
        st.dataframe(pd.DataFrame(table), width='stretch', hide_index=True)

    if client is None or not owner or plan_status != "ok" or exec_status != "ok":
        return rows
    from stock_lab_core.monthly_fill_view import edit_plans, render_fill_book
    from stock_lab_core.monthly_fills import active_fills, allocation_kind
    outside = {}
    for fill in active_fills(exec_rows, account_scope=scope, month_key=month_key):
        if allocation_kind(fill) == "계획 외":
            outside[fill["ticker"]] = outside.get(fill["ticker"], 0) + fill["amount_krw"]
    holding_weights = {r["티커"]: r.get("현재비중") for r in holdings_table.to_dict("records")} if isinstance(holdings_table, pd.DataFrame) else {}
    by_ticker = {r["ticker"]: r for r in plan["rows"]}
    summary = {}
    for r in rows:
        t = r["ticker"]
        std = standard_amounts(r, executed_status=exec_status)
        summary[t] = {"보유·배분 상태": ("미보유" if not by_ticker[t].get("qty") else "보유") + " · " + str(by_ticker[t].get("status") or "미확인"),
                      "현재비중(%)": holding_weights.get(t), "목표비중(%)": by_ticker[t].get("target_w"),
                      "월계획액": std[STD_PLAN], "계획 차감 집행액": std[STD_EXECUTED], "계획 외 집행액": _fmt(outside.get(t, 0)),
                      "남은 계획액": std[STD_OPEN], "오늘 추가 가능액": std[STD_TODAY], "월적립 게이트": r["gate_text"]}
    selected_ticker = edit_plans(st, plan["rows"], confirmed, plan_rows, client=client, owner=owner, scope=scope, month=month_key,
               decisions=decisions, types={r["ticker"]: r["type"] for r in rows}, summary=summary)
    render_fill_book(st, store=store, calc_rows=plan["rows"], current_month=month_key, plan_rows=plan_rows,
                     exec_rows=exec_rows, selected_ticker=selected_ticker)
    from stock_lab_core.trade_journal_view import render_trade_journal
    render_trade_journal(st, client=client, owner=owner, accounts=(store or {}).get("accounts"), monthly_rows=rows,
                         known={r["ticker"]: r.get("name", r["ticker"]) for r in plan["rows"]})
    return rows


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
