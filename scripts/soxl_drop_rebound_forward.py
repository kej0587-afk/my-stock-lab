"""SOXL 급락 반등 단기 스윙 forward mock ledger (research record, not imported by the app).

Default: fetch Yahoo daily (split-adjusted, not dividend-back-adjusted, regular session), keep completed sessions only,
write docs/research/soxl_drop_rebound_forward/ledger.csv + manifest.json. Rules live in
stock_lab_core/drop_rebound_forward.py (identical to #108 close-confirmed 20-day-high arm).

Record the app's 허용/보류 seen on the production screen for a signal day (no inference, no default 허용):
  python scripts/soxl_drop_rebound_forward.py --record 2026-12-08 보류 "레버리지 시장방어" \
      --captured "2026-12-09 06:20 KST" --source "운영 정밀관측소 SOXL 화면"
"""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stock_lab_core import drop_rebound_forward as fw  # noqa: E402

OUT = ROOT / "docs/research/soxl_drop_rebound_forward"
DECISIONS = ("허용", "보류", "미확인")
COLUMNS = ["signal_date", "reference_price", "reference_date", "trigger", "signal_close", "status", "entry_date",
           "entry_fill", "target_10", "target_20", "stop", "last_hold_date", "result_10", "result_20",
           "app_decision", "app_reason"]


def record(date, decision, reason, captured, source, path=fw.APP_STATUS_PATH):
    if decision not in DECISIONS:
        raise SystemExit(f"app_decision must be one of {DECISIONS}")
    pd.Timestamp(date)  # validate
    if date in fw.load_app_status(path):
        raise SystemExit(f"{date} already recorded; edit the CSV by hand only to correct a wrong record")
    with open(path, "a", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerow([date, decision, reason, captured, source])


def completed_sessions(start, now):
    import exchange_calendars as xc
    schedule = xc.get_calendar("XNYS").schedule.loc[start:str(now.date())]
    return schedule.loc[schedule["close"] <= now].index


def fetch(now):
    import yfinance as yf
    data = yf.Ticker("SOXL").history(start="2026-08-01", interval="1d", auto_adjust=False, back_adjust=False,
                                     repair=False, actions=True, prepost=False, timeout=30)
    if data.empty:
        raise SystemExit("Yahoo returned no data")
    data.index = data.index.tz_convert("America/New_York").tz_localize(None).normalize()
    sessions = completed_sessions(str(data.index[0].date()), pd.Timestamp(now))
    data = data.loc[data.index.isin(sessions)]
    missing = sessions.difference(data.index)
    if len(missing):
        raise SystemExit(f"missing completed sessions, not filled: {[str(d.date()) for d in missing]}")
    return data


def rows_for_csv(ledger):
    out = []
    for r in ledger["rows"]:
        row = {"signal_date": r["signal_date"].date(), "reference_price": r["reference_price"],
               "reference_date": r["reference_date"].date(), "trigger": r["trigger"], "signal_close": r["signal_close"],
               "status": r["status"], "entry_date": "", "entry_fill": "", "target_10": "", "target_20": "",
               "stop": "", "last_hold_date": "", "result_10": "", "result_20": "",
               "app_decision": (r.get("app") or {}).get("app_decision", "미기록"),
               "app_reason": (r.get("app") or {}).get("reason", "")}
        if r["status"] == "entered":
            row.update(entry_date=r["entry_date"].date(), entry_fill=r["entry_fill"],
                       target_10=r["target_prices"][0.10], target_20=r["target_prices"][0.20], stop=r["stop_price"],
                       last_hold_date="" if r["last_hold_date"] is None else r["last_hold_date"].date(),
                       result_10=fw._arm_text(r["arms"][0.10]), result_20=fw._arm_text(r["arms"][0.20]))
        out.append(row)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--record", nargs=3, metavar=("SIGNAL_DATE", "DECISION", "REASON"))
    parser.add_argument("--captured", default="")
    parser.add_argument("--source", default="")
    args = parser.parse_args()
    if args.record:
        if not args.captured or not args.source:
            raise SystemExit("--captured and --source are required with --record")
        record(*args.record, args.captured, args.source)
        return
    now = datetime.now(timezone.utc)
    data = fetch(now)
    ledger = fw.forward_ledger(data)
    if ledger["status"] != "ok":
        raise SystemExit(ledger["note"])
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows_for_csv(ledger), columns=COLUMNS).to_csv(OUT / "ledger.csv", index=False, float_format="%.6f", lineterminator="\n")
    raw = data[["Open", "High", "Low", "Close", "Dividends", "Stock Splits"]].to_csv(float_format="%.6f", lineterminator="\n")
    manifest = {"fetched_at_utc": now.isoformat(timespec="seconds"), "source": "Yahoo Finance via yfinance",
                "first_bar": str(data.index[0].date()), "last_completed_bar": str(ledger["last_bar"].date()),
                "rows": len(data), "prices_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                "criteria_fixed": fw.CRITERIA_FIXED, "anchor_entry": str(fw.ANCHOR_ENTRY.date()),
                "lockout_active": ledger["lockout_active"], "lockout_sessions_left": ledger["lockout_left"],
                "new_signals": len(ledger["rows"]), "summary": fw.defense_comparison(ledger)["text"]}
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
