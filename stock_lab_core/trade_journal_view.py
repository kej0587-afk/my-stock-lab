"""매매일지 screen: buy/sell entry, 타점 record, round trips and the monthly discipline check.

Rendering never writes; only the save/cancel buttons insert rows. Nothing here changes a score,
gate, weight or amount of the app.
"""
from datetime import datetime

import pandas as pd

from stock_lab_core import trade_journal as tj
from stock_lab_core import trade_journal_store as store
from stock_lab_core.monthly_execution import KST

_FLASH = "_trade_journal_flash"
_REV = "_trade_journal_rev"


def _money(value, currency="KRW"):
    if value is None:
        return tj.UNKNOWN
    value = float(value)
    return f"${value:,.2f}" if currency == "USD" else f"{value:,.0f}원"


def _feedback(st, status, success):
    if status == "ok":
        st.session_state[_FLASH] = success
        st.session_state[_REV] = st.session_state.get(_REV, 0) + 1
        st.rerun()
    st.warning({"duplicate": "같은 식별번호의 기록이 이미 있습니다. 목록을 확인하세요.",
                "table_missing": "매매일지 저장 표가 아직 없습니다. 아래 SQL을 먼저 실행하세요."}
               .get(status, "저장 여부를 확인할 수 없습니다. 목록을 다시 확인하세요."))


def _auto_reference(rows, account, day, ticker, side):
    same = [r for r in rows if r.get("event") == "trade" and r.get("account") == account
            and r.get("trade_date") == day and r.get("ticker") == ticker and r.get("side") == side]
    return f"{day.replace('-', '')}-{ticker}-{'B' if side == '매수' else 'S'}{len(same) + 1}"


def _summary(st, rows, month):
    s = tj.monthly_discipline(rows, month)
    counts = s["buy_signal_counts"]
    cols = st.columns(4)
    cols[0].metric("매수", f"{s['buys']}건", help="이 달에 기록한 매수 건수")
    cols[1].metric("타점 매수", f"{counts['타점']}건")
    cols[2].metric("타점 외 매수", f"{counts['타점 외']}건",
                   help=f"타점 미확인 {counts['미확인']}건은 따로 셉니다")
    cols[3].metric("초단타 왕복", f"{s['short_term_round_trips']}회",
                   help=f"매수 후 {s['short_hold_days']}일 안에 판 경우 (같은 날 = 0일)")
    table = [{"구분": label, "왕복": g["round_trips"], "초단타": g["short_term"],
              "실현손익(원)": _money(g["pnl_krw"]) + (f" · 미확인 {g['pnl_krw_missing']}건 제외" if g["pnl_krw_missing"] else "")}
             for label, g in s["by_buy_signal"].items() if g["round_trips"]]
    if table:
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    past = tj.history_by_month(rows).get(month)
    if past:
        st.caption(f"가져온 지난 거래(위 숫자와 별도): 거래한 날 {past['days']}일 · 매수 {past['buy_lines']}줄 · "
                   f"매도 {past['sell_lines']}줄 · 실현손익 {_money(past['realized_krw'])}")
    if s["unmatched_sells"]:
        st.caption(f"매도 {s['unmatched_sells']}건은 앞선 매수 기록이 없어 보유일수·손익을 계산하지 않았습니다 (일지 이전에 산 주식).")


def _form(st, rows, *, client, owner, accounts, monthly_rows, known):
    today = datetime.now(KST).date()
    prefix = f"trade_journal_{owner}_"
    a, b, c = st.columns(3)
    side = a.radio("구분", tj.SIDES, horizontal=True, key=prefix + "side")
    day = b.date_input("체결일", value=today, max_value=today, key=prefix + "date")
    account = c.selectbox("계좌", accounts, key=prefix + "account")
    a, b = st.columns(2)
    choice = a.selectbox("종목", ["직접 입력", *sorted(known)],
                         format_func=lambda t: f"{known[t]} ({t})" if t in known else t, key=prefix + "pick")
    if choice == "직접 입력":
        ticker = b.text_input("종목코드 (예: SOXL, 418660.KS)", key=prefix + "ticker").strip().upper()
        name = ticker
    else:
        ticker, name = choice, known[choice]
    currency = st.radio("체결 통화", ["USD", "KRW"], horizontal=True, key=prefix + "currency",
                        index=1 if ticker.endswith((".KS", ".KQ")) else 0)
    if not ticker or not day:
        return
    signal = None
    if side == "매수":
        signal = tj.app_signal(ticker=ticker, trade_day=day.isoformat(), today=today.isoformat(), monthly_rows=monthly_rows)
        box = {"타점": st.success, "타점 외": st.error}.get(signal["state"], st.warning)
        box(f"앱 판정: **{signal['state']}** · {signal['source']} · {signal['detail']}")
    with st.form(prefix + side + currency + "form", clear_on_submit=True):
        a, b = st.columns(2)
        qty = a.number_input("수량", min_value=0.0, value=None, format="%.6f")
        price = b.number_input("체결단가", min_value=0.0, value=None, format="%.6f")
        fee = a.number_input("수수료 (체결 통화 · 모르면 비움)", min_value=0.0, value=None, format="%.4f")
        fx = fx_source = None
        if currency == "USD":
            fx = b.number_input("환율 (원/USD · 모르면 비움)", min_value=0.0, value=None, format="%.4f")
            fx_source = st.radio("환율 출처", tj.FX_SOURCES, horizontal=True,
                                 help="거래내역의 실제 적용 환율이면 '실제 적용', 그날 기준환율로 채웠으면 '기준환율'")
        paid = st.number_input("거래내역의 원화 금액 (선택 · 수수료 별도)", min_value=0, value=None)
        reason = ""
        if side == "매수" and signal and signal["state"] != "타점":
            reason = st.text_input("타점이 아닌데 사는 이유 (필수 · 한 줄)")
        ref = st.text_input("체결 식별번호 (비우면 자동)", help="같은 날 같은 종목을 여러 번 사고팔면 건마다 달라야 합니다")
        memo = st.text_input("메모")
        save = st.form_submit_button(f"{side} 기록 저장")
    if not save:
        return
    try:
        row = tj.prepare_trade(side=side, account=account, day=day.isoformat(), today=today, ticker=ticker, name=name,
                               quantity=qty, price=price, currency=currency, fee=fee, fx=fx or None,
                               fx_source=fx_source if fx else None, paid_krw=paid or None,
                               reference=ref.strip() or _auto_reference(rows, account, day.isoformat(), ticker, side),
                               memo=memo, signal=signal, off_signal_reason=reason)
    except ValueError as exc:
        st.warning(str(exc))
        return
    _feedback(st, store.insert(client, owner_email=owner, row=row), f"{ticker} {side} 기록을 저장했습니다.")


def _tables(st, rows):
    closed, open_lots, unmatched = tj.match_round_trips(rows)
    if closed:
        st.markdown("**매도 완료 (매수분과 짝지은 결과 · 먼저 산 것부터)**")
        st.dataframe(pd.DataFrame([{
            "매도일": c["sell_date"], "매수일": c["buy_date"], "계좌": c["account"], "종목": c["ticker"],
            "수량": float(c["quantity"]), "보유일수": c["holding_days"], "초단타": "예" if c["short_term"] else "",
            "매수 판정": c["buy_signal"], "손익": _money(c["pnl"], c["currency"]),
            "수익률": f"{float(c['pnl_pct']):+.2f}%" if c["pnl_pct"] is not None else tj.UNKNOWN,
            "원화 손익": _money(c["pnl_krw"]), "환율": c["fx_note"]} for c in reversed(closed)]),
            hide_index=True, width="stretch")
        st.caption("손익은 수수료를 뺀 값입니다. 수수료나 환율을 비워 둔 거래는 그 손익을 미확인으로 둡니다.")
    if open_lots:
        st.markdown("**아직 들고 있는 매수분 (일지에 기록한 것만)**")
        st.dataframe(pd.DataFrame([{"매수일": l["buy_date"], "계좌": l["account"], "종목": l["ticker"],
                                    "남은 수량": float(l["quantity"]), "매수가": _money(l["buy_price"], l["currency"]),
                                    "매수 판정": l["buy_signal"]} for l in open_lots]), hide_index=True, width="stretch")
    if unmatched:
        st.caption("앞선 매수 기록이 없는 매도: " + ", ".join(
            f"{u['row']['trade_date']} {u['row']['ticker']} {u['quantity']}주 ({u['reason']})" for u in unmatched))


def _cancel(st, rows, *, client, owner):
    trades = list(reversed(tj.active_trades(rows) + tj.active_history(rows)))
    trades.sort(key=lambda r: r["trade_date"], reverse=True)
    if not trades:
        return
    with st.expander("기록 취소 (원기록은 남고 취소 이력이 추가됩니다)"):
        pick = st.selectbox("취소할 기록", range(len(trades)), key=f"trade_journal_{owner}_undo",
                            format_func=lambda i: _label(trades[i]))
        with st.form(f"trade_journal_{owner}_undo_form"):
            note = st.text_input("취소 사유")
            submit = st.form_submit_button("선택한 기록 취소")
        if submit:
            try:
                payload = tj.cancellation(trades[pick], note, today=datetime.now(KST).date())
            except ValueError as exc:
                st.warning(str(exc))
                return
            _feedback(st, store.insert(client, owner_email=owner, row=payload), "취소 이력을 추가했습니다.")


def _label(r):
    if r.get("event") == "history":
        return (f"{r['trade_date']} · 가져온 기록 · {r['name']} · 매수 {r['buy_qty']} · 매도 {r['sell_qty']} · "
                f"{_money(r.get('realized_krw'))} · {r.get('broker') or ''}")
    return f"{r['trade_date']} · {r['side']} · {r['ticker']} · {r['quantity']}주 × {r['price']} · {r['reference']}"


def _history(st, rows, *, client, owner, accounts):
    months = tj.history_by_month(rows)
    if months:
        st.markdown("**가져온 지난 거래 (증권사 화면 기준 · 매수 당시 타점 미확인)**")
        st.dataframe(pd.DataFrame([{"월": m, "거래한 날": v["days"], "매수 줄": v["buy_lines"], "매도 줄": v["sell_lines"],
                                    "실현손익(원)": _money(v["realized_krw"]) + (f" · 미확인 {v['realized_missing']}건 제외" if v["realized_missing"] else "")}
                                   for m, v in reversed(list(months.items()))]), hide_index=True, width="stretch")
    with st.expander("지난 거래 가져오기 (CSV)"):
        st.caption("열: " + ", ".join(tj.HISTORY_COLUMNS) + " · 날짜는 2026-11-06 형식, 실현손익은 손실이면 음수. "
                   "가져온 줄은 손익 계산(매수·매도 짝짓기)에 쓰지 않고 월별 기록으로만 보여 줍니다.")
        account = st.selectbox("넣을 계좌", accounts, key=f"trade_journal_{owner}_hist_account")
        upload = st.file_uploader("CSV 파일", type=["csv"], key=f"trade_journal_{owner}_hist_file")
        if upload is None:
            return
        try:
            frame = pd.read_csv(upload, dtype=str).fillna("")
        except Exception:
            st.warning("CSV를 읽지 못했습니다.")
            return
        today = datetime.now(KST).date()
        prepared, errors = [], []
        for i, record in enumerate(frame.to_dict("records"), start=1):
            try:
                prepared.append(tj.prepare_history(record, account=account, today=today, sequence=i))
            except (ValueError, TypeError) as exc:
                errors.append(f"{i}행: {exc}")
        existing = {r.get("trade_key") for r in rows}
        new = [r for r in prepared if r["trade_key"] not in existing]
        st.write(f"읽은 줄 {len(frame)} · 가져올 줄 {len(new)} · 이미 있는 줄 {len(prepared) - len(new)} · 오류 {len(errors)}")
        if errors:
            st.warning("오류가 있는 줄은 가져오지 않습니다: " + "; ".join(errors[:10]))
        if new and st.button(f"{len(new)}줄 가져오기", key=f"trade_journal_{owner}_hist_save"):
            results = [store.insert(client, owner_email=owner, row=r) for r in new]
            ok = results.count("ok")
            if ok:
                _feedback(st, "ok", f"지난 거래 {ok}줄을 가져왔습니다." + (f" 실패 {len(results) - ok}줄." if ok < len(results) else ""))
            else:
                _feedback(st, results[0], "")


def render_trade_journal(st, *, client, owner, accounts, monthly_rows=None, known=None):
    accounts = sorted({str(a).strip() for a in (accounts or []) if str(a).strip()})
    with st.expander("📒 매매일지 · 매수·매도 기록과 타점 점검", expanded=False):
        if client is None or not owner:
            st.caption("로그인한 계정에서만 기록합니다.")
            return
        if not accounts:
            st.caption("계좌를 먼저 선택하세요.")
            return
        flash = st.session_state.pop(_FLASH, None)
        if flash:
            st.success(flash)
        rows, status = store.load_all(client, owner_email=owner)
        if status == "table_missing":
            from stock_lab_core.db_schema import get_trade_journal_create_sql
            st.warning("매매일지 저장 표가 아직 없습니다. Supabase SQL Editor에서 아래 SQL을 한 번 실행하세요.")
            st.code(get_trade_journal_create_sql(), language="sql")
            return
        if status != "ok":
            st.warning("매매일지를 읽지 못했습니다. 기록 미확인.")
            return
        st.caption("타점 = 오늘 월적립 '오늘 추가 가능액'이 0원보다 큰 종목 (앱의 기존 매수 판정 그대로). "
                   "타점이 아닌 매수도 저장되지만 이유를 남기고 '타점 외'로 집계합니다. "
                   f"보유 {tj.SHORT_HOLD_DAYS}일 미만 왕복은 초단타로 표시합니다.")
        months = sorted({r["month_key"] for r in tj.active_trades(rows)} | set(tj.history_by_month(rows)) | {datetime.now(KST).strftime("%Y-%m")}, reverse=True)
        month_key = f"trade_journal_{owner}_month"
        if st.session_state.get(month_key) not in (None, *months):
            # The selected month can lose its last row (cancel); fall back instead of keeping a stale value.
            del st.session_state[month_key]
        month = st.selectbox("점검할 달", months, key=month_key)
        _summary(st, rows, month)
        st.markdown("**새 기록**")
        _form(st, rows, client=client, owner=owner, accounts=accounts, monthly_rows=monthly_rows or [], known=known or {})
        _tables(st, rows)
        _history(st, rows, client=client, owner=owner, accounts=accounts)
        _cancel(st, rows, client=client, owner=owner)


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
