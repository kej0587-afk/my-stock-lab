"""TQQQ·UPRO 급락 반등 모의 관찰 장부 (research record only; not imported by the app, never a buy signal).

User decisions 2026-11-29: TQQQ 19:48 KST (−30% observation only), UPRO 20:15 KST (mock ledger only, no real-buy
permission), QLD closed as 근거 부족 (no ledger). Each symbol has its own rule, ledger, lockout chain and files;
one symbol failing never touches another symbol's files.

Rules are fixed from the 11-29 reports (not optimised): reference = highest regular close of the previous 20
sessions (signal day excluded); signal = completed close <= reference x (1 - drop); mock entry at the next regular
open (+0.10% slippage, 0.05% commission); +10% base / +20% comparison, stop −10%, max 10 sessions incl. entry,
#108 gap/lockout/sell costs. History window 2010-03-11 ~ 2026-11-27; signals after 2026-11-27 are "new".

  python scripts/mock_drop_ledger.py --symbol TQQQ                  # snapshot + fresh Yahoo completed sessions
  python scripts/mock_drop_ledger.py --symbol UPRO --offline        # snapshot only
  python scripts/mock_drop_ledger.py --symbol UPRO --record 2026-12-10 보류 "<시장방어 상태>" "<이유>" \
      --captured "2026-12-11 06:30 KST" --source "운영 화면"        # app 허용/보류 + 시장방어 as seen; never inferred
A failed fetch or a missing completed session exits with an error and writes nothing (never "신규 신호 0건").
Re-running on the same data rewrites identical files; --record refuses a second row for the same signal date.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stock_lab_core import drop_rebound_forward as fw  # noqa: E402

PRODUCTS = ROOT / "docs/research/short_term_products_20261129"
FOLLOWUP = ROOT / "docs/research/qld_upro_followup_20261129/results.json"
LAST_SESSION_BEFORE = pd.Timestamp("2026-11-27")
HISTORY_WINDOW = ["2010-03-11", "2026-11-27"]
CONFIGS = {
    "TQQQ": dict(drop=0.30, out=ROOT / "docs/research/tqqq_deep_drop_forward", decided="2026-11-29 19:48 KST",
                 report="docs/maintenance/20261129_short_term_products_report.md §3-4",
                 groups={2020: "2020년", 2022: "2022년"}),
    "UPRO": dict(drop=0.20, out=ROOT / "docs/research/upro_drop_rebound_forward", decided="2026-11-29 20:15 KST",
                 report="docs/maintenance/20261129_short_term_followup_tqqq_qld_upro.md §2",
                 groups={2020: "2020년", 2022: "2022년"}),
}
DECISIONS = ("허용", "보류", "미확인")
APP_FIELDS = ("signal_date", "app_decision", "market_defense", "reason", "captured_at_kst", "source")
LEDGER_COLUMNS = ["signal_date", "reference_price", "reference_date", "trigger", "signal_close", "drawdown", "cycle_id",
                  "cycle_first", "status", "entry_date", "next_open", "entry_fill", "buy_cost", "target_10", "target_20",
                  "stop", "last_hold_date", "mae_since_entry", "result_10", "result_20", "app_decision",
                  "market_defense", "app_reason"]


def rule(sym: str) -> dict:
    return dict(fw.RULE, drop=CONFIGS[sym]["drop"])


def year_group(sym: str, ts) -> str:
    return CONFIGS[sym]["groups"].get(pd.Timestamp(ts).year, "그 외 연도")


def app_status_path(sym: str) -> Path:
    return CONFIGS[sym]["out"] / "app_status.csv"


def load_app_status(sym: str) -> dict:
    try:
        with open(app_status_path(sym), encoding="utf-8") as h:
            return {r["signal_date"]: r for r in csv.DictReader(h) if r.get("signal_date")}
    except (OSError, csv.Error, KeyError):
        return {}


def record(sym, date, decision, defense, reason, captured, source):
    if decision not in DECISIONS:
        raise SystemExit(f"app_decision must be one of {DECISIONS}")
    pd.Timestamp(date)
    if date in load_app_status(sym):
        raise SystemExit(f"{sym} {date} already recorded")
    path = app_status_path(sym)
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="") as h:
        w = csv.writer(h, lineterminator="\n")
        if new:
            w.writerow(APP_FIELDS)
        w.writerow([date, decision, defense, reason, captured, source])


def load_snapshot(sym: str) -> pd.DataFrame:
    man = json.loads((PRODUCTS / "data_manifest.json").read_text(encoding="utf-8"))
    path = PRODUCTS / f"{sym}.csv"
    if hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != man["symbols"][sym]["sha256"]:
        raise SystemExit(f"{sym}: snapshot hash mismatch")
    return fw.completed_bars(pd.read_csv(path, index_col="Date", parse_dates=True))


def fetch_new(sym: str, now) -> pd.DataFrame:
    """Completed US regular sessions only; a missing completed session aborts (nothing written)."""
    import exchange_calendars as xc
    import yfinance as yf
    data = yf.Ticker(sym).history(start="2026-10-01", interval="1d", auto_adjust=False, back_adjust=False,
                                  repair=False, actions=True, prepost=False, timeout=30)
    if data is None or data.empty:
        raise SystemExit(f"{sym}: Yahoo returned no data")
    data.index = data.index.tz_convert("America/New_York").tz_localize(None).normalize()
    sch = xc.get_calendar("XNYS").schedule.loc[str(data.index[0].date()):str(pd.Timestamp(now).date())]
    sessions = sch.loc[sch["close"] <= pd.Timestamp(now)].index
    data = data.loc[data.index.isin(sessions)]
    missing = sessions.difference(data.index)
    if len(missing):
        raise SystemExit(f"{sym}: missing completed sessions, not filled: {[str(d.date()) for d in missing]}")
    bars = fw.completed_bars(data)
    if len(bars) != len(sessions):
        raise SystemExit(f"{sym}: invalid OHLC on a completed session; not recorded")
    return bars


def combine(snapshot: pd.DataFrame, fresh: pd.DataFrame | None) -> pd.DataFrame:
    if fresh is None or fresh.empty:
        return snapshot
    overlap = snapshot.index.intersection(fresh.index)
    cols = ["Open", "High", "Low", "Close"]
    if len(overlap) and not np.allclose(snapshot.loc[overlap, cols], fresh.loc[overlap, cols], rtol=1e-6):
        raise SystemExit("fresh bars disagree with the hashed snapshot (split or revision?); not merged")
    return pd.concat([snapshot, fresh.loc[fresh.index > snapshot.index[-1]]])


def assign_cycles(frame: pd.DataFrame, entered: list[dict]) -> None:
    """Independent drop event: lasts until close recovers above −10% of its first signal's 20-day reference."""
    c = frame.Close.to_numpy()
    pos = {d: i for i, d in enumerate(frame.index)}
    cid, end_i = 0, -1
    for r in entered:
        s = pos[r["signal_date"]]
        first = s > end_i
        if first:
            cid += 1
            rec = np.nonzero(c[s + 1:] > r["reference_price"] * 0.9)[0]
            end_i = s + 1 + rec[0] if len(rec) else len(c)
        r["cycle_id"], r["cycle_first"] = cid, first


def mae(frame: pd.DataFrame, r: dict) -> float | None:
    if r["status"] != "entered":
        return None
    arm = r["arms"][0.20]  # the longer-held arm bounds the +10% arm
    end = frame.index.get_loc(arm["exit_date"]) if arm["state"] == "closed" else len(frame) - 1
    return float(frame.Low.iloc[r["entry_index"]:end + 1].min() / r["entry_fill"] - 1)


def build(sym: str, frame: pd.DataFrame) -> dict:
    signals, next_entry = fw.chain(frame, rule=rule(sym))
    entered = [r for r in signals if r["status"] == "entered"]
    assign_cycles(frame, entered)
    for r in signals:
        r["mae"] = mae(frame, r)
    return dict(history=[r for r in signals if r["signal_date"] <= LAST_SESSION_BEFORE],
                new=[r for r in signals if r["signal_date"] > LAST_SESSION_BEFORE], next_entry=next_entry)


def stats(rows: list[dict], target: float) -> dict:
    closed = [r for r in rows if r["status"] == "entered" and r["arms"][target]["state"] == "closed"]
    firsts = [r for r in closed if r["cycle_first"]]
    out = dict(entries=sum(r["status"] == "entered" for r in rows), closed=len(closed),
               independent_events=len({r["cycle_id"] for r in rows if r["status"] == "entered"}))
    for name, sel in (("trades", closed), ("first_per_event", firsts)):
        v = np.array([r["arms"][target]["net_return"] for r in sel])
        out[name] = dict(n=len(v), win=float((v > 0).mean()) if len(v) else None,
                         mean=float(v.mean()) if len(v) else None, median=float(np.median(v)) if len(v) else None,
                         worst=float(v.min()) if len(v) else None)
    out["stops"] = sum(r["arms"][target]["exit_reason"].startswith("stop") for r in closed)
    out["gap_stops"] = sum(r["arms"][target]["exit_reason"] == "stop_gap" for r in closed)
    maes = [r["mae"] for r in closed if r["mae"] is not None]
    out["worst_mae"] = float(min(maes)) if maes else None
    return out


def history_summary(sym: str, history: list[dict]) -> list[dict]:
    groups = list(dict.fromkeys(list(CONFIGS[sym]["groups"].values()) + ["그 외 연도", "전체"]))
    out = []
    for g in groups:
        rows = history if g == "전체" else [r for r in history if year_group(sym, r["signal_date"]) == g]
        for t in fw.RULE["targets"]:
            out.append(dict(group=g, target=t, **stats(rows, t)))
    return out


def summary_text(new: list[dict]) -> str:
    if not new:
        return fw.NO_SAMPLE
    entered = [r for r in new if r["status"] == "entered"]
    parts = []
    for t in fw.RULE["targets"]:
        s = stats(new, t)
        tr = s["trades"]
        parts.append(f"+{int(t * 100)}% 완료 {tr['n']}건" + (f" 평균 {tr['mean'] * 100:+.2f}%" if tr["n"] else " · 성과 미산출"))
    events = len({r["cycle_id"] for r in entered})
    return f"신규 신호 {len(new)}건 · 모의 진입 {len(entered)}건(독립 급락 {events}건) · " + " / ".join(parts)


def ledger_rows(sym: str, rows: list[dict], app: dict) -> list[dict]:
    out = []
    for r in rows:
        a = app.get(r["signal_date"].strftime("%Y-%m-%d"), {})
        row = dict.fromkeys(LEDGER_COLUMNS, "")
        row.update(signal_date=r["signal_date"].date(), reference_price=r["reference_price"],
                   reference_date=r["reference_date"].date(), trigger=r["trigger"], signal_close=r["signal_close"],
                   drawdown=r["drawdown"], status=r["status"], app_decision=a.get("app_decision", "미기록"),
                   market_defense=a.get("market_defense", "미기록"), app_reason=a.get("reason", ""))
        if r["status"] == "entered":
            row.update(cycle_id=r["cycle_id"], cycle_first=r["cycle_first"], entry_date=r["entry_date"].date(),
                       next_open=r["entry_open"], entry_fill=r["entry_fill"],
                       buy_cost=f"slippage {fw.RULE['buy_slippage']:.2%} + commission {fw.RULE['commission']:.2%}",
                       target_10=r["target_prices"][0.10], target_20=r["target_prices"][0.20], stop=r["stop_price"],
                       last_hold_date="" if r["last_hold_date"] is None else r["last_hold_date"].date(),
                       mae_since_entry=r["mae"], result_10=fw._arm_text(r["arms"][0.10]),
                       result_20=fw._arm_text(r["arms"][0.20]))
        out.append(row)
    return out


def synthetic_reference(sym: str):
    if sym != "UPRO" or not FOLLOWUP.exists():
        return None
    res = json.loads(FOLLOWUP.read_text(encoding="utf-8"))["synthetic"]["UPRO"]
    return {"label": "합성 스트레스(지수 3배 합성, 실제 거래·승률 아님, 합산 금지)",
            "periods": {name: {tp: {k: v[tp]["all"].get(k) for k in ("n", "win", "mean", "median", "worst")}
                               for tp in ("tp10", "tp20")} | {"independent_events": v["tp10"]["cycles"]["count"]}
                        for name, v in res.items()}}


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def run(sym: str, offline: bool, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    frame = combine(load_snapshot(sym), None if offline else fetch_new(sym, now))
    res = build(sym, frame)
    app = load_app_status(sym)
    out = CONFIGS[sym]["out"]
    out.mkdir(parents=True, exist_ok=True)
    ne, r = res["next_entry"], rule(sym)
    raw = frame[["Open", "High", "Low", "Close"]].to_csv(float_format="%.6f", lineterminator="\n")
    manifest = {
        "symbol": sym, "purpose": "연구용 모의 관찰 장부 · 실제 매수 신호 아님 · 실행게이트 미연결 · 실전 매수 허용 미승인",
        "decided": CONFIGS[sym]["decided"], "source_report": CONFIGS[sym]["report"],
        "rule": {k: (list(v) if isinstance(v, tuple) else v) for k, v in r.items()},
        "reference": "신호일 제외 직전 20거래일 최고 정규장 종가", "history_window": HISTORY_WINDOW,
        "independent_event": "진입 신호 기준가 대비 종가가 −10% 위로 회복할 때까지 같은 급락 사건",
        "data": "Yahoo 실제 ETF 일봉(분할 반영·배당 미반영), 미국 정규장 완료 세션만",
        "fetched_at_utc": None if offline else now.isoformat(timespec="seconds"),
        "last_completed_bar": str(frame.index[-1].date()), "rows": len(frame),
        "prices_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "last_mock_entry": str(frame.index[ne - r["hold"]].date()),
        "lockout_last": str(frame.index[ne - 1].date()) if ne - 1 < len(frame) else "미도래",
        "lockout_sessions_left": max(0, ne - len(frame)),
        "new_signals": len(res["new"]), "summary": summary_text(res["new"]),
        "history_by_year_group": history_summary(sym, res["history"]),
        "synthetic_stress_reference": synthetic_reference(sym)}
    hist = pd.DataFrame(ledger_rows(sym, res["history"], {}), columns=LEDGER_COLUMNS).drop(
        columns=["app_decision", "market_defense", "app_reason"])
    hist.insert(1, "year_group", [year_group(sym, d) for d in hist.signal_date])
    write_atomic(out / "history.csv", hist.to_csv(index=False, float_format="%.6f", lineterminator="\n"))
    write_atomic(out / "ledger.csv", pd.DataFrame(ledger_rows(sym, res["new"], app), columns=LEDGER_COLUMNS).to_csv(
        index=False, float_format="%.6f", lineterminator="\n"))
    write_atomic(out / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, default=float) + "\n")
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--symbol", required=True, choices=sorted(CONFIGS))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--record", nargs=4, metavar=("SIGNAL_DATE", "DECISION", "MARKET_DEFENSE", "REASON"))
    ap.add_argument("--captured", default="")
    ap.add_argument("--source", default="")
    a = ap.parse_args()
    if a.record:
        if not a.captured or not a.source:
            raise SystemExit("--captured and --source are required with --record")
        record(a.symbol, *a.record, a.captured, a.source)
        return
    m = run(a.symbol, a.offline)
    print(json.dumps({k: m[k] for k in ("symbol", "last_completed_bar", "last_mock_entry", "lockout_last",
                                        "lockout_sessions_left", "new_signals", "summary")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
