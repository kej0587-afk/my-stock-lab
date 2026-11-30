"""KODEX 코스닥150레버리지 상승추세 눌림 모의 관찰 장부 (research record only; not imported by the app).

User decision 2026-11-29 22:26 KST: mock ledger only, rule fixed in advance, never linked to real-buy permission or
recommendations. The rule is the one picked in docs/maintenance/20261129_kr_leveraged_report.md §3 (not re-optimised):
  regime  : KODEX 코스닥150 (229200) close > SMA200 and SMA200 > SMA200 20 sessions earlier (signal day close)
  signal  : 233740 close <= highest close of the previous 20 sessions x (1 - 0.75 x sigma60 x sqrt(20))
  entry   : next regular open + 0.05% slippage, commission 0.015%; next signal only after the hold ends (lockout)
  exit    : target = entry x (1 + 1.0 x sigma60 x sqrt(10)); NO stop (pre-registered pick); max 5 sessions incl. entry,
            else 5th close; sell slippage 0.05% + commission 0.015%; ETF sell tax 0; income tax excluded
Comparisons: same-regime random buy (every regime-up day, next open, same exits, no lockout) and cash (0%).
Independent phases: uptrend phase = run of regime-up sessions; pullback episode = from a signal until 233740 closes at
or above that signal's 20-day reference, or the regime ends.
History = 2015-12-17 ~ 2026-11-27 (Naver snapshot + scaled Yahoo prefix); signals after 2026-11-27 are "new".

  python scripts/mock_kr_pullback_ledger.py            # snapshot + Naver completed KRX sessions
  python scripts/mock_kr_pullback_ledger.py --offline  # snapshot only
A failed fetch, a missing completed session or a revised overlap exits with an error and writes nothing
(never "신규 신호 0건"). Re-running on the same data rewrites identical files.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kr_ledger_close_check import evidence_root, verify_ledger_closes
import research_kr_leveraged as kr  # noqa: E402
import short_term_products_engine as eng  # noqa: E402
from mock_stock_ledgers import completed_sessions, fetch_naver  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/research/kosdaq150_pullback_forward"
SYMBOL, REGIME = "233740.KS", "229200.KS"
LAST_SESSION_BEFORE = pd.Timestamp("2026-11-27")
RULE = dict(strategy="uptrend_pullback", k=0.75, lookback=20, tp_kind="vol", tp_m=1.0, stop=None, hold=5,
            commission=kr.BASE.commission, slippage=kr.BASE.slippage)
NO_SAMPLE = "신규 신호 0건 · 성과 미산출"
COLUMNS = ["signal_date", "reference_price", "reference_date", "drop_threshold", "signal_close", "drawdown",
           "regime_close", "regime_sma200", "uptrend_phase", "pullback_episode", "episode_first", "status",
           "entry_date", "next_open", "entry_gap", "entry_fill", "buy_cost", "target_price", "stop", "last_hold_date",
           "exit_date", "exit_reason", "net_return", "mae_since_entry", "control_same_regime_mean", "cash_return"]


def _check_fresh(snapshot: pd.DataFrame, fresh: pd.DataFrame, name: str) -> pd.DataFrame:
    cols = ["Open", "High", "Low", "Close"]
    overlap = snapshot.index.intersection(fresh.index)
    if len(overlap) < 5:
        raise SystemExit(f"{name}: fewer than 5 overlapping sessions with the snapshot; not merged")
    if not np.allclose(snapshot.loc[overlap, cols], fresh.loc[overlap, cols], rtol=1e-6):
        raise SystemExit(f"{name}: fresh bars disagree with the snapshot (distribution or revision?); not merged")
    return pd.concat([snapshot, fresh.loc[fresh.index > snapshot.index[-1]]])


def fetch_fresh(sym: str, now) -> pd.DataFrame:
    """Completed XKRX sessions only (close + 1h); a missing completed session aborts and nothing is written."""
    done = completed_sessions("kr", "2026-10-01", now)
    raw = fetch_naver(sym.removesuffix(".KS"), count=len(done) + 5)
    completed = raw.loc[raw.index.isin(done)].sort_index()
    if completed.index.has_duplicates or completed["Halt"].any():
        raise SystemExit(f"{sym}: duplicate or halted Naver session; not recorded")
    data = completed[["Open", "High", "Low", "Close", "Volume"]].copy()
    missing = done.difference(data.index)
    if len(missing):
        raise SystemExit(f"{sym}: missing completed sessions, not filled: {[str(d.date()) for d in missing]}")
    if (not np.isfinite(data.to_numpy()).all() or (data <= 0).any().any()
            or (data.High < data[["Open", "Low", "Close"]].max(axis=1)).any()
            or (data.Low > data[["Open", "Close"]].min(axis=1)).any()):
        raise SystemExit(f"{sym}: invalid OHLC on a completed session; not recorded")
    data["Dividends"] = 0.0
    return data


def load(offline: bool, now=None) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    frame, meta = kr.load_kr(SYMBOL)
    regime, rmeta = kr.load_kr(REGIME)
    if meta["missing_sessions"] or rmeta["missing_sessions"]:
        raise SystemExit("snapshot has missing sessions; not recorded")
    info = dict(fetched_at_utc=None)
    if not offline:
        now = now or datetime.now(timezone.utc)
        try:
            evidence_root()
            frame = _check_fresh(frame, fetch_fresh(SYMBOL, now), SYMBOL)
            regime = _check_fresh(regime, fetch_fresh(REGIME, now), REGIME)
            verify_ledger_closes(SYMBOL.split(".")[0], frame, LAST_SESSION_BEFORE, 61, now)
            verify_ledger_closes(REGIME.split(".")[0], regime, LAST_SESSION_BEFORE, 220, now)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        info["fetched_at_utc"] = pd.Timestamp(now).isoformat(timespec="seconds")
    if not frame.index.equals(regime.loc[regime.index >= frame.index[0]].index):
        raise SystemExit("product and regime sessions differ; not recorded")
    return frame, regime, info


def regime_state(frame: pd.DataFrame, regime: pd.DataFrame) -> pd.DataFrame:
    rc = regime.Close.reindex(frame.index)
    sma = regime.Close.rolling(200, min_periods=200).mean().reindex(frame.index)
    slope_ok = sma > regime.Close.rolling(200, min_periods=200).mean().shift(20).reindex(frame.index)
    up = ((rc > sma) & slope_ok).fillna(False)
    phase = (up & ~up.shift(1, fill_value=False)).cumsum().where(up)
    return pd.DataFrame(dict(close=rc, sma=sma, up=up, phase=phase))


def build(frame: pd.DataFrame, regime: pd.DataFrame) -> dict:
    a = eng.arrays(frame)
    o, h, l, c, _ = a
    n = len(c)
    sigma = eng.sigma60(frame.Close)
    reg = regime_state(frame, regime)
    sig = kr.signals(frame, regime.Close, RULE["strategy"], RULE["k"])
    ref = frame.Close.shift(1).rolling(RULE["lookback"], min_periods=RULE["lookback"])
    ref_max, ref_arg = ref.max().to_numpy(), ref.apply(np.argmax, raw=True).to_numpy()
    costs = kr.BASE
    control = control_trades(frame, reg, sigma)
    rows, next_entry, episode, ep_end = [], 0, 0, -1
    for i in np.nonzero(sig)[0]:
        d = RULE["k"] * sigma[i] * math.sqrt(20)
        r = dict(signal_index=int(i), signal_date=frame.index[i], reference_price=float(ref_max[i]),
                 reference_date=frame.index[i - RULE["lookback"] + int(ref_arg[i])], drop_threshold=float(d),
                 signal_close=float(c[i]), drawdown=float(c[i] / ref_max[i] - 1), regime_close=float(reg.close.iloc[i]),
                 regime_sma200=float(reg.sma.iloc[i]), uptrend_phase=int(reg.phase.iloc[i]), cash_return=0.0)
        j = i + 1
        if j < next_entry:
            r["status"] = "skipped_lockout"
        elif j >= n:
            r["status"] = "pending_entry"
            next_entry = j + RULE["hold"]
        else:
            fill = o[j] * (1 + costs.slippage)
            e = dict(signal_index=int(i), entry_index=j, entry_fill=fill, sigma=sigma[i],
                     units=costs.cash_per_trade / (fill * (1 + costs.commission)))
            tp = eng.resolve(RULE["tp_kind"], RULE["tp_m"], sigma[i])
            t = eng.simulate(a, e, tp, RULE["stop"], RULE["hold"], costs)
            closed = t["reason"] != "data_end"
            last_hold = j + RULE["hold"] - 1
            r.update(status="closed" if closed else "open", entry_index=j, entry_date=frame.index[j],
                     next_open=float(o[j]), entry_gap=float(o[j] / c[i] - 1), entry_fill=float(fill),
                     target_price=float(fill * (1 + tp)), target_return=float(tp),
                     last_hold_date=frame.index[last_hold] if last_hold < n else None,
                     exit_date=frame.index[t["exit_index"]] if closed else None,
                     exit_reason=t["reason"] if closed else None, net_return=float(t["net_return"]) if closed else None,
                     mae=float(l[j:t["exit_index"] + 1].min() / fill - 1), trade=t)
            next_entry = j + RULE["hold"]
            ctrl = [x["net_return"] for x in control if j <= x["entry_index"] <= t["exit_index"]]
            r["control_same_regime_mean"] = float(np.mean(ctrl)) if ctrl else None
        if r["status"] in ("closed", "open", "pending_entry"):
            first = i > ep_end
            if first:
                episode += 1
                after = np.nonzero((c[i + 1:] >= ref_max[i]) | ~reg.up.to_numpy()[i + 1:])[0]
                ep_end = i + 1 + after[0] if len(after) else n
            r["pullback_episode"], r["episode_first"] = episode, first
        rows.append(r)
    return dict(rows=rows, control=control, next_entry=next_entry, regime=reg, arrays=a)


def control_trades(frame: pd.DataFrame, reg: pd.DataFrame, sigma: np.ndarray) -> list[dict]:
    """Same-regime random buy: every regime-up day with sigma60, next open, same exits, no lockout."""
    a = eng.arrays(frame)
    o = a[0]
    costs = kr.BASE
    out = []
    up = reg.up.to_numpy()
    for i in range(len(o) - 1):
        if not up[i] or math.isnan(sigma[i]):
            continue
        fill = o[i + 1] * (1 + costs.slippage)
        e = dict(signal_index=i, entry_index=i + 1, entry_fill=fill, sigma=sigma[i],
                 units=costs.cash_per_trade / (fill * (1 + costs.commission)))
        t = eng.simulate(a, e, eng.resolve(RULE["tp_kind"], RULE["tp_m"], sigma[i]), RULE["stop"], RULE["hold"], costs)
        if t["reason"] != "data_end":
            t["entry_date"] = frame.index[i + 1]
            out.append(t)
    return out


def summarise(rows: list[dict], control: list[dict], arrays, start=None, end=None) -> dict:
    closed = [r for r in rows if r["status"] == "closed"]
    entered = [r for r in rows if r["status"] in ("closed", "open")]
    v = np.array([r["net_return"] for r in closed])
    ctrl = np.array([t["net_return"] for t in control
                     if (start is None or t["entry_date"] >= start) and (end is None or t["entry_date"] <= end)])
    out = dict(signals=len(rows), entries=len(entered), closed=len(closed), open=len(entered) - len(closed),
               skipped_lockout=sum(r["status"] == "skipped_lockout" for r in rows),
               uptrend_phases=len({r["uptrend_phase"] for r in entered}),
               pullback_episodes=len({r["pullback_episode"] for r in entered}),
               win=float((v > 0).mean()) if len(v) else None, mean=float(v.mean()) if len(v) else None,
               median=float(np.median(v)) if len(v) else None, worst=float(v.min()) if len(v) else None,
               target_hits=sum(r["exit_reason"] in ("target", "target_gap") for r in closed),
               worst_entry_gap=float(min(r["entry_gap"] for r in entered)) if entered else None,
               worst_mae=float(min(r["mae"] for r in entered)) if entered else None,
               hold_mean=float(np.mean([r["trade"]["hold"] for r in closed])) if closed else None,
               mdd=float(eng.strategy_mdd(arrays, [r["trade"] for r in closed], kr.BASE)) if closed else None,
               control_same_regime=dict(n=len(ctrl), mean=float(ctrl.mean()) if len(ctrl) else None,
                                        median=float(np.median(ctrl)) if len(ctrl) else None),
               cash=0.0)
    firsts = np.array([r["net_return"] for r in closed if r.get("episode_first")])
    out["first_per_episode"] = dict(n=len(firsts), mean=float(firsts.mean()) if len(firsts) else None)
    return out


def summary_text(new: list[dict]) -> str:
    if not new:
        return NO_SAMPLE
    closed = [r for r in new if r["status"] == "closed"]
    entered = [r for r in new if r["status"] in ("closed", "open")]
    pend = sum(r["status"] == "pending_entry" for r in new)
    perf = (f"완료 {len(closed)}건 평균 {np.mean([r['net_return'] for r in closed]) * 100:+.2f}%" if closed
            else "완료 0건 · 성과 미산출")
    eps = len({r["pullback_episode"] for r in new if "pullback_episode" in r})
    return (f"신규 신호 {len(new)}건 · 모의 진입 {len(entered)}건" + (f" · 진입 대기 {pend}건" if pend else "")
            + f"(독립 눌림 {eps}건) · {perf}")


def ledger_frame(rows: list[dict]) -> pd.DataFrame:
    out = []
    for r in rows:
        row = dict.fromkeys(COLUMNS, "")
        for k in ("reference_price", "drop_threshold", "signal_close", "drawdown", "regime_close", "regime_sma200",
                  "uptrend_phase", "status", "cash_return"):
            row[k] = r[k]
        row["signal_date"], row["reference_date"] = r["signal_date"].date(), r["reference_date"].date()
        row["stop"] = "없음(사전 확정 규칙)"
        if "pullback_episode" in r:
            row["pullback_episode"], row["episode_first"] = r["pullback_episode"], r["episode_first"]
        if r["status"] == "pending_entry":
            row["entry_date"] = "다음 거래일 시가(미도래)"
        if r["status"] in ("closed", "open"):
            row.update(entry_date=r["entry_date"].date(), next_open=r["next_open"], entry_gap=r["entry_gap"],
                       entry_fill=r["entry_fill"], target_price=r["target_price"], mae_since_entry=r["mae"],
                       buy_cost=f"slippage {RULE['slippage']:.2%} + commission {RULE['commission']:.3%}",
                       last_hold_date="미도래" if r["last_hold_date"] is None else r["last_hold_date"].date(),
                       control_same_regime_mean="" if r.get("control_same_regime_mean") is None
                       else r["control_same_regime_mean"])
            if r["status"] == "closed":
                row.update(exit_date=r["exit_date"].date(), exit_reason=r["exit_reason"], net_return=r["net_return"])
            else:
                row.update(exit_reason="보유 중", net_return="미산출")
        out.append(row)
    return pd.DataFrame(out, columns=COLUMNS)


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def run(offline: bool, now=None, out: Path = OUT) -> dict:
    frame, regime, info = load(offline, now)
    res = build(frame, regime)
    rows = res["rows"]
    hist = [r for r in rows if r["signal_date"] <= LAST_SESSION_BEFORE]
    new = [r for r in rows if r["signal_date"] > LAST_SESSION_BEFORE]
    a, ne, n = res["arrays"], res["next_entry"], len(frame)
    split = eng.SPLIT
    raw = frame[["Open", "High", "Low", "Close"]].to_csv(float_format="%.6f", lineterminator="\n")
    first_new = LAST_SESSION_BEFORE + pd.Timedelta(days=1)
    manifest = {
        "symbol": SYMBOL, "name": kr.NAMES[SYMBOL], "regime_source": f"{REGIME} {kr.NAMES[REGIME]}",
        "purpose": "연구용 모의 관찰 장부 · 실제 매수 허용·추천 미연결 · 실행게이트 미연결",
        "decided": "2026-11-29 22:26 KST", "source_report": "docs/maintenance/20261129_kr_leveraged_report.md §3",
        "rule": RULE, "reference": "신호일 제외 직전 20거래일 최고 종가",
        "stop_note": "사전 확정 규칙에 손절 없음 · 최대 5세션 시간 청산 · 국내 시가 갭 위험(최악 시가 갭 −13.0%) 그대로 노출",
        "comparisons": "같은 시장 국면(상승추세)의 매일 임의 매수(같은 청산·잠금 없음) / 현금 보유 0%",
        "independent_phases": "상승 국면 = 연속된 상승추세 세션 구간, 눌림 국면 = 신호부터 종가가 그 신호의 20일 기준가 이상으로 회복하거나 상승추세가 끝날 때까지",
        "data": "네이버 일봉 스냅숏(2014-09 이후, 사용자 PC 수집) + 그 이전 Yahoo, 이후 신규 세션은 네이버 정규장 일봉만",
        "history_window": [str(frame.index[0].date()), str(LAST_SESSION_BEFORE.date())], **info,
        "last_completed_bar": str(frame.index[-1].date()), "rows": n,
        "prices_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "uptrend_now": bool(res["regime"].up.iloc[-1]),
        "lockout_last": str(frame.index[ne - 1].date()) if 0 < ne <= n else ("미도래" if ne > n else "없음"),
        "lockout_sessions_left": max(0, ne - n),
        "new_signals": len(new), "summary": summary_text(new),
        "history": {"전체": summarise(hist, res["control"], a, end=LAST_SESSION_BEFORE),
                    "학습(~2018)": summarise([r for r in hist if r["signal_date"] < split], res["control"], a,
                                           end=split - pd.Timedelta(days=1)),
                    "검증(2019~)": summarise([r for r in hist if r["signal_date"] >= split], res["control"], a,
                                           start=split, end=LAST_SESSION_BEFORE)},
        "new_period": summarise(new, res["control"], a, start=first_new) if new else NO_SAMPLE}
    out.mkdir(parents=True, exist_ok=True)
    write_atomic(out / "history.csv", ledger_frame(hist).to_csv(index=False, float_format="%.6f", lineterminator="\n"))
    write_atomic(out / "ledger.csv", ledger_frame(new).to_csv(index=False, float_format="%.6f", lineterminator="\n"))
    write_atomic(out / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n")
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true")
    m = run(ap.parse_args().offline)
    print(json.dumps({k: m[k] for k in ("symbol", "last_completed_bar", "uptrend_now", "lockout_last",
                                        "lockout_sessions_left", "new_signals", "summary")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
