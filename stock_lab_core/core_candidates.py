"""Long-term core candidate comparison for the money-flow radar.

Pure functions: no Streamlit, no network. The caller passes daily OHLCV
frames already loaded through the existing price loader, the user's saved
target weights, and optional ETF metadata/holdings snapshots.

Rules kept on purpose:
- This is research/comparison only. It never feeds scores, gates, R/R,
  market defense, monthly DCA, L3 or executable amounts.
- Recent returns never decide the order. Candidates are ordered by
  suitability tier, then by the simulated portfolio-volatility change,
  then by correlation with the current target portfolio.
- Missing or too-short history stays None ("미확인"), never 0.
- The weight simulation only moves weight between assets inside the
  existing 100% target; no new cash inflow is assumed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from stock_lab_core.asset_classifier import is_leveraged_or_inverse_product

DEFAULT_CANDIDATES = ("RSP", "VTV", "SCHD", "VXUS", "IBB", "XLV", "CIBR")
BENCHMARK = "SPY"

# Trading-day windows.
RS_WINDOWS = (5, 20, 63)
DAYS_6M, DAYS_1Y, DAYS_3Y = 126, 252, 756
MIN_TREND_BARS = 200
MIN_CORR_WEEKS = 52
CORR_WEEKS = 156

# Fund mandate (what the fund holds by design), not performance.
# kind: broad / factor / intl / sector / theme / commodity
MANDATES = {
    "SPY": ("broad", "미국 대형주 시가총액(S&P 500)"),
    "VOO": ("broad", "미국 대형주 시가총액(S&P 500)"),
    "IVV": ("broad", "미국 대형주 시가총액(S&P 500)"),
    "VTI": ("broad", "미국 전체 주식"),
    "RSP": ("broad", "미국 대형주 동일가중(S&P 500)"),
    "DIA": ("broad", "미국 대형주 30종목(다우)"),
    "QQQ": ("broad", "나스닥100(대형 성장·기술 집중)"),
    "VT": ("intl", "전 세계 주식"),
    "VXUS": ("intl", "미국 외 전 세계 주식"),
    "ACWX": ("intl", "미국 외 전 세계 주식"),
    "VEA": ("intl", "선진국(미국 외) 주식"),
    "IEFA": ("intl", "선진국(미국 외) 주식"),
    "EFA": ("intl", "선진국(미국 외) 주식"),
    "VWO": ("intl", "신흥국 주식"),
    "IEMG": ("intl", "신흥국 주식"),
    "VTV": ("factor", "미국 대형 가치주"),
    "VUG": ("factor", "미국 대형 성장주"),
    "SCHD": ("factor", "미국 배당 성장·질(배당 팩터)"),
    "USMV": ("factor", "미국 최소변동성"),
    "QUAL": ("factor", "미국 퀄리티"),
    "IWM": ("factor", "미국 소형주"),
    "XLV": ("sector", "미국 헬스케어 업종"),
    "IBB": ("sector", "미국 바이오텍 업종"),
    "XLK": ("sector", "미국 기술 업종"),
    "XLF": ("sector", "미국 금융 업종"),
    "XLE": ("sector", "미국 에너지 업종"),
    "XLI": ("sector", "미국 산업재 업종"),
    "XLP": ("sector", "미국 필수소비재 업종"),
    "XLU": ("sector", "미국 유틸리티 업종"),
    "XLY": ("sector", "미국 경기소비재 업종"),
    "XLC": ("sector", "미국 커뮤니케이션 업종"),
    "XLB": ("sector", "미국 소재 업종"),
    "VNQ": ("sector", "미국 리츠"),
    "SMH": ("sector", "반도체 업종"),
    "SOXX": ("sector", "반도체 업종"),
    "IGV": ("sector", "소프트웨어 업종"),
    "CIBR": ("theme", "사이버보안 테마"),
    "BUG": ("theme", "사이버보안 테마"),
    "IAU": ("commodity", "금 현물"),
    "GLD": ("commodity", "금 현물"),
}

# Exposure tags for sector/industry overlap with existing holdings.
EXPOSURE_TAGS = {
    "SPY": {"미국 대형 광역"}, "VOO": {"미국 대형 광역"}, "IVV": {"미국 대형 광역"},
    "VTI": {"미국 대형 광역"}, "RSP": {"미국 대형 광역"}, "DIA": {"미국 대형 광역"},
    "QQQ": {"미국 대형 광역", "기술·성장"}, "VUG": {"미국 대형 광역", "기술·성장"},
    "VTV": {"미국 대형 광역", "가치"}, "SCHD": {"미국 대형 광역", "가치"},
    "XLV": {"헬스케어"}, "IBB": {"헬스케어"},
    "CIBR": {"기술·성장", "사이버보안"}, "BUG": {"기술·성장", "사이버보안"},
    "XLK": {"기술·성장"}, "IGV": {"기술·성장"}, "SMH": {"기술·성장", "반도체"},
    "SOXX": {"기술·성장", "반도체"}, "SOXL": {"기술·성장", "반도체"},
    "OKTA": {"기술·성장", "사이버보안"}, "AMZN": {"기술·성장", "경기소비재"},
    "IAU": {"금"}, "GLD": {"금"}, "BITX": {"비트코인"},
    "VXUS": {"미국 외 주식"}, "VEA": {"미국 외 주식"}, "VWO": {"미국 외 주식"},
    "418660.KS": {"미국 대형 광역", "기술·성장"},
}

SCOPE_LABELS = {"all_reported": "전체 공시", "partial": "일부", "top10": "상위 10", "top5": "상위 5"}

TIER_ORDER = {"장기 코어 후보": 0, "코어 후보 · 추가 확인": 1, "위성 후보": 2, "판정 보류": 3, "코어 제외": 4}


def _f(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _text(value, default=""):
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return default
    text = str(value).strip()
    return text if text and text.lower() != "nan" else default


def _series(frame, column):
    if frame is None or getattr(frame, "empty", True) or column not in frame.columns:
        return pd.Series(dtype=float)
    s = pd.to_numeric(frame[column], errors="coerce")
    s = s[s > 0].dropna()
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s.index = idx.normalize()
    return s[~s.index.duplicated(keep="last")].sort_index()


def total_return_close(frame):
    """Adj Close (distributions reinvested) when present, else Close."""
    adj = _series(frame, "Adj Close")
    close = _series(frame, "Close")
    if len(adj) and len(adj) >= len(close) * 0.98:
        return adj, "분배 재투자"
    return close, "가격 기준"


def _ret(close, days):
    if close is None or len(close) <= days:
        return None
    base = float(close.iloc[-days - 1])
    return float(close.iloc[-1]) / base - 1 if base > 0 else None


def _mdd(close):
    if close is None or len(close) < 2:
        return None
    return float((close / close.cummax() - 1).min())


def _vol(close):
    if close is None or len(close) < 21:
        return None
    r = close.pct_change().dropna()
    return float(r.std() * math.sqrt(252)) if len(r) > 1 else None


def trend_label(close):
    """중기 추세: 200일선·50일선 위치와 200일선 20일 기울기."""
    if close is None or len(close) < MIN_TREND_BARS + 20:
        return "미확인(이력 부족)"
    ma50 = close.rolling(50).mean()
    ma200 = close.rolling(200).mean()
    cur, m50, m200 = float(close.iloc[-1]), float(ma50.iloc[-1]), float(ma200.iloc[-1])
    slope_up = float(ma200.iloc[-1]) > float(ma200.iloc[-21])
    if cur > m200 and m50 > m200 and slope_up:
        return "상승"
    if cur < m200 and m50 < m200 and not slope_up:
        return "하락"
    return "혼조"


def relative_strength(close, bench_close, days):
    """Return gap vs benchmark over the same common dates (same rule as radar RS)."""
    if close is None or bench_close is None or close.empty or bench_close.empty:
        return None
    common = close.index.intersection(bench_close.index)
    if len(common) <= days:
        return None
    a, b = close.loc[common], bench_close.loc[common]
    ra, rb = _ret(a, days), _ret(b, days)
    return ra - rb if ra is not None and rb is not None else None


def liquidity_usd(frame):
    close, vol = _series(frame, "Close"), _series(frame, "Volume")
    common = close.index.intersection(vol.index)
    if len(common) < 20:
        return None
    dollar = (close.loc[common] * vol.loc[common]).tail(63)
    return float(dollar.median()) if len(dollar) else None


def candidate_metrics(ticker, frame, bench_frame):
    tr, basis = total_return_close(frame)
    price = _series(frame, "Close")
    bench = _series(bench_frame, "Close")
    n = len(tr)
    tail_1y = tr.tail(DAYS_1Y + 1) if n > DAYS_1Y else None
    tail_3y = tr.tail(DAYS_3Y + 1) if n > DAYS_3Y else None
    r3 = _ret(tr, DAYS_3Y)
    return {
        "티커": ticker,
        "기준일": tr.index[-1].strftime("%Y-%m-%d") if n else "",
        "이력일수": n,
        "수익률기준": basis if n else "",
        "RS5": relative_strength(price, bench, 5),
        "RS20": relative_strength(price, bench, 20),
        "RS63": relative_strength(price, bench, 63),
        "중기추세": trend_label(price) if len(price) else "미확인(이력 부족)",
        "수익률6M": _ret(tr, DAYS_6M),
        "수익률1Y": _ret(tr, DAYS_1Y),
        "수익률3Y": r3,
        "연환산3Y": ((1 + r3) ** (1 / 3) - 1) if r3 is not None and r3 > -1 else None,
        "변동성1Y": _vol(tail_1y),
        "변동성3Y": _vol(tail_3y),
        "MDD1Y": _mdd(tail_1y),
        "MDD3Y": _mdd(tail_3y),
        "거래대금중앙값": liquidity_usd(frame),
    }


def weekly_returns(frames):
    """W-FRI total-return series per ticker (avoids KR/US close-time mismatch)."""
    cols = {}
    for ticker, frame in frames.items():
        tr, _ = total_return_close(frame)
        if len(tr) >= 30:
            cols[ticker] = tr.resample("W-FRI").last()
    if not cols:
        return pd.DataFrame()
    return pd.DataFrame(cols).pct_change(fill_method=None).iloc[1:]


def _joint(weekly, cols, weeks=CORR_WEEKS):
    data = weekly[[c for c in cols if c in weekly.columns]].tail(weeks).dropna(how="any")
    return data


def portfolio_weights(target_weights, available):
    """Target weights (percent) limited to assets with history; reports coverage."""
    weights = {t: float(w) for t, w in target_weights.items() if _f(w) and float(w) > 0}
    total = sum(weights.values())
    usable = {t: w for t, w in weights.items() if t in available}
    missing = {t: w for t, w in weights.items() if t not in available}
    return usable, missing, total


def _port_stats(data, weights):
    w = pd.Series(weights, dtype=float)
    w = w / w.sum()
    rets = data[w.index].mul(w, axis=1).sum(axis=1)
    vol = float(rets.std() * math.sqrt(52))
    curve = (1 + rets).cumprod()
    mdd = float((curve / curve.cummax() - 1).min())
    cov = data[w.index].cov() * 52
    pv = float(w.T @ cov @ w)
    contrib = (w * cov.dot(w) / pv) if pv > 0 else pd.Series(np.nan, index=w.index)
    return {"vol": vol, "mdd": mdd, "contrib": contrib, "returns": rets}


def correlation_rows(weekly, candidate, holdings_weights):
    """Weekly correlation of a candidate with each holding and the target portfolio."""
    out = {"포트폴리오상관": None, "상관주수": 0, "보유별상관": {}}
    if candidate not in weekly.columns:
        return out
    held = [t for t in holdings_weights if t in weekly.columns and t != candidate]
    for t in held:
        pair = _joint(weekly, [candidate, t])
        if len(pair) >= MIN_CORR_WEEKS:
            out["보유별상관"][t] = float(pair[candidate].corr(pair[t]))
    data = _joint(weekly, [candidate] + held)
    if len(data) >= MIN_CORR_WEEKS and held:
        w = pd.Series({t: holdings_weights[t] for t in held}, dtype=float)
        port = data[held].mul(w / w.sum(), axis=1).sum(axis=1)
        out["포트폴리오상관"] = float(data[candidate].corr(port))
        out["상관주수"] = int(len(data))
    return out


def simulate_addition(weekly, holdings_weights, candidate, add_pct, *, exclude_funding=()):
    """Move ``add_pct`` of target weight from one existing asset to the candidate.

    Returns (base, rows). Each row is one funding source. No new cash is assumed:
    the total target weight is unchanged.
    """
    held = [t for t in holdings_weights if t in weekly.columns]
    if candidate not in weekly.columns or len(held) < 2:
        return None, []
    data = _joint(weekly, list(dict.fromkeys(held + [candidate])))
    if len(data) < MIN_CORR_WEEKS:
        return None, []
    base_w = {t: holdings_weights[t] for t in held}
    base = _port_stats(data, base_w)
    base_top = base["contrib"].sort_values(ascending=False)
    base_info = {"vol": base["vol"], "mdd": base["mdd"], "weeks": int(len(data)),
                 "top": base_top.index[0], "top_share": float(base_top.iloc[0])}
    rows = []
    for source in held:
        if source == candidate or source in exclude_funding:
            continue
        if base_w[source] + 1e-9 < add_pct:
            continue
        w = dict(base_w)
        w[source] -= add_pct
        w[candidate] = w.get(candidate, 0.0) + add_pct
        w = {t: v for t, v in w.items() if v > 1e-9}
        stats = _port_stats(data, w)
        contrib = stats["contrib"].sort_values(ascending=False)
        rows.append({
            "줄일 자산": source,
            "줄인 뒤 목표비중": base_w[source] - add_pct,
            "포트폴리오 변동성": stats["vol"],
            "변동성 변화": stats["vol"] - base["vol"],
            "MDD": stats["mdd"],
            "MDD 변화": stats["mdd"] - base["mdd"],
            "후보 위험기여": float(stats["contrib"].get(candidate, np.nan)),
            "최대 위험기여 자산": contrib.index[0],
            "최대 위험기여": float(contrib.iloc[0]),
        })
    rows.sort(key=lambda r: r["변동성 변화"])
    # Pro-rata: every existing asset gives up weight in proportion (candidate-only effect).
    scale = (sum(base_w.values()) - add_pct) / sum(base_w.values())
    w = {t: v * scale for t, v in base_w.items()}
    w[candidate] = w.get(candidate, 0.0) + add_pct
    stats = _port_stats(data, w)
    base_info["pro_rata"] = {"vol": stats["vol"], "vol_change": stats["vol"] - base["vol"],
                             "mdd_change": stats["mdd"] - base["mdd"],
                             "candidate_contrib": float(stats["contrib"].get(candidate, np.nan))}
    return base_info, rows


def overlap_summary(candidate, holdings_weights, candidate_holdings=None, held_etf_holdings=None):
    """Industry tags shared with holdings and company overlap where holdings data exists."""
    tags = EXPOSURE_TAGS.get(candidate, set())
    shared = []
    for t, w in holdings_weights.items():
        common = tags & EXPOSURE_TAGS.get(t, set())
        if common and t != candidate:
            shared.append(f"{t}({'·'.join(sorted(common))}, 목표 {w:g}%)")
    company = "미확인(구성종목 자료 없음)"
    snap = candidate_holdings or {}
    rows = [r for r in snap.get("rows", []) if r.get("ticker") and _f(r.get("weight_pct")) is not None]
    if rows:
        cand_w = {r["ticker"].upper(): float(r["weight_pct"]) for r in rows}
        parts = []
        direct = [t for t in holdings_weights if t.upper() in cand_w]
        for t in direct:
            parts.append(f"{t} 직접보유 · 후보 내 {cand_w[t.upper()]:.1f}%")
        for etf, hsnap in (held_etf_holdings or {}).items():
            hrows = [r for r in (hsnap or {}).get("rows", []) if r.get("ticker") and _f(r.get("weight_pct")) is not None]
            if not hrows or etf == candidate:
                continue
            hw = {r["ticker"].upper(): float(r["weight_pct"]) for r in hrows}
            common = set(cand_w) & set(hw)
            if common:
                ov = sum(min(cand_w[c], hw[c]) for c in common)
                parts.append(f"{etf} 공통 {len(common)}종목 · 겹침 {ov:.1f}%({SCOPE_LABELS.get(hsnap.get('scope'), '범위 미확인')})")
        scope = SCOPE_LABELS.get(snap.get("scope"), "범위 미확인")
        company = ("; ".join(parts) if parts else "확인 범위 내 공통 종목 없음") + f" [후보 구성 {scope}]"
    return {"업종중복": ", ".join(shared) if shared else "없음(분류 기준)", "기업중복": company}


@dataclass(frozen=True)
class SuitabilityRules:
    max_core_expense_pct: float = 0.30
    min_core_liquidity_usd: float = 20_000_000.0
    max_core_mdd_gap: float = 0.10  # vs SPY 3Y MDD


def classify_suitability(ticker, name, metrics, bench_metrics, expense_pct, *, held=False, rules=SuitabilityRules()):
    """장기 코어/위성 적합성. 최근 수익률은 사용하지 않는다."""
    kind, mandate = MANDATES.get(ticker.upper(), ("unknown", "분류 미확인"))
    reasons = []
    if is_leveraged_or_inverse_product(name or "", ticker, ""):
        return "코어 제외", ["레버리지·인버스 상품"], mandate
    if metrics.get("이력일수", 0) <= DAYS_3Y or metrics.get("MDD3Y") is None:
        return "판정 보류", ["3년 이력 부족 → 장기 비교 미확인"], mandate
    if kind in {"sector", "theme", "commodity"}:
        reasons.append(f"{mandate}: 특정 업종·테마·자산 집중")
        return "위성 후보", reasons, mandate
    if kind == "unknown":
        return "위성 후보", ["운용 대상 분류 미확인 → 코어 판단 보류"], mandate
    issues = []
    bench_mdd = (bench_metrics or {}).get("MDD3Y")
    if bench_mdd is not None and metrics["MDD3Y"] < bench_mdd - rules.max_core_mdd_gap:
        issues.append(f"3년 MDD {metrics['MDD3Y']:.0%}가 SPY {bench_mdd:.0%}보다 {rules.max_core_mdd_gap:.0%}p 이상 깊음")
    liq = metrics.get("거래대금중앙값")
    if liq is None:
        issues.append("거래대금 미확인")
    elif liq < rules.min_core_liquidity_usd:
        issues.append("거래대금 작음")
    if expense_pct is None:
        reasons.append(f"{mandate}: 분산형")
        return "코어 후보 · 추가 확인", reasons + issues + ["운용보수 미확인"], mandate
    if expense_pct > rules.max_core_expense_pct:
        issues.append(f"운용보수 {expense_pct:.2f}% > {rules.max_core_expense_pct:.2f}%")
    reasons.append(f"{mandate}: 분산형")
    if issues:
        return "코어 후보 · 추가 확인", reasons + issues, mandate
    return "장기 코어 후보", reasons, mandate


def reliability_label(metrics, expense_pct, holdings_snap):
    parts = []
    n = metrics.get("이력일수", 0)
    parts.append("3년+" if n > DAYS_3Y else "1년+" if n > DAYS_1Y else "1년 미만")
    parts.append("분배 재투자" if metrics.get("수익률기준") == "분배 재투자" else "가격 기준")
    parts.append("보수 확인" if expense_pct is not None else "보수 미확인")
    status = (holdings_snap or {}).get("status")
    parts.append({"ok": "구성 전체", "partial": "구성 일부", "stale": "구성 오래됨"}.get(status, "구성 미확인"))
    return " · ".join(parts)


def build_core_candidate_table(frames, *, target_weights, names=None, candidates=DEFAULT_CANDIDATES,
                               expense=None, holdings=None, add_pct=5.0, held_tickers=()):
    """Assemble the comparison rows. ``frames`` holds OHLCV per ticker incl. SPY."""
    names = names or {}
    expense = expense or {}
    holdings = holdings or {}
    bench_frame = frames.get(BENCHMARK)
    bench_metrics = candidate_metrics(BENCHMARK, bench_frame, bench_frame) if bench_frame is not None else {}
    weekly = weekly_returns(frames)
    usable, missing, total = portfolio_weights(target_weights, set(weekly.columns))
    held_etf_snaps = {t: holdings.get(t) for t in usable if holdings.get(t)}
    rows, sims = [], {}
    for ticker in dict.fromkeys(candidates):
        frame = frames.get(ticker)
        if frame is None or getattr(frame, "empty", True):
            rows.append({"티커": ticker, "이름": names.get(ticker, ticker), "적합성": "판정 보류",
                         "적합성근거": "가격 이력 수신 실패", "기준일": "", "이력일수": 0})
            continue
        m = candidate_metrics(ticker, frame, bench_frame)
        exp = _f(expense.get(ticker))
        in_target = ticker in usable
        held = ticker in held_tickers or in_target
        hold_label = "보유" if ticker in held_tickers else ("목표비중만(현재 미보유)" if in_target else "미보유")
        tier, reasons, mandate = classify_suitability(ticker, names.get(ticker, ""), m, bench_metrics, exp, held=held)
        corr = correlation_rows(weekly, ticker, usable)
        base, sim = simulate_addition(weekly, usable, ticker, add_pct) if not held else (None, [])
        sims[ticker] = {"base": base, "rows": sim}
        ov = overlap_summary(ticker, usable, holdings.get(ticker), held_etf_snaps)
        best = sim[0] if sim else None
        pro = (base or {}).get("pro_rata") or {}
        rows.append({
            **m, "이름": names.get(ticker, ticker), "운용대상": mandate, "보유여부": hold_label,
            "적합성": tier, "적합성근거": "; ".join(reasons),
            "운용보수": exp, "포트폴리오상관": corr["포트폴리오상관"], "상관주수": corr["상관주수"],
            "보유별상관": corr["보유별상관"],
            "업종중복": ov["업종중복"], "기업중복": ov["기업중복"],
            "비례축소 변동성 변화": pro.get("vol_change"),
            "비례축소 MDD 변화": pro.get("mdd_change"),
            "비례축소 후보 위험기여": pro.get("candidate_contrib"),
            "최소변동성 재원": best["줄일 자산"] if best else None,
            "최소변동성 재원 변화": best["변동성 변화"] if best else None,
            "자료신뢰도": reliability_label(m, exp, holdings.get(ticker)),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["_tier"] = df["적합성"].map(TIER_ORDER).fillna(9)
        df["_vol"] = pd.to_numeric(df.get("비례축소 변동성 변화"), errors="coerce").fillna(9.0)
        df["_corr"] = pd.to_numeric(df.get("포트폴리오상관"), errors="coerce").fillna(9.0)
        df = df.sort_values(["_tier", "_vol", "_corr"]).drop(columns=["_tier", "_vol", "_corr"]).reset_index(drop=True)
    meta = {"benchmark": bench_metrics, "usable_weights": usable, "missing_weights": missing,
            "target_total": total, "add_pct": add_pct, "weeks": CORR_WEEKS}
    return df, sims, meta


def three_questions(row, today_row=None):
    """Separate long-term fit, current relative strength and today's buy condition."""
    if row is None:
        fit = "돈흐름 레이더 장기 코어 비교 미계산"
        strength = "미계산"
    else:
        fit = f"{_text(row.get('적합성'), '미확인')} · {_text(row.get('적합성근거'), '')}"
        rs = [row.get(k) for k in ("RS5", "RS20", "RS63")]
        rs_txt = " / ".join("미확인" if _f(v) is None else f"{_f(v) * 100:+.1f}%p" for v in rs)
        strength = f"SPY 대비 5·20·63일 {rs_txt} · 중기추세 {_text(row.get('중기추세'), '미확인')}"
    if today_row is None:
        buy = "오늘점검 결과 없음(오늘점검 계산 또는 정밀관측소에서 확인)"
    else:
        state = _text(today_row.get("게이트상태"), "미확인")
        why = _text(today_row.get("게이트근거"))
        grade = _text(today_row.get("후보등급"))
        buy = f"{state}" + (f" · {why}" if why else "") + (f" · 후보품질 {grade}" if grade else "")
    return {"1. 장기 코어 적합성": fit, "2. 현재 상대강도": strength, "3. 오늘 신규매수 조건": buy}
