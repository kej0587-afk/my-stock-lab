"""개별주 모의 관찰 장부 2개 (research record only; not imported by the app, never a buy signal or recommendation).

User decision 2026-11-29 23:46 KST: observe only US 상승추세 눌림 and KR 급락 반등 with the rules picked in
docs/maintenance/20261129_individual_stocks_report.md §2 (fixed, not re-optimised); the other four are 근거 부족.
  us : 47 US stocks, uptrend pullback k=1.0 (close <= prior-20 high x (1 - k sigma60 sqrt20), SMA50 > SMA200 rising)
  kr : 59 KR stocks, drop rebound k=1.5 (same drop test, no trend filter)
Both: next regular open entry, target 1.5 x sigma60 x sqrt(10), NO stop, max 10 sessions incl. entry, per-stock
lockout while held, research costs (KR adds 0.20% sell tax), entries touching a trading halt are skipped.
Each signal records its cause class (시장 동반 / 실적 관련 / 기업 고유 / 미확인) and the 구조적 하락 flag, computed only
from data up to the signal day. Comparison: every-day entry of the same stocks (US: their uptrend days) with the
same exits over the same new period, and cash 0%.

  python scripts/mock_stock_ledgers.py --market us            # snapshot + fresh Yahoo completed sessions
  python scripts/mock_stock_ledgers.py --market kr            # snapshot + fresh Naver fchart (needs Naver access)
  python scripts/mock_stock_ledgers.py --market us --offline
A stock whose fresh data fails, misses a completed session or disagrees with the snapshot keeps its snapshot rows and
is listed as 갱신 실패(미확인); it is never counted as "신규 신호 0건". If every stock fails, nothing is written.
KR new signals after 2026-11-27 have no DART dates in the cloud -> 실적 구분 미연결 (market-wide still separated).
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kr_ledger_close_check import evidence_root, verify_ledger_closes
import research_individual_stocks as rs  # noqa: E402
import short_term_products_engine as eng  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LAST_SESSION_BEFORE = pd.Timestamp("2026-11-27")
NO_SAMPLE = "신규 신호 0건 · 성과 미산출"
CONFIGS = {
    "us": dict(strategy="uptrend_pullback", k=1.0, tp_m=1.5, stop=None, hold=10, out=ROOT / "docs/research/us_stock_pullback_forward",
               label="미국 개별주 상승추세 눌림", calendar="XNYS", tz="America/New_York"),
    "kr": dict(strategy="drop_rebound", k=1.5, tp_m=1.5, stop=None, hold=10, out=ROOT / "docs/research/kr_stock_drop_forward",
               label="국내 개별주 급락 반등", calendar="XKRX", tz="Asia/Seoul"),
}
COLUMNS = ["symbol", "signal_date", "reference_price", "reference_date", "drop_threshold", "signal_close", "drawdown",
           "cause", "structural_decline", "status", "entry_date", "next_open", "entry_gap", "entry_fill", "costs",
           "target_price", "stop", "last_hold_date", "exit_date", "exit_reason", "net_return", "mae_since_entry"]


def rule(market: str) -> dict:
    c = CONFIGS[market]
    costs = rs.COSTS[market]["base"]
    return dict(strategy=c["strategy"], k=c["k"], tp=f"{c['tp_m']} x sigma60 x sqrt(10)", stop="없음(사전 확정)",
                hold=c["hold"], commission=costs.commission, slippage=costs.slippage, sell_tax=rs.COSTS[market]["tax"])


# ---------------------------------------------------------------- data
def snapshot(market: str):
    """frames, market frames by key, market key per stock, earnings events, meta."""
    if market == "us":
        frames, mkt, earnings, meta = rs.load_us()
        return frames, {"SPY": mkt}, {s: "SPY" for s in frames}, earnings, meta
    frames, (markets, mkt_of), earnings, meta = rs.load_kr()
    return frames, markets, mkt_of, earnings, meta


MARKET_SYMBOL = {"SPY": "SPY", "KS": "069500", "KQ": "229200"}


def completed_sessions(market: str, start, now) -> pd.DatetimeIndex:
    import exchange_calendars as xc
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import research_kr_leveraged as krl
    sch = xc.get_calendar(CONFIGS[market]["calendar"]).schedule.loc[str(pd.Timestamp(start).date()):str(pd.Timestamp(now).date())]
    done = sch.loc[sch["close"] + timedelta(hours=1) <= pd.Timestamp(now)].index
    return done.difference(pd.DatetimeIndex(sorted(krl.CALENDAR_NOT_TRADED))) if market == "kr" else done


def fetch_yahoo(sym: str, market: str) -> pd.DataFrame:
    import yfinance as yf
    d = yf.Ticker(sym).history(start="2026-10-01", interval="1d", auto_adjust=False, back_adjust=False, repair=False,
                               actions=True, prepost=False, timeout=30)
    if d is None or d.empty:
        raise ValueError("Yahoo 응답 없음")
    d.index = d.index.tz_convert(CONFIGS[market]["tz"]).tz_localize(None).normalize()
    if "Dividends" not in d:
        d["Dividends"] = 0.0
    return d[["Open", "High", "Low", "Close", "Volume", "Dividends"]].astype(float)


def fetch_naver(code: str, *, count: int = 60) -> pd.DataFrame:
    import requests
    r = requests.get(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0",
                     timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    rows = [x.split("|") for x in re.findall(r'<item data="([^"]+)"', r.content.decode("euc-kr", errors="replace"))]
    if not rows:
        raise ValueError("네이버 응답에 일봉 없음")
    d = pd.DataFrame([x[1:6] for x in rows], index=pd.to_datetime([x[0] for x in rows]),
                     columns=["Open", "High", "Low", "Close", "Volume"]).astype(float)
    halt = (d[["Open", "High", "Low", "Close"]] <= 0).any(axis=1) | (d.Volume <= 0)
    for col in ("Open", "High", "Low"):
        d.loc[halt, col] = d.loc[halt, "Close"]
    d["Dividends"], d["Halt"] = 0.0, halt
    return d


def merge_fresh(snap: pd.DataFrame, fresh: pd.DataFrame, sessions: pd.DatetimeIndex) -> pd.DataFrame:
    fresh = fresh.loc[fresh.index.isin(sessions)]
    need = sessions[sessions > snap.index[-1]]
    missing = need.difference(fresh.index)
    if len(missing):
        raise ValueError(f"완료 세션 누락 {[str(x.date()) for x in missing[:5]]}")
    cols = ["Open", "High", "Low", "Close"]
    overlap = snap.index.intersection(fresh.index)
    if len(overlap) < 3:
        raise ValueError("스냅숏과 겹치는 세션 부족")
    if not np.allclose(snap.loc[overlap, cols], fresh.loc[overlap, cols], rtol=1e-6):
        raise ValueError("스냅숏과 값 불일치(분할·수정 의심)")
    add = fresh.loc[fresh.index > snap.index[-1]]
    if (add[cols] <= 0).any().any() or add[cols].isna().any().any():
        raise ValueError("완료 세션 가격 오류")
    if "Halt" in snap and "Halt" not in add:
        add = add.assign(Halt=False)
    return pd.concat([snap, add[snap.columns]])


def us_earnings_fresh(sym: str) -> list:
    import yfinance as yf
    e = yf.Ticker(sym).get_earnings_dates(limit=12)
    ts = pd.to_datetime(e.index, utc=True).tz_convert("America/New_York")
    return [(t.tz_localize(None).normalize(), t.hour * 60 + t.minute >= 16 * 60) for t in ts]


# ---------------------------------------------------------------- ledger
def chain(sym: str, frame: pd.DataFrame, fe: dict, market: str, react, cover, connected_until) -> list[dict]:
    c = CONFIGS[market]
    costs, tax = rs.COSTS[market]["base"], rs.COSTS[market]["tax"]
    a = eng.arrays(frame)
    o, h, l, cl, _ = a
    n, dates, sigma, hold = len(frame), frame.index, fe["sigma"], c["hold"]
    halt = frame["Halt"].to_numpy(bool) if "Halt" in frame else np.zeros(n, bool)
    hc = np.concatenate([[0], np.cumsum(halt)])
    rows, nxt = [], 0
    for i in np.nonzero(rs.signals(frame, fe, c["strategy"], c["k"]))[0]:
        r0 = i - 20 + int(np.argmax(cl[i - 20:i]))
        connected = connected_until is None or dates[i] <= connected_until
        cause, struct, _ = rs.classify(i, frame, fe, react, cover, connected)
        row = dict(symbol=sym, signal_date=dates[i], reference_price=float(cl[r0]), reference_date=dates[r0],
                   drop_threshold=float(c["k"] * sigma[i] * math.sqrt(20)), signal_close=float(cl[i]),
                   drawdown=float(cl[i] / cl[r0] - 1), cause=cause, structural_decline=bool(struct))
        j = i + 1
        if j < nxt:
            row["status"] = "skipped_lockout"
        elif hc[min(i + hold + 1, n)] - hc[i] != 0:
            row["status"] = "skipped_halt"
        elif j >= n:
            row["status"] = "pending_entry"
            nxt = j + hold
        else:
            e = rs.entry(o, i, sigma, costs)
            tp = c["tp_m"] * sigma[i] * math.sqrt(10)
            t = rs.sim(a, e, tp, c["stop"], hold, costs, tax)
            closed = t["reason"] != "data_end"
            last = j + hold - 1
            row.update(status="closed" if closed else "open", entry_date=dates[j], next_open=float(o[j]),
                       entry_gap=float(o[j] / cl[i] - 1), entry_fill=float(e["entry_fill"]),
                       target_price=float(e["entry_fill"] * (1 + tp)),
                       last_hold_date=dates[last] if last < n else None,
                       exit_date=dates[t["exit_index"]] if closed else None, exit_reason=t["reason"] if closed else None,
                       net_return=float(t["net_return"]) if closed else None,
                       mae=float(l[j:t["exit_index"] + 1].min() / e["entry_fill"] - 1))
            nxt = j + hold
        rows.append(row)
    return rows


def control_mean(frames, fes, market, start) -> dict:
    """Same stocks, every day (US: uptrend days), same exits, entries on/after `start`; closed trades only."""
    c = CONFIGS[market]
    costs, tax = rs.COSTS[market]["base"], rs.COSTS[market]["tax"]
    r = []
    for sym, f in frames.items():
        fe = fes[sym]
        a = eng.arrays(f)
        n = len(f)
        halt = f["Halt"].to_numpy(bool) if "Halt" in f else np.zeros(n, bool)
        hc = np.concatenate([[0], np.cumsum(halt)])
        for i in range(max(0, int(f.index.searchsorted(start)) - 1), n - 1):
            if np.isnan(fe["sigma"][i]) or (c["strategy"] == "uptrend_pullback" and not fe["up"][i]):
                continue
            if f.index[i + 1] < start or hc[min(i + c["hold"] + 1, n)] - hc[i] != 0:
                continue
            t = rs.sim(a, rs.entry(a[0], i, fe["sigma"], costs), c["tp_m"] * fe["sigma"][i] * math.sqrt(10), None,
                       c["hold"], costs, tax)
            if t["reason"] != "data_end":
                r.append(t["net_return"])
    return dict(n=len(r), mean=float(np.mean(r)) if r else None)


def stats(rows: list[dict]) -> dict:
    closed = [r for r in rows if r["status"] == "closed"]
    entered = [r for r in rows if r["status"] in ("closed", "open")]
    v = np.array([r["net_return"] for r in closed])
    out = dict(signals=len(rows), entries=len(entered), closed=len(closed), open=len(entered) - len(closed),
               pending=sum(r["status"] == "pending_entry" for r in rows),
               stocks=len({r["symbol"] for r in entered}), entry_dates=len({r["entry_date"] for r in entered}),
               mean=float(v.mean()) if len(v) else None, median=float(np.median(v)) if len(v) else None,
               win=float((v > 0).mean()) if len(v) else None, worst=float(v.min()) if len(v) else None,
               worst_mae=float(min(r["mae"] for r in entered)) if entered else None)
    out["by_cause"] = {k: dict(n=len(g), mean=float(np.mean([r["net_return"] for r in g])) if g else None)
                       for k in rs.CATS if (g := [r for r in closed if r["cause"] == k]) or
                       any(r["cause"] == k for r in entered)}
    return out


def max_concurrent(rows: list[dict], index: pd.DatetimeIndex) -> int:
    held = np.zeros(len(index), int)
    for r in rows:
        if r["status"] in ("closed", "open"):
            a = index.searchsorted(r["entry_date"])
            b = index.searchsorted(r["exit_date"]) if r["exit_date"] is not None else len(index) - 1
            held[a:b + 1] += 1
    return int(held.max()) if len(held) else 0


SLOTS = (1, 3, 5, 10)
NO_STOP_RISK = ("손절 없는 과거 모형: 최대 10세션 보유 중 손실을 끊지 않는다. 과거 최악 거래 미국 −40.5%·국내 −46.5%, "
                "보유 중 최저가 기준 최대 손실 미국 −55.5%·국내 −49.4%. 실제 매수 허용·금액 산정에 연결하지 않음.")


def portfolio(rows: list[dict], frames: dict, slots: int, market: str) -> dict:
    """Cash-inclusive account with at most `slots` concurrent stocks (cash earns 0).

    Fixed rules (set 2026-11-30 before any new-period result): entries are taken in entry-date order, same-day ties by
    deeper drop relative to its threshold, then symbol; each entry uses equity at the previous close / slots, limited
    by cash; entries are processed at the open before that day's exits (exit cash is usable from the next day);
    positions are marked at daily closes, and a closed trade returns slot x (1 + net_return) on its exit date."""
    trades = [r for r in rows if r["status"] in ("closed", "open")]
    if not trades:
        return dict(trades_taken=0)
    comm = rs.COSTS[market]["base"].commission
    trades.sort(key=lambda r: (r["entry_date"], -(r["drawdown"] / -r["drop_threshold"]), r["symbol"]))
    idx = pd.DatetimeIndex(sorted(set().union(*[set(frames[s].index) for s in {r["symbol"] for r in trades}])))
    idx = idx[(idx >= trades[0]["entry_date"])]
    closes = {s: frames[s].Close.reindex(idx).ffill() for s in {r["symbol"] for r in trades}}
    by_day = {}
    for r in trades:
        by_day.setdefault(r["entry_date"], []).append(r)
    cash, prev_eq, held, taken, skipped = 1.0, 1.0, [], 0, 0
    curve, expo = [], []
    for d in idx:
        for r in by_day.get(d, []):
            size = min(prev_eq / slots, cash)
            if len(held) >= slots or size <= 1e-12:
                skipped += 1
                continue
            cash -= size
            held.append(dict(r=r, size=size, units=size / (r["entry_fill"] * (1 + comm))))
            taken += 1
        keep = []
        for h in held:
            ex = h["r"]["exit_date"]
            if ex is not None and ex <= d:
                cash += h["size"] * (1 + h["r"]["net_return"])
            else:
                keep.append(h)
        held = keep
        invested = sum(h["units"] * closes[h["r"]["symbol"]].loc[d] for h in held)
        prev_eq = cash + invested
        curve.append(prev_eq)
        expo.append(invested / prev_eq if prev_eq > 0 else 0.0)
    eq = pd.Series(curve, index=idx)
    years = max((idx[-1] - idx[0]).days / 365.25, 1e-9)
    return dict(trades_taken=taken, trades_skipped=skipped, start=str(idx[0].date()), end=str(idx[-1].date()),
                total_return=float(eq.iloc[-1] - 1), cagr=float(eq.iloc[-1] ** (1 / years) - 1) if eq.iloc[-1] > 0 else None,
                mdd=float((eq / eq.cummax() - 1).min()), avg_exposure=float(np.mean(expo)), open_at_end=len(held))


def portfolio_table(rows, frames, market) -> dict:
    return {f"{n}종목": portfolio(rows, frames, n, market) for n in SLOTS}


def summary_text(new: list[dict], failed: dict) -> str:
    if failed:
        known = f" · 정상 수신 종목에서 확인한 신호 {len(new)}건" if new else ""
        return f"전체 신규 신호 미확인 · 갱신 실패 {len(failed)}종목{known} · 전체 성과 미산출"
    if not new:
        return NO_SAMPLE
    s = stats(new)
    perf = f"완료 {s['closed']}건 평균 {s['mean'] * 100:+.2f}%" if s["closed"] else "완료 0건 · 성과 미산출"
    return (f"신규 신호 {s['signals']}건 · 모의 진입 {s['entries']}건({s['stocks']}종목)"
            + (f" · 진입 대기 {s['pending']}건" if s["pending"] else "") + f" · {perf}")


def frame_rows(rows: list[dict]) -> pd.DataFrame:
    out = []
    for r in rows:
        x = dict.fromkeys(COLUMNS, "")
        for k in ("symbol", "reference_price", "drop_threshold", "signal_close", "drawdown", "cause",
                  "structural_decline", "status"):
            x[k] = r[k]
        x["signal_date"], x["reference_date"], x["stop"] = r["signal_date"].date(), r["reference_date"].date(), "없음"
        if r["status"] == "pending_entry":
            x["entry_date"] = "다음 거래일 시가(미도래)"
        if r["status"] in ("closed", "open"):
            x.update(entry_date=r["entry_date"].date(), next_open=r["next_open"], entry_gap=r["entry_gap"],
                     entry_fill=r["entry_fill"], target_price=r["target_price"], mae_since_entry=r["mae"],
                     costs="연구 기본 비용", last_hold_date="미도래" if r["last_hold_date"] is None else r["last_hold_date"].date())
            if r["status"] == "closed":
                x.update(exit_date=r["exit_date"].date(), exit_reason=r["exit_reason"], net_return=r["net_return"])
            else:
                x.update(exit_reason="보유 중", net_return="미산출")
        out.append(x)
    return pd.DataFrame(out, columns=COLUMNS)


def ledger_csv(path: Path, rows: list[dict], failed: dict) -> str:
    current = frame_rows(rows).to_csv(index=False, float_format="%.6f", lineterminator="\n")
    if not failed or not path.exists():
        return current
    # A failed ticker has only the old price snapshot. Retain its last published trade states.
    with path.open(encoding="utf-8-sig", newline="") as src:
        reader = csv.DictReader(src)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f"{path.name}: unexpected ledger columns; not recorded")
        saved = [r for r in reader if r["symbol"] in failed]
    saved_symbols = {r["symbol"] for r in saved}
    records = saved + [r for r in csv.DictReader(io.StringIO(current)) if r["symbol"] not in saved_symbols]
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(records, key=lambda r: (r["signal_date"], r["symbol"])))
    return buf.getvalue()


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def run(market: str, offline: bool, now=None, out: Path | None = None, fetchers=None) -> dict:
    cfg = CONFIGS[market]
    out = out or cfg["out"]
    frames, mframes, mkt_of, earnings, meta = snapshot(market)
    frames = {s: f for s, f in frames.items() if len(f) >= 80}
    if not frames:
        raise SystemExit("미확인 · 유효한 종목 스냅숏 없음; 아무것도 쓰지 않음")
    failed, fetched_at = {}, None
    connected_until = LAST_SESSION_BEFORE if market == "kr" else None
    if not offline:
        now = now or datetime.now(timezone.utc)
        fetched_at = pd.Timestamp(now).isoformat(timespec="seconds")
        fetch = (fetchers or {}).get("price") or (
            (lambda s: fetch_yahoo(s, market)) if market == "us" else (lambda s: fetch_naver(s)))
        if market == "kr" and not fetchers:
            try:
                evidence_root()
            except ValueError as exc:
                raise SystemExit(str(exc)) from exc
        for key in list(mframes):
            m0 = mframes[key]
            try:
                updated = merge_fresh(m0, fetch(MARKET_SYMBOL[key]), completed_sessions(market, m0.index[-40], now))
                if market == "kr":
                    verify_ledger_closes(MARKET_SYMBOL[key], updated, LAST_SESSION_BEFORE, 270, now)
                mframes[key] = updated
            except Exception as e:
                raise SystemExit(f"시장 기준 {MARKET_SYMBOL[key]} 갱신 실패: {e}; 아무것도 쓰지 않음")
        for s in list(frames):
            try:
                updated = merge_fresh(frames[s], fetch(s), completed_sessions(market, frames[s].index[-40], now))
                if market == "kr":
                    verify_ledger_closes(s, updated, LAST_SESSION_BEFORE, 270, now)
                frames[s] = updated
            except Exception as e:
                failed[s] = f"{type(e).__name__}: {e}"[:160]
        if len(failed) == len(frames):
            raise SystemExit(f"모든 종목 갱신 실패(예: {next(iter(failed.values()))}); 아무것도 쓰지 않음")
    mkts = {s: mframes[mkt_of[s]] for s in frames}
    rows, fes = [], {}
    for s, f in frames.items():
        fe = rs.features(f, mkts[s].Close)
        fes[s] = fe
        ev = list(earnings.get(s, []))
        if market == "us" and not offline and s not in failed and f.index[-1] > LAST_SESSION_BEFORE:
            try:
                ev += [x for x in us_earnings_fresh(s) if x[0] > LAST_SESSION_BEFORE]
            except Exception:
                pass   # missing fresh dates -> new signals may read 기업 고유; recorded in manifest note
        react, cover = rs.reaction_sessions(f.index, ev)
        rows += chain(s, f, fe, market, react, cover, connected_until)
    rows.sort(key=lambda r: (r["signal_date"], r["symbol"]))
    hist = [r for r in rows if r["signal_date"] <= LAST_SESSION_BEFORE]
    new = [r for r in rows if r["signal_date"] > LAST_SESSION_BEFORE]
    all_idx = pd.DatetimeIndex(sorted(set().union(*[set(f.index) for f in frames.values()])))
    first_new = LAST_SESSION_BEFORE + pd.Timedelta(days=1)
    last_bars = {s: str(f.index[-1].date()) for s, f in frames.items()}
    prices = "".join(f"{s}:{last_bars[s]}:{frames[s].Close.iloc[-1]:.6f}\n" for s in sorted(frames))
    manifest = {
        "market": market, "name": cfg["label"], "purpose": "연구용 모의 관찰 장부 · 실제 매수 허용·추천 미연결 · 실행게이트 미연결",
        "decided": "2026-11-29 23:46 KST", "source_report": "docs/maintenance/20261129_individual_stocks_report.md §2·§5",
        "rule": rule(market), "reference": "신호일 제외 직전 20거래일 최고 종가",
        "cause_classes": "시장 동반 급락 / 실적 관련 하락 / 기업 고유 하락(실적 외) / 기업 고유(실적 구분 미연결) / 미확인 + 구조적 하락 표시 (신호일까지 자료만)",
        "comparison": "같은 종목 매일 매수" + ("(상승추세 날)" if market == "us" else "") + "·같은 청산, 현금 0%",
        "selection_bias": "현재 앱 종목 목록(상장폐지 없음) → 결과가 좋게 나오는 편향",
        "data": "미국 Yahoo 일봉·실적일" if market == "us" else "네이버 일봉(정규장 종가), DART 실적 공시일은 2026-11-27까지(이후 신규 신호는 실적 구분 미연결)",
        "stocks": len(frames), "fetched_at_utc": fetched_at, "update_failed": failed,
        "last_completed_bar": max(last_bars.values()), "last_bar_by_stock": last_bars,
        "prices_sha256": hashlib.sha256(prices.encode()).hexdigest(),
        "new_signals": None if failed else len(new), "summary": summary_text(new, failed),
        "no_stop_risk": NO_STOP_RISK,
        "history": stats(hist), "history_max_concurrent": max_concurrent(hist, all_idx),
        "history_portfolio_reference": {"label": "과거 참고(선택 편향 있음, 신규 성과 아님, 합산 금지)",
                                        **portfolio_table(hist, frames, market)},
        "new_period": (stats(new) | {"max_concurrent": max_concurrent(new, all_idx),
                                     "portfolio": portfolio_table(new, frames, market),
                                     "comparison_every_day": control_mean(frames, fes, market, first_new), "cash": 0.0})
        if new and not failed else summary_text(new, failed)}
    history_csv = ledger_csv(out / "history.csv", hist, failed)
    new_csv = ledger_csv(out / "ledger.csv", new, failed)
    out.mkdir(parents=True, exist_ok=True)
    write_atomic(out / "history.csv", history_csv)
    write_atomic(out / "ledger.csv", new_csv)
    write_atomic(out / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1, default=str) + "\n")
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--market", required=True, choices=sorted(CONFIGS))
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    m = run(a.market, a.offline)
    print(json.dumps({k: m[k] for k in ("market", "stocks", "last_completed_bar", "update_failed", "new_signals",
                                        "summary")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
