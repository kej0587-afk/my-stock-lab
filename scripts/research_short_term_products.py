"""Fetch hashed daily snapshots once, then replay the per-product drop-rebound grid offline.

Research only. Protocol: docs/maintenance/20261129_short_term_products_protocol.md.
  python scripts/research_short_term_products.py --fetch            # new snapshots (never overwrites)
  python scripts/research_short_term_products.py --grid-out DIR     # replay; writes results.json + full grids
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from soxl_drawdown_engine import validate_prices  # noqa: E402
import short_term_products_engine as eng  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "docs/research/short_term_products_20261129"
PROTOCOL = ROOT / "docs/maintenance/20261129_short_term_products_protocol.md"
SYMBOLS = ("TQQQ", "SOXL", "QLD", "UPRO", "QQQ", "SOXX")
START, END = "2010-03-11", "2026-11-27"
SOXL_RULE = dict(hold=10, drop_kind="fixed", drop=0.20, tp_kind="fixed", tp=0.10, stop_kind="fixed", stop=0.10)
SOXL_RULE_20 = dict(SOXL_RULE, tp=0.20)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sessions():
    import exchange_calendars as xc
    sch = xc.get_calendar("XNYS", start="2010-01-01", end="2026-12-31").schedule
    return sch.loc[START:END].index


def fetch():
    import yfinance as yf
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    manifest_path = DIRECTORY / "data_manifest.json"
    if manifest_path.exists():
        raise ValueError("snapshot already exists; never overwrite")
    sess = sessions()
    out = {}
    for sym in SYMBOLS:
        data = yf.Ticker(sym).history(start=START, end="2026-11-28", interval="1d", auto_adjust=False,
                                      back_adjust=False, repair=False, actions=True, prepost=False,
                                      keepna=True, timeout=30)
        if data.empty:
            raise ValueError(f"{sym}: Yahoo returned no data")
        data.index = data.index.tz_convert("America/New_York").tz_localize(None).normalize()
        data = data.loc[START:END]
        validate_prices(data, sess)
        path = DIRECTORY / f"{sym}.csv"
        data.to_csv(path, index_label="Date", float_format="%.12g", lineterminator="\n")
        out[sym] = dict(rows=len(data), first=str(data.index[0].date()), last=str(data.index[-1].date()),
                        sha256=sha(path))
    manifest_path.write_text(json.dumps(dict(
        source="Yahoo Finance via yfinance", fetched_at_utc=datetime.now(timezone.utc).isoformat(),
        params=dict(auto_adjust=False, back_adjust=False, repair=False, actions=True, prepost=False),
        price_basis="split-adjusted OHLC, not dividend-adjusted", window=[START, END], symbols=out,
        versions={n: importlib.metadata.version(n) for n in ("pandas", "numpy", "yfinance", "exchange-calendars")},
        protocol_sha256=sha(PROTOCOL)), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load(sym: str) -> pd.DataFrame:
    manifest = json.loads((DIRECTORY / "data_manifest.json").read_text(encoding="utf-8"))
    path = DIRECTORY / f"{sym}.csv"
    if sha(path) != manifest["symbols"][sym]["sha256"]:
        raise ValueError(f"{sym}: snapshot hash mismatch")
    frame = pd.read_csv(path, index_col="Date", parse_dates=True)
    validate_prices(frame, sessions())
    return frame


def vol_profile(frame: pd.DataFrame) -> dict:
    c, o = frame.Close, frame.Open
    r = np.log(c).diff().dropna()
    gap = (o / c.shift(1) - 1).dropna()
    dd20 = (c / c.shift(1).rolling(20).max() - 1).dropna()
    sig = pd.Series(eng.sigma60(c), index=c.index)
    year = r.index.year
    return dict(daily_sigma=float(r.std()), daily_sigma_train=float(r[r.index < eng.SPLIT].std()),
                daily_sigma_test=float(r[r.index >= eng.SPLIT].std()),
                sigma20_median=float((sig * np.sqrt(20)).median()),
                sigma20_now=float(sig.iloc[-1] * np.sqrt(20)),
                gap_abs_p95=float(gap.abs().quantile(.95)), gap_worst=float(gap.min()),
                dd20_p10=float(dd20.quantile(.10)), dd20_p05=float(dd20.quantile(.05)),
                dd20_min=float(dd20.min()), worst_day=float((c / c.shift(1) - 1).min()),
                years=int(len(set(year))))


def key_match(df: pd.DataFrame, k: dict) -> pd.Series:
    m = pd.Series(True, index=df.index)
    for col, v in k.items():
        m &= df[col].astype(str) == str(v)
    return m


def pick(df: pd.DataFrame, mask=None):
    ok = (df.train_n >= 15) & (df.train_worst >= -0.30)
    if mask is not None:
        ok &= mask
    cand = df[ok]
    if cand.empty:
        return None
    return cand.sort_values(["train_mean", "train_win"], ascending=False).iloc[0]


def neighbours(df: pd.DataFrame, row) -> pd.DataFrame:
    """Combinations differing from `row` by one step in exactly one dimension (same kind)."""
    drops, tps, stops = eng.grid()
    axes = dict(drop=[d for d in drops], tp=[t for t in tps], stop=[s for s in stops])
    out = []
    for axis, values in axes.items():
        kind = row[f"{axis}_kind"]
        same = [v for k, v in values if k == kind]
        cur = row[axis] if not (axis == "stop" and row[axis] == "none") else None
        try:
            idx = [str(v) for v in same].index(str(cur))
        except ValueError:
            continue
        for j in (idx - 1, idx + 1):
            if 0 <= j < len(same):
                k = {c: row[c] for c in ("hold", "drop_kind", "drop", "tp_kind", "tp", "stop_kind", "stop")}
                k[axis] = same[j] if same[j] is not None else "none"
                out.append(df[key_match(df, k)])
    hi = list(eng.HOLDS).index(int(row.hold))
    for j in (hi - 1, hi + 1):
        if 0 <= j < len(eng.HOLDS):
            k = {c: row[c] for c in ("drop_kind", "drop", "tp_kind", "tp", "stop_kind", "stop")}
            k["hold"] = eng.HOLDS[j]
            out.append(df[key_match(df, k)])
    return pd.concat(out) if out else df.iloc[0:0]


COLS = ["ctrl_mean", "n", "win", "hit", "mean", "median", "worst", "p05", "hold_mean", "per_day", "gap_stops", "data_end"]


def brief(row, prefixes=("all", "train", "test")) -> dict:
    d = {c: (row[c] if not isinstance(row[c], (np.floating, np.integer)) else row[c].item())
         for c in ("hold", "drop_kind", "drop", "tp_kind", "tp", "stop_kind", "stop")}
    for p in prefixes:
        for c in COLS:
            v = row.get(f"ctrl_{p}_mean") if c == "ctrl_mean" else row.get(f"{p}_{c}")
            d[f"{p}_{c}"] = None if v is None or (isinstance(v, float) and np.isnan(v)) else (v.item() if hasattr(v, "item") else v)
    if "all_mdd" in row:
        d["all_mdd"] = float(row["all_mdd"])
    return d


def yearly(frame, key):
    a = eng.arrays(frame)
    sig = eng.sigma60(frame.Close)
    led = eng.entries(frame, key["drop_kind"], key["drop"], key["hold"], sig)
    tr = [eng.simulate(a, e, eng.resolve(key["tp_kind"], key["tp"], e["sigma"]),
                       eng.resolve(key["stop_kind"], None if key["stop"] == "none" else key["stop"], e["sigma"]),
                       key["hold"]) for e in led]
    years = {}
    for t in tr:
        y = int(frame.index[t["entry_index"]].year)
        years.setdefault(y, []).append(t["net_return"])
    return {y: dict(n=len(v), mean=float(np.mean(v))) for y, v in sorted(years.items())}, [
        dict(entry=str(frame.index[t["entry_index"]].date()), exit=str(frame.index[t["exit_index"]].date()),
             reason=t["reason"], net=round(t["net_return"], 5), hold=t["hold"]) for t in tr]


def replay(grid_out: Path | None):
    results = {}
    for sym in SYMBOLS:
        frame = load(sym)
        base, _ = eng.run_grid(frame, eng.BASE)
        stress, _ = eng.run_grid(frame, eng.STRESS)
        if grid_out:
            grid_out.mkdir(parents=True, exist_ok=True)
            base.to_csv(grid_out / f"{sym}_grid_base.csv.gz", index=False, float_format="%.6g")
            stress.to_csv(grid_out / f"{sym}_grid_stress.csv.gz", index=False, float_format="%.6g")
        r = dict(profile=vol_profile(frame))
        for name, k in (("soxl_rule_tp10", SOXL_RULE), ("soxl_rule_tp20", SOXL_RULE_20)):
            row = base[key_match(base, k)].iloc[0]
            r[name] = brief(row)
            r[name + "_stress"] = brief(stress[key_match(stress, k)].iloc[0])
        for name, mask in (("pick", None), ("pick_fixed_drop", base.drop_kind == "fixed"),
                           ("pick_vol_drop", base.drop_kind == "vol")):
            row = pick(base, mask)
            if row is None:
                r[name] = None
                continue
            k = {c: row[c] for c in ("hold", "drop_kind", "drop", "tp_kind", "tp", "stop_kind", "stop")}
            nb = neighbours(base, row)
            r[name] = brief(row)
            r[name]["neighbours"] = dict(count=len(nb), train_mean=float(nb.train_mean.mean()),
                                         test_mean=float(nb.test_mean.mean()),
                                         test_positive_share=float((nb.test_mean > 0).mean()))
            r[name]["stress"] = brief(stress[key_match(stress, k)].iloc[0])
            if name == "pick":
                r[name]["yearly"], r[name]["trades"] = yearly(frame, {**k, "hold": int(k["hold"])})
        # how many combos stay positive out of sample, among train-eligible ones
        ok = (base.train_n >= 15) & (base.train_worst >= -0.30)
        ex_tr, ex_te = base.train_mean - base.ctrl_train_mean, base.test_mean - base.ctrl_test_mean
        r["grid"] = dict(combos=len(base), train_eligible=int(ok.sum()),
                         train_excess_positive=int((ok & (ex_tr > 0)).sum()),
                         test_excess_positive_given_train_excess_positive=float(
                             ((ex_te > 0) & ok & (ex_tr > 0)).sum() / max(1, (ok & (ex_tr > 0)).sum())),
                         corr_train_test_excess=float(pd.concat([ex_tr[ok], ex_te[ok]], axis=1).corr().iloc[0, 1]),
                         train_positive=int((ok & (base.train_mean > 0)).sum()),
                         test_positive_given_train_positive=float(
                             ((base.test_mean > 0) & ok & (base.train_mean > 0)).sum() / max(1, (ok & (base.train_mean > 0)).sum())),
                         corr_train_test_mean=float(base.loc[ok, ["train_mean", "test_mean"]].corr().iloc[0, 1]))
        # per-hold, per-stop family best in train (descriptive)
        fam = []
        for hold in eng.HOLDS:
            for sk in ("none", "fixed", "vol"):
                m = base.hold == hold
                m &= (base.stop == "none") if sk == "none" else ((base.stop_kind == sk) & (base.stop != "none"))
                row = pick(base, m)
                if row is not None:
                    fam.append(brief(row, ("train", "test")))
        r["families"] = fam
        results[sym] = r
        print(sym, "done", flush=True)
    out = DIRECTORY / "results.json"
    out.write_text(json.dumps(dict(protocol_sha256=sha(PROTOCOL),
                                   engine_sha256=sha(Path(__file__).with_name("short_term_products_engine.py")),
                                   runner_sha256=sha(Path(__file__)), results=results),
                              indent=1, ensure_ascii=False, default=float) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--grid-out", type=Path)
    a = ap.parse_args()
    if a.fetch:
        fetch()
    replay(a.grid_out)
