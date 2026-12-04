"""Money-flow radar view: long-term core candidate comparison.

Reuses existing loaders passed in by app.py (price history, Yahoo info reader,
ETF holdings, today-check results). It never writes target weights, scores,
gates or orders.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pandas as pd

from stock_lab_core.etf_expense_disclosures import issuer_expense

from stock_lab_core import core_candidates as cc

RESULT_KEY = "core_candidate_result"
KST = timezone(timedelta(hours=9))


def _pct(v, digits=1, sign=False):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "미확인"
    return f"{v * 100:{'+' if sign else ''}.{digits}f}%"


def _pp(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "미확인"
    return f"{v * 100:+.1f}%p"


def _num(v, digits=2):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "미확인"
    return f"{v:.{digits}f}"


def _money(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "미확인"
    return f"${v / 1e6:,.0f}M"


def expense_from_info(info):
    """Yahoo fund metadata → expense ratio in percent points, else None."""
    if not isinstance(info, dict):
        return None
    net = cc._f(info.get("netExpenseRatio"))
    if net is not None and 0 <= net < 5:
        return net
    annual = cc._f(info.get("annualReportExpenseRatio"))
    if annual is not None and 0 <= annual < 0.05:
        return annual * 100
    return None


def holdings_target_weights(holdings_table):
    """Saved target weights per ticker (percent), read-only."""
    weights, names, held = {}, {}, set()
    if holdings_table is None or getattr(holdings_table, "empty", True) or "티커" not in holdings_table.columns:
        return weights, names, held
    for _, row in holdings_table.iterrows():
        t = str(row.get("티커", "") or "").strip().upper()
        if not t or t in {"KRW", "USD", "현금"}:
            continue
        w = cc._f(row.get("목표비중"))
        if w is not None:
            weights[t] = weights.get(t, 0.0) + w
        names[t] = str(row.get("자산명", "") or t)
        value = cc._f(row.get("원화환산")) or 0.0
        qty = cc._f(row.get("보유량")) or 0.0
        if value > 0 or qty > 0:
            held.add(t)
    return weights, names, held


def compute(candidates, *, holdings_table, load_histories, read_info, load_holdings, add_pct, with_holdings=True):
    target, names, held = holdings_target_weights(holdings_table)
    tickers = list(dict.fromkeys([cc.BENCHMARK, *candidates, *target]))
    frames = load_histories(tickers) or {}
    frames = {t: f for t, f in frames.items() if f is not None and not getattr(f, "empty", True)}
    expense, aum, expense_status, expense_source = {}, {}, {}, {}
    for t in candidates:
        info = read_info(t)
        expense[t] = expense_from_info(info)
        if expense[t] is not None:
            stale_at = str((info or {}).get("__stale_fetched_at") or "") if isinstance(info, dict) else ""
            expense_source[t] = f"Yahoo 이전 자료 · {stale_at[:16].replace('T', ' ')} UTC" if stale_at else "Yahoo"
        else:
            disclosed = issuer_expense(t)
            if disclosed:
                expense[t] = disclosed["pct"]
                expense_source[t] = f"운용사 공시 · {disclosed['as_of']}"
            else:
                expense_status[t] = expense_missing_reason(info) + " · 운용사 공시값 미등록"
        aum[t] = cc._f((info or {}).get("totalAssets")) if isinstance(info, dict) else None
        if isinstance(info, dict) and info.get("longName"):
            names.setdefault(t, str(info.get("longName")))
    holdings = {}
    if with_holdings:
        etfs = [t for t in dict.fromkeys([*candidates, *target]) if "." not in t]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for t, snap in zip(etfs, pool.map(lambda s: _safe(load_holdings, s), etfs)):
                if snap:
                    holdings[t] = snap
    df, sims, meta = cc.build_core_candidate_table(
        frames, target_weights=target, names=names, candidates=candidates, expense=expense,
        holdings=holdings, add_pct=add_pct, held_tickers=tuple(held))
    if not df.empty:
        df["순자산"] = df["티커"].map(aum)
        df["보수출처"] = df["티커"].map(expense_source)
    meta.update(computed_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"), names=names,
                missing_frames=[t for t in tickers if t not in frames], with_holdings=with_holdings,
                expense_status=expense_status, expense_source=expense_source)
    return {"df": df, "sims": sims, "meta": meta}


INFO_STATUS_TEXT = {
    "rate_limited": "Yahoo 요청 제한",
    "error": "Yahoo 조회 오류",
    "no_data": "Yahoo 응답 없음",
}


def expense_missing_reason(info):
    """Why the expense ratio is unknown. Never substitutes a value."""
    if not isinstance(info, dict) or not info:
        return "정보 미수신"
    status = info.get("__fetch_status")
    if status:
        text = INFO_STATUS_TEXT.get(str(status), f"Yahoo {status}")
        remaining = cc._f(info.get("__cooldown_remaining"))
        if status == "rate_limited" and remaining is not None:
            minutes = max(1, math.ceil(remaining / 60))
            if info.get("__provider_called"):
                text += f"(이번 요청 429 응답 · 앱이 약 {minutes}분 대기)"
            else:
                text += f"(앞선 429로 앱이 요청을 멈춘 상태 · 약 {minutes}분 남음)"
        return text
    return "보수 항목 없음"


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None


def _fee_text(row):
    fee = row.get("운용보수")
    if fee is None or pd.isna(fee):
        return "미확인"
    source = row.get("보수출처")
    tag = (" (공시)" if isinstance(source, str) and source.startswith("운용사 공시")
           else " (이전 자료)" if isinstance(source, str) and source.startswith("Yahoo 이전 자료") else "")
    return f"{fee:.2f}%{tag}"


def table_view(df):
    rows = []
    for _, r in df.iterrows():
        rows.append({
            "티커": r["티커"], "적합성": r.get("적합성"), "보유": r.get("보유여부", ""),
            "운용대상": r.get("운용대상", ""),
            "RS 5일": _pp(r.get("RS5")), "RS 20일": _pp(r.get("RS20")), "RS 63일": _pp(r.get("RS63")),
            "중기추세": r.get("중기추세", "미확인"),
            "6개월": _pct(r.get("수익률6M"), sign=True), "1년": _pct(r.get("수익률1Y"), sign=True),
            "3년(연)": _pct(r.get("연환산3Y"), sign=True),
            "변동성 3년": _pct(r.get("변동성3Y")), "MDD 3년": _pct(r.get("MDD3Y")),
            "포트폴리오 상관": _num(r.get("포트폴리오상관")),
            "5% 비례편입 변동성": _pp(r.get("비례축소 변동성 변화")),
            "후보 위험기여": _pct(r.get("비례축소 후보 위험기여")),
            "운용보수": _fee_text(r),
            "거래대금(63일 중앙)": _money(r.get("거래대금중앙값")),
            "자료 신뢰도": r.get("자료신뢰도", ""), "기준일": r.get("기준일", ""),
        })
    return pd.DataFrame(rows)


def watch_reasons(row):
    """후보별로 바로 매수보다 관찰이 적절한 이유 (자료 기반)."""
    out = []
    tier = row.get("적합성")
    if tier == "판정 보류":
        out.append("장기 자료가 부족해 코어 판단 자체가 미확인")
    if tier == "위성 후보":
        out.append("업종·테마 집중 상품이라 코어 대체가 아닌 위성 비중으로만 검토")
    if tier == "코어 후보 · 추가 확인":
        out.append("코어 조건 중 일부(" + (cc._text(row.get("적합성근거")).split("; ", 1)[-1] or "추가 항목") + ") 확인 전")
    corr = row.get("포트폴리오상관")
    if corr is not None and not pd.isna(corr) and corr >= 0.7:
        out.append(f"현재 목표 포트폴리오와 주간 상관 {corr:.2f}로 분산 효과가 작음")
    rs63 = row.get("RS63")
    if rs63 is not None and not pd.isna(rs63) and rs63 >= 0.08:
        out.append(f"63일 상대강도 {rs63 * 100:+.1f}%p로 최근 강세가 커서 추격 위험 확인 필요")
    if row.get("중기추세") == "하락":
        out.append("중기 추세 하락(200일선 아래)")
    out.append("실제 매수는 오늘점검·정밀관측소의 게이트와 목표비중 변경 결정이 먼저 필요")
    return out


def render(st, *, holdings_table, load_histories, read_info, load_holdings, today_signal_df,
           open_precision, add_watch, radar_top=None):
    st.subheader("장기 코어 후보 비교")
    st.caption(
        "기존 가격·보유·목표비중 자료를 재사용한 연구용 비교입니다. 목표비중·점수·판정·주문은 바꾸지 않습니다. "
        "순서는 장기 적합성 → 5% 비례 편입 시 포트폴리오 변동성 변화 → 포트폴리오 상관 순이며 최근 수익률로 순위를 정하지 않습니다."
    )
    extra = st.text_input("추가 비교 티커(쉼표 구분)", key="core_cand_extra", placeholder="예: VEA, USMV")
    c1, c2, c3 = st.columns(3)
    add_pct = c1.selectbox("편입 시뮬레이션 비중(%p)", [3.0, 5.0, 10.0], index=1, key="core_cand_add_pct")
    with_holdings = c2.checkbox("구성종목 겹침 조회", value=True, key="core_cand_with_holdings",
                                help="ETF 운용사·Yahoo 구성종목을 조회합니다. 실패하면 기업 중복은 미확인으로 표시합니다.")
    use_radar = c3.checkbox("돈흐름 상위 ETF 포함", value=False, key="core_cand_radar",
                            help="돈흐름 점수 상위 미국 ETF 5개를 비교 대상에 추가합니다. 순위는 적합성 기준으로 다시 정합니다.")
    candidates = list(cc.DEFAULT_CANDIDATES)
    candidates += [t.strip().upper() for t in (extra or "").split(",") if t.strip()]
    if use_radar and radar_top:
        candidates += list(radar_top())
    candidates = list(dict.fromkeys(candidates))
    st.caption("비교 대상: " + ", ".join(candidates))
    if st.button("장기 코어 비교 계산", key="core_cand_run", type="primary"):
        with st.spinner("5년 일봉·ETF 정보 조회 중..."):
            st.session_state[RESULT_KEY] = compute(
                candidates, holdings_table=holdings_table, load_histories=load_histories, read_info=read_info,
                load_holdings=load_holdings, add_pct=float(add_pct), with_holdings=with_holdings)
    result = st.session_state.get(RESULT_KEY)
    if not result or result["df"].empty:
        st.info("버튼을 누르면 후보와 현재 보유 자산의 5년 일봉을 조회해 비교합니다.")
        return
    df, sims, meta = result["df"], result["sims"], result["meta"]
    usable = meta["usable_weights"]
    st.caption(
        f"계산 {meta['computed_at']} · 수익률·상관은 각 자산 현지통화 기준(기존 포트폴리오 분석과 같은 방식) · "
        f"상관·위험기여는 최근 최대 {meta['weeks']}주 주간수익률(한·미 종가 시차 완화) · 상대강도는 SPY 대비 같은 날짜 수익률 차이 · "
        f"목표비중 합계 {meta['target_total']:g}% 중 가격 확보 {sum(usable.values()):g}%"
    )
    if meta.get("missing_weights"):
        st.warning("가격 이력이 없어 시뮬레이션에서 빠진 목표 자산: " +
                   ", ".join(f"{t} {w:g}%" for t, w in meta["missing_weights"].items()))
    if meta.get("missing_frames"):
        st.caption("이력 미수신: " + ", ".join(meta["missing_frames"]))
    issuer_used = {t: src for t, src in (meta.get("expense_source") or {}).items() if src.startswith("운용사 공시")}
    if issuer_used:
        st.caption("운용보수 (공시) 표시는 Yahoo 조회가 막혀 운용사 공시값을 쓴 경우입니다: "
                   + ", ".join(f"{t} {src.split(' · ', 1)[-1]}" for t, src in issuer_used.items()))
    if meta.get("expense_status"):
        st.caption("운용보수 미확인 원인: " + ", ".join(f"{t} {why}" for t, why in meta["expense_status"].items())
                   + " · 추정값으로 채우지 않습니다. 요청 제한이면 몇 분 뒤 다시 계산하세요.")
    st.dataframe(table_view(df), hide_index=True, width="stretch")
    st.caption("‘5% 비례편입 변동성’은 기존 목표비중을 모두 같은 비율로 줄여 후보를 넣었을 때의 연환산 변동성 변화입니다. "
               "현금 유입은 가정하지 않습니다. 보유 중이거나 이미 목표비중이 있는 후보는 편입 시뮬레이션을 하지 않습니다. ‘보유’는 실제 보유 수량 기준입니다.")

    today = {}
    if isinstance(today_signal_df, pd.DataFrame) and not today_signal_df.empty and "티커" in today_signal_df.columns:
        for _, r in today_signal_df.iterrows():
            today[str(r.get("티커", "")).upper()] = r
    for idx, row in df.iterrows():
        t = row["티커"]
        with st.expander(f"{t} · {row.get('적합성')} · {row.get('운용대상', '')}", expanded=idx < 3):
            q = cc.three_questions(row, today.get(t))
            st.dataframe(pd.DataFrame([{"질문": k, "결과": v} for k, v in q.items()]), hide_index=True, width="stretch")
            st.markdown("**선정 근거** · " + cc._text(row.get("적합성근거"), "미확인"))
            fee = row.get("운용보수")
            source = row.get("보수출처")
            st.caption("운용보수 " + ("미확인" if fee is None or pd.isna(fee) else f"{fee:.2f}%")
                       + (f" · 출처 {source}" if isinstance(source, str) and source else "")
                       + (" (위성 후보는 보수로 등급을 바꾸지 않습니다)" if row.get("적합성") == "위성 후보" else ""))
            st.markdown("**기존 보유와 중복** · 업종: " + str(row.get("업종중복", "미확인")) + " · 기업: " + str(row.get("기업중복", "미확인")))
            corr = row.get("보유별상관") if isinstance(row.get("보유별상관"), dict) else {}
            if corr:
                st.caption("보유 자산별 주간 상관: " + ", ".join(f"{k} {v:.2f}" for k, v in sorted(corr.items(), key=lambda x: -x[1])))
            sim = sims.get(t) or {}
            if sim.get("rows"):
                base = sim["base"]
                st.markdown(f"**포트폴리오 분산 효과** · 현재 목표 기준 변동성 {_pct(base['vol'])}, MDD {_pct(base['mdd'])} "
                            f"({base['weeks']}주) → 비례 편입 {_pp(base['pro_rata']['vol_change'])}")
                sim_df = pd.DataFrame([{
                    "줄일 자산": r["줄일 자산"], "줄인 뒤 목표": f"{r['줄인 뒤 목표비중']:g}%",
                    "변동성 변화": _pp(r["변동성 변화"]), "MDD 변화": _pp(r["MDD 변화"]),
                    "후보 위험기여": _pct(r["후보 위험기여"]),
                    "최대 위험기여": f"{r['최대 위험기여 자산']} {_pct(r['최대 위험기여'])}",
                } for r in sim["rows"]])
                st.dataframe(sim_df, hide_index=True, width="stretch")
                st.caption("어느 자산을 줄일지에 따른 시뮬레이션입니다. 레버리지·변동성이 큰 자산을 줄이면 대부분 변동성이 낮아지며, "
                           "이는 후보의 장점이 아니라 재원 자산의 효과입니다. 목표비중 변경은 사용자의 별도 결정입니다.")
            elif str(row.get("보유여부", "")) != "미보유":
                st.caption("이미 목표비중에 있는 자산이라 편입 시뮬레이션 대상이 아닙니다.")
            else:
                st.caption("공통 주간 자료가 52주 미만이라 분산 효과는 미확인입니다.")
            st.markdown(f"**최근 추세와 주요 위험** · 중기추세 {row.get('중기추세')} · RS 5/20/63일 "
                        f"{_pp(row.get('RS5'))} / {_pp(row.get('RS20'))} / {_pp(row.get('RS63'))} · "
                        f"3년 변동성 {_pct(row.get('변동성3Y'))} · 3년 MDD {_pct(row.get('MDD3Y'))}")
            st.markdown("**지금은 관찰이 적절한 이유** · " + " / ".join(watch_reasons(row)))
            b1, b2 = st.columns(2)
            if b1.button("정밀관측소에서 보기", key=f"core_cand_precision_{t}"):
                open_precision(t)
            if b2.button("오늘점검 관심 등록", key=f"core_cand_watch_{t}"):
                ok, message = add_watch({"Ticker": t, "ETF 이름": meta["names"].get(t, t)})
                (st.success if ok else st.warning)(message)


def _today_row(today_signal_df, ticker):
    if isinstance(today_signal_df, pd.DataFrame) and not today_signal_df.empty and "티커" in today_signal_df.columns:
        hit = today_signal_df[today_signal_df["티커"].astype(str).str.upper() == str(ticker).upper()]
        if not hit.empty:
            return hit.iloc[0]
    return None


def precision_question_rows(ticker, *, held, values, hold, decision, result=None, today_row=None):
    """Three separate questions plus hold / trim / add split, from existing results only."""
    row = None
    if result and isinstance(result.get("df"), pd.DataFrame) and not result["df"].empty:
        hit = result["df"][result["df"]["티커"].astype(str).str.upper() == str(ticker).upper()]
        row = hit.iloc[0] if not hit.empty else None
    q = cc.three_questions(row, today_row)
    action = "추가매수" if held else "신규 진입"
    q["3. 오늘 신규매수 조건"] = (f"{values.get('최종', '미확인')} · 오늘 {action} 가능액 {values.get('금액', '미확인')}"
                              f" (정밀관측소 최종 실행 점검 · 후보품질 {values.get('품질', '미확인')})")
    if row is None:
        q["1. 장기 코어 적합성"] = "미계산 · 돈흐름 레이더 → 장기 코어 후보에서 비교를 먼저 계산하세요"
        rs = str((decision or {}).get("rs_label", "") or "")
        q["2. 현재 상대강도"] = f"정밀관측소 RS {rs}" if rs else "미계산"
    rows = [{"구분": k, "결과": v} for k, v in q.items()]
    if held:
        hold = hold or {}
        decision_text = str(hold.get("decision", "") or "")
        rows.append({"구분": "보유 유지", "결과": decision_text or "보유판단 미표시"})
        trim = any(word in decision_text for word in ("축소", "매도", "손절"))
        cur, tgt = cc._f((decision or {}).get("current_w")), cc._f((decision or {}).get("target_w"))
        weight = f" · 현재 {cur:.2f}% / 목표 {tgt:.2f}%" if cur is not None and tgt is not None else ""
        over = cur is not None and tgt is not None and cur > tgt
        trim_text = "보유판단이 축소·매도 검토" if trim else ("목표비중 초과(리밸런싱 검토 대상)" if over else "현재 판정상 해당 없음")
        rows.append({"구분": "일부 매도", "결과": trim_text + weight})
        rows.append({"구분": "추가매수", "결과": q["3. 오늘 신규매수 조건"]})
    return rows


def render_precision_questions(st, ticker, *, held, values, hold, decision, today_signal_df=None):
    rows = precision_question_rows(ticker, held=held, values=values, hold=hold, decision=decision,
                                   result=st.session_state.get(RESULT_KEY),
                                   today_row=_today_row(today_signal_df, ticker))
    with st.expander("장기 코어 적합성 · 상대강도 · 오늘 매수조건 구분", expanded=False):
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("후보품질 S/A/B는 기술·재무 혼합 후보등급이며 장기 코어 적합성과 다른 개념입니다. "
                   "코어 적합성이 높아도 오늘 매수조건(게이트·R/R·비중)이 충족되지 않으면 실행하지 않습니다.")
