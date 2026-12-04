"""Monthly DCA: plan, executed, today executable, remaining (C-6/C-11 step 3, 2026-11-26, user decisions 1, 6, 7).

Pure functions, no Streamlit and no database. Four amounts per ticker and KST month:
  ① plan       : the confirmed plan if one exists for the same account scope and month, else the shared calculation
  ② executed   : sum of this month's execution records (same scope)
  ③ executable : today's amount, within ①−②, the target shortfall, the monthly gate, the sizing cap and cash
  ④ remaining  : ①−②−③ (waits for a later day this month)
Showing ③ never changes ②; only an explicit execution record does. Missing inputs stay None (미확인), never 0.

Monthly gate per holding type (decision 1):
  core ETF        : C2 - the Today gate is 실행가능, or 대기/관찰 for timing reasons only (R/R, overheat, pattern,
                    condition wait, flow). Safety blocks (방어우선, 데이터확인) and leveraged conditional waits block.
                    D (user decision 11-26 12:59 KST, after the step-4 comparison): weekly/monthly trend damage alone
                    does not block core regular DCA for CORE_PULLBACK/NEUTRAL/OVERHEAT/DRAWDOWN/CRASH_DCA. The gate is
                    re-evaluated from the same row with only the damage label removed, so every other block (market
                    defense, macro hard block, macro unknown, data check, weight over/filled, target 0, hard blocks,
                    defense prose) still applies. CORE_STORM_DCA and PANIC_* keep the damage block (C-8/C-9).
                    The Today and precision gates themselves are unchanged; this only feeds the monthly ③.
  long-term stock : C1 - only 실행가능.
  swing           : C1.
  leverage        : C1 (the leveraged safety conditions are already in the Today gate).
"""
import math
import re
from datetime import datetime, timedelta, timezone

POLICY_VERSION = "monthly_execution_v2_core_mtf_exception_2026-11-26"
KST = timezone(timedelta(hours=9))

TYPE_CORE_ETF = "core_etf"
TYPE_STOCK = "long_term_stock"
TYPE_SWING = "swing"
TYPE_LEVERAGE = "leverage"
TYPE_LABELS = {TYPE_CORE_ETF: "코어 ETF", TYPE_STOCK: "장기보유 개별주", TYPE_SWING: "스윙", TYPE_LEVERAGE: "레버리지",
               "core_stock": "코어 개별주(정기적립 시범)"}

GATE_EXECUTABLE = "실행가능"
GATE_WAIT = "대기/관찰"
_TIMING_PART = re.compile(r"^(R/R [^·]*|과열/추격금지|조건 확인 대기|하락/저항 패턴 확인 필요|주의 판정은 실행 전 조건 확인|돈흐름 [^·]*)$")
_SCOUT = re.compile(r"1/3|정찰")
MTF_DAMAGE_LABEL = "상위 시간대 경고"
CORE_MTF_EXCEPTION_CODES = frozenset({"CORE_PULLBACK_DCA", "CORE_NEUTRAL_DCA", "CORE_OVERHEAT_DCA",
                                      "CORE_DRAWDOWN_DCA", "CORE_CRASH_DCA"})
CORE_MTF_EXCEPTION_TEXT = "상위 시간대 추세훼손 · 코어 정기적립 정책에 따른 예외 허용"


def kst_month_key(now=None):
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    return now.astimezone(KST).strftime("%Y-%m")


def holding_type(bucket, is_etf):
    bucket = str(bucket or "").strip().lower()
    if bucket == "leverage":
        return TYPE_LEVERAGE
    if bucket == "swing":
        return TYPE_SWING
    if bucket == "core" and bool(is_etf):
        return TYPE_CORE_ETF
    return TYPE_STOCK


def _finite(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def timing_only(reason):
    parts = [p.strip() for p in str(reason or "").split("·") if p.strip()]
    return bool(parts) and all(_TIMING_PART.match(p) for p in parts)


def core_dca_gate_without_mtf_damage(row):
    """D: the Today gate re-evaluated with only the trend-damage label removed (None when D does not apply).

    row is the final Today workflow row (after the market guard). Applies only when the row shows weekly/monthly
    trend damage and its decision code is one of CORE_MTF_EXCEPTION_CODES. Every other gate input is kept, so
    any other safety block present at the same time still decides the result.
    """
    if not isinstance(row, dict) or str(row.get("상위시간대상태") or "") != MTF_DAMAGE_LABEL:
        return None
    if str(row.get("판정코드") or "").upper() not in CORE_MTF_EXCEPTION_CODES:
        return None
    from stock_lab_core.execution_gate import build_execution_gate
    probe = dict(row)
    probe["상위시간대상태"] = ""
    gate = build_execution_gate(probe)
    return {"state": gate.get("게이트상태"), "reason": gate.get("게이트근거"), "mtf_exception": True}


def monthly_gate(htype, gate_state, gate_reason, core_exception=None):
    """(allowed, reason). allowed is None when the gate is unknown (no valid Today record).

    core_exception: the D gate from core_dca_gate_without_mtf_damage, used for core ETFs only.
    """
    if htype == TYPE_CORE_ETF and isinstance(core_exception, dict) and core_exception.get("state"):
        allowed, text = monthly_gate(htype, core_exception.get("state"), core_exception.get("reason"))
        if allowed:
            return True, f"{CORE_MTF_EXCEPTION_TEXT} · {text}"
        return False, f"상위 시간대 추세훼손(코어 예외 대상) · 다른 차단 유지: {text}"
    if not gate_state:
        return None, "게이트 미확인(오늘 점검 기록 없음·계좌/기준일 불일치)"
    if gate_state == GATE_EXECUTABLE:
        return True, "실행가능"
    if htype == TYPE_CORE_ETF and gate_state == GATE_WAIT and timing_only(gate_reason) \
            and "레버리지 조건부" not in str(gate_reason or ""):
        return True, f"타이밍 대기({gate_reason}) · 코어 정기적립은 배율로 반영"
    return False, f"{gate_state}: {gate_reason or '-'}"


# Core-stock pilot (design docs/maintenance/20261204_core_stock_dca_design.md, user approval 2026-12-04 17:35 KST
# for validation only). Not wired into the app: monthly_gate is unchanged until the pilot PR is approved.
TYPE_CORE_STOCK = "core_stock"
CORE_STOCK_POLICY_VERSION = "monthly_execution_v3_core_stock_pilot_draft"
# Pilot scope (user 2026-12-04 17:35 KST): AMZN only, monthly ③ only. Merging does not activate it (user review
# 17:56 KST): the active set stays empty until a separate approval, so ③ keeps the current C1 everywhere. The
# preview set only adds a side-by-side "시범 ③ 미리보기" value; it never changes ③.
CORE_STOCK_PILOT_TICKERS = frozenset()
CORE_STOCK_PREVIEW_TICKERS = frozenset({"AMZN"})
# Stop rule picked on 2008-2016 (V3, docs/maintenance/20261204_core_stock_dca_v3.md): S2, 6 month-ends in a row
# below the daily MA200 stops the pilot from the next month; a month-end close at or above MA200 resumes it.
CORE_STOCK_STOP_MONTHS = 6
CORE_STOCK_STRUCTURE_TEXT = "추세훼손(MA50/MA20) 표시 중 · 코어 정기적립 예외"
_CORE_STOCK_SEVERE = re.compile(r"고점대비|단일\s*봉|하락추세|역배열|급락")


def _core_stock_residual_block(row):
    """Checks build_execution_gate runs after its defense branch; a structure exception must not skip them."""
    from stock_lab_core.execution_gate import GATE_DATA_CHECK
    from stock_lab_core.formatters import clean_float
    from stock_lab_core.macro_status import macro_unknown_reason
    if str(row.get("매크로상태") or "").strip().upper() == "UNKNOWN":
        missing = [p.strip() for p in str(row.get("매크로누락") or "").split(",") if p.strip()]
        return GATE_DATA_CHECK, macro_unknown_reason(missing)
    market = str(row.get("시장실행상태") or "").strip()
    if market.startswith("시장정보 확인 필요"):
        return GATE_DATA_CHECK, market
    missing_ind = [k for k in ("RSI", "MFI", "볼린저 %B")
                   if k in row and not math.isfinite(clean_float(row.get(k), math.nan))]
    if missing_ind:
        return GATE_DATA_CHECK, "핵심 지표 미확인: " + ", ".join(missing_ind)
    from stock_lab_core.data_freshness import PRICE_BLOCK_STATES
    if row.get("가격신선도검증대상", False) is True and row.get("가격신선도") in PRICE_BLOCK_STATES:
        return GATE_DATA_CHECK, str(row.get("가격신선도근거") or "가격 기준일 확인 필요")
    return None


def core_stock_monthly_gate(row, *, _depth=0):
    """(allowed, reason) for an approved core stock's monthly ③ (pilot draft, not used by the app yet).

    row: final Today row after the market guard. Allows 실행가능, timing-only waits, 관망 (no buy signal is not a
    risk for regular DCA), weekly/monthly trend damage alone, and STRUCTURE_DAMAGE from MA50/MA20 breaks alone.
    Market defense, macro, weight, hard and financial blocks, data checks and severe price-risk codes still block.
    """
    from stock_lab_core.execution_gate import (GATE_DEFENSE, GATE_WATCH_ONLY, build_execution_gate)
    if not isinstance(row, dict):
        return None, "게이트 미확인(오늘 점검 기록 없음·계좌/기준일 불일치)"
    state = row.get("게이트상태")
    if not state:
        return None, "게이트 미확인(오늘 점검 기록 없음·계좌/기준일 불일치)"
    reason = str(row.get("게이트근거") or "")
    ids = set(filter(None, str(row.get("게이트근거ID") or "").split("|")))
    code = str(row.get("판정코드") or "").upper()
    if state == GATE_EXECUTABLE:
        return True, "실행가능"
    if state == GATE_WAIT and timing_only(reason) and "레버리지 조건부" not in reason:
        return True, f"타이밍 대기({reason}) · 코어 정기적립은 배율로 반영"
    if state == GATE_WATCH_ONLY:
        return True, f"매수 신호 없음({reason}) · 코어 정기적립은 신호와 별도"
    if state == GATE_DEFENSE and ids == {"mtf"} and _depth == 0:
        probe = dict(row)
        probe["상위시간대상태"] = ""
        probe.update(build_execution_gate(probe))
        allowed, text = core_stock_monthly_gate(probe, _depth=1)
        if allowed:
            return True, f"{CORE_MTF_EXCEPTION_TEXT} · {text}"
        return False, f"상위 시간대 추세훼손 · 다른 차단 유지: {text}"
    if state == GATE_DEFENSE and ids == {"structure"} and code.startswith("STRUCTURE_DAMAGE"):
        basis = str(row.get("핵심근거") or "")
        if not _CORE_STOCK_SEVERE.search(basis) and re.search(r"MA50 하회|MA20 하회", basis):
            residual = _core_stock_residual_block(row)
            if residual:
                return False, f"{residual[0]}: {residual[1]}"
            return True, CORE_STOCK_STRUCTURE_TEXT
    return False, f"{state}: {reason or '-'}"


def core_stock_stop_state(close, *, sessions=None, today=None, months=CORE_STOCK_STOP_MONTHS):
    """S2 stop rule from confirmed regular-session daily closes. Unverifiable input stays 미확인 (never opens).

    close: pd.Series of daily closes indexed by session date (no intraday/overnight bar).
    sessions: the exchange's official trading days (DatetimeIndex) covering the last `months` completed months.
    today: current exchange-local date; its month is not used. The last `months` completed months must each
    have a close on their official last session and a MA200 on that date; otherwise the result is 미확인.
    stopped is True only when all of those month-end closes are below MA200 (a month-end at or above MA200
    resumes, so the stop state equals "the last N month-ends were all below").
    """
    import pandas as pd
    unknown = lambda why: {"stopped": None, "text": f"중단 규칙 미확인({why})"}
    if not isinstance(close, pd.Series) or close.dropna().empty:
        return unknown("가격 이력 없음")
    if sessions is None or len(sessions) == 0:
        return unknown("거래소 달력 없음")
    c = close.dropna().astype(float)
    c.index = pd.DatetimeIndex(pd.to_datetime(c.index)).tz_localize(None).normalize()
    c = c[~c.index.duplicated(keep="last")]
    days = pd.DatetimeIndex(pd.to_datetime(sessions)).tz_localize(None).normalize()
    cur = pd.Timestamp(today if today is not None else c.index[-1]).to_period("M")
    wanted = [cur - k for k in range(months, 0, -1)]
    ma200 = c.rolling(200).mean()
    below = []
    for month in wanted:
        in_month = days[days.to_period("M") == month]
        if len(in_month) == 0:
            return unknown(f"{month} 거래소 달력 없음")
        last = in_month.max()
        if last not in c.index:
            return unknown(f"{month} 마지막 거래일 {last.date()} 확정 종가 없음")
        if pd.isna(ma200.loc[last]):
            return unknown(f"{last.date()} MA200 계산 불가")
        below.append(bool(c.loc[last] < ma200.loc[last]))
    end = wanted[-1]
    if all(below):
        return {"stopped": True, "text": f"정기적립 중단: 월말 종가 MA200 아래 {months}개월 연속({end} 기준)"}
    run = 0
    for flag in reversed(below):
        if not flag:
            break
        run += 1
    return {"stopped": False, "text": f"중단 규칙 해당 없음(월말 MA200 아래 연속 {run}개월, {end} 기준)"}


def core_stock_pilot_gate(row, stop_state):
    """Combine the core-stock monthly gate and the S2 stop rule. Blocks win; unknown stays unknown."""
    allowed, reason = core_stock_monthly_gate(row)
    if allowed is not True:
        return {"allowed": allowed, "reason": reason, "policy": CORE_STOCK_POLICY_VERSION}
    stopped = (stop_state or {}).get("stopped")
    if stopped is None:
        return {"allowed": None, "reason": (stop_state or {}).get("text") or "중단 규칙 미확인",
                "policy": CORE_STOCK_POLICY_VERSION}
    if stopped:
        return {"allowed": False, "reason": stop_state["text"], "policy": CORE_STOCK_POLICY_VERSION}
    return {"allowed": True, "reason": reason, "policy": CORE_STOCK_POLICY_VERSION}


# Research risk shown with every pilot value (V3 test period 2017-01-03..2026-12-03, docs/maintenance/
# 20261204_core_stock_dca_v3.md, C+S2 = monthly ×1.0 with the S2 stop rule). Display only.
CORE_STOCK_RISK_TEXT = ("연구 검증기간(2017~2026.12.3) 정기적립(C+S2) 최대낙폭: AMZN −44.6%, "
                        "부진 6종 중앙값 −58.6%(최악 PYPL −69.2%) · 현행 월적립(A) AMZN −6.2%. "
                        "정기적립은 신호와 무관하게 사므로 하락장에서 손실이 커질 수 있습니다.")


def core_stock_plan_parts(pilot_row):
    """(plan, dca_budget) in KRW from the pilot plan row, or (None, None) when the signal is unknown.

    The pilot plan row comes from the same monthly calculator with the pilot ticker handled like 항상투자
    (multiplier 1.0 unless a safety code, profit-take exclusion or a missing signal applies), so its budget is
    taken out of the same monthly amount and never redistributed to another ticker twice.
    dca_budget = the target-weight share (base_alloc) after the calculator's normalisation; the rest of the
    plan is the redistribution bonus from blocked tickers, which stays a technical (C1) amount.
    """
    if not isinstance(pilot_row, dict) or pilot_row.get("signal_unknown"):
        return None, None
    if not _finite(pilot_row.get("final_alloc")):
        return None, None
    plan = max(0.0, float(pilot_row["final_alloc"]))
    base = pilot_row.get("base_alloc")
    if not _finite(base):
        return plan, plan
    return plan, min(plan, max(0.0, float(base)))


def core_stock_amounts(*, pilot_row, pilot_gate, c1_allowed, executed_krw, shortfall_krw, sizing=None,
                       cash_krw=None):
    """③ for a core-stock pilot ticker with one shared ② / shortfall / cash (pure, tested).

    The pilot gate opens only the regular-DCA budget; the redistribution bonus also needs the current C1 gate.
    Executed records of the month count once against the whole plan (four_amounts), so a tactical buy already
    recorded lowers the DCA room too. Shortfall and cash caps are the same single caps as the current ③.
    """
    plan, dca = core_stock_plan_parts(pilot_row)
    allowed = (pilot_gate or {}).get("allowed") if isinstance(pilot_gate, dict) else None
    if plan is None:
        out = four_amounts(plan_krw=None, executed_krw=executed_krw, shortfall_krw=shortfall_krw,
                           gate_allowed=allowed, sizing=sizing, cash_krw=cash_krw)
        out["limit"] = "신호 미확인(계획 미확인)"
    else:
        plan_eff = plan if c1_allowed is True else dca
        out = four_amounts(plan_krw=plan_eff, executed_krw=executed_krw, shortfall_krw=shortfall_krw,
                           gate_allowed=allowed, sizing=sizing, cash_krw=cash_krw)
    out.update(plan_total=plan, dca_budget=dca,
               tactical_extra=None if plan is None else max(0.0, plan - dca))
    return out


def is_scout(sizing):
    return bool(_SCOUT.search(str(sizing or "")))


def four_amounts(*, plan_krw, executed_krw, shortfall_krw, gate_allowed, sizing=None, cash_krw=None):
    """Return ① plan ② executed ③ executable ④ remaining (KRW) and the limiting reason.

    Missing plan or executed -> executable None. The gate, target shortfall and cash only lower ③.
    A scout sizing (1/3) caps the month's executed total at plan/3, so reruns or repeated execution of the
    same signal never pass it. ③ uses min(), so holdings that already include a recorded execution (lower
    shortfall) and the execution log (higher ②) are never subtracted twice.
    """
    out = {"plan": plan_krw if _finite(plan_krw) else None,
           "executed": executed_krw if _finite(executed_krw) else None,
           "executable": None, "remaining": None, "limit": None}
    if out["plan"] is None:
        out["limit"] = "계획 미확인"
        return out
    if out["executed"] is None:
        out["limit"] = "집행 기록 미확인"
        return out
    open_amt = max(0.0, float(out["plan"]) - float(out["executed"]))
    if gate_allowed is None:
        out["limit"] = "게이트 미확인"
        out["remaining"] = open_amt
        return out
    caps = [("월 계획 잔액", open_amt)]
    if not gate_allowed:
        caps.append(("게이트", 0.0))
    if _finite(shortfall_krw):
        caps.append(("목표비중 부족분", max(0.0, float(shortfall_krw))))
    else:
        out["limit"] = "목표비중 부족분 미확인"
        out["remaining"] = open_amt
        return out
    if is_scout(sizing):
        caps.append(("1차 정찰 1/3", max(0.0, float(out["plan"]) / 3.0 - float(out["executed"]))))
    if _finite(cash_krw):
        caps.append(("가용 현금", max(0.0, float(cash_krw))))
    else:
        out["limit"] = "가용 현금 미확인"
        out["remaining"] = open_amt
        return out
    label, value = min(caps, key=lambda kv: kv[1])
    out["executable"] = value
    out["remaining"] = open_amt - value
    out["limit"] = label
    return out


# Standard names (user decision 2026-11-26 16:37 KST), shared by the monthly screen and the execution-rate study.
# Unit: one account scope · ticker · plan month at one reference time.
#   월계획액        plan valid at the reference time (임시 계획 before confirmation)
#   누적 집행기록액  sum of execution records the user saved after buying (never raised by viewing or by ③)
#   남은 계획액      max(0, 월계획액 − 누적 집행기록액); an excess over the plan is shown separately
#   오늘 추가 가능액 the executable amount (four_amounts ③)
#   현재 대기액      남은 계획액 − 오늘 추가 가능액
STD_PLAN = "월계획액"
STD_EXECUTED = "누적 집행기록액"
STD_OPEN = "남은 계획액"
STD_EXCESS = "계획 초과 집행액"
STD_TODAY = "오늘 추가 가능액"
STD_WAIT = "현재 대기액"
STD_APP_RATE = "앱 기록 기준 실제 집행률"
STD_REPLAY_RATE = "재생상 집행 가능률"
NO_TARGET = "대상 없음"


def _won(value):
    return f"{float(value):,.0f}원"


def plan_source_label(plan_src):
    src = str(plan_src or "")
    if src.startswith("확정"):
        return src.replace("확정", "확정 계획", 1)
    if src == "신호 미확인":
        return "미확인 (신호 미확인)"
    return "임시 계획"


def execution_rate(numerator, plan):
    """Share of 월계획액 as text. 대상 없음 when the plan is 0, 미확인 when an input is missing."""
    if not _finite(plan) or not _finite(numerator):
        return "미확인"
    if float(plan) <= 0:
        return NO_TARGET
    return f"{float(numerator) / float(plan) * 100:.1f}%"


def standard_amounts(row, *, executed_status):
    """Display strings in the standard names for one row of build_execution_rows (pure, tested).

    Gate checked and blocked -> "0원 · 차단: …"; a missing input -> "미확인 · …". Records read with none for the
    ticker -> "0원 · 기록 없음"; storage unreadable -> "미확인". Plan 0 -> both rates 대상 없음.
    """
    plan, executed, today = row.get("plan"), row.get("executed"), row.get("executable")
    limit = row.get("limit") or ""
    plan_txt = "미확인" if plan is None else f"{_won(plan)} · {plan_source_label(row.get('plan_src'))}"
    if executed_status != "ok" or executed is None:
        exec_txt = "미확인 (집행 저장소를 읽지 못함)" if executed_status in ("error", "table_missing") else "미확인"
    elif float(executed) == 0:
        exec_txt = "0원 · 기록 없음"
    else:
        exec_txt = _won(executed)
    open_amt = excess = None
    if plan is not None and executed is not None:
        open_amt = max(0.0, float(plan) - float(executed))
        excess = max(0.0, float(executed) - float(plan))
    if plan is not None and float(plan) <= 0:
        today_txt = "0원 · 이번 달 계획 0원(적립 대상 아님)"
    elif today is None:
        today_txt = f"미확인 · {limit}" if limit else "미확인"
    elif float(today) > 0:
        today_txt = f"{_won(today)} (상한: {limit})"
    elif limit == "게이트":
        today_txt = f"0원 · 차단: {row.get('gate_text') or '-'}"
    else:
        today_txt = f"0원 · {limit}" if limit else "0원"
    wait = None if (open_amt is None or today is None) else max(0.0, open_amt - float(today))
    return {STD_PLAN: plan_txt, STD_EXECUTED: exec_txt,
            STD_OPEN: "미확인" if open_amt is None else _won(open_amt),
            STD_EXCESS: _won(excess) if excess else "-",
            STD_TODAY: today_txt, STD_WAIT: "미확인" if wait is None else _won(wait),
            STD_APP_RATE: execution_rate(executed if executed_status == "ok" else None, plan),
            "_open": open_amt, "_wait": wait}


def monthly_totals(rows, *, executed_status):
    """Account-level totals in the standard names for the top-of-screen line (pure, tested).

    A column with any missing value is 미확인 (never a partial sum shown as the total).
    """
    rows = list(rows or [])
    if not rows:
        return {}

    def total(values, missing_reason):
        values = list(values)
        unknown = sum(v is None for v in values)
        if unknown:
            return f"미확인({unknown}종목 {missing_reason})"
        return _won(sum(float(v) for v in values))

    plans = [r.get("plan") for r in rows]
    no_signal = sum(r.get("plan") is None and r.get("plan_src") == "신호 미확인" for r in rows)
    if no_signal and no_signal == sum(p is None for p in plans):
        # Every missing plan is a missing signal: name the fix (자산 현황 → 기술적 타점계산 fills _ticker_signal_cache).
        reason = "신호 미계산 · 자산 현황 ‘기술적 타점계산’ 후 표시"
        executed_ok = executed_status == "ok"
        executed_txt = (total([r.get("executed") for r in rows], "기록 미확인") if executed_ok
                        else "미확인(집행 기록을 읽지 못함)")
        return {STD_PLAN: f"미확인({no_signal}종목 {reason})", STD_EXECUTED: executed_txt,
                STD_OPEN: f"미확인({no_signal}종목 {reason})", STD_TODAY: f"미확인({no_signal}종목 {reason})"}
    executed_ok = executed_status == "ok"
    executed = [r.get("executed") for r in rows] if executed_ok else [None] * len(rows)
    opened = [None if p is None or e is None else max(0.0, float(p) - float(e)) for p, e in zip(plans, executed)]
    today = [0.0 if (p is not None and float(p) <= 0) else r.get("executable") for p, r in zip(plans, rows)]
    return {STD_PLAN: total(plans, "계획 미확인"),
            STD_EXECUTED: total(executed, "기록 미확인") if executed_ok else "미확인(집행 기록을 읽지 못함)",
            STD_OPEN: total(opened, "계산 불가"),
            STD_TODAY: total(today, "자료 부족")}


def executed_by_ticker(executions, *, account_scope, month_key):
    """Sum execution records of the same scope and month. Rows of another scope or month are ignored."""
    totals = {}
    from stock_lab_core.monthly_fills import active_fills, allocation_kind
    for row in active_fills(executions, account_scope=account_scope, month_key=month_key):
        if allocation_kind(row) == "계획 외":
            continue
        if not _finite(row.get("amount_krw")):
            continue
        key = str(row.get("ticker", "")).upper()
        totals[key] = totals.get(key, 0.0) + float(row["amount_krw"])
    return totals


def active_confirmed_plan(rows, *, account_scope, month_key):
    """Latest confirmed version per ticker for this scope and month: {TICKER: row}. Older versions stay as history."""
    best = {}
    for row in rows or []:
        if str(row.get("account_scope")) != str(account_scope) or str(row.get("month_key")) != str(month_key):
            continue
        key = str(row.get("ticker", "")).upper()
        if key not in best or int(row.get("plan_version") or 0) > int(best[key].get("plan_version") or 0):
            best[key] = row
    return best


def confirmed_plan_remaining(plans, plan_status, executions, exec_status, *, account_scope, month_key, ticker):
    """Step 5 (L3 link): plan − executed of the latest confirmed plan for the ticker in this scope and month.

    None when storage was not read ("ok" needed for both) or no plan was confirmed this month (L3 stays a
    candidate). 0.0 when the month is confirmed but the ticker got no plan. Never negative.
    """
    if plan_status != "ok" or exec_status != "ok":
        return None
    confirmed = active_confirmed_plan(plans, account_scope=account_scope, month_key=month_key)
    if not confirmed:
        return None
    row = confirmed.get(str(ticker).upper())
    if row is None:
        return 0.0
    if not _finite(row.get("plan_krw")):
        return None
    done = executed_by_ticker(executions, account_scope=account_scope, month_key=month_key).get(str(ticker).upper(), 0.0)
    return max(0.0, float(row["plan_krw"]) - float(done))


def execution_key(*, account_scope, month_key, ticker, exec_date, signal_key):
    """Idempotency key: the same signal on the same day can be recorded once (duplicate insert is refused)."""
    return "|".join(str(v) for v in (account_scope, month_key, str(ticker).upper(), exec_date, signal_key or "-"))


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
