"""Core-stock pilot budget split (user request 2026-12-04 22:34 KST): fixed inputs, preview only.

The regular-DCA budget (target-weight share of the monthly amount) is computed even when the technical
multiplier makes the current plan 0, and it is taken out of the same monthly amount (no double count of the
redistribution, ②, target shortfall or shared cash). The active pilot set stays empty, so ③ is unchanged.
"""
import unittest

import pandas as pd

from stock_lab_core.monthly_execution import (CORE_STOCK_PILOT_TICKERS, CORE_STOCK_RISK_TEXT,
                                              core_stock_amounts, core_stock_pilot_gate)
from stock_lab_core.monthly_execution_view import build_execution_rows, preview_text
from stock_lab_core.monthly_rebalance_view import compute_plan_with_core_stock_preview
from stock_lab_core.monthly_rebalance import prepare_rebalance_holdings
from stock_lab_core.rebalance_multiplier import decision_signal_multiplier, legacy_label_multiplier

LABELS = {
    "ABOVE_COST_WAIT": "⏳평단이상: 하락대기(보유)",
    "STRENGTH_ADD_ON_OK": "✅상승확인: 2차 정찰 추매 가능",
    "A_GRADE_ADD_ON_REVIEW": "📈A급 비중여유: 소액 추가 검토",
    "STRUCTURE_DAMAGE_HOLDING_CHECK": "⚠️추세훼손: 추매금지/손절기준 점검",
    "HARD_BLOCK_OVERWEIGHT": None,
    "HARD_BLOCK_FINANCIAL_F": None,
}
MONTHLY = 750_000.0
TOTAL_ASSET = 100_000_000.0
NOT_STOPPED = {"stopped": False, "text": "중단 규칙 해당 없음"}


def multiplier(tap, bucket, dip_level=0, decision=None):  # same as app._rebcalc_signal_multiplier
    if isinstance(decision, dict) and str(decision.get("dec", "") or "").strip() == str(tap).strip():
        return decision_signal_multiplier(decision, bucket, dip_level=dip_level)
    return legacy_label_multiplier(tap, bucket, dip_level=dip_level)


def holdings(amzn_weight=2.0):
    rows = [("VOO", "S&P500", 30.0, True, 28.0), ("QQQM", "나스닥100", 25.0, True, 24.0),
            ("AMZN", "아마존", 6.0, False, amzn_weight), ("OKTA", "옥타", 5.0, False, 4.0),
            ("XLV", "헬스케어", 6.0, True, 5.0)]
    return pd.DataFrame([{"티커": t, "자산명": n, "목표비중": w, "bucket": "core", "asset_class": "",
                          "현재가": 100.0, "매입가": 90.0, "보유량": 10.0, "is_etf": etf, "현재비중": cur}
                         for t, n, w, etf, cur in rows])


def decision(code, label=None):
    label = label or LABELS.get(code) or code
    return {"decision_code": code, "dec": label}


def plan_for(amzn_code, *, redistribute=True, amzn_label=None, hold=None, monthly=MONTHLY):
    hold = holdings() if hold is None else hold
    decisions = {"VOO": decision("ETF_DCA_OK", "ETF_DCA_OK"), "QQQM": decision("ETF_DCA_OK", "ETF_DCA_OK"),
                 "OKTA": decision("ABOVE_COST_WAIT"), "XLV": decision("ETF_DCA_OK", "ETF_DCA_OK")}
    cache = {t: d["dec"] for t, d in decisions.items()}
    if amzn_code is not None:
        decisions["AMZN"] = decision(amzn_code, amzn_label)
        cache["AMZN"] = decisions["AMZN"]["dec"]
    return compute_plan_with_core_stock_preview(
        hold, prepare_rebalance_holdings(hold), set(), total_invest=monthly, usdkrw=1400.0, signal_cache=cache,
        signal_decisions=decisions, redistribute_mode=redistribute, accumulated={}, signal_multiplier=multiplier,
        month="2026-12"), decisions


def today_row(state, reason="", ids="", code="", basis=""):
    return {"게이트상태": state, "게이트근거": reason, "게이트근거ID": ids, "판정코드": code, "핵심근거": basis}


def execution(plan, decisions, *, amzn_today, stop=NOT_STOPPED, c1_state=None, executed=None, cash=5_000_000.0,
              hold=None):
    pilot_gate = core_stock_pilot_gate(amzn_today, stop) if amzn_today is not None else None
    gates = {t: {"state": "실행가능", "reason": "R/R·패턴·방어 게이트 통과"} for t in ("VOO", "QQQM", "XLV", "OKTA")}
    gates["AMZN"] = {"state": c1_state or (amzn_today or {}).get("게이트상태"),
                     "reason": (amzn_today or {}).get("게이트근거"), "core_stock": pilot_gate}
    pilot_rows = {r["ticker"].upper(): r for r in plan.get("core_stock_pilot_rows") or []}
    rows = build_execution_rows(plan["rows"], holdings() if hold is None else hold, total_asset=TOTAL_ASSET,
                                cash_krw=cash, gate_reader=lambda t: gates.get(t), decisions=decisions,
                                confirmed={}, executed=executed or {}, executed_status="ok", pilot_rows=pilot_rows)
    return {r["ticker"]: r for r in rows}


BASE = MONTHLY * 6.0 / 72.0  # AMZN target-weight share of the monthly amount


class BudgetSplitFixedInputs(unittest.TestCase):
    def test_active_set_stays_empty(self):
        self.assertEqual(CORE_STOCK_PILOT_TICKERS, frozenset())

    def test_main_plan_unchanged_by_preview(self):
        plan, _ = plan_for("ABOVE_COST_WAIT")
        from stock_lab_core.monthly_rebalance import compute_monthly_plan
        hold = holdings()
        _, decisions = plan_for("ABOVE_COST_WAIT")
        ref = compute_monthly_plan(hold, total_invest=MONTHLY, usdkrw=1400.0,
                                   signal_cache={t: d["dec"] for t, d in decisions.items()},
                                   signal_decisions=decisions, always_invest_set=set(), redistribute_mode=True,
                                   accumulated={}, signal_multiplier=multiplier, month="2026-12")
        strip = lambda rows: [{k: v for k, v in r.items()} for r in rows]
        self.assertEqual(strip(plan["rows"]), strip(ref["rows"]))

    def test_normal_allow_with_technical_plan_zero(self):
        # 12/4 prod shape: technical 평단이상 하락대기 -> plan 0; Today gate = timing wait -> pilot allows.
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"))
        amzn = out["AMZN"]
        self.assertEqual(amzn["plan"], 0.0)          # current plan
        self.assertEqual(amzn["executable"], 0.0)    # current ③ unchanged
        pv = amzn["pilot_preview"]
        self.assertAlmostEqual(pv["dca_budget"], BASE)
        self.assertAlmostEqual(pv["executable"], BASE)
        self.assertEqual(pv["limit"], "월 계획 잔액")
        # its budget is no longer redistributed: the other tickers lose exactly AMZN's pilot plan (DCA share +
        # its own share of OKTA's blocked amount, which still needs the current gate)
        amzn_pilot = next(r for r in plan["core_stock_pilot_rows"] if r["ticker"] == "AMZN")
        self.assertAlmostEqual(pv["redistribution_cut"], amzn_pilot["final_alloc"])
        self.assertAlmostEqual(pv["plan_total"] - pv["dca_budget"], BASE * 5.0 / 67.0)
        total_main = sum(r["final_alloc"] for r in plan["rows"])
        total_pilot = sum(r["final_alloc"] for r in plan["core_stock_pilot_rows"])
        self.assertAlmostEqual(total_main, total_pilot)
        self.assertLessEqual(total_pilot, MONTHLY * 1.005)

    def test_structure_ma50_only_allowed(self):
        plan, d = plan_for("STRUCTURE_DAMAGE_HOLDING_CHECK")
        out = execution(plan, d, amzn_today=today_row("방어우선", "시장/가격/추세 방어 신호 우선", "structure",
                                                      "STRUCTURE_DAMAGE_HOLDING_CHECK", "MA50 하회"))
        self.assertEqual(out["AMZN"]["executable"], 0.0)
        self.assertAlmostEqual(out["AMZN"]["pilot_preview"]["executable"], BASE)

    def test_market_defense_blocks(self):
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("방어우선", "시장방어: 신규매수 중단", "market"))
        pv = out["AMZN"]["pilot_preview"]
        self.assertEqual(pv["executable"], 0.0)
        self.assertEqual(pv["limit"], "게이트")

    def test_major_risk_blocks(self):
        plan, d = plan_for("STRUCTURE_DAMAGE_HOLDING_CHECK")
        out = execution(plan, d, amzn_today=today_row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_HOLDING_CHECK",
                                                      "MA50 하회 · 고점대비 −25%"))
        self.assertEqual(out["AMZN"]["pilot_preview"]["executable"], 0.0)
        # financial hard block: the calculator itself keeps the plan at 0 (always-invest safety code)
        plan, d = plan_for("HARD_BLOCK_FINANCIAL_F", amzn_label="⛔재무 하드차단")
        out = execution(plan, d, amzn_today=today_row("방어우선", "재무", "quality"))
        self.assertEqual(out["AMZN"]["pilot_preview"]["dca_budget"], 0.0)
        self.assertEqual(out["AMZN"]["pilot_preview"]["executable"], 0.0)

    def test_s2_stop_blocks(self):
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"),
                        stop={"stopped": True, "text": "정기적립 중단: 월말 종가 MA200 아래 6개월 연속"})
        pv = out["AMZN"]["pilot_preview"]
        self.assertEqual(pv["executable"], 0.0)
        self.assertIn("정기적립 중단", pv["reason"])

    def test_monthly_amount_zero(self):
        plan, _ = plan_for("ABOVE_COST_WAIT", monthly=0.0)
        self.assertEqual(plan["status"], "no_input")
        self.assertNotIn("core_stock_pilot_rows", plan)

    def test_overweight_blocks(self):
        hold = holdings(amzn_weight=7.0)  # above the 6% target -> shortfall 0
        plan, d = plan_for("ABOVE_COST_WAIT", hold=hold)
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"), hold=hold)
        pv = out["AMZN"]["pilot_preview"]
        self.assertEqual(pv["executable"], 0.0)
        self.assertEqual(pv["limit"], "목표비중 부족분")
        plan, d = plan_for("HARD_BLOCK_OVERWEIGHT", amzn_label="⛔비중초과")
        out = execution(plan, d, amzn_today=today_row("방어우선", "비중초과", "weight"))
        self.assertEqual(out["AMZN"]["pilot_preview"]["dca_budget"], 0.0)

    def test_price_data_missing_stays_unknown(self):
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"),
                        stop={"stopped": None, "text": "중단 규칙 미확인(2026-11 마지막 거래일 확정 종가 없음)"})
        self.assertIsNone(out["AMZN"]["pilot_preview"]["executable"])
        # no signal (engine failed / not computed): plan 미확인, never 0 or an estimate
        plan, d = plan_for(None)
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"))
        self.assertIsNone(out["AMZN"]["pilot_preview"]["executable"])
        self.assertIsNone(out["AMZN"]["executable"])
        # Today gate data check blocks (not opened)
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("데이터확인", "가격 기준일 확인 필요", "data"))
        self.assertEqual(out["AMZN"]["pilot_preview"]["executable"], 0.0)

    def test_executed_counted_once(self):
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"), executed={"AMZN": 40_000.0})
        self.assertAlmostEqual(out["AMZN"]["pilot_preview"]["executable"], BASE - 40_000.0)

    def test_cash_cap_shared_and_not_consumed(self):
        plan, d = plan_for("ABOVE_COST_WAIT")
        out = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"), cash=1_000_000.0)
        before_amzn = [r for r in plan["rows"] if r["ticker"] in ("VOO", "QQQM")]  # rows ahead of AMZN
        left = max(0.0, 1_000_000.0 - sum(out[r["ticker"]]["executable"] for r in before_amzn))
        self.assertAlmostEqual(out["AMZN"]["pilot_preview"]["executable"], min(BASE, left))
        self.assertEqual(out["AMZN"]["pilot_preview"]["limit"], "가용 현금" if left < BASE else "월 계획 잔액")

    def test_redistribution_bonus_needs_current_gate(self):
        # technical plan positive with redistribution bonus (OKTA blocked): pilot opens only the DCA share
        plan, d = plan_for("STRENGTH_ADD_ON_OK")
        amzn_main = next(r for r in plan["rows"] if r["ticker"] == "AMZN")
        self.assertGreater(amzn_main["final_alloc"], BASE)
        waiting = execution(plan, d, amzn_today=today_row("대기/관찰", "R/R 1 미만", "rr"))["AMZN"]
        self.assertAlmostEqual(waiting["pilot_preview"]["executable"], BASE)
        self.assertEqual(waiting["executable"], 0.0)
        go = execution(plan, d, amzn_today=today_row("실행가능", "R/R·패턴·방어 게이트 통과"))["AMZN"]
        self.assertAlmostEqual(go["executable"], amzn_main["final_alloc"])
        self.assertAlmostEqual(go["pilot_preview"]["executable"], go["executable"])

    def test_amounts_unit(self):
        row = {"final_alloc": 100.0, "base_alloc": 60.0, "multiplier": 1.0}
        ok = {"allowed": True}
        a = core_stock_amounts(pilot_row=row, pilot_gate=ok, c1_allowed=False, executed_krw=0.0,
                               shortfall_krw=1e9, cash_krw=1e9)
        self.assertEqual((a["executable"], a["dca_budget"], a["tactical_extra"]), (60.0, 60.0, 40.0))
        a = core_stock_amounts(pilot_row=row, pilot_gate=ok, c1_allowed=True, executed_krw=70.0,
                               shortfall_krw=1e9, cash_krw=1e9)
        self.assertEqual(a["executable"], 30.0)
        a = core_stock_amounts(pilot_row={"signal_unknown": True}, pilot_gate=ok, c1_allowed=False,
                               executed_krw=0.0, shortfall_krw=1e9, cash_krw=1e9)
        self.assertIsNone(a["executable"])

    def test_preview_text_and_risk(self):
        self.assertIn("−44.6%", CORE_STOCK_RISK_TEXT)
        self.assertIn("−58.6%", CORE_STOCK_RISK_TEXT)
        text = preview_text({"executable": 62_500.0, "limit": "월 계획 잔액", "reason": "타이밍 대기",
                             "dca_budget": 62_500.0, "budget_source": "정기적립 예산(목표비중 몫)",
                             "redistribution_cut": 62_500.0})
        self.assertIn("62,500원", text)
        self.assertIn("재분배", text)


if __name__ == "__main__":
    unittest.main()
