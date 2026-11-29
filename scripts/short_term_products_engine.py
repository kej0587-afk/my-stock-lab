"""Per-product drop-rebound grid (research only; never imported by the app).

Protocol: docs/maintenance/20261129_short_term_products_protocol.md (frozen before data).
Trade mechanics mirror scripts/soxl_drawdown_engine.py (PR #108) for close-confirmed
entries; tests assert the #108 SOXL summary is reproduced exactly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

FIXED_DROPS = (0.10, 0.15, 0.20, 0.25, 0.30)
VOL_DROPS = (0.5, 0.75, 1.0, 1.25, 1.5)          # k * sigma60 * sqrt(20)
FIXED_TPS = (0.05, 0.075, 0.10, 0.15, 0.20)
VOL_TPS = (0.5, 1.0, 1.5)                         # m * sigma60 * sqrt(10)
FIXED_STOPS = (None, 0.05, 0.10, 0.15, 0.20)
VOL_STOPS = (1.0, 1.5)                            # s * sigma60 * sqrt(10)
HOLDS = (5, 10, 20)
SPLIT = pd.Timestamp("2019-01-01")


@dataclass(frozen=True)
class Costs:
    commission: float = .0005
    slippage: float = .001
    capital: float = 100_000.
    cash_per_trade: float = 10_000.


BASE = Costs()
STRESS = Costs(slippage=.0025)


def sigma60(close: pd.Series) -> np.ndarray:
    r = np.log(close).diff()
    return r.rolling(60, min_periods=60).std(ddof=1).to_numpy()


def entries(frame: pd.DataFrame, drop_kind: str, drop: float, hold: int, sig: np.ndarray,
            lookback: int = 20, costs: Costs = BASE) -> list[dict]:
    """Close-confirmed ledger with common lockout (entry day + hold - 1); same as #108."""
    c = frame.Close.to_numpy(float)
    o = frame.Open.to_numpy(float)
    ref = frame.Close.shift(1).rolling(lookback, min_periods=lookback).max().to_numpy()
    out, next_entry = [], 0
    for i in range(len(c)):
        if math.isnan(ref[i]):
            continue
        if drop_kind == "fixed":
            d = drop
        else:
            if math.isnan(sig[i]):
                continue
            d = drop * sig[i] * math.sqrt(20)
        if not c[i] <= ref[i] * (1 - d):
            continue
        j = i + 1
        if j < next_entry or j >= len(c):
            continue
        fill = o[j] * (1 + costs.slippage)
        out.append(dict(signal_index=i, entry_index=j, entry_fill=fill, sigma=sig[i], drop_used=d,
                        units=costs.cash_per_trade / (fill * (1 + costs.commission))))
        next_entry = j + hold
    return out


def simulate(frame_arrays, e: dict, tp: float, stop: float | None, hold: int, costs: Costs = BASE) -> dict:
    """Open-entry trade; same order as soxl_drawdown_engine.simulate_trade."""
    o, h, l, c, dv = frame_arrays
    start = e["entry_index"]
    n = len(c)
    last = min(start + hold - 1, n - 1)
    fill = e["entry_fill"]
    target_price = fill * (1 + tp)
    stop_price = fill * (1 - stop) if stop is not None else -1.0
    dividends, reason, raw, both = 0.0, None, None, 0
    i = start
    for i in range(start, last + 1):
        if i > start:
            dividends += e["units"] * dv[i]
            if o[i] <= stop_price:
                raw, reason = o[i], "stop_gap"
                break
            if o[i] >= target_price:
                raw, reason = target_price, "target_gap"
                break
        sh, th = l[i] <= stop_price, h[i] >= target_price
        both += int(sh and th)
        if sh:
            raw, reason = stop_price, "stop_both" if th else "stop"
            break
        if th:
            raw, reason = target_price, "target"
            break
    else:
        i, raw = last, c[last]
        reason = "horizon" if start + hold <= n else "data_end"
    proceeds = e["units"] * raw * (1 - costs.slippage) * (1 - costs.commission)
    pnl = proceeds + dividends - costs.cash_per_trade
    return dict(entry_index=start, exit_index=i, reason=reason, net_pnl=pnl,
                net_return=pnl / costs.cash_per_trade, hold=i - start + 1,
                target_hit=reason in ("target", "target_gap"), both=both,
                proceeds=proceeds, units=e["units"])


def strategy_mdd(frame_arrays, trades: list[dict], costs: Costs = BASE) -> float:
    """Daily close mark-to-market MDD, same accounting as soxl_drawdown_engine.equity_curve."""
    o, h, l, c, dv = frame_arrays
    n = len(c)
    flow = np.zeros(n)
    hold_units = np.zeros(n)
    for t in trades:
        s, x = t["entry_index"], t["exit_index"]
        flow[s] -= costs.cash_per_trade
        if x > s:
            flow[s + 1:x + 1] += t["units"] * dv[s + 1:x + 1]
        flow[x] += t["proceeds"]
        if x > s:
            hold_units[s:x] += t["units"]
    equity = costs.capital + np.cumsum(flow) + hold_units * c
    peak = np.maximum.accumulate(np.maximum(equity, costs.capital))
    return float((equity / peak - 1).min())


def arrays(frame: pd.DataFrame):
    dv = frame["Dividends"].to_numpy(float) if "Dividends" in frame else np.zeros(len(frame))
    return tuple(frame[k].to_numpy(float) for k in ("Open", "High", "Low", "Close")) + (dv,)


def stats(trades: list[dict], frame_arrays=None, costs: Costs = BASE) -> dict:
    n = len(trades)
    if not n:
        return dict(n=0)
    r = np.array([t["net_return"] for t in trades])
    hd = np.array([t["hold"] for t in trades])
    out = dict(n=n, win=float((r > 0).mean()), hit=float(np.mean([t["target_hit"] for t in trades])),
               mean=float(r.mean()), median=float(np.median(r)), worst=float(r.min()),
               p05=float(np.quantile(r, .05)), hold_mean=float(hd.mean()),
               per_day=float(r.sum() / hd.sum()), data_end=sum(t["reason"] == "data_end" for t in trades),
               gap_stops=sum(t["reason"] == "stop_gap" for t in trades))
    if frame_arrays is not None:
        out["mdd"] = strategy_mdd(frame_arrays, trades, costs)
    return out


def grid():
    drops = [("fixed", d) for d in FIXED_DROPS] + [("vol", k) for k in VOL_DROPS]
    tps = [("fixed", t) for t in FIXED_TPS] + [("vol", m) for m in VOL_TPS]
    stops = [("fixed", s) for s in FIXED_STOPS] + [("vol", s) for s in VOL_STOPS]
    return drops, tps, stops


def resolve(kind, value, sigma):
    if value is None:
        return None
    return value if kind == "fixed" else value * sigma * math.sqrt(10)


def every_day_ledger(frame: pd.DataFrame, sig: np.ndarray, costs: Costs = BASE) -> list[dict]:
    """Control added after the first results (not in the frozen protocol): enter at EVERY next open
    where sigma60 exists, no lockout, so each exit rule can be compared with 'no drop signal at all'."""
    o = frame.Open.to_numpy(float)
    out = []
    for i in range(len(o) - 1):
        if math.isnan(sig[i]):
            continue
        fill = o[i + 1] * (1 + costs.slippage)
        out.append(dict(signal_index=i, entry_index=i + 1, entry_fill=fill, sigma=sig[i], drop_used=None,
                        units=costs.cash_per_trade / (fill * (1 + costs.commission))))
    return out


def run_grid(frame: pd.DataFrame, costs: Costs = BASE, keep_trades=None):
    """All protocol combinations; returns summary rows (full / train / test) and optional trade lists."""
    a = arrays(frame)
    sig = sigma60(frame.Close)
    dates = frame.index
    drops, tps, stops = grid()
    rows, kept = [], {}
    everyday = every_day_ledger(frame, sig, costs)
    for hold in HOLDS:
        control = {}
        for tk, tv in tps:
            for sk, sv in stops:
                tr = [simulate(a, e, resolve(tk, tv, e["sigma"]), resolve(sk, sv, e["sigma"]), hold, costs)
                      for e in everyday]
                tr = [t for t in tr if t["reason"] != "data_end"]
                r_all = np.array([t["net_return"] for t in tr])
                is_train = np.array([dates[t["entry_index"]] < SPLIT for t in tr])
                control[(tk, tv, sk, sv)] = (float(r_all.mean()), float(r_all[is_train].mean()),
                                             float(r_all[~is_train].mean()))
        for dk, dv_ in drops:
            ledger = entries(frame, dk, dv_, hold, sig, costs=costs)
            for tk, tv in tps:
                for sk, sv in stops:
                    trades = [simulate(a, e, resolve(tk, tv, e["sigma"]), resolve(sk, sv, e["sigma"]), hold, costs)
                              for e in ledger]
                    key = dict(hold=hold, drop_kind=dk, drop=dv_, tp_kind=tk, tp=tv, stop_kind=sk,
                               stop=sv if sv is not None else "none")
                    train = [t for t in trades if dates[t["entry_index"]] < SPLIT]
                    test = [t for t in trades if dates[t["entry_index"]] >= SPLIT]
                    row = dict(key)
                    row["ctrl_all_mean"], row["ctrl_train_mean"], row["ctrl_test_mean"] = control[(tk, tv, sk, sv)]
                    for name, part, with_mdd in (("all", trades, True), ("train", train, False), ("test", test, False)):
                        for k, v in stats(part, a if with_mdd else None, costs).items():
                            row[f"{name}_{k}"] = v
                    rows.append(row)
                    if keep_trades and keep_trades(key):
                        kept[tuple(key.values())] = trades
    return pd.DataFrame(rows), kept
