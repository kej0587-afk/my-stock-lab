"""Individual-stock short-term study, US and KR (research only; never imported by the app).

Protocol: docs/maintenance/20261129_individual_stocks_protocol.md (frozen before data, 5b5e953).
Trade mechanics: scripts/short_term_products_engine.simulate (PR #108 parity). Three strategies kept separate;
drop signals are classified by cause using only data up to the signal day.
  python scripts/research_individual_stocks.py --market us      # -> docs/research/individual_stocks_20261129/results_us.json
  python scripts/research_individual_stocks.py --market kr
"""

from __future__ import annotations

import argparse
from collections import Counter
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
BASE_DIR = ROOT / "docs/research/individual_stocks_20261129"
PROTOCOL = ROOT / "docs/maintenance/20261129_individual_stocks_protocol.md"
END = pd.Timestamp("2026-11-27")
SPLIT = eng.SPLIT
STRATEGIES = {"drop_rebound": (1.0, 1.5), "uptrend_pullback": (0.75, 1.0), "volume_breakout": (2.0, 3.0)}
LABELS = {"drop_rebound": "급락 반등", "uptrend_pullback": "상승추세 눌림", "volume_breakout": "거래량 돌파"}
TPS = (1.0, 1.5)
STOPS = (None, 1.5)
HOLDS = (5, 10)
COSTS = {"us": dict(base=eng.Costs(commission=.0005, slippage=.001), stress=eng.Costs(commission=.0005, slippage=.0025),
                    tax=0.0),
         "kr": dict(base=eng.Costs(commission=.00015, slippage=.001), stress=eng.Costs(commission=.00015, slippage=.0025),
                    tax=0.002)}
CATS = ("시장 동반 급락", "실적 관련 하락", "기업 고유 하락(실적 외)", "기업 고유(실적 구분 미연결)", "미확인")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ---------------------------------------------------------------- data
def _sessions(cal: str, start, end=END):
    import exchange_calendars as xc
    return xc.get_calendar(cal, start="2009-01-01", end="2026-12-31").schedule.loc[start:end].index


def _truncate_at_missing(frame: pd.DataFrame, cal: str, skip=()) -> tuple[pd.DataFrame, list]:
    sess = _sessions(cal, frame.index[0]).difference(pd.DatetimeIndex(sorted(skip)))
    missing = sess.difference(frame.index)
    frame = frame.loc[frame.index.isin(sess)]
    if len(missing):
        frame = frame.loc[frame.index < missing[0]]
    return frame, [str(d.date()) for d in missing]


def load_us() -> tuple[dict, pd.DataFrame, dict, dict]:
    d = BASE_DIR / "us"
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    frames, earnings, meta = {}, {}, {}
    for sym, ent in man["symbols"].items():
        p = d / f"{sym}.csv"
        if sha(p) != ent["sha256"]:
            raise ValueError(f"{sym}: hash mismatch")
        f = pd.read_csv(p, index_col="Date", parse_dates=True)[["Open", "High", "Low", "Close", "Volume", "Dividends"]]
        f, missing = _truncate_at_missing(f.astype(float), "XNYS")
        meta[sym] = dict(rows=len(f), first=str(f.index[0].date()) if len(f) else None, missing=missing[:5])
        if sym == "SPY":
            market = f
            continue
        frames[sym] = f
        q = d / f"{sym}_earnings.csv"
        if q.exists() and ent.get("earnings_sha256") and sha(q) == ent["earnings_sha256"]:
            e = pd.read_csv(q)
            ts = pd.to_datetime(e["ts"], utc=True).dt.tz_convert("America/New_York")
            earnings[sym] = [(t.tz_localize(None).normalize(), t.hour * 60 + t.minute >= 16 * 60) for t in ts]
    return frames, market, earnings, meta


def load_kr() -> tuple[dict, dict, dict, dict]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import research_kr_leveraged as krl
    d = BASE_DIR / "kr"
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    uni = json.loads((BASE_DIR / "universe.json").read_text(encoding="utf-8"))
    markets = {"KS": krl.load_kr("069500.KS")[0], "KQ": krl.load_kr("229200.KS")[0]}
    frames, mkt_of, meta = {}, {}, {}
    for code, ent in man["naver"].items():
        p = d / "naver" / f"{code}.csv"
        # Git may check out LF text as CRLF on Windows; price contents must still match.
        if (not p.is_file() or "sha256_csv" not in ent
                or (sha(p) != ent["sha256_csv"] and hashlib.sha256(p.read_bytes()).hexdigest() != ent["sha256_csv"])):
            meta[code] = dict(error="자료 없음 또는 해시 불일치")
            continue
        f = pd.read_csv(p, index_col="Date", parse_dates=True).astype(float)
        # Naver rows with a 0 open/high/low and 0 volume are trading-halt sessions (close = previous close).
        # Kept as flat bars only so arrays stay finite; no entry or holding window may touch a halt (run_stock).
        halt = (f[["Open", "High", "Low", "Close"]] <= 0).any(axis=1) | (f.Volume <= 0)
        if (f.Close <= 0).any():
            raise ValueError(f"{code}: zero close")
        for col in ("Open", "High", "Low"):
            f.loc[halt, col] = f.loc[halt, "Close"]
        f["Halt"] = halt
        f["Dividends"] = 0.0
        f, missing = _truncate_at_missing(f, "XKRX", krl.CALENDAR_NOT_TRADED)
        frames[code] = f
        mkt_of[code] = "KQ" if uni[code]["yahoo"].endswith(".KQ") else "KS"
        meta[code] = dict(rows=len(f), first=str(f.index[0].date()) if len(f) else None, missing=missing[:5],
                          halt_sessions=int(f.Halt.sum()), market=mkt_of[code])
    earnings = {}
    if man.get("dart", {}).get("status") == "ok":
        e = pd.read_csv(d / "dart_earnings_dates.csv", dtype=str)
        for code, g in e.groupby("code"):
            earnings[code] = [(pd.Timestamp(x), True) for x in g.rcept_dt]   # no time -> next session (protocol)
    return frames, (markets, mkt_of), earnings, meta


# ---------------------------------------------------------------- signals & classification
def features(frame: pd.DataFrame, market_close: pd.Series) -> dict:
    c = frame.Close
    m = market_close.reindex(frame.index)
    sma50, sma200 = c.rolling(50, min_periods=50).mean(), c.rolling(200, min_periods=200).mean()
    return dict(sigma=eng.sigma60(c), ref=c.shift(1).rolling(20, min_periods=20).max().to_numpy(),
                vavg=frame.Volume.shift(1).rolling(20, min_periods=20).mean().to_numpy(),
                up=((sma50 > sma200) & (sma200 > sma200.shift(20))).to_numpy(),
                sma200=sma200.to_numpy(), m=m.to_numpy(float), m20=(m / m.shift(20) - 1).to_numpy(float),
                ret=c.pct_change().to_numpy(), mret=m.pct_change().to_numpy(float))


def signals(frame: pd.DataFrame, fe: dict, strategy: str, p: float) -> np.ndarray:
    c, v = frame.Close.to_numpy(), frame.Volume.to_numpy()
    with np.errstate(invalid="ignore"):
        ok = ~np.isnan(fe["sigma"]) & ~np.isnan(fe["ref"])
        if strategy == "volume_breakout":
            return ok & ~np.isnan(fe["vavg"]) & (c > fe["ref"]) & (v >= p * fe["vavg"])
        drop = ok & (c <= fe["ref"] * (1 - p * fe["sigma"] * math.sqrt(20)))
        return drop & fe["up"] if strategy == "uptrend_pullback" else drop


def reaction_sessions(index: pd.DatetimeIndex, events: list) -> tuple[np.ndarray, pd.Timestamp | None]:
    if not events:
        return np.array([], dtype=int), None
    pos = [int(index.searchsorted(d, side="right" if after else "left")) for d, after in events]
    return np.array(sorted(set(p for p in pos if p < len(index)))), min(d for d, _ in events)


def classify(i: int, frame: pd.DataFrame, fe: dict, react: np.ndarray, cover_from, earnings_connected: bool) -> tuple:
    c = frame.Close.to_numpy()
    r0 = i - 20 + int(np.argmax(c[i - 20:i]))
    r_s = c[i] / c[r0] - 1
    m = fe["m"]
    struct = False
    if i >= 250 and not np.isnan(fe["sma200"][i]) and i >= 260 and not np.isnan(fe["sma200"][i - 60]):
        rel = (c[i] / c[i - 250] - 1) - (m[i] / m[i - 250] - 1) if not np.isnan(m[i - 250]) else np.nan
        struct = bool(c[i] < fe["sma200"][i] and fe["sma200"][i] < fe["sma200"][i - 60] and rel <= -0.30)
    if np.isnan(m[i]) or np.isnan(m[r0]):
        return "미확인", struct, r0
    r_m = m[i] / m[r0] - 1
    lo = max(1, r0 - 249)
    x, y = fe["mret"][lo:r0 + 1], fe["ret"][lo:r0 + 1]
    okm = ~np.isnan(x) & ~np.isnan(y)
    if okm.sum() < 200:
        return "미확인", struct, r0
    beta = float(np.clip(np.polyfit(x[okm], y[okm], 1)[0], 0, 3))
    if r_m <= -0.05 and beta * r_m <= 0.5 * r_s:
        return "시장 동반 급락", struct, r0
    if not earnings_connected:
        return "기업 고유(실적 구분 미연결)", struct, r0
    if cover_from is None or frame.index[r0] < cover_from:
        return "미확인", struct, r0
    if len(react) and ((react > r0) & (react <= i)).any():
        return "실적 관련 하락", struct, r0
    return "기업 고유 하락(실적 외)", struct, r0


# ---------------------------------------------------------------- trades
def sim(a, e, tp, stop, hold, costs, tax):
    t = eng.simulate(a, e, tp, stop, hold, costs)
    if tax:
        t["net_return"] -= t["proceeds"] * tax / costs.cash_per_trade
    return t


def entry(o, i, sigma, costs):
    fill = o[i + 1] * (1 + costs.slippage)
    return dict(signal_index=int(i), entry_index=i + 1, entry_fill=fill, sigma=sigma[i],
                units=costs.cash_per_trade / (fill * (1 + costs.commission)))


def run_stock(sym, frame, fe, costs, tax, react, cover, connected) -> tuple[list, list]:
    """Returns (strategy trades, control trades) as flat dict rows."""
    if len(frame) < 80:
        return [], []
    a = eng.arrays(frame)
    o, n, dates = a[0], len(frame), frame.index
    sigma = fe["sigma"]
    rows, ctrl = [], []
    halt = frame["Halt"].to_numpy(bool) if "Halt" in frame else np.zeros(n, bool)
    hc = np.concatenate([[0], np.cumsum(halt)])

    def clear(i, hold):  # signal day .. last holding day free of trading halts
        return hc[min(i + hold + 1, n)] - hc[i] == 0

    valid = ~np.isnan(sigma)
    for hold in HOLDS:
        for tp in TPS:
            for stop in STOPS:
                ex = dict(tp=tp, stop="none" if stop is None else stop, hold=hold)
                for i in np.nonzero(valid[:-1])[0]:
                    if not clear(i, hold):
                        continue
                    s_ = sigma[i]
                    t = sim(a, entry(o, i, sigma, costs), tp * s_ * math.sqrt(10),
                            None if stop is None else stop * s_ * math.sqrt(10), hold, costs, tax)
                    if t["reason"] == "data_end":
                        continue
                    ctrl.append(dict(sym=sym, date=dates[i + 1], up=bool(fe["up"][i]),
                                     mkt_down=bool(fe["m20"][i] <= -0.05) if not np.isnan(fe["m20"][i]) else False,
                                     r=t["net_return"], **ex))
                for strategy, params in STRATEGIES.items():
                    for p in params:
                        nxt = 0
                        for i in np.nonzero(signals(frame, fe, strategy, p))[0]:
                            j = i + 1
                            if j < nxt or j >= n or not clear(i, hold):
                                continue
                            nxt = j + hold
                            s_ = sigma[i]
                            t = sim(a, entry(o, i, sigma, costs), tp * s_ * math.sqrt(10),
                                    None if stop is None else stop * s_ * math.sqrt(10), hold, costs, tax)
                            if t["reason"] == "data_end":
                                continue
                            cat, struct = ("해당 없음", False)
                            if strategy != "volume_breakout":
                                cat, struct, _ = classify(i, frame, fe, react, cover, connected)
                            rows.append(dict(sym=sym, strategy=strategy, param=p, date=dates[j], r=t["net_return"],
                                             reason=t["reason"], cat=cat, struct=struct, **ex))
    return rows, ctrl


def build(market: str, cost_key: str):
    costs, tax = COSTS[market][cost_key], COSTS[market]["tax"]
    if market == "us":
        frames, mkt, earnings, meta = load_us()
        mclose = {s: mkt.Close for s in frames}
        connected = True
        cal_index = None
    else:
        frames, (markets, mkt_of), earnings, meta = load_kr()
        mclose = {s: markets[mkt_of[s]].Close for s in frames}
        connected = bool(earnings)
    rows, ctrl = [], []
    for sym, frame in frames.items():
        fe = features(frame, mclose[sym])
        react, cover = reaction_sessions(frame.index, earnings.get(sym, []))
        r, c = run_stock(sym, frame, fe, costs, tax, react, cover, connected)
        rows += r
        ctrl += c
    return pd.DataFrame(rows), pd.DataFrame(ctrl), meta, connected


# ---------------------------------------------------------------- evaluation
EXK = ["tp", "stop", "hold"]


def _m(x):
    return float(x.mean()) if len(x) else None


def summary(df: pd.DataFrame) -> dict:
    if not len(df):
        return dict(n=0)
    r = df.r.to_numpy()
    return dict(n=len(r), mean=float(r.mean()), median=float(np.median(r)), win=float((r > 0).mean()),
                worst=float(r.min()), p05=float(np.quantile(r, .05)),
                stop_rate=float(df.reason.str.startswith("stop").mean()) if "reason" in df else None,
                gap_stops=int((df.reason == "stop_gap").sum()) if "reason" in df else None,
                gap_stop_mean=_m(df.r[df.reason == "stop_gap"]) if "reason" in df else None,
                stocks=int(df.sym.nunique()), signal_dates=int(df.date.nunique()))


def combos(trades: pd.DataFrame, ctrl: pd.DataFrame, strategy: str) -> pd.DataFrame:
    cpool = ctrl[ctrl.up] if strategy == "uptrend_pullback" else ctrl
    cg = {k: g for k, g in cpool.groupby(EXK)}
    out = []
    for p in STRATEGIES[strategy]:
        for hold in HOLDS:
            for tp in TPS:
                for stop in ("none", 1.5):
                    key = (tp, stop, hold)
                    t = trades[(trades.strategy == strategy) & (trades.param == p) & (trades.tp == tp)
                               & (trades.stop.astype(str) == str(stop)) & (trades.hold == hold)]
                    c = cg.get(key, cpool.iloc[0:0])
                    tr, te = t[t.date < SPLIT], t[t.date >= SPLIT]
                    out.append(dict(param=p, tp=tp, stop=stop, hold=hold, all_n=len(t), all_mean=_m(t.r),
                                    train_n=len(tr), train_mean=_m(tr.r), train_worst=float(tr.r.min()) if len(tr) else None,
                                    test_n=len(te), test_mean=_m(te.r), test_worst=float(te.r.min()) if len(te) else None,
                                    ctrl_train=_m(c.r[c.date < SPLIT]), ctrl_test=_m(c.r[c.date >= SPLIT])))
    return pd.DataFrame(out)


def neighbours(df, row):
    out = []
    for axis, vals in (("param", None), ("tp", TPS), ("stop", ("none", 1.5)), ("hold", HOLDS)):
        other = df[(df[axis].astype(str) != str(row[axis]))]
        for k in ("param", "tp", "stop", "hold"):
            if k != axis:
                other = other[other[k].astype(str) == str(row[k])]
        out.append(other)
    return pd.concat(out)


def evaluate(base_df, stress_df, trades, strategy):
    df = base_df
    ok = (df.train_n >= 30) & (df.train_worst.fillna(-1) >= -0.40)
    beat = ok & (df.train_mean > df.ctrl_train)
    stab = float(((df.test_mean > df.ctrl_test) & beat).sum() / beat.sum()) if beat.sum() else None
    res = dict(strategy=strategy, label=LABELS[strategy], combos=len(df), eligible=int(ok.sum()),
               train_beats=int(beat.sum()), stability=stab, table=df.to_dict("records"))
    if not ok.any():
        res.update(pick=None, verdict="근거 부족", failed=["학습 거래 30건 이상·최악 −40% 이상 조합 없음"])
        return res
    row = df[ok].sort_values("train_mean", ascending=False).iloc[0]
    nb = neighbours(df, row)
    srow = stress_df[(stress_df.param == row.param) & (stress_df.tp == row.tp)
                     & (stress_df.stop.astype(str) == str(row.stop)) & (stress_df.hold == row.hold)].iloc[0]
    te = trades[(trades.strategy == strategy) & (trades.param == row.param) & (trades.tp == row.tp)
                & (trades.stop.astype(str) == str(row.stop)) & (trades.hold == row.hold) & (trades.date >= SPLIT)]
    top_stock = float(te.sym.value_counts(normalize=True).iloc[0]) if len(te) else None
    top_year = float(te.date.dt.year.value_counts(normalize=True).iloc[0]) if len(te) else None
    checks = {"① 검증 평균 > 대조군": bool(row.test_mean is not None and row.test_mean > row.ctrl_test),
              "② 이웃 조합 검증 > 대조군": bool(nb.test_mean.mean() > nb.ctrl_test.mean()),
              "③ 검증 30건 이상": bool(row.test_n >= 30),
              "④ 비용 스트레스 유지": bool(srow.test_mean is not None and srow.test_mean > srow.ctrl_test),
              "⑤ 학습 우위 조합 검증 유지 ≥ 50%": bool(stab is not None and stab >= 0.5),
              "⑥ 종목 ≤ 25%·연도 ≤ 40% 편중": bool(top_stock is not None and top_stock <= .25 and top_year <= .40)}
    res.update(pick={k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()},
               neighbours=dict(n=len(nb), test_mean=float(nb.test_mean.mean()), ctrl_test=float(nb.ctrl_test.mean())),
               stress=dict(test_mean=srow.test_mean, ctrl_test=srow.ctrl_test),
               test_top_stock=te.sym.value_counts().head(3).to_dict(), test_top_stock_share=top_stock,
               test_years=te.date.dt.year.value_counts().sort_index().to_dict(), test_top_year_share=top_year,
               checks=checks, verdict="모의 장부 후보" if all(checks.values()) else "근거 부족",
               failed=[k for k, v in checks.items() if not v])
    return res


def by_category(trades, ctrl, strategy, param, tp, stop, hold):
    t = trades[(trades.strategy == strategy) & (trades.param == param) & (trades.tp == tp)
               & (trades.stop.astype(str) == str(stop)) & (trades.hold == hold)]
    c = ctrl[(ctrl.tp == tp) & (ctrl.stop.astype(str) == str(stop)) & (ctrl.hold == hold)]
    if strategy == "uptrend_pullback":
        c = c[c.up]
    cb = c[c.mkt_down]
    out = []
    for cat in CATS:
        for struct in (None, False, True):
            g = t[t.cat == cat] if struct is None else t[(t.cat == cat) & (t.struct == struct)]
            if not len(g):
                continue
            tr, te = g[g.date < SPLIT], g[g.date >= SPLIT]
            row = dict(cat=cat, struct={None: "전체", False: "구조적 하락 아님", True: "구조적 하락"}[struct], **summary(g),
                       train_n=len(tr), train_mean=_m(tr.r), test_n=len(te), test_mean=_m(te.r),
                       ctrl_train=_m(c.r[c.date < SPLIT]), ctrl_test=_m(c.r[c.date >= SPLIT]),
                       ctrl_b_train=_m(cb.r[cb.date < SPLIT]), ctrl_b_test=_m(cb.r[cb.date >= SPLIT]),
                       top_year=g.date.dt.year.value_counts().head(3).to_dict(),
                       top_stock=g.sym.value_counts().head(3).to_dict())
            ref_tr, ref_te = (row["ctrl_b_train"], row["ctrl_b_test"]) if cat == "시장 동반 급락" else (row["ctrl_train"], row["ctrl_test"])
            row["both_beat_20"] = bool(len(tr) >= 20 and len(te) >= 20 and ref_tr is not None and ref_te is not None
                                       and row["train_mean"] > ref_tr and row["test_mean"] > ref_te)
            out.append(row)
    return out


def month_cluster(trades, ctrl, strategy, pick) -> dict:
    """Post-hoc supplement (not a protocol criterion): signals cluster on the same days across stocks, so trade
    counts overstate independent evidence. Excess per calendar month = mean strategy return - mean control return
    (same exits, same pool) in that month; t = mean / sd * sqrt(months)."""
    t = trades[(trades.strategy == strategy) & (trades.param == pick["param"]) & (trades.tp == pick["tp"])
               & (trades.stop.astype(str) == str(pick["stop"])) & (trades.hold == pick["hold"])]
    c = ctrl[(ctrl.tp == pick["tp"]) & (ctrl.stop.astype(str) == str(pick["stop"])) & (ctrl.hold == pick["hold"])]
    if strategy == "uptrend_pullback":
        c = c[c.up]
    cm = c.groupby(c.date.dt.to_period("M")).r.mean()
    out = {}
    for name, part in (("train", t[t.date < SPLIT]), ("test", t[t.date >= SPLIT])):
        tm = part.groupby(part.date.dt.to_period("M")).r.mean()
        ex = (tm - cm.reindex(tm.index)).dropna()
        yr = (part.groupby(part.date.dt.year).r.mean()
              - c[c.date.dt.year.isin(part.date.dt.year.unique())].groupby(c.date.dt.year).r.mean()).dropna()
        out[name] = dict(months=len(ex), positive_share=float((ex > 0).mean()) if len(ex) else None,
                         mean_excess=float(ex.mean()) if len(ex) else None,
                         t=float(ex.mean() / ex.std(ddof=1) * math.sqrt(len(ex))) if len(ex) > 2 else None,
                         years_positive=f"{int((yr > 0).sum())}/{len(yr)}",
                         yearly_excess={int(k): float(v) for k, v in yr.items()})
    return out


def replay(market: str, out_dir: Path | None = None):
    base_t, base_c, meta, connected = build(market, "base")
    st_t, st_c, _, _ = build(market, "stress")
    res = dict(market=market, protocol_sha256=sha(PROTOCOL), runner_sha256=sha(Path(__file__)), data=meta,
               earnings_connected=connected, stocks=int(len([m for m in meta.values() if m.get("rows")])),
               control=dict(n=len(base_c), train_mean=_m(base_c.r[base_c.date < SPLIT]),
                            test_mean=_m(base_c.r[base_c.date >= SPLIT])), strategies={})
    for s in STRATEGIES:
        b, st = combos(base_t, base_c, s), combos(st_t, st_c, s)
        ev = evaluate(b, st, base_t, s)
        if s != "volume_breakout":
            p = ev["pick"] or dict(param=STRATEGIES[s][0], tp=1.0, stop="none", hold=10)
            ev["categories_pick"] = by_category(base_t, base_c, s, p["param"], p["tp"], p["stop"], p["hold"])
            ev["categories_reference"] = by_category(base_t, base_c, s, p["param"], 1.0, "none", 10)
        if ev["pick"]:
            ev["month_cluster_posthoc"] = month_cluster(base_t, base_c, s, ev["pick"])
        res["strategies"][s] = ev
    (BASE_DIR / f"results_{market}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str) + "\n",
                                                     encoding="utf-8")
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        base_t.to_csv(out_dir / f"{market}_trades_base.csv.gz", index=False, float_format="%.6g")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--market", choices=("us", "kr"), required=True)
    ap.add_argument("--trades-out", type=Path)
    a = ap.parse_args()
    r = replay(a.market, a.trades_out)
    for s, ev in r["strategies"].items():
        print(s, ev["verdict"], ev.get("failed"), ev.get("pick"))
