"""TQQQ 깊은 급락(−30%) 모의 관찰 장부 (research record only; not imported by the app, not a buy signal).

User decision 2026-11-29 19:48 KST: TQQQ is NOT adopted for real short-term buys. Observe only the −30% condition
from the 11-29 per-product report (docs/maintenance/20261129_short_term_products_report.md §3-4) as a mock ledger.

Rule (taken unchanged from that report; exits are the existing SOXL rule, not optimised):
- Reference: highest regular close of the previous 20 sessions (signal day excluded), same as #108.
- Signal: completed close <= 70% of the reference. Mock entry at the next regular open (+0.10% slippage, 0.05% fee).
- Exits: +10% base / +20% comparison from the fill, stop −10%, max 10 sessions incl. entry, #108 gap/lockout/costs.
- History window of the report: 2010-03-11 ~ 2026-11-27. Signals after 2026-11-27 are "new".
Not connected to 실행게이트·투자판정·시장방어·월적립·L3·주문가능액.

  python scripts/tqqq_deep_drop_forward.py            # snapshot + fresh Yahoo bars -> ledger/history/manifest
  python scripts/tqqq_deep_drop_forward.py --offline  # snapshot only (no network)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stock_lab_core import drop_rebound_forward as fw  # noqa: E402

SNAPSHOT = ROOT / "docs/research/short_term_products_20261129/TQQQ.csv"
OUT = ROOT / "docs/research/tqqq_deep_drop_forward"
RULE = dict(fw.RULE, drop=0.30)
DECIDED = "2026-11-29 19:48 KST"
LAST_SESSION_BEFORE = pd.Timestamp("2026-11-27")
LEDGER_COLUMNS = ["signal_date", "reference_price", "reference_date", "trigger", "signal_close", "status", "year_group",
                  "entry_date", "entry_fill", "target_10", "target_20", "stop", "last_hold_date", "result_10", "result_20"]
CONCENTRATED = {2020: "2020년", 2022: "2022년"}


def year_group(ts) -> str:
    return CONCENTRATED.get(pd.Timestamp(ts).year, "그 외 연도")


def load_snapshot() -> pd.DataFrame:
    return fw.completed_bars(pd.read_csv(SNAPSHOT, index_col="Date", parse_dates=True))


def fetch_new(now) -> pd.DataFrame:
    import exchange_calendars as xc
    import yfinance as yf
    data = yf.Ticker("TQQQ").history(start="2026-10-01", interval="1d", auto_adjust=False, back_adjust=False,
                                     repair=False, actions=True, prepost=False, timeout=30)
    if data.empty:
        raise SystemExit("Yahoo returned no data")
    data.index = data.index.tz_convert("America/New_York").tz_localize(None).normalize()
    sch = xc.get_calendar("XNYS").schedule.loc[str(data.index[0].date()):str(pd.Timestamp(now).date())]
    sessions = sch.loc[sch["close"] <= pd.Timestamp(now)].index
    data = data.loc[data.index.isin(sessions)]
    missing = sessions.difference(data.index)
    if len(missing):
        raise SystemExit(f"missing completed sessions, not filled: {[str(d.date()) for d in missing]}")
    return fw.completed_bars(data)


def combine(snapshot: pd.DataFrame, fresh: pd.DataFrame | None) -> pd.DataFrame:
    if fresh is None or fresh.empty:
        return snapshot
    overlap = snapshot.index.intersection(fresh.index)
    cols = ["Open", "High", "Low", "Close"]
    if len(overlap) and not np.allclose(snapshot.loc[overlap, cols], fresh.loc[overlap, cols], rtol=1e-6):
        raise SystemExit("fresh bars disagree with the hashed snapshot (split or revision?); not merged")
    return pd.concat([snapshot, fresh.loc[fresh.index > snapshot.index[-1]]])


def build(frame: pd.DataFrame) -> dict:
    signals, next_entry = fw.chain(frame, rule=RULE)
    history = [r for r in signals if r["signal_date"] <= LAST_SESSION_BEFORE]
    new = [r for r in signals if r["signal_date"] > LAST_SESSION_BEFORE]
    ledger = {"rows": new, "last_bar": frame.index[-1]}
    return dict(history=history, new=new, ledger=ledger, next_entry=next_entry, frame=frame)


def group_summary(history: list[dict]) -> list[dict]:
    out = []
    entered = [r for r in history if r["status"] == "entered"]
    for name in ("2020년", "2022년", "그 외 연도", "전체"):
        rows = entered if name == "전체" else [r for r in entered if year_group(r["entry_date"]) == name]
        for t in RULE["targets"]:
            closed = [r["arms"][t] for r in rows if r["arms"][t]["state"] == "closed"]
            rets = np.array([a["net_return"] for a in closed]) if closed else np.array([])
            out.append(dict(group=name, target=t, entries=len(rows), closed=len(closed),
                            open=len(rows) - len(closed),
                            win=float((rets > 0).mean()) if len(rets) else None,
                            mean=float(rets.mean()) if len(rets) else None,
                            median=float(np.median(rets)) if len(rets) else None,
                            worst=float(rets.min()) if len(rets) else None,
                            stops=sum(a["exit_reason"].startswith("stop") for a in closed),
                            gap_stops=sum(a["exit_reason"] == "stop_gap" for a in closed)))
    return out


def history_rows(history: list[dict]) -> list[dict]:
    out = []
    for r in history:
        row = {"signal_date": r["signal_date"].date(), "reference_price": r["reference_price"],
               "reference_date": r["reference_date"].date(), "signal_close": r["signal_close"],
               "drawdown": r["drawdown"], "status": r["status"], "year_group": year_group(r["signal_date"]),
               "entry_date": "", "entry_fill": "", "result_10": "", "result_20": ""}
        if r["status"] == "entered":
            row.update(entry_date=r["entry_date"].date(), entry_fill=r["entry_fill"],
                       result_10=fw._arm_text(r["arms"][0.10]), result_20=fw._arm_text(r["arms"][0.20]))
        out.append(row)
    return out


def ledger_rows(new: list[dict]) -> list[dict]:
    out = []
    for r in new:
        row = {"signal_date": r["signal_date"].date(), "reference_price": r["reference_price"],
               "reference_date": r["reference_date"].date(), "trigger": r["trigger"],
               "signal_close": r["signal_close"], "status": r["status"], "year_group": year_group(r["signal_date"]),
               "entry_date": "", "entry_fill": "", "target_10": "", "target_20": "", "stop": "",
               "last_hold_date": "", "result_10": "", "result_20": ""}
        if r["status"] == "entered":
            row.update(entry_date=r["entry_date"].date(), entry_fill=r["entry_fill"],
                       target_10=r["target_prices"][0.10], target_20=r["target_prices"][0.20], stop=r["stop_price"],
                       last_hold_date="" if r["last_hold_date"] is None else r["last_hold_date"].date(),
                       result_10=fw._arm_text(r["arms"][0.10]), result_20=fw._arm_text(r["arms"][0.20]))
        out.append(row)
    return out


def summary_text(new: list[dict]) -> str:
    if not new:
        return fw.NO_SAMPLE
    entered = [r for r in new if r["status"] == "entered"]
    parts = []
    for t in RULE["targets"]:
        closed = [r["arms"][t]["net_return"] for r in entered if r["arms"][t]["state"] == "closed"]
        parts.append(f"+{int(t * 100)}% 완료 {len(closed)}건" + (f" 평균 {np.mean(closed) * 100:+.2f}%" if closed else " · 성과 미산출"))
    return f"신규 신호 {len(new)}건 · 모의 진입 {len(entered)}건 · " + " / ".join(parts)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    frame = combine(load_snapshot(), None if a.offline else fetch_new(now))
    res = build(frame)
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(history_rows(res["history"])).to_csv(OUT / "history.csv", index=False, float_format="%.6f", lineterminator="\n")
    pd.DataFrame(ledger_rows(res["new"]), columns=LEDGER_COLUMNS).to_csv(
        OUT / "ledger.csv", index=False, float_format="%.6f", lineterminator="\n")
    ne = res["next_entry"]
    raw = frame[["Open", "High", "Low", "Close"]].to_csv(float_format="%.6f", lineterminator="\n")
    manifest = {"purpose": "연구용 모의 관찰 장부 · 실제 매수 신호 아님 · 실행게이트 미연결",
                "decided": DECIDED, "rule": {k: (list(v) if isinstance(v, tuple) else v) for k, v in RULE.items()},
                "reference": "신호일 제외 직전 20거래일 최고 정규장 종가", "history_window": ["2010-03-11", "2026-11-27"],
                "fetched_at_utc": None if a.offline else now.isoformat(timespec="seconds"),
                "last_completed_bar": str(frame.index[-1].date()), "rows": len(frame),
                "prices_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                "last_mock_entry": str(frame.index[ne - RULE["hold"]].date()),
                "lockout_last": str(frame.index[ne - 1].date()) if ne - 1 < len(frame) else "미도래",
                "lockout_sessions_left": max(0, ne - len(frame)),
                "new_signals": len(res["new"]), "summary": summary_text(res["new"]),
                "history_by_year_group": group_summary(res["history"])}
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=float) + "\n", encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("last_completed_bar", "last_mock_entry", "lockout_last",
                                                 "lockout_sessions_left", "summary")}, ensure_ascii=False, indent=2))
    for g in manifest["history_by_year_group"]:
        print(g)


if __name__ == "__main__":
    main()
