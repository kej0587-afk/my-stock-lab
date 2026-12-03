"""Explicit manual trade and plan forms. Rendering a form never writes a trade."""
from datetime import datetime
from hashlib import sha256
import json

import pandas as pd

from stock_lab_core import monthly_store
from stock_lab_core.monthly_execution import KST
from stock_lab_core.monthly_fills import active_fills, allocation_kind, cancellation, plans_at_close_of_day, prepare_fill


def _feedback(st, status, success):
    if status == "ok":
        st.session_state["_monthly_execution_flash"] = (status, success)
        st.session_state["_monthly_store_rev"] = st.session_state.get("_monthly_store_rev", 0) + 1
        st.rerun()
    else:
        st.warning({"duplicate": "동일한 기록 또는 계획 버전이 이미 있습니다. 목록을 다시 확인하세요.",
                    "nothing": "확정할 수 있는 계획이 없습니다."}.get(status, "저장 여부를 확인할 수 없습니다. 같은 식별번호로 확인하세요."))


def edit_plans(st, calc_rows, confirmed, plan_rows, *, client, owner, scope, month, decisions, types, summary):
    eligible = [r for r in calc_rows if not r.get("signal_unknown")]
    if not eligible:
        st.caption("기술적 타점을 계산한 뒤 종목별 월계획안을 편집할 수 있습니다.")
        return
    records = []
    for r in eligible:
        t = r["ticker"].upper()
        prev = confirmed.get(t) or {}
        records.append({"종목": r["name"], "티커": t, **summary.get(t, {}),
                        "월계획안(원)": round(prev.get("plan_krw", r["final_alloc"])), "기존 버전": prev.get("plan_version"), "매수 기록": False})
    identity = [[r["티커"], r["기존 버전"]] for r in records]
    identity.append(st.session_state.get("_monthly_store_rev", 0))
    version = sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:12]
    draft_key = f"monthly_plan_edits_{owner}_{scope}_{month}"
    draft = st.session_state.get(draft_key, {})
    refresh = st.button("편집표를 최신 계산값으로 다시 열기", key=draft_key+"_refresh",
                        help="저장 전 편집값과 행 선택을 지우고 현재 계산값을 불러옵니다.")
    if refresh or draft.get("version") != version:
        inputs = [{"ticker": r["ticker"].upper(), "holding_type": types[r["ticker"].upper()],
                   "multiplier": r.get("multiplier"), "tap_raw": r.get("tap_raw"),
                   "decision_code": (decisions.get(r["ticker"].upper()) or {}).get("decision_code")} for r in eligible]
        draft = {"version": version, "records": records, "inputs": inputs,
                 "asof": datetime.now(KST).isoformat(timespec="microseconds")}
        st.session_state[draft_key] = draft
    # Streamlit includes every displayed cell in the editor identity. A changing live weight must
    # not replace the widget between a click and the form submission that consumes that click.
    df = pd.DataFrame(draft["records"])
    if "amounts" in draft:
        df["월계획안(원)"] = df["티커"].map(draft["amounts"])
    st.caption(f"편집표 기준 {draft['asof'][:19].replace('T', ' ')} KST · 최신 실행 상한과 게이트는 월적립 계산 결과에서 확인하세요.")
    order = ["종목", "현재비중(%)", "목표비중(%)", "월계획안(원)", "계획 차감 집행액", "계획 외 집행액",
             "남은 계획액", "오늘 추가 가능액", "월적립 게이트", "매수 기록"]
    order = [c for c in order if c in df] + [c for c in df if c not in order]
    with st.form(f"monthly_draft_{owner}_{scope}_{month}_{version}", enter_to_submit=False):
        edited = st.data_editor(df, disabled=[c for c in df if c not in ("월계획안(원)", "매수 기록")], column_order=order, hide_index=True, width="stretch",
                                column_config={"월계획안(원)": st.column_config.NumberColumn(min_value=0, step=1, required=True)},
                                key=f"monthly_editor_{owner}_{scope}_{month}_{version}_{draft['asof']}")
        st.caption("편집 중인 금액은 임시안입니다. 확정하면 이 계좌 범위의 새 월계획 버전으로 저장합니다. 오늘의 게이트와 실행 상한은 별도로 계산합니다.")
        open_book = st.form_submit_button("선택 종목 매수 기록 열기")
        submitted = st.form_submit_button("이번 달 계획 확정" if not confirmed else "수정 월계획 새 버전으로 확정")
    if open_book:
        draft["amounts"] = dict(zip(edited["티커"], edited["월계획안(원)"]))
        st.session_state[draft_key] = draft
        picked = edited.loc[edited["매수 기록"], "티커"]
        if len(picked) == 1:
            return picked.iloc[0]
        st.info("표의 매수 기록 열에서 종목 하나를 선택하세요.")
        return
    if submitted:
        values = dict(zip(edited["티커"], edited["월계획안(원)"]))
        amounts = pd.to_numeric(edited["월계획안(원)"], errors="coerce")
        if amounts.isna().any() or (amounts < 0).any() or (amounts > 999999999999).any():
            st.warning("종목별 원화 계획액을 확인하세요.")
            return
        selected = [dict(r, final_alloc=values[r["ticker"]]) for r in draft["inputs"]]
        count, status = monthly_store.confirm_plan(client, owner_email=owner, account_scope=scope, month_key=month,
                                                  rows=selected, existing=plan_rows)
        _feedback(st, status, f"{count}종목의 월계획을 새 버전으로 확정했습니다.")


def _active_groups(rows, month):
    return [r for scope in sorted({r["account_scope"] for r in rows})
            for r in active_fills(rows, account_scope=scope, month_key=month)]


def _fill_form(st, *, client, owner, scope, accounts, day, known, plans, prefix):
    account = st.selectbox("실제 체결 계좌", accounts, key=prefix+"account")
    tick = st.selectbox("종목 검색 또는 직접 입력", ["직접 입력", *sorted(known)],
                        format_func=lambda t: f"{known[t]} ({t})" if t in known else t, key=prefix+"ticker")
    if tick == "직접 입력":
        tick = st.text_input("종목코드 (예: AMZN, 418660.KS)", key=prefix+"manual").strip().upper()
        name = st.text_input("실제 종목명", key=prefix+"name")
    else:
        name = known[tick]
    versions = {r["plan_version"]:r for r in plans_at_close_of_day(plans, account_scope=scope, ticker=tick, day=day)}
    version = st.selectbox("거래 당시 대응 계획", [None, *versions], format_func=lambda v: "계획 외 매수" if v is None
                           else f"승인 v{v} · {versions[v]['plan_krw']:,.0f}원", key=prefix+tick+"version")
    currency = st.radio("체결 통화", ["KRW","USD"], horizontal=True, key=prefix+"currency")
    with st.form(prefix+tick+currency+"fill"):
        a,b = st.columns(2)
        qty = a.number_input("실제 매수수량", min_value=0.0, value=None, format="%.6f")
        price = b.number_input("체결단가", min_value=0.0, value=None, format="%.6f")
        fee = a.number_input("수수료 (체결 통화·선택)", min_value=0.0, value=None, format="%.4f")
        fx = b.number_input("실제 적용 환율 (원/USD)", min_value=0.0, value=None, format="%.4f") if currency == "USD" else None
        paid = st.number_input("거래내역 원화 체결원금 (선택 · 수수료 별도)", min_value=0, value=None)
        ref = st.text_input("체결 식별번호 (같은 계좌·날짜·종목의 각 체결마다 하나)")
        memo = st.text_input("메모 또는 정정한 원거래 식별번호")
        st.caption("수량 × 단가를 원화로 환산합니다. 거래내역의 원화 체결원금을 입력하면 그 금액을 사용합니다. 수수료는 별도 보존합니다.")
        save = st.form_submit_button("실제 매수 기록 저장")
    if save:
        try:
            payload = prepare_fill(account_scope=scope, account=account, day=day, today=datetime.now(KST).date(),
                                   ticker=tick, name=name, quantity=qty, price=price, currency=currency, fee=fee,
                                   fx=fx, paid_krw=paid, reference=ref, memo=memo, plan=versions.get(version))
        except ValueError as exc:
            st.warning(str(exc))
            return
        _feedback(st, monthly_store.record_execution(client, owner_email=owner, **payload), "실제 매수 기록을 저장했습니다.")


def render_book_without_allocation(st, execution_context):
    """Recording a completed fill does not depend on having a positive monthly budget or target."""
    store = (execution_context or {}).get("store") or {}
    if store.get("client") is None or not store.get("owner_email"):
        return
    from stock_lab_core.monthly_execution import kst_month_key
    scope = monthly_store.storage_scope(store.get("accounts"))
    opts = dict(owner_email=store["owner_email"], account_scope=scope, month_key=kst_month_key())
    plans, pstat = monthly_store.load_month(store["client"], monthly_store.PLANS, **opts)
    executions, estat = monthly_store.load_month(store["client"], monthly_store.EXECUTIONS, **opts)
    if pstat == estat == "ok":
        render_fill_book(st, store=store, calc_rows=[], current_month=opts["month_key"], plan_rows=plans, exec_rows=executions)
    else:
        st.warning("매수 장부 조회 미확인")


def render_fill_book(st, *, store, calc_rows, current_month, plan_rows, exec_rows, selected_ticker=None):
    client, owner = store["client"], store["owner_email"]
    accounts = sorted(set(store.get("accounts") or []))
    if not accounts:
        st.caption("실제 체결 계좌를 먼저 선택하세요.")
        return
    scope = monthly_store.storage_scope(accounts)
    prefix = f"monthly_book_{owner}_{scope}_"
    today = datetime.now(KST).date()
    date_value = st.date_input("매수일 · 조회할 장부의 월", value=today, max_value=today, key=prefix+"date")
    if not date_value:
        return
    day = date_value.isoformat()
    month = day[:7]
    if month != current_month:
        plan_rows, pstatus = monthly_store.load_month(client, monthly_store.PLANS, owner_email=owner, account_scope=scope, month_key=month)
        exec_rows, estatus = monthly_store.load_month(client, monthly_store.EXECUTIONS, owner_email=owner, account_scope=scope, month_key=month)
        if pstatus != "ok" or estatus != "ok":
            st.warning("해당 월 장부를 조회하지 못했습니다. 실제매수액 미확인.")
            return
    extra, status = monthly_store.fills_in_other_scopes(client, owner_email=owner, accounts=accounts, account_scope=scope, month_key=month)
    if status != "ok":
        st.warning("다른 계좌 선택 범위에 저장한 체결 조회 실패 · 전체 실제매수액 미확인")
        return
    fills = _active_groups([*exec_rows, *extra], month)
    totals = {}
    for row in fills:
        kind = allocation_kind(row)
        totals[kind] = totals.get(kind, 0) + row["amount_krw"]
    st.write(f"{month} 실제 매수원금 {sum(totals.values()):,.0f}원 · 승인 계획 {totals.get('승인 계획',0):,.0f}원 · "
             f"계획 외 {totals.get('계획 외',0):,.0f}원 · 기존 임시계획 기록 {totals.get('기존 임시계획',0):,.0f}원")
    if fills:
        st.dataframe(pd.DataFrame([{"일자":r["exec_date"], "종목":r["ticker"], "계좌":(r.get("conditions") or {}).get("fill_account") or "개별 계좌 미기록",
                                   "계획 범위":r["account_scope"], "구분":allocation_kind(r), "승인 버전":r.get("plan_version"),
                                   "체결원금(원)":r["amount_krw"], **{label:(r.get("conditions") or {}).get(k)
                                   for k,label in (("quantity","수량"),("price","단가"),("currency","통화"),("fee","수수료"),
                                   ("fx","환율"),("reference","식별번호"),("memo","메모"))}} for r in fills]), hide_index=True, width="stretch")
    known = {r["ticker"]:r["name"] for r in calc_rows}
    if selected_ticker in known:
        st.session_state[prefix+day+"ticker"] = selected_ticker
        st.session_state[prefix+"open"] = True
    with st.expander("계획 내·외 실제 매수 입력", expanded=st.session_state.get(prefix+"open", False)):
        _fill_form(st, client=client, owner=owner, scope=scope, accounts=accounts, day=day, known=known, plans=plan_rows, prefix=prefix+day)
    if fills:
        with st.expander("기록 취소·정정 이력"):
            choices = {r["exec_key"]:r for r in fills if r.get("exec_key")}
            choice = st.selectbox("원거래", list(choices), format_func=lambda k: f"{choices[k]['exec_date']} · {choices[k]['ticker']} · "
                                  f"{choices[k]['amount_krw']:,.0f}원 · {(choices[k].get('conditions') or {}).get('reference') or choices[k].get('id')}",
                                  key=prefix+month+"undo_pick")
            with st.form(prefix+month+"undo"):
                note = st.text_input("취소 사유")
                submit = st.form_submit_button("선택한 기록의 취소 이력 추가")
            if submit and choice:
                try:
                    payload = cancellation(choices[choice], note)
                except ValueError as exc:
                    st.warning(str(exc))
                else:
                    _feedback(st, monthly_store.record_execution(client, owner_email=owner, **payload), "원거래를 보존하고 취소 이력을 추가했습니다.")
            st.caption("정정은 원기록을 취소한 뒤 새 식별번호로 올바른 거래를 입력하고 메모에 원거래 번호를 남깁니다.")
    cancelled = [r for r in [*exec_rows,*extra] if (r.get("conditions") or {}).get("event") == "cancel"]
    if cancelled:
        with st.expander("취소된 원거래와 사유"):
            originals = {r.get("exec_key"):r for r in [*exec_rows,*extra]}
            for r in cancelled:
                orig = originals.get(r["conditions"].get("original")) or {}
                st.write(f"{r['exec_date']} · {r['ticker']} · {r['amount_krw']:,.0f}원 · 원기록 {(orig.get('conditions') or {}).get('reference') or orig.get('id')} · {r['conditions'].get('memo','')}")


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
