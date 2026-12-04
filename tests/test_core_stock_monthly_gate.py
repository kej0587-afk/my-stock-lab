"""V1: core-stock monthly gate (pilot draft) — one case per row of the design table."""
import unittest

from stock_lab_core.execution_gate import build_execution_gate
from stock_lab_core.monthly_execution import (CORE_STOCK_STRUCTURE_TEXT, core_stock_monthly_gate, monthly_gate,
                                              TYPE_STOCK)


def row(state, reason="", ids="", code="", basis="", **extra):
    r = {"게이트상태": state, "게이트근거": reason, "게이트근거ID": ids, "판정코드": code, "핵심근거": basis}
    r.update(extra)
    return r


class CoreStockGateTable(unittest.TestCase):
    def test_executable(self):
        self.assertEqual(core_stock_monthly_gate(row("실행가능"))[0], True)

    def test_timing_wait_allowed(self):
        for reason in ("R/R 0.59 < 1 · 조건 확인 대기", "과열/추격금지", "하락/저항 패턴 확인 필요", "주의 판정은 실행 전 조건 확인"):
            self.assertTrue(core_stock_monthly_gate(row("대기/관찰", reason, "rr|entry"))[0], reason)

    def test_leverage_wait_blocked(self):
        self.assertFalse(core_stock_monthly_gate(row("대기/관찰", "레버리지 조건부 확인 대기", "leverage"))[0])

    def test_watch_only_allowed(self):
        self.assertTrue(core_stock_monthly_gate(row("관망", "실행 신호 아님", "entry"))[0])

    def test_structure_ma50_only_allowed(self):
        ok, text = core_stock_monthly_gate(row("방어우선", "시장/가격/추세 방어 신호 우선", "structure",
                                               "STRUCTURE_DAMAGE_HOLDING_CHECK",
                                               "MA50 하회 (대장주 요건 미충족) / MA20 하회 + RS ➖보통"))
        self.assertTrue(ok)
        self.assertEqual(text, CORE_STOCK_STRUCTURE_TEXT)

    def test_structure_with_drawdown_text_blocked(self):
        self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_NO_ENTRY",
                                                     "MA50 하회 / 고점대비 -22%"))[0])
        self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_NO_ENTRY",
                                                     "MA50 하회 / 단일 봉 -7%"))[0])

    def test_severe_codes_blocked(self):
        for code in ("PRICE_DRAWDOWN_HOLDING", "DRAWDOWN_20_NO_ENTRY", "SINGLE_DAY_BREAKDOWN", "DOWNTREND_NO_ENTRY",
                     "REVERSE_TREND_WAIT"):
            self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", code, "MA50 하회"))[0], code)

    def test_other_defense_blocked(self):
        for ids in ("market", "macro", "weight", "gate.hard_block", "quality", "gate.unresolved"):
            self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", ids, "STRUCTURE_DAMAGE_X", "MA50 하회"))[0], ids)

    def test_data_check_blocked(self):
        for ids in ("data", "macro", "mtf", "data.price", "overheat", "rr"):
            self.assertFalse(core_stock_monthly_gate(row("데이터확인", "x", ids))[0], ids)

    def test_missing_gate_unknown(self):
        self.assertIsNone(core_stock_monthly_gate({})[0])
        self.assertIsNone(core_stock_monthly_gate(None)[0])

    def test_structure_exception_keeps_residual_data_blocks(self):
        self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_HOLDING_CHECK",
                                                     "MA50 하회", 매크로상태="UNKNOWN", 매크로누락="VIX"))[0])
        self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_HOLDING_CHECK",
                                                     "MA50 하회", RSI=float("nan")))[0])
        self.assertFalse(core_stock_monthly_gate(row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_HOLDING_CHECK",
                                                     "MA50 하회", 시장실행상태="시장정보 확인 필요: KR"))[0])

    def test_composite_market_defense_wins_from_real_gate(self):
        # Market defense is checked before structure in build_execution_gate, so the composite row reports market.
        r = {"판정코드": "STRUCTURE_DAMAGE_HOLDING_CHECK", "핵심근거": "MA50 하회", "판정분류": "caution",
             "시장실행상태": "시장방어: 미장 신규/추매 중단", "데이터상태": "OK", "RSI": 45, "MFI": 40, "볼린저 %B": 0.3}
        r.update(build_execution_gate(r))
        self.assertEqual(r["게이트근거ID"], "market")
        self.assertFalse(core_stock_monthly_gate(r)[0])

    def test_composite_data_check_wins_from_real_gate(self):
        r = {"판정코드": "STRUCTURE_DAMAGE_HOLDING_CHECK", "핵심근거": "MA50 하회", "데이터상태": "가격 결측"}
        r.update(build_execution_gate(r))
        self.assertEqual(r["게이트상태"], "데이터확인")
        self.assertFalse(core_stock_monthly_gate(r)[0])

    def test_mtf_damage_reevaluates_other_blocks(self):
        r = {"판정코드": "S_PULLBACK_ADD_ON", "판정분류": "caution", "상위시간대상태": "상위 시간대 경고",
             "데이터상태": "OK", "RSI": 45, "MFI": 40, "볼린저 %B": 0.3, "RR값": 0.6}
        r.update(build_execution_gate(r))
        self.assertEqual(r["게이트근거ID"], "mtf")
        self.assertTrue(core_stock_monthly_gate(r)[0])
        r2 = dict(r, 매크로상태="UNKNOWN", 매크로누락="VIX")
        self.assertFalse(core_stock_monthly_gate(r2)[0])

    def test_existing_stock_gate_unchanged(self):
        self.assertEqual(monthly_gate(TYPE_STOCK, "방어우선", "x")[0], False)
        self.assertEqual(monthly_gate(TYPE_STOCK, "대기/관찰", "R/R 0.5 < 1")[0], False)


class StopRuleAndPilot(unittest.TestCase):
    """S2 stop rule with official sessions (user review 2026-12-04 17:56 KST: a missing month-end close must
    give 미확인, never a resumed/open state)."""

    def _data(self, below_months, end="2026-12-02"):
        import numpy as np
        import pandas as pd
        from stock_lab_core.report_eventstudy import _exchange_schedule
        sessions = _exchange_schedule("US", "2025-01-01", end).index.tz_localize(None).normalize()
        values = np.full(len(sessions), 100.0)
        months = sessions.to_period("M")
        cur = pd.Timestamp(end).to_period("M")
        for k in range(1, below_months + 1):
            values[months == cur - k] = 60.0
        return pd.Series(values, index=sessions), sessions

    def _state(self, close, sessions, today="2026-12-02"):
        import pandas as pd
        from stock_lab_core.monthly_execution import core_stock_stop_state
        return core_stock_stop_state(close, sessions=sessions, today=pd.Timestamp(today))

    def test_stop_after_six_months(self):
        close, sessions = self._data(6)
        self.assertTrue(self._state(close, sessions)["stopped"])
        close, sessions = self._data(5)
        self.assertFalse(self._state(close, sessions)["stopped"])

    def test_missing_month_end_close_is_unknown_not_resumed(self):
        # Reproduces the review: with 11/30 the rule says 중단; dropping only the 11/30 close used to adopt
        # 11/27 as the month-end and report 해당 없음. It must now be 미확인.
        import pandas as pd
        close, sessions = self._data(6)
        self.assertTrue(self._state(close, sessions)["stopped"])
        st = self._state(close.drop(pd.Timestamp("2026-11-30")), sessions)
        self.assertIsNone(st["stopped"], st)
        self.assertIn("2026-11-30", st["text"])
        # the same when the series is not stopped: an unverifiable month never reads as 해당 없음
        close, sessions = self._data(0)
        self.assertIsNone(self._state(close.drop(pd.Timestamp("2026-10-30")), sessions)["stopped"])

    def test_no_calendar_is_unknown(self):
        close, _ = self._data(6)
        self.assertIsNone(self._state(close, None)["stopped"])

    def test_current_month_not_used(self):
        close, sessions = self._data(6)
        # in December the running month is excluded; November is the last completed month
        self.assertTrue(self._state(close, sessions, today="2026-12-31")["stopped"])
        st = self._state(close[close.index < "2026-12-01"], sessions[sessions < "2026-12-01"], today="2026-11-27")
        self.assertFalse(st["stopped"], st)   # Jun–Oct below only 5 of May–Oct

    def test_short_history_unknown(self):
        import pandas as pd
        close, sessions = self._data(0)
        self.assertIsNone(self._state(close.tail(150), sessions)["stopped"])
        self.assertIsNone(self._state(None, sessions)["stopped"])
        self.assertIsNone(self._state(pd.Series(dtype=float), sessions)["stopped"])

    def test_pilot_gate_priority(self):
        from stock_lab_core.monthly_execution import core_stock_pilot_gate
        ok = row("방어우선", "x", "structure", "STRUCTURE_DAMAGE_HOLDING_CHECK", "MA50 하회")
        self.assertTrue(core_stock_pilot_gate(ok, {"stopped": False, "text": ""})["allowed"])
        self.assertFalse(core_stock_pilot_gate(ok, {"stopped": True, "text": "중단"})["allowed"])
        self.assertIsNone(core_stock_pilot_gate(ok, {"stopped": None, "text": "미확인"})["allowed"])
        blocked = row("방어우선", "x", "market", "STRUCTURE_DAMAGE_HOLDING_CHECK", "MA50 하회")
        self.assertFalse(core_stock_pilot_gate(blocked, {"stopped": False, "text": ""})["allowed"])
        self.assertIsNone(core_stock_pilot_gate({}, {"stopped": False, "text": ""})["allowed"])


class ExecutionRowsPilotScope(unittest.TestCase):
    def _rows(self, gates, pilot_set=None, preview_set=None):
        import pandas as pd
        from stock_lab_core import monthly_execution_view as v
        calc = [{"ticker": t, "name": t, "bucket": "core", "is_etf": False, "final_alloc": 300000.0} for t in gates]
        hold = pd.DataFrame([{"티커": t, "목표비중": 6.0, "현재비중": 2.0} for t in gates])
        old = (v.CORE_STOCK_PILOT_TICKERS, v.CORE_STOCK_PREVIEW_TICKERS)
        if pilot_set is not None:
            v.CORE_STOCK_PILOT_TICKERS = frozenset(pilot_set)
        if preview_set is not None:
            v.CORE_STOCK_PREVIEW_TICKERS = frozenset(preview_set)
        try:
            return v.build_execution_rows(calc, hold, total_asset=1e8, cash_krw=1e7,
                                          gate_reader=lambda t: gates[t], decisions={}, confirmed={},
                                          executed={}, executed_status="ok")
        finally:
            v.CORE_STOCK_PILOT_TICKERS, v.CORE_STOCK_PREVIEW_TICKERS = old

    def _gate(self):
        return {"state": "방어우선", "reason": "시장/가격/추세 방어 신호 우선",
                "core_stock": {"allowed": True, "reason": CORE_STOCK_STRUCTURE_TEXT}}

    @staticmethod
    def _core(rows):
        return [{k: v for k, v in r.items() if k != "pilot_preview"} for r in rows]

    def test_default_is_preview_only(self):
        from stock_lab_core.monthly_execution import CORE_STOCK_PILOT_TICKERS, CORE_STOCK_PREVIEW_TICKERS
        self.assertEqual(CORE_STOCK_PILOT_TICKERS, frozenset())
        self.assertEqual(CORE_STOCK_PREVIEW_TICKERS, frozenset({"AMZN"}))
        gates = {"AMZN": self._gate(), "GOOGL": self._gate()}
        out = {r["ticker"]: r for r in self._rows(gates)}
        # ③ unchanged (current C1 blocks), preview shows the pilot amount beside it
        self.assertEqual(out["AMZN"]["type"], "long_term_stock")
        self.assertEqual(out["AMZN"]["executable"], 0)
        self.assertGreater(out["AMZN"]["pilot_preview"]["executable"], 0)
        self.assertIsNone(out["GOOGL"]["pilot_preview"])

    def test_default_equals_current_for_every_row(self):
        gates = {"AMZN": self._gate(), "GOOGL": self._gate()}
        current = self._rows({k: {kk: vv for kk, vv in g.items() if kk != "core_stock"} for k, g in gates.items()},
                             preview_set=())
        self.assertEqual(self._core(self._rows(gates)), self._core(current))

    def test_preview_does_not_consume_cash(self):
        gates = {"AMZN": self._gate(), "GOOGL": {"state": "실행가능", "reason": "R/R·패턴·방어 게이트 통과"}}
        with_preview = {r["ticker"]: r for r in self._rows(gates)}
        without = {r["ticker"]: r for r in self._rows(gates, preview_set=())}
        self.assertEqual(with_preview["GOOGL"]["executable"], without["GOOGL"]["executable"])

    def test_activation_changes_only_amzn(self):
        gates = {"AMZN": self._gate(), "GOOGL": self._gate()}
        out = {r["ticker"]: r for r in self._rows(gates, pilot_set={"AMZN"})}
        self.assertEqual(out["AMZN"]["type"], "core_stock")
        self.assertGreater(out["AMZN"]["executable"], 0)
        self.assertEqual(out["GOOGL"]["type"], "long_term_stock")
        self.assertEqual(out["GOOGL"]["executable"], 0)

    def test_preview_unknown_without_pilot_gate(self):
        gates = {"AMZN": {"state": "방어우선", "reason": "x"}}
        out = self._rows(gates)[0]
        self.assertIsNone(out["pilot_preview"]["executable"])
        self.assertEqual(out["executable"], 0)


if __name__ == "__main__":
    unittest.main()
