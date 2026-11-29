"""Korean leveraged ETF short-term study (research only; never imported by the app).

Protocol: docs/maintenance/20261129_kr_leveraged_protocol.md (frozen before data). Trade mechanics reuse
scripts/short_term_products_engine.py (PR #108 parity). Three strategies are kept separate.
  python scripts/research_kr_leveraged.py --fetch    # hashed Yahoo .KS snapshots (never overwrites)
  python scripts/research_kr_leveraged.py            # offline replay -> results.json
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
DIRECTORY = ROOT / "docs/research/kr_leveraged_20261129"
PROTOCOL = ROOT / "docs/maintenance/20261129_kr_leveraged_protocol.md"
PRODUCTS = {"122630.KS": "069500.KS", "233740.KS": "229200.KS"}   # leveraged -> 1x regime source
NAMES = {"122630.KS": "KODEX 레버리지", "233740.KS": "KODEX 코스닥150레버리지",
         "069500.KS": "KODEX 200", "229200.KS": "KODEX 코스닥150"}
END = "2026-11-27"
BASE = eng.Costs(commission=0.00015, slippage=0.0005)
STRESS = eng.Costs(commission=0.00015, slippage=0.002)
STRATEGIES = {"drop_rebound": (0.75, 1.0, 1.25), "uptrend_pullback": (0.5, 0.75, 1.0), "volume_breakout": (1.5, 2.0, 3.0)}
LABELS = {"drop_rebound": "급락 반등", "uptrend_pullback": "상승추세 눌림", "volume_breakout": "거래량 돌파"}
KEYS = ("strategy", "param", "hold", "tp_kind", "tp", "stop_kind", "stop")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sessions(start, end=END):
    import exchange_calendars as xc
    return xc.get_calendar("XKRX", start="2009-01-01", end="2026-12-31").schedule.loc[start:end].index


def fetch():
    import yfinance as yf
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    if (DIRECTORY / "data_manifest.json").exists():
        raise ValueError("snapshot exists; never overwrite")
    out = {}
    for sym in list(PRODUCTS) + list(PRODUCTS.values()):
        d = yf.Ticker(sym).history(start="2009-01-01", end="2026-11-28", interval="1d", auto_adjust=False,
                                   back_adjust=False, repair=False, actions=True, prepost=False, timeout=30)
        d.index = d.index.tz_convert("Asia/Seoul").tz_localize(None).normalize()
        d = d.loc[:END]
        sess = sessions(d.index[0])
        missing, extra = sess.difference(d.index), d.index.difference(sess)
        p = DIRECTORY / f"{sym}.csv"
        d.to_csv(p, index_label="Date", float_format="%.12g", lineterminator="\n")
        out[sym] = dict(name=NAMES[sym], rows=len(d), first=str(d.index[0].date()), last=str(d.index[-1].date()),
                        missing_sessions=[str(x.date()) for x in missing], extra_rows=[str(x.date()) for x in extra],
                        sha256=sha(p))
    (DIRECTORY / "data_manifest.json").write_text(json.dumps(dict(
        source="Yahoo Finance via yfinance (.KS)", fetched_at_utc=datetime.now(timezone.utc).isoformat(),
        params=dict(auto_adjust=False, repair=False, actions=True), symbols=out,
        protocol_sha256=sha(PROTOCOL)), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load(sym: str) -> tuple[pd.DataFrame, dict]:
    man = json.loads((DIRECTORY / "data_manifest.json").read_text(encoding="utf-8"))
    p = DIRECTORY / f"{sym}.csv"
    if sha(p) != man["symbols"][sym]["sha256"]:
        raise ValueError(f"{sym}: hash mismatch")
    return pd.read_csv(p, index_col="Date", parse_dates=True), man["symbols"][sym]


NAVER = DIRECTORY / "naver"
# KRX holidays some exchange_calendars versions still list as sessions (absent from both Yahoo and Naver):
# 2026-07-17 제헌절 (public holiday again from 2026; listed by 4.11.3 and 4.13.3), 2026-05-25 부처님오신날 대체공휴일 and
# 2026-06-03 지방선거일 (listed by 4.11.3, the version pinned in requirements.txt). Calendar gaps, not missing bars.
CALENDAR_NOT_TRADED = {pd.Timestamp("2026-07-17"), pd.Timestamp("2026-05-25"), pd.Timestamp("2026-06-03")}


def load_kr(sym: str) -> tuple[pd.DataFrame, dict]:
    """Naver daily OHLCV (complete, fetched on the user's PC) + Yahoo bars before Naver's 3,000-row limit.

    Protocol deviation (recorded in the report): the frozen protocol named Yahoo, but Yahoo misses 32-33 real KRX
    sessions; the replay switched to Naver before any strategy result was computed. The Yahoo prefix is used only
    where Yahoo has no missing session, scaled by the Naver/Yahoo close ratio on the first Naver day (Naver prices
    are distribution-adjusted for the 1x ETFs; ratio is exactly 1 for the leveraged ETFs)."""
    code = sym.split(".")[0]
    man = json.loads((NAVER / "manifest.json").read_text(encoding="utf-8"))
    path = NAVER / f"{code}.csv"
    entry = man["codes"][code] if "codes" in man else man[code]
    want = entry.get("csv_sha256") or entry.get("sha256_csv")
    if want and sha(path) != want and hashlib.sha256(path.read_bytes()).hexdigest() != want:
        raise ValueError(f"{code}: naver csv hash mismatch")
    nav = pd.read_csv(path, index_col="Date", parse_dates=True)
    yah, _ = load(sym)
    pre = yah.loc[yah.index < nav.index[0], ["Open", "High", "Low", "Close", "Volume"]]
    info = dict(naver_first=str(nav.index[0].date()), yahoo_prefix_rows=len(pre), scale=None)
    if len(pre):
        first = nav.index[0]
        if first not in yah.index:
            raise ValueError(f"{code}: no Yahoo bar on Naver's first day")
        ratio = float(nav.Close.iloc[0] / yah.Close.loc[first])
        pre = pre.copy()
        pre[["Open", "High", "Low", "Close"]] *= ratio
        info["scale"] = ratio
    frame = pd.concat([pre, nav[["Open", "High", "Low", "Close", "Volume"]]]).astype(float)
    frame["Dividends"] = 0.0
    sess = sessions(frame.index[0]).difference(pd.DatetimeIndex(sorted(CALENDAR_NOT_TRADED)))
    missing, extra = sess.difference(frame.index), frame.index.difference(sess)
    info.update(rows=len(frame), first=str(frame.index[0].date()), missing_sessions=[str(x.date()) for x in missing],
                extra_rows=[str(x.date()) for x in extra])
    if (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError(f"{code}: non-positive price")
    return frame, info


def signals(frame: pd.DataFrame, regime_close: pd.Series, strategy: str, param: float) -> np.ndarray:
    c = frame.Close
    ref = c.shift(1).rolling(20, min_periods=20).max()
    sig = pd.Series(eng.sigma60(c), index=c.index)
    if strategy == "volume_breakout":
        vavg = frame.Volume.shift(1).rolling(20, min_periods=20).mean()
        return ((c > ref) & (frame.Volume >= param * vavg) & ref.notna() & vavg.notna()).to_numpy()
    drop = c <= ref * (1 - param * sig * math.sqrt(20))
    ok = ref.notna() & sig.notna()
    if strategy == "drop_rebound":
        return (drop & ok).to_numpy()
    rc = regime_close.reindex(c.index)
    sma = rc.rolling(200, min_periods=200).mean()
    up = (rc > sma) & (sma > sma.shift(20))
    return (drop & ok & up.fillna(False)).to_numpy()


def ledger(frame, sig_bool, hold, sigma, costs):
    o = frame.Open.to_numpy(float)
    out, next_entry = [], 0
    for i in np.nonzero(sig_bool)[0]:
        j = i + 1
        if j < next_entry or j >= len(o):
            continue
        fill = o[j] * (1 + costs.slippage)
        out.append(dict(signal_index=int(i), entry_index=j, entry_fill=fill, sigma=sigma[i],
                        units=costs.cash_per_trade / (fill * (1 + costs.commission))))
        next_entry = j + hold
    return out


def control_ledger(frame, sigma, costs):
    o = frame.Open.to_numpy(float)
    return [dict(signal_index=i, entry_index=i + 1, entry_fill=o[i + 1] * (1 + costs.slippage), sigma=sigma[i],
                 units=costs.cash_per_trade / (o[i + 1] * (1 + costs.slippage) * (1 + costs.commission)))
            for i in range(len(o) - 1) if not math.isnan(sigma[i])]


def grid(frame, regime_close, costs):
    a = eng.arrays(frame)
    sigma = eng.sigma60(frame.Close)
    dates = frame.index
    _, tps, stops = eng.grid()
    ctrl_all = control_ledger(frame, sigma, costs)
    rows = []
    for hold in eng.HOLDS:
        control = {}
        for tk, tv in tps:
            for sk, sv in stops:
                tr = [eng.simulate(a, e, eng.resolve(tk, tv, e["sigma"]), eng.resolve(sk, sv, e["sigma"]), hold, costs)
                      for e in ctrl_all]
                tr = [t for t in tr if t["reason"] != "data_end"]
                r = np.array([t["net_return"] for t in tr])
                tr_mask = np.array([dates[t["entry_index"]] < eng.SPLIT for t in tr])
                control[(tk, tv, sk, sv)] = (r.mean(), r[tr_mask].mean() if tr_mask.any() else np.nan,
                                             r[~tr_mask].mean())
        for strategy, params in STRATEGIES.items():
            for p in params:
                led = ledger(frame, signals(frame, regime_close, strategy, p), hold, sigma, costs)
                for tk, tv in tps:
                    for sk, sv in stops:
                        trades = [eng.simulate(a, e, eng.resolve(tk, tv, e["sigma"]), eng.resolve(sk, sv, e["sigma"]),
                                               hold, costs) for e in led]
                        row = dict(strategy=strategy, param=p, hold=hold, tp_kind=tk, tp=tv, stop_kind=sk,
                                   stop=sv if sv is not None else "none")
                        row["ctrl_all_mean"], row["ctrl_train_mean"], row["ctrl_test_mean"] = control[(tk, tv, sk, sv)]
                        train = [t for t in trades if dates[t["entry_index"]] < eng.SPLIT]
                        test = [t for t in trades if dates[t["entry_index"]] >= eng.SPLIT]
                        for name, part, mdd in (("all", trades, True), ("train", train, False), ("test", test, False)):
                            for k, v in eng.stats(part, a if mdd else None, costs).items():
                                row[f"{name}_{k}"] = v
                        rows.append(row)
    return pd.DataFrame(rows)


def match(df, key):
    m = pd.Series(True, index=df.index)
    for c in KEYS:
        m &= df[c].astype(str) == str(key[c])
    return df[m]


def neighbours(df, row):
    _, tps, stops = eng.grid()
    out = []
    axes = {"tp": tps, "stop": stops}
    for axis, values in axes.items():
        same = [v for k, v in values if k == row[f"{axis}_kind"]]
        cur = None if row[axis] == "none" else row[axis]
        names = [str(v) for v in same]
        if str(cur) not in names:
            continue
        i = names.index(str(cur))
        for j in (i - 1, i + 1):
            if 0 <= j < len(same):
                k = {c: row[c] for c in KEYS}
                k[axis] = "none" if same[j] is None else same[j]
                out.append(match(df, k))
    params = list(STRATEGIES[row["strategy"]])
    for seq, axis in ((params, "param"), (list(eng.HOLDS), "hold")):
        i = [str(float(v)) for v in seq].index(str(float(row[axis])))
        for j in (i - 1, i + 1):
            if 0 <= j < len(seq):
                k = {c: row[c] for c in KEYS}
                k[axis] = seq[j]
                out.append(match(df, k))
    return pd.concat(out) if out else df.iloc[0:0]


def f(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v.item() if hasattr(v, "item") else v


def evaluate(base, stress, strategy):
    df = base[base.strategy == strategy]
    st = stress[stress.strategy == strategy]
    ok = (df.train_n >= 15) & (df.train_worst >= -0.30)
    ex_tr, ex_te = df.train_mean - df.ctrl_train_mean, df.test_mean - df.ctrl_test_mean
    elig = ok & (ex_tr > 0)
    stab = float(((ex_te > 0) & elig).sum() / elig.sum()) if elig.sum() else None
    out = dict(strategy=strategy, label=LABELS[strategy], combos=len(df), train_eligible=int(ok.sum()),
               train_beats_control=int(elig.sum()), test_also_beats_share=stab,
               full_signal_counts={str(p): int(df[(df.param == p)].all_n.max()) for p in STRATEGIES[strategy]})
    if not ok.any():
        out.update(pick=None, verdict="근거 부족", reasons=["학습 구간 거래 15건 이상 조합 없음"])
        return out
    row = df[ok].sort_values(["train_mean", "train_win"], ascending=False).iloc[0]
    nb = neighbours(df, row)
    srow = match(st, {c: row[c] for c in KEYS}).iloc[0]
    pick = {c: f(row[c]) for c in KEYS}
    for c in ("all_n", "all_win", "all_mean", "all_median", "all_worst", "all_mdd", "all_hold_mean", "train_n", "train_mean",
              "train_win", "test_n", "test_mean", "test_win", "test_worst", "ctrl_all_mean", "ctrl_train_mean", "ctrl_test_mean",
              "all_gap_stops"):
        pick[c] = f(row[c])
    pick["neighbours"] = dict(count=len(nb), test_mean=f(nb.test_mean.mean()), ctrl_test_mean=f(nb.ctrl_test_mean.mean()))
    pick["stress"] = dict(test_mean=f(srow.test_mean), ctrl_test_mean=f(srow.ctrl_test_mean), all_mean=f(srow.all_mean))
    checks = {
        "검증 구간 대조군 초과": bool(row.test_mean > row.ctrl_test_mean),
        "이웃 조합 검증 대조군 초과": bool(nb.test_mean.mean() > nb.ctrl_test_mean.mean()),
        "검증 거래 15건 이상": bool(row.test_n >= 15),
        "비용 스트레스 유지": bool(srow.test_mean > srow.ctrl_test_mean),
        "학습 우위 조합의 검증 유지 50% 이상": bool(stab is not None and stab >= 0.5),
    }
    out.update(pick=pick, checks=checks, verdict="모의 장부 후보" if all(checks.values()) else "근거 부족",
               reasons=[k for k, v in checks.items() if not v])
    return out


def profile(frame):
    c, o = frame.Close, frame.Open
    r = np.log(c).diff().dropna()
    gap = (o / c.shift(1) - 1).dropna()
    sig = pd.Series(eng.sigma60(c), index=c.index)
    return dict(daily_sigma=float(r.std()), sigma20_median=float((sig * np.sqrt(20)).median()),
                sigma20_now=float(sig.iloc[-1] * np.sqrt(20)), gap_abs_p95=float(gap.abs().quantile(.95)),
                gap_worst=float(gap.min()), gap_best=float(gap.max()), worst_day=float((c / c.shift(1) - 1).min()),
                first=str(frame.index[0].date()), rows=len(frame))


def replay(grid_out=None):
    out = dict(protocol_sha256=sha(PROTOCOL), runner_sha256=sha(Path(__file__)), products={})
    for sym, reg in PRODUCTS.items():
        frame, meta = load_kr(sym)
        regf, rmeta = load_kr(reg)
        if meta["missing_sessions"]:
            out["products"][sym] = dict(name=NAMES[sym], error=f"빠진 세션 {len(meta['missing_sessions'])}개, 보간 안 함",
                                        missing=meta["missing_sessions"][:20])
            continue
        base = grid(frame, regf.Close, BASE)
        stress = grid(frame, regf.Close, STRESS)
        if grid_out:
            grid_out.mkdir(parents=True, exist_ok=True)
            base.to_csv(grid_out / f"{sym}_grid_base.csv.gz", index=False, float_format="%.6g")
        out["products"][sym] = dict(name=NAMES[sym], profile=profile(frame), data=meta, regime_data=rmeta,
                                    extra_rows=meta["extra_rows"],
                                    regime_missing=rmeta["missing_sessions"][:20],
                                    strategies={s: evaluate(base, stress, s) for s in STRATEGIES})
        print(sym, "done", flush=True)
    (DIRECTORY / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n",
                                            encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--grid-out", type=Path)
    a = ap.parse_args()
    if a.fetch:
        fetch()
    replay(a.grid_out)
