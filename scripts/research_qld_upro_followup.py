"""QLD·UPRO follow-up (research only). Protocol: docs/maintenance/20261129_qld_upro_followup_protocol.md.

Real ETF trades use the hashed snapshots of the 11-29 per-product study. Synthetic 2x/3x series from price
indices are a separate stress test and are never added to the real results.
  python scripts/research_qld_upro_followup.py --fetch   # regime/index snapshots (never overwrites)
  python scripts/research_qld_upro_followup.py           # offline replay -> results.json
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import short_term_products_engine as eng  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS = ROOT / "docs/research/short_term_products_20261129"
DIRECTORY = ROOT / "docs/research/qld_upro_followup_20261129"
PROTOCOL = ROOT / "docs/maintenance/20261129_qld_upro_followup_protocol.md"
PAIRS = {"QLD": dict(regime="QQQ", index="^NDX", lev=2), "UPRO": dict(regime="SPY", index="^GSPC", lev=3)}
EXTRA = {"QQQ": "2009-01-01", "SPY": "2009-01-01", "^NDX": "1998-01-01", "^GSPC": "1998-01-01", "^IRX": "1998-01-01"}
END = "2026-11-27"
RULE = dict(drop=0.20, stop=0.10, hold=10, targets=(0.10, 0.20))
STRESS = {"2000 닷컴(1999~2003)": ("1999-01-04", "2003-12-31"), "2008 금융위기(2007~2009)": ("2007-01-03", "2009-12-31")}
FEE = 0.0095
REGIMES = ("상승장", "횡보장", "하락장")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def fname(sym: str) -> str:
    return sym.replace("^", "IDX_") + ".csv"


def fetch():
    import yfinance as yf
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    if (DIRECTORY / "data_manifest.json").exists():
        raise ValueError("snapshot exists; never overwrite")
    out = {}
    for sym, start in EXTRA.items():
        d = yf.Ticker(sym).history(start=start, end="2026-11-28", interval="1d", auto_adjust=False,
                                   back_adjust=False, repair=False, actions=True, prepost=False, timeout=30)
        d.index = d.index.tz_convert("America/New_York").tz_localize(None).normalize()
        d = d.loc[:END]
        p = DIRECTORY / fname(sym)
        d.to_csv(p, index_label="Date", float_format="%.12g", lineterminator="\n")
        out[sym] = dict(rows=len(d), first=str(d.index[0].date()), last=str(d.index[-1].date()), sha256=sha(p))
    (DIRECTORY / "data_manifest.json").write_text(json.dumps(dict(
        source="Yahoo Finance via yfinance", fetched_at_utc=datetime.now(timezone.utc).isoformat(),
        params=dict(auto_adjust=False, repair=False, actions=True), symbols=out,
        protocol_sha256=sha(PROTOCOL)), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load(sym: str, directory: Path = DIRECTORY) -> pd.DataFrame:
    man = json.loads((directory / "data_manifest.json").read_text(encoding="utf-8"))
    p = directory / (f"{sym}.csv" if directory == PRODUCTS else fname(sym))
    if sha(p) != man["symbols"][sym]["sha256"]:
        raise ValueError(f"{sym}: hash mismatch")
    return pd.read_csv(p, index_col="Date", parse_dates=True)


def sessions(start, end):
    import exchange_calendars as xc
    return xc.get_calendar("XNYS", start="1998-01-01", end="2026-12-31").schedule.loc[start:end].index


def regime_series(close: pd.Series) -> pd.Series:
    sma = close.rolling(200, min_periods=200).mean()
    slope = sma - sma.shift(20)
    out = pd.Series("횡보장", index=close.index)
    out[(close > sma) & (slope > 0)] = "상승장"
    out[(close < sma) & (slope < 0)] = "하락장"
    out[sma.isna() | slope.isna()] = None
    return out


def synthetic(index: pd.DataFrame, irx: pd.Series, lev: int) -> pd.DataFrame:
    """Daily-reset L-times OHLC from a price index; fee + (L-1)*T-bill financing charged at each close."""
    idx = index[["Open", "High", "Low", "Close"]].astype(float)
    rate = irx.reindex(idx.index).ffill() / 100.0
    pc = idx.Close.shift(1).to_numpy()
    o, h, l, c = (idx[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
    cost = (FEE + (lev - 1) * rate.to_numpy()) / 252.0
    n = len(idx)
    so, sh, sl, sc = (np.full(n, np.nan) for _ in range(4))
    sc[0] = so[0] = sh[0] = sl[0] = 100.0
    for i in range(1, n):
        base = sc[i - 1]
        so[i] = base * (1 + lev * (o[i] / pc[i] - 1))
        sh[i] = base * (1 + lev * (h[i] / pc[i] - 1))
        sl[i] = base * (1 + lev * (l[i] / pc[i] - 1))
        sc[i] = base * (1 + lev * (c[i] / pc[i] - 1)) * (1 - (cost[i] if not math.isnan(cost[i]) else 0.0))
    f = pd.DataFrame({"Open": so, "High": np.maximum.reduce([so, sh, sc]), "Low": np.minimum.reduce([so, sl, sc]),
                      "Close": sc, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx.index)
    if (f[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError("synthetic price <= 0")
    return f


def trade_set(frame: pd.DataFrame, target: float, ledger=None):
    a = eng.arrays(frame)
    if ledger is None:
        ledger = eng.entries(frame, "fixed", RULE["drop"], RULE["hold"], eng.sigma60(frame.Close))
    return [dict(eng.simulate(a, e, target, RULE["stop"], RULE["hold"]), signal_index=e["signal_index"]) for e in ledger], a


def metrics(trades, a=None) -> dict:
    trades = [t for t in trades if t["reason"] != "data_end"]
    if not trades:
        return dict(n=0)
    r = np.array([t["net_return"] for t in trades])
    gaps = [t["net_return"] for t in trades if t["reason"] == "stop_gap"]
    out = dict(n=len(r), win=float((r > 0).mean()), mean=float(r.mean()), median=float(np.median(r)),
               worst=float(r.min()), stop_rate=float(np.mean([t["reason"].startswith("stop") for t in trades])),
               gap_stops=len(gaps), gap_stop_mean=float(np.mean(gaps)) if gaps else None,
               target_rate=float(np.mean([t["target_hit"] for t in trades])),
               hold_mean=float(np.mean([t["hold"] for t in trades])))
    if a is not None:
        out["mdd"] = eng.strategy_mdd(a, trades)
    return out


def cycles(frame: pd.DataFrame, trades) -> list[int]:
    """Cycle id per trade: a cycle lasts until close recovers above -10% of the first signal's 20-day reference."""
    c = frame.Close.to_numpy()
    ref = frame.Close.shift(1).rolling(20, min_periods=20).max().to_numpy()
    ids, cid, cycle_ref, end_i = [], -1, None, -1
    for t in sorted(trades, key=lambda x: x["signal_index"]):
        s = t["signal_index"]
        if cycle_ref is None or s > end_i:
            cid += 1
            cycle_ref = ref[s]
            rec = np.nonzero(c[s + 1:] > cycle_ref * 0.9)[0]
            end_i = s + 1 + rec[0] if len(rec) else len(c)
        ids.append(cid)
    return ids


def control_by_regime(frame, regime: pd.Series, target, mask=None):
    led = eng.every_day_ledger(frame, np.zeros(len(frame)))  # sigma not needed for fixed exits
    trades, a = trade_set(frame, target, led)
    trades = [t for t in trades if t["reason"] != "data_end"]
    out = {}
    reg = regime.reindex(frame.index).to_numpy()
    for name in REGIMES + ("전체",):
        sel = [t for t in trades if (name == "전체" or reg[t["signal_index"]] == name)
               and (mask is None or mask[t["signal_index"]])]
        r = np.array([t["net_return"] for t in sel])
        out[name] = dict(n=len(r), mean=float(r.mean()) if len(r) else None,
                         median=float(np.median(r)) if len(r) else None,
                         win=float((r > 0).mean()) if len(r) else None)
    return out


def analyse(frame, regime, mask=None, label=""):
    reg = regime.reindex(frame.index).to_numpy()
    res = {}
    for target in RULE["targets"]:
        trades, a = trade_set(frame, target)
        if mask is not None:
            trades = [t for t in trades if mask[t["entry_index"]]]
        cyc = cycles(frame, trades)
        for t, cid in zip(sorted(trades, key=lambda x: x["signal_index"]), cyc):
            t["cycle"] = cid
        by_reg = {name: metrics([t for t in trades if reg[t["signal_index"]] == name]) for name in REGIMES}
        years = {}
        for t in trades:
            years.setdefault(int(frame.index[t["entry_index"]].year), []).append(t["net_return"])
        counts = sorted((len(v) for v in years.values()), reverse=True)
        first = [t for t in trades if t is min((x for x in trades if x["cycle"] == t["cycle"]), key=lambda x: x["signal_index"])]
        res[f"tp{int(target * 100)}"] = dict(
            all=metrics(trades, a), by_regime=by_reg,
            control=control_by_regime(frame, regime, target, mask),
            yearly={y: dict(n=len(v), mean=float(np.mean(v))) for y, v in sorted(years.items())},
            top1_share=counts[0] / len(trades) if trades else None,
            top2_share=sum(counts[:2]) / len(trades) if trades else None,
            cycles=dict(count=len(set(cyc)), trades=len(trades),
                        max_per_cycle=max(np.bincount(cyc)) if cyc else 0,
                        repeated_trades=len(trades) - len(set(cyc)), first_only=metrics(first, a)),
            trades=[dict(signal=str(frame.index[t["signal_index"]].date()), entry=str(frame.index[t["entry_index"]].date()),
                         exit=str(frame.index[t["exit_index"]].date()), reason=t["reason"], net=round(t["net_return"], 5),
                         hold=t["hold"], regime=reg[t["signal_index"]], cycle=t["cycle"]) for t in
                    sorted(trades, key=lambda x: x["signal_index"])])
    return res


def replay():
    out = dict(protocol_sha256=sha(PROTOCOL), runner_sha256=sha(Path(__file__)), real={}, synthetic={}, synthetic_quality={})
    irx = load("^IRX").Close
    for sym, cfg in PAIRS.items():
        etf = load(sym, PRODUCTS)
        reg_src = load(cfg["regime"])
        if not reg_src.index.equals(sessions(reg_src.index[0], END)):
            raise ValueError(f"{cfg['regime']}: session mismatch")
        out["real"][sym] = analyse(etf, regime_series(reg_src.Close))
        index = load(cfg["index"])
        if not index.index.equals(sessions(index.index[0], END)):
            raise ValueError(f"{cfg['index']}: session mismatch")
        syn = synthetic(index, irx, cfg["lev"])
        regime = regime_series(index.Close)
        # quality vs the real ETF where both exist
        j = syn.index.intersection(etf.index)
        rs, re_ = syn.Close.loc[j].pct_change().dropna(), etf.Close.loc[j].pct_change().dropna()
        yrs = len(j) / 252
        out["synthetic_quality"][sym] = dict(
            overlap=[str(j[0].date()), str(j[-1].date())], daily_corr=float(rs.corr(re_)),
            ann_return_synthetic=float((syn.Close.loc[j[-1]] / syn.Close.loc[j[0]]) ** (1 / yrs) - 1),
            ann_return_real_price=float((etf.Close.loc[j[-1]] / etf.Close.loc[j[0]]) ** (1 / yrs) - 1),
            real_trades_on_synthetic=analyse(syn, regime, mask=syn.index >= j[0])["tp10"]["all"])
        out["synthetic"][sym] = {name: analyse(syn, regime, mask=(syn.index >= s) & (syn.index <= e))
                                 for name, (s, e) in STRESS.items()}
        print(sym, "done", flush=True)
    (DIRECTORY / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args()
    if a.fetch:
        fetch()
    replay()
