"""SOXL 급락 반등 단기 스윙 · forward mock ledger (user rules fixed 2026-11-29 17:34 KST).

Research record only. Nothing here grants an entry, changes 투자판정·시장방어·월적립·L3 or an order amount.

Rules (user, 2026-11-29; costs/gaps/lockout = PR #108 protocol 5ada8a50):
1. Signal: completed regular close <= 80% of the highest regular close of the previous 20 sessions
   (signal day excluded). Mock entry at the next regular open (+0.10% buy slippage, 0.05% commission).
2. +10% base and +20% comparison share the same entry fill and USD 10,000 amount. Stop −10% from the fill.
   Max hold 10 sessions including the entry day; unfinished positions exit at the 10th close.
   Gap through the stop exits at the open; a gap over the target fills at the target; stop first if both touch.
   Sell slippage 0.10% + commission 0.05%. Common lockout: entry day + 9 sessions, no overlapping lots.
3. Only signals after the last session before the decision (2026-11-27) are "new". The lockout chain continues
   from the last #108 mock entry (2026-11-24) so the forward record uses exactly the historical rule.
"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd

from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)

RULE = {"lookback": 20, "drop": 0.20, "stop": 0.10, "targets": (0.10, 0.20), "hold": 10,
        "buy_slippage": 0.001, "sell_slippage": 0.001, "commission": 0.0005, "cash": 10_000.0}
CRITERIA_FIXED = "2026-11-29 17:34 KST"
LAST_SESSION_BEFORE_CRITERIA = pd.Timestamp("2026-11-27")
ANCHOR_ENTRY = pd.Timestamp("2026-11-24")  # #108 trade 140 (close-confirmed, 20-day high)
APP_STATUS_PATH = Path(__file__).resolve().parents[1] / "docs/research/soxl_drop_rebound_forward/app_status.csv"
APP_STATUS_FIELDS = ("signal_date", "app_decision", "reason", "captured_at_kst", "source")
NO_SAMPLE = "신규 신호 0건·성과 미산출"
HISTORY_108 = ("과거 비교(#108, 2010-03-11~2026-11-25 종가 기준, 같은 규칙): 모의 진입 140건 · +10% 비용 후 승률 57.14%·평균 +0.93% · "
               "+20% 43.57%·+1.18% · 최악 −23.01%(갭 손절) · 2026년 15건 평균 −1.38%/−0.98%. "
               "민감도(#114): 손절 폭·최대 보유가 +10/+20 차이보다 결과를 좌우. 현재 가격의 승률이 아닙니다.")


def completed_bars(daily):
    """Completed regular daily OHLC only; incomplete live rows and invalid prices are dropped, never filled."""
    if daily is None or getattr(daily, "empty", True) or not {"Open", "High", "Low", "Close"} <= set(daily.columns):
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Dividends"])
    frame = daily
    if "LiveQuoteOnly" in frame:
        frame = frame.loc[~frame["LiveQuoteOnly"].astype("boolean").fillna(False).astype(bool)]
    out = frame[["Open", "High", "Low", "Close"]].apply(pd.to_numeric, errors="coerce")
    out["Dividends"] = pd.to_numeric(frame["Dividends"], errors="coerce") if "Dividends" in frame else np.nan
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is not None:
        idx = idx.tz_convert("America/New_York").tz_localize(None)
    out.index = idx.normalize()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    ok = out[["Open", "High", "Low", "Close"]].gt(0).all(axis=1) & np.isfinite(out[["Open", "High", "Low", "Close"]]).all(axis=1)
    return out.loc[ok]


def simulate(frame, entry_index, target, rule=RULE):
    """One paired arm for a next-open entry; mirrors scripts/soxl_drawdown_engine.simulate_trade."""
    fill = float(frame.Open.iloc[entry_index]) * (1 + rule["buy_slippage"])
    units = rule["cash"] / (fill * (1 + rule["commission"]))
    stop_price, target_price = fill * (1 - rule["stop"]), fill * (1 + target)
    last = entry_index + rule["hold"] - 1
    dividends, reason, i, raw = 0.0, None, entry_index, None
    for i in range(entry_index, min(last, len(frame) - 1) + 1):
        row = frame.iloc[i]
        if i > entry_index:
            div = row.Dividends
            dividends += units * (0.0 if pd.isna(div) else float(div))
            if row.Open <= stop_price:
                raw, reason = float(row.Open), "stop_gap"
                break
            if row.Open >= target_price:
                raw, reason = target_price, "target_gap"
                break
        stop_hit, target_hit = row.Low <= stop_price, row.High >= target_price
        if stop_hit:
            raw, reason = stop_price, ("stop_both" if target_hit else "stop")
            break
        if target_hit:
            raw, reason = target_price, "target"
            break
    if reason is None:
        if last > len(frame) - 1:
            return {"target": target, "state": "open", "held": len(frame) - entry_index,
                    "stop_price": stop_price, "target_price": target_price}
        i, raw, reason = last, float(frame.Close.iloc[last]), "horizon"
    proceeds = units * raw * (1 - rule["sell_slippage"]) * (1 - rule["commission"])
    pnl = proceeds + dividends - rule["cash"]
    return {"target": target, "state": "closed", "exit_date": frame.index[i], "exit_reason": reason,
            "held": i - entry_index + 1, "net_return": pnl / rule["cash"], "net_pnl": pnl,
            "stop_price": stop_price, "target_price": target_price}


def chain(frame, next_entry=0, rule=RULE):
    """Close-confirmed 20-day-high signals in order, with the common lockout. Returns one dict per signal day."""
    close = frame.Close
    ref = close.shift(1).rolling(rule["lookback"], min_periods=rule["lookback"]).max()
    rows = []
    for i in range(len(frame)):
        if pd.isna(ref.iloc[i]) or close.iloc[i] > ref.iloc[i] * (1 - rule["drop"]):
            continue
        window = close.iloc[i - rule["lookback"]:i]
        row = {"signal_date": frame.index[i], "reference_price": float(ref.iloc[i]),
               "reference_date": window.idxmax(), "trigger": float(ref.iloc[i]) * (1 - rule["drop"]),
               "signal_close": float(close.iloc[i]), "drawdown": float(close.iloc[i] / ref.iloc[i] - 1)}
        j = i + 1
        if j < next_entry:
            row.update(status="lockout", lock_from=frame.index[next_entry - rule["hold"]],
                       lockout_last=frame.index[next_entry - 1] if next_entry - 1 < len(frame) else None)
        elif j >= len(frame):
            row.update(status="pending_open")
        else:
            fill = float(frame.Open.iloc[j]) * (1 + rule["buy_slippage"])
            last = j + rule["hold"] - 1
            row.update(status="entered", entry_index=j, entry_date=frame.index[j],
                       entry_open=float(frame.Open.iloc[j]), entry_fill=fill, stop_price=fill * (1 - rule["stop"]),
                       target_prices={t: fill * (1 + t) for t in rule["targets"]},
                       last_hold_date=frame.index[last] if last < len(frame) else None,
                       arms={t: simulate(frame, j, t, rule) for t in rule["targets"]})
            next_entry = j + rule["hold"]
        rows.append(row)
    return rows, next_entry


def load_app_status(path=APP_STATUS_PATH):
    """Recorded 당시 앱 허용/보류 by signal date. Missing file or rows mean 미기록, never 허용."""
    try:
        with open(path, encoding="utf-8") as handle:
            return {r["signal_date"]: r for r in csv.DictReader(handle) if r.get("signal_date")}
    except (OSError, csv.Error, KeyError):
        return {}


def forward_ledger(daily, *, app_status=None, rule=RULE):
    """New signals after the decision. `status` is ok / data_gap; rows hold the fields the user asked to keep."""
    frame = completed_bars(daily)
    if frame.empty or ANCHOR_ENTRY not in frame.index:
        return {"status": "data_gap", "rows": [], "last_bar": frame.index[-1] if len(frame) else None,
                "note": "일봉에 직전 모의 진입일 2026-11-24가 없어 재진입 제한을 이어 계산할 수 없음"}
    start = frame.index.get_loc(ANCHOR_ENTRY)
    if start < rule["lookback"]:
        return {"status": "data_gap", "rows": [], "last_bar": frame.index[-1],
                "note": "직전 20거래일 최고 종가 계산에 필요한 일봉 부족"}
    signals, next_entry = chain(frame, next_entry=start + rule["hold"], rule=rule)
    recorded = load_app_status() if app_status is None else app_status
    rows = [dict(r, app=recorded.get(r["signal_date"].strftime("%Y-%m-%d")))
            for r in signals if r["signal_date"] > LAST_SESSION_BEFORE_CRITERIA]
    lock_end = frame.index[next_entry - 1] if next_entry - 1 < len(frame) else None
    # A close signal on the last locked session may enter the next open (#108), so it is locked only before it.
    return {"status": "ok", "rows": rows, "last_bar": frame.index[-1], "next_entry_index": next_entry,
            "last_entry": frame.index[next_entry - rule["hold"]], "lockout_last": lock_end,
            "lockout_left": max(0, next_entry - len(frame)), "lockout_active": len(frame) - 1 < next_entry - 1,
            "dividends_known": bool(frame["Dividends"].notna().all()), "note": ""}


def _d(value):
    return "-" if value is None or pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d")


def _usd(value):
    return "-" if value is None else f"${value:,.2f}"


def _arm_text(arm):
    if arm is None:
        return "-"
    if arm["state"] == "open":
        return f"보유 중 {arm['held']}/10일 · 성과 미산출"
    names = {"target": "익절", "target_gap": "갭 익절", "stop": "손절", "stop_gap": "갭 손절",
             "stop_both": "손절(같은 봉 양방향)", "horizon": "10일째 종가"}
    return f"{_d(arm['exit_date'])} {names.get(arm['exit_reason'], arm['exit_reason'])} {arm['net_return'] * 100:+.2f}%"


def app_text(row, current_gate=None, last_bar=None):
    app = row.get("app")
    if app:
        return f"{app.get('app_decision', '미확인')} · {app.get('reason', '')} ({app.get('captured_at_kst', '')} 기록)"
    if current_gate and last_bar is not None and row["signal_date"] == last_bar:
        return f"현재 화면: {current_gate} (기록 전)"
    return "미기록 · 당시 앱 판정 기록 없음"


def display_rows(ledger, current_gate=None):
    """Korean columns in the order the user listed them."""
    out = []
    for r in ledger.get("rows", []):
        base = {"신호일": _d(r["signal_date"]),
                "기준가(직전 20일 최고 종가)": f"{_usd(r['reference_price'])} ({_d(r['reference_date'])})",
                "신호 종가·하락률": f"{_usd(r['signal_close'])} · {r['drawdown'] * 100:+.1f}%"}
        if r["status"] == "entered":
            arms = r["arms"]
            base.update({"모의 진입가": f"{_usd(r['entry_fill'])} ({_d(r['entry_date'])} 시가 {_usd(r['entry_open'])}+0.10%)",
                         "익절가 +10% / +20%": f"{_usd(r['target_prices'][0.10])} / {_usd(r['target_prices'][0.20])}",
                         "손절가 −10%": _usd(r["stop_price"]),
                         "최대 보유일": _d(r["last_hold_date"]) if r["last_hold_date"] is not None else "진입일 포함 10거래일째(미도래)",
                         "+10% 결과": _arm_text(arms[0.10]), "+20% 결과": _arm_text(arms[0.20])})
        elif r["status"] == "pending_open":
            base.update({"모의 진입가": "다음 정규장 시가 대기(+0.10%)", "익절가 +10% / +20%": "진입가×1.10 / ×1.20",
                         "손절가 −10%": "진입가×0.90", "최대 보유일": "진입일 포함 10거래일째 종가",
                         "+10% 결과": "미진입", "+20% 결과": "미진입"})
        else:
            last = r.get("lockout_last")
            limit = (f"마지막 제한 세션 {_d(last)}" if last is not None
                     else f"직전 모의 진입 {_d(r.get('lock_from'))} 포함 10세션")
            base.update({"모의 진입가": f"없음 · 재진입 제한({limit})",
                         "익절가 +10% / +20%": "-", "손절가 −10%": "-", "최대 보유일": "-",
                         "+10% 결과": "-", "+20% 결과": "-"})
        base["당시 앱 허용/보류와 이유"] = app_text(r, current_gate, ledger.get("last_bar"))
        out.append(base)
    return out


def defense_comparison(ledger):
    """Same-rule comparison of what 보류 avoided or missed. Only closed arms with a recorded app decision count."""
    rows = ledger.get("rows", [])
    entered = [r for r in rows if r["status"] == "entered"]
    if not rows:
        return {"text": NO_SAMPLE, "signals": 0}
    out = {"signals": len(rows), "entered": len(entered), "by_target": {}}
    for t in RULE["targets"]:
        closed = [r for r in entered if r["arms"][t]["state"] == "closed"]
        held = [r for r in closed if (r.get("app") or {}).get("app_decision") == "보류"]
        out["by_target"][t] = {"closed": len(closed),
                               "held_avoided_loss": sum(r["arms"][t]["net_return"] < 0 for r in held),
                               "held_missed_gain": sum(r["arms"][t]["net_return"] > 0 for r in held),
                               "unrecorded": sum(not r.get("app") for r in closed)}
    parts = [f"+{int(t * 100)}% 완료 {v['closed']}건(보류 중 손실 회피 {v['held_avoided_loss']} · 놓친 반등 "
             f"{v['held_missed_gain']} · 앱 판정 미기록 {v['unrecorded']})" for t, v in out["by_target"].items()]
    out["text"] = f"신규 신호 {len(rows)}건 · 모의 진입 {len(entered)}건 · " + " / ".join(parts)
    return out
