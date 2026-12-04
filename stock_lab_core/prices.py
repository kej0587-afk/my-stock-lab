"""Price loading and latest-price cache helpers for Stock Lab."""

import json
import logging
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import html
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta

import pandas as pd
import streamlit as st
import yfinance as yf

from stock_lab_core.security_identity import verified_listing
from stock_lab_core.yahoo_transport import YAHOO_HISTORY_LOCK, yahoo_session_kwargs
from stock_lab_core.result_cache import cache_result
from stock_lab_core import result_cache as _result_cache
from stock_lab_core.performance import measure, submit_with_context, timed_call
from stock_lab_core import performance as _performance
from stock_lab_core.quote_prefetch import fresh_quote_scope, prefetched_quote, invalidate_prefetched_quotes
from stock_lab_core.quote_html import read_quote_html
from stock_lab_core.yahoo_chart_connections import open_yahoo_chart, reuse_yahoo_chart_connections
from stock_lab_core.price_batch_selection import DownloadFrameSelector
from stock_lab_core.quote_observation import QuoteObservation, observed_price, quote_provenance

# ── yfinance SQLite tz-cache 동시성 보호 ─────────────────────────────────────
# Streamlit Cloud 멀티스레드 환경에서 여러 스레드가 동시에 yfinance를 호출하면
# SQLite tz 캐시에 동시 쓰기 → "database is locked" 오류 발생.
# 모듈 레벨 Lock으로 yfinance 호출을 직렬화해 방지.
_YF_LOCK = YAHOO_HISTORY_LOCK
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
logging.getLogger("peewee").setLevel(logging.CRITICAL)

_YAHOO_BLOCK_UNTIL = 0.0
_YAHOO_BLOCK_LOCK = threading.Lock()
_YAHOO_BLOCK_SECONDS = 180
_FORCE_LIVE_REFRESH_KEY = "_force_live_price_refresh_until"
_PREFETCHED_HISTORY = ContextVar("stock_lab_prefetched_history", default=None)
_HISTORY_REQUEST_MEMO = ContextVar("stock_lab_history_request_memo", default=None)
_REALTIME_QUOTE_MEMO = ContextVar("stock_lab_realtime_quote_memo", default=None)
_SCOPED_QUOTE_USED = ContextVar("stock_lab_scoped_quote_used", default=None)
_OVERNIGHT_QUOTE_TICKERS = ContextVar("stock_lab_overnight_quote_tickers", default=None)
_REALTIME_QUOTE_GENERATION = object()
_NAVER_QUOTE_FALLBACK_SLOTS = threading.BoundedSemaphore(4)


@contextmanager
def overnight_quote_scope(tickers):
    """Limit expensive HTML only for this queue run; precision stays unrestricted."""
    token = _OVERNIGHT_QUOTE_TICKERS.set(tuple(sorted({normalize_price_lookup_key(t) for t in tickers})))
    try:
        yield
    finally:
        _OVERNIGHT_QUOTE_TICKERS.reset(token)


def overnight_quote_allowed(ticker):
    allowed = _OVERNIGHT_QUOTE_TICKERS.get()
    return allowed is None or normalize_price_lookup_key(ticker) in allowed


def _overnight_policy_cache_key(fn):
    from functools import wraps

    @wraps(fn)
    def wrapped(*args, **kwargs):
        policy = _OVERNIGHT_QUOTE_TICKERS.get()
        if policy is not None:
            # A queue fallback must never fill an unrestricted precision cache.
            kwargs["overnight_policy"] = policy
        return fn(*args, **kwargs)

    if hasattr(fn, "clear"):
        wrapped.clear = fn.clear
    return wrapped


def _limit_overnight_quote(fn):
    from functools import wraps

    @wraps(fn)
    def wrapped(ticker):
        if not overnight_quote_allowed(ticker):
            _quote_transport_event("yahoo_overnight", "scope_skipped")
            return 0.0
        return fn(ticker)

    return wrapped


def _quote_transport_event(provider, outcome, error=None):
    counter = getattr(_performance, "count_event", None)
    if error is not None:
        cause = getattr(error, "reason", error)
        outcome = "timeout" if isinstance(cause, TimeoutError) else "error"
        if counter is not None and isinstance(error, urllib.error.HTTPError) and error.code == 429:
            counter(f"{provider}.http_429")
    if counter is not None:
        counter(f"{provider}.{outcome}")


@contextmanager
def realtime_quote_scope():
    """Share successful exact-source quotes only within one holdings valuation."""
    if not hasattr(_result_cache, "UncachedValue"):
        _quote_transport_event("us_quote_scope", "unavailable")
        yield
        return
    token = _REALTIME_QUOTE_MEMO.set({})
    try:
        yield
    finally:
        _REALTIME_QUOTE_MEMO.reset(token)


def _reuse_realtime_quote(fn):
    from functools import wraps

    @wraps(fn)
    def wrapped(ticker):
        memo = _REALTIME_QUOTE_MEMO.get()
        if memo is None:
            return fn(ticker)
        key = (normalize_price_lookup_key(ticker), overnight_quote_allowed(ticker))
        now = time.monotonic()
        entry = memo.get(key)
        if entry is not None:
            generation, started, price = entry
            if generation is _REALTIME_QUOTE_GENERATION and 0 <= now - started < _LATEST_PRICE_CACHE_TTL_SECONDS:
                _quote_transport_event("us_quote_scope", "hit")
                if _SCOPED_QUOTE_USED.get() is not None:
                    _SCOPED_QUOTE_USED.set(True)
                return price
            memo.pop(key, None)
            _quote_transport_event("us_quote_scope", "expired")
        _quote_transport_event("us_quote_scope", "miss")
        generation = _REALTIME_QUOTE_GENERATION
        price = fn(ticker)
        if (isinstance(price, (int, float)) and math.isfinite(price) and price > 0
                and generation is _REALTIME_QUOTE_GENERATION
                and 0 <= time.monotonic() - now < _LATEST_PRICE_CACHE_TTL_SECONDS):
            memo[key] = (generation, now, price)
            _quote_transport_event("us_quote_scope", "success")
        return price

    return wrapped


@contextmanager
def price_frame_scope(frames, period):
    """Reuse successful exact-request histories only for this calculation run.

    Prefetched frames keep precedence. Missing requests use the existing cache
    and retain a private success snapshot in this scope, including in workers
    started with submit_with_context. Live quotes and failed histories are not
    memoized. Nested scopes restore their parent's snapshots on exit.
    """
    prepared = dict(_PREFETCHED_HISTORY.get() or {})
    prepared.update({
        (str(ticker).strip().upper(), period): frame
        for ticker, frame in (frames or {}).items()
        if isinstance(frame, pd.DataFrame) and not frame.empty
    })
    token = _PREFETCHED_HISTORY.set(prepared)
    memo_token = _HISTORY_REQUEST_MEMO.set(dict(_HISTORY_REQUEST_MEMO.get() or {}))
    try:
        yield
    finally:
        _HISTORY_REQUEST_MEMO.reset(memo_token)
        _PREFETCHED_HISTORY.reset(token)


def _reuse_prefetched_history(fn):
    from functools import wraps

    generation = object()

    @wraps(fn)
    def wrapped(ticker, period="1y"):
        frames = _PREFETCHED_HISTORY.get()
        key = (str(ticker).strip().upper(), period)
        if frames is not None and key in frames:
            _performance.count_event("history_scope.prefetched_hit")
            return frames[key].copy(deep=True)
        memo = _HISTORY_REQUEST_MEMO.get()
        if memo is None:
            return fn(ticker, period)
        # Keep the original arguments: only prefetched keys are normalized.
        request = (ticker, period)
        entry = memo.get(request)
        if entry is not None and entry[0] is generation:
            _performance.count_event("history_scope.memo_hit")
            return entry[1].copy(deep=True)
        started_generation = generation
        frame = fn(ticker, period)
        if isinstance(frame, pd.DataFrame) and not frame.empty and started_generation is generation:
            # Do not hold a lock across provider I/O; the existing cache handles
            # simultaneous misses. Never retain a caller-owned mutable frame.
            memo[request] = (started_generation, frame.copy(deep=True))
        return frame

    def clear(*args, **kwargs):
        nonlocal generation
        generation = object()
        return fn.clear(*args, **kwargs)

    wrapped.__wrapped__ = getattr(fn, "__wrapped__", fn)
    if hasattr(fn, "clear"):
        wrapped.clear = clear
    return wrapped


def enable_force_live_price_refresh(seconds: int = 45) -> None:
    """Temporarily use slower live-price fallbacks after a manual refresh."""
    try:
        st.session_state[_FORCE_LIVE_REFRESH_KEY] = (
            pd.Timestamp.now().timestamp() + max(int(seconds), 1)
        )
    except Exception:
        pass


def _force_live_price_refresh_active() -> bool:
    try:
        return pd.Timestamp.now().timestamp() < float(st.session_state.get(_FORCE_LIVE_REFRESH_KEY, 0.0))
    except Exception:
        return False


def _is_yahoo_temporarily_blocked() -> bool:
    return (not _force_live_price_refresh_active()) and pd.Timestamp.now().timestamp() < _YAHOO_BLOCK_UNTIL

_NAVER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
    "Accept": "application/json, text/plain, */*",
}


def _is_kr_ticker(ticker: str) -> bool:
    t = str(ticker or "").strip().upper()
    if t.endswith(".KS") or t.endswith(".KQ"):
        return True
    # 0117V0, 0022T0 같이 .KS 접미사 없는 6자리 영숫자 KR ETF 코드
    code = re.sub(r"\.(KS|KQ)$", "", t, flags=re.IGNORECASE)
    return len(code) == 6 and code[0].isdigit() and code.isalnum()


def _kr_code(ticker: str) -> str:
    """000660.KS → 000660"""
    return re.sub(r"\.(KS|KQ)$", "", str(ticker).strip().upper(), flags=re.IGNORECASE)


LEVERAGED_TARGET_ETF_PROXIES = {
    # RAM은 상장 초기라 일부 quote API가 법인명/가격을 안정적으로 못 맞춘다.
    # 공식 실시간가가 안정되기 전에는 DRAM 당일 수익률의 2배를 이용해 평가용 가격을 보정한다.
    "RAM": {"underlying": "DRAM", "leverage": 2.0},
}
LIVE_PRIORITY_US_TICKERS = set(LEVERAGED_TARGET_ETF_PROXIES) | {"BITX", "BITU", "SOXL"}

OHLC_LIVE_ALIGNMENT_TICKERS = {"HON"}
OHLC_ALIGNMENT_FACTORS = (0.5, 0.25, 0.2, 0.1, 2.0, 4.0, 5.0, 10.0)


def _latest_close_from_price_df(df: pd.DataFrame) -> float:
    if df is None or df.empty or "Close" not in df.columns:
        return 0.0
    close = pd.to_numeric(df["Close"], errors="coerce").dropna()
    if close.empty:
        return 0.0
    try:
        return float(close.iloc[-1])
    except Exception:
        return 0.0


def _maybe_align_ohlcv_to_live_price(ticker: str, df: pd.DataFrame) -> pd.DataFrame:
    key = normalize_price_lookup_key(ticker)
    if key not in OHLC_LIVE_ALIGNMENT_TICKERS:
        return df
    if df is None or df.empty or "Close" not in df.columns:
        return df

    hist_close = _latest_close_from_price_df(df)
    if hist_close <= 0:
        return df

    try:
        live_price = float(_fetch_price_uncached(ticker) or 0.0)
    except Exception:
        live_price = 0.0
    if live_price <= 0:
        return df

    ratio = live_price / hist_close
    if 0.85 <= ratio <= 1.15:
        return df

    factor = min(OHLC_ALIGNMENT_FACTORS, key=lambda candidate: abs(ratio - candidate))
    if abs((ratio / factor) - 1.0) > 0.08:
        return df

    adjusted = df.copy()
    for col in ("Open", "High", "Low", "Close", "Adj Close"):
        if col in adjusted.columns:
            adjusted[col] = pd.to_numeric(adjusted[col], errors="coerce") * factor
    return adjusted


def _fetch_proxy_underlying_live_price(underlying: str) -> float:
    price = _fetch_yahoo_overnight_page_price(underlying)
    if price > 0:
        return price
    price = _fetch_configured_us_quote_price(underlying)
    if price > 0:
        return price
    price = _fetch_pyth_us_live_price(underlying)
    if price > 0:
        return price
    return 0.0


def _estimate_leveraged_target_etf_proxy_price(
    ticker: str,
    underlying_live_price: float | None = None,
) -> float:
    cfg = LEVERAGED_TARGET_ETF_PROXIES.get(normalize_price_lookup_key(ticker))
    if not cfg:
        return 0.0

    underlying = str(cfg.get("underlying", "") or "").strip()
    leverage = float(cfg.get("leverage", 1.0) or 1.0)
    if not underlying or leverage <= 0:
        return 0.0

    try:
        target_close = _latest_close_from_price_df(load_price_df(ticker, "5d"))
        underlying_close = _latest_close_from_price_df(load_price_df(underlying, "5d"))
        if target_close <= 0 or underlying_close <= 0:
            return 0.0

        live = float(underlying_live_price or 0.0)
        if live <= 0:
            live = _fetch_proxy_underlying_live_price(underlying)
        if live <= 0:
            return 0.0

        underlying_ret = (live / underlying_close) - 1.0
        if abs(underlying_ret) > 0.35:
            return 0.0

        # 레버리지 ETF는 일일 목표 수익률 상품이므로 기준가 이하로 내려갈 수 없게 하한만 둔다.
        estimate = target_close * max(0.05, 1.0 + leverage * underlying_ret)
        return float(estimate) if estimate > 0 else 0.0
    except Exception:
        return 0.0


def _period_start_timestamp(period: str) -> pd.Timestamp:
    text = str(period or "1y").strip().lower()
    today = pd.Timestamp.today().normalize()
    if text == "ytd":
        return pd.Timestamp(year=today.year, month=1, day=1)
    if text == "max":
        return today - pd.DateOffset(years=10)
    try:
        if text.endswith("mo"):
            return today - pd.DateOffset(months=max(int(text[:-2]), 1))
        if text.endswith("y"):
            return today - pd.DateOffset(years=max(int(text[:-1]), 1))
        if text.endswith("d"):
            return today - pd.DateOffset(days=max(int(text[:-1]), 1) + 7)
    except Exception:
        pass
    return today - pd.DateOffset(years=1)


def _select_download_ohlcv(df, ticker: str) -> pd.DataFrame:
    """Select the requested instrument before discarding Yahoo column levels."""
    return DownloadFrameSelector(df).select(ticker)


def _clean_ohlcv_frame(df: pd.DataFrame, *, keep_adj_close: bool = False) -> pd.DataFrame:
    """Normalize OHLCV without carrying prior candles into missing closes."""
    if df is None or df.empty or "Close" not in df.columns:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        return pd.DataFrame()
    if out.columns.has_duplicates:
        for col in out.columns[out.columns.duplicated()].unique():
            duplicates = out.loc[:, col]
            if not all(duplicates.iloc[:, 0].equals(duplicates.iloc[:, i]) for i in range(1, duplicates.shape[1])):
                logging.warning("OHLCV rejected: conflicting duplicate column %s", col)
                return pd.DataFrame()
        out = out.loc[:, ~out.columns.duplicated()].copy()
    for col in ("Open", "High", "Low", "Close", "Adj Close", "Volume"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out.index = pd.to_datetime(out.index, errors="coerce")
    out = out[~out.index.isna()]
    out = out[~out.index.duplicated(keep="last")].sort_index()

    # Close가 없는 행을 먼저 제거해야 전일 OHLC가 당일 봉처럼 복사되지 않습니다.
    out = out.dropna(subset=["Close"])
    out = out[out["Close"] > 0]
    if out.empty:
        return pd.DataFrame()

    for col in ("Open", "High", "Low"):
        if col not in out.columns:
            out[col] = out["Close"]
        out.loc[~(out[col] > 0), col] = pd.NA
        out[col] = out[col].fillna(out["Close"])
    out["High"] = out[["High", "Open", "Close"]].max(axis=1)
    out["Low"] = out[["Low", "Open", "Close"]].min(axis=1)
    missing_volume = (out["Volume"].isna() if "Volume" in out else pd.Series(True, index=out.index))
    missing_sessions = set(out.attrs.get("volume_missing_sessions") or [])
    missing_sessions.update(out.index[missing_volume].strftime("%Y-%m-%d"))
    if missing_sessions:
        # Preserve provenance while retaining legacy numeric inputs for TA.
        out.attrs["volume_missing_sessions"] = sorted(missing_sessions)
    if "Volume" not in out.columns:
        out["Volume"] = 0.0
    else:
        out["Volume"] = out["Volume"].fillna(0.0)

    cols = ["Open", "High", "Low", "Close", "Volume"]
    if keep_adj_close and "Adj Close" in out.columns:
        cols.append("Adj Close")
    return out[cols]


def _normalize_pykrx_ohlcv(df) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy().rename(columns={
        "시가": "Open",
        "고가": "High",
        "저가": "Low",
        "종가": "Close",
        "거래량": "Volume",
    })
    if "Close" not in out.columns:
        return pd.DataFrame()
    for col in ("Open", "High", "Low"):
        if col not in out.columns:
            out[col] = out["Close"]
    if "Volume" not in out.columns:
        out["Volume"] = pd.NA
    cols = ["Open", "High", "Low", "Close", "Volume"]
    out = out[cols].apply(pd.to_numeric, errors="coerce")
    return _clean_ohlcv_frame(out)


@cache_result(ttl=900, failure_ttl=15, is_success=lambda frame: not frame.empty)
def _fetch_pykrx_ohlcv(ticker: str, period: str = "1y") -> pd.DataFrame:
    """Bound Naver daily transport and preserve missing-volume provenance (v2)."""
    if not _is_kr_ticker(ticker):
        return pd.DataFrame()
    try:
        from stock_lab_core.kr_flow_history import load_kr_flow_history
        frame = load_kr_flow_history(ticker, start=_period_start_timestamp(period))
    except (ImportError, TypeError, ValueError, OverflowError):
        # A cached pre-period helper is unavailable, never a one-year substitute
        # for a requested ten-year history. The caller retains Yahoo fallback.
        return pd.DataFrame()
    return _normalize_pykrx_ohlcv(frame)


def _fetch_pykrx_latest_close(ticker: str) -> float:
    df = _fetch_pykrx_ohlcv(ticker, "1mo")
    if df.empty or "Close" not in df.columns:
        return 0.0
    return get_latest_close_from_series(df["Close"])


def _yahoo_history_symbol(ticker: str) -> str:
    """Translate verified listings and share classes at the Yahoo history boundary."""
    symbol = verified_listing(normalize_price_lookup_key(ticker))
    return {"BRK.B": "BRK-B", "BRK.A": "BRK-A"}.get(symbol, symbol)


def _yfinance_history_candidates(ticker: str) -> list[str]:
    """Return Yahoo symbols to try for OHLCV history."""
    raw = str(ticker or "").strip().upper()
    if not raw:
        return []
    candidates = [_yahoo_history_symbol(raw)]
    if _is_kr_ticker(raw) and not candidates[0].endswith((".KS", ".KQ")):
        code = _kr_code(raw)
        candidates.extend([f"{code}.KS", f"{code}.KQ"])
    return list(dict.fromkeys(candidates))


def _fetch_yfinance_ohlcv(ticker: str, period: str = "1y") -> pd.DataFrame:
    for yf_ticker in _yfinance_history_candidates(ticker):
        try:
            with _YF_LOCK:
                _performance.count_event("yfinance_history.download_call")
                df = yf.download(
                    yf_ticker, period=period, interval="1d",
                    progress=False, threads=False, auto_adjust=False, timeout=5,
                    **yahoo_session_kwargs(),
                )
        except Exception:
            continue
        if df is None or df.empty:
            continue
        df = _select_download_ohlcv(df, yf_ticker)
        if "Close" not in df.columns:
            continue
        evidence = _history_download_evidence(df, yf_ticker, period, "single")
        df = _repair_missing_us_daily_close(yf_ticker, df)
        df = _repair_kr_index_daily_close(yf_ticker, df, period)
        df = _clean_ohlcv_frame(df, keep_adj_close=True)
        if not df.empty:
            df.attrs["history_download"] = evidence
            return _maybe_align_ohlcv_to_live_price(normalize_price_lookup_key(ticker), df)
    return pd.DataFrame()


def _history_download_evidence(frame, symbol, period, mode):
    """Describe the library response, not an HTTP fetch or fresh-trade claim.

    Stored with the frame, so cache hits retain the original response time.
    No additional requests, invalidation, numeric edits or cache lifetime.
    """
    close = pd.to_numeric(frame["Close"], errors="coerce")
    valid = frame.index[close.notna() & close.gt(0)]
    return {
        "source": "Yahoo/yfinance.download", "symbol": symbol, "period": period,
        "mode": mode, "library_version": yf.__version__,
        "returned_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "rows": len(frame), "last_index": str(frame.index[-1]),
        "last_positive_close_index": str(valid[-1]) if len(valid) else "",
        "missing_or_invalid_close_rows": int((~(close.notna() & close.gt(0))).sum()),
    }


def _repair_missing_us_daily_close(ticker, frame):
    # Query only an existing incomplete tail, never every symbol on every render.
    if (not _looks_like_us_equity_ticker(ticker) or frame.empty or not frame.columns.is_unique or "Close" not in frame
            or not isinstance(frame.index, pd.DatetimeIndex) or pd.notna(frame.Close.iloc[-1])):
        return frame
    from stock_lab_core.yahoo_history_tail import missing_tail_dates, recover_tail
    if missing_tail_dates(frame):
        repaired = recover_tail(frame, ticker, _fetch_yahoo_daily_tail(ticker, frame))
        if repaired is not frame:
            return repaired
    from stock_lab_core.yahoo_daily_close import fill_history_close
    return fill_history_close(frame, ticker, _fetch_yahoo_regular_close_price(ticker))


def _repair_kr_index_daily_close(ticker, frame, period):
    """KOSPI/KOSDAQ only: fill Yahoo's empty/missing completed-session closes from KRX via Naver."""
    try:
        from stock_lab_core.kr_index_close import KR_INDEX_SYMBOLS, repair_kr_index_history
    except ImportError:
        return frame
    symbol = str(ticker or "").strip().upper()
    if symbol not in KR_INDEX_SYMBOLS or frame is None or frame.empty:
        return frame
    try:
        from stock_lab_core.kr_flow_history import load_kr_flow_history
        naver = load_kr_flow_history(KR_INDEX_SYMBOLS[symbol], start=_period_start_timestamp(period))
    except Exception as exc:
        logging.warning("KR index close repair source unavailable for %s (%s)", symbol, type(exc).__name__)
        return frame
    repaired, _ = repair_kr_index_history(frame, naver, symbol)
    return repaired


def _fetch_yahoo_daily_tail(ticker, frame):
    """One bounded same-provider query only for a multi-session missing tail."""
    try:
        anchor = frame.loc[frame.Close.notna() & frame.Close.gt(0)].tail(3)
        if len(anchor) < 3:
            return {}
        start = pd.Timestamp(anchor.index[0]).tz_localize(None).tz_localize("America/New_York")
        end = (pd.Timestamp(frame.index[-1]).tz_localize(None) + pd.Timedelta(days=1)).tz_localize("America/New_York")
        if end - start > pd.Timedelta(days=31):
            return {}
        params = urllib.parse.urlencode({"period1": int(start.timestamp()), "period2": int(end.timestamp()),
                                        "interval": "1d", "includePrePost": "false", "events": "div,splits"})
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?{params}"
        _performance.count_event("yfinance_history.tail_recovery_request")
        with open_yahoo_chart(urllib.request.Request(url, headers=_YQ_HEADERS), timeout=5) as response:
            result = json.loads(response.read())["chart"]["result"][0]
        frame.attrs["daily_tail_attempt"] = {
            "endpoint": "query1.finance.yahoo.com", "status": "response", "rows": len(result.get("timestamp", [])),
            "symbol": result.get("meta", {}).get("symbol", ""),
            "returned_at": pd.Timestamp.now(tz="UTC").isoformat(),
        }
        return result
    except Exception as exc:
        frame.attrs["daily_tail_attempt"] = {
            "status": "request_failed", "error_type": type(exc).__name__,
            "http_status": getattr(exc, "code", None),
            "returned_at": pd.Timestamp.now(tz="UTC").isoformat(),
        }
        return {}


@timed_call("prices")
@cache_result(ttl=300, failure_ttl=15, is_success=bool, trace_name="history_batch")
def load_price_frames_batch(tickers, period="1y") -> dict:
    """Batch histories with missing-volume provenance (v2); omit failed symbols."""
    symbols = sorted({normalize_price_lookup_key(t) for t in tickers
                      if str(t or "").strip() and not _is_kr_ticker(t)})
    if not symbols:
        return {}
    provider_symbols = sorted({_yahoo_history_symbol(symbol) for symbol in symbols})
    try:
        with _YF_LOCK:
            _performance.count_event("yfinance_history.batch_download_call")
            data = yf.download(
                provider_symbols, period=period, interval="1d", group_by="ticker",
                progress=False, threads=min(4, len(provider_symbols)), auto_adjust=False, timeout=5,
                **yahoo_session_kwargs(),
            )
    except Exception:
        return {}
    if data is None or data.empty:
        return {}
    if len(provider_symbols) > 1 and not isinstance(data.columns, pd.MultiIndex):
        return {}
    frames = {}
    selector = DownloadFrameSelector(data)
    for symbol in symbols:
        try:
            provider_symbol = _yahoo_history_symbol(symbol)
            frame = selector.select(provider_symbol)
            if frame.empty or "Close" not in frame:
                continue
            evidence = _history_download_evidence(frame, provider_symbol, period, "batch")
            frame = _repair_missing_us_daily_close(provider_symbol, frame)
            frame = _clean_ohlcv_frame(frame, keep_adj_close=True)
            if not frame.empty:
                frame.attrs["history_download"] = evidence
                frames[symbol] = _maybe_align_ohlcv_to_live_price(symbol, frame)
        except Exception:
            continue
    return frames


def prefetch_price_data_parallel(tickers, period="1y", max_workers=8, *, load_batch=None, load_one=None):
    """Overlap domestic histories with the overseas-only batch loader.

    Injected batch loaders follow load_price_frames_batch's overseas-only
    contract. Missing overseas symbols still fall back only after the batch.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from stock_lab_core.formatters import sanitize_ticker_value
    from stock_lab_core.kr_flow_history import reuse_kr_history_connections

    if not tickers:
        return {}
    load_batch = load_price_frames_batch if load_batch is None else load_batch
    load_one = load_price_df if load_one is None else load_one
    unique = list(dict.fromkeys(sanitize_ticker_value(t) for t in tickers if sanitize_ticker_value(t)))
    def fetch(ticker):
        try:
            return load_one(ticker, period)
        except Exception:
            return None

    # Join all workers before closing their separate HTTP sessions.
    with reuse_kr_history_connections():
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            domestic = [ticker for ticker in unique if _is_kr_ticker(ticker)]
            futures = {submit_with_context(executor, fetch, ticker): ticker for ticker in domestic}
            try:
                frames = dict(load_batch(tuple(sorted(unique)), period))
            except Exception:
                frames = {}
            futures.update({submit_with_context(executor, fetch, ticker): ticker
                            for ticker in unique if ticker not in frames and ticker not in domestic})
            for future in as_completed(futures):
                frames[futures[future]] = future.result()
    return frames


def _fetch_naver_price(ticker: str) -> float:
    """
    네이버 모바일 API로 한국 주식 현재가 조회.
    장중·동시호가 시 실시간에 가까운 가격을 반환.
    실패 시 0.0 반환.
    """
    code = _kr_code(ticker)
    if not code:
        return 0.0
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/basic"
        req = urllib.request.Request(url, headers=_NAVER_HEADERS)
        raw = urllib.request.urlopen(req, timeout=5).read()
        text = raw.decode("utf-8", errors="ignore")
        # closePrice: "1,847,000" 형태 → 숫자 추출
        field = "closePrice"
        m = re.search(r'"closePrice"\s*:\s*"([\d,]+)"', text)
        if not m:
            # 장 시작 전/후 stockEndType 대비 fallback
            field = "stockEndPrice"
            m = re.search(r'"stockEndPrice"\s*:\s*"([\d,]+)"', text)
        if m:
            return _observe_naver_text_price(float(m.group(1).replace(",", "")), text, ticker, "naver_basic", field)
    except Exception:
        pass
    return 0.0


def _fetch_naver_realtime_price(ticker: str) -> float:
    code = _kr_code(ticker)
    if not code:
        return 0.0
    try:
        query = urllib.parse.quote(f"SERVICE_ITEM:{code}")
        url = f"https://polling.finance.naver.com/api/realtime?query={query}"
        req = urllib.request.Request(url, headers=_NAVER_HEADERS)
        raw = urllib.request.urlopen(req, timeout=4).read()
        text = raw.decode("utf-8", errors="ignore")
        m = re.search(r'"nv"\s*:\s*"?([\d,]+)"?', text)
        if m:
            return _observe_naver_text_price(float(m.group(1).replace(",", "")), text, ticker, "naver_polling", "nv")
    except Exception:
        pass
    return 0.0


def _coerce_naver_number(value) -> float:
    try:
        text = html.unescape(str(value or "")).strip()
        text = text.replace(",", "").replace("%", "")
        if not text or text.lower() in {"nan", "none", "null", "-"}:
            return 0.0
        return float(text)
    except Exception:
        return 0.0


def _naver_quote_sign(obj: dict) -> int:
    values = [
        obj.get("rf"),
        obj.get("compareToPreviousClosePriceCode"),
        obj.get("compareToPreviousPriceCode"),
        obj.get("fluctuationsType"),
    ]
    joined = " ".join(str(v or "").strip().lower() for v in values)
    if any(token in joined for token in ["5", "하락", "fall", "bear"]):
        return -1
    if any(token in joined for token in ["1", "2", "상승", "rise", "bull"]):
        return 1
    return 0


def _observe_naver_selected_price(price, ticker, obj, source, field, *, item_code=""):
    """Attach same-object supplier evidence without changing the selected number.

    Polling's result.time is response time, and nxtOverMarketPriceInfo belongs to
    a different price. Neither is evidence for nv, even when prices coincide.
    """
    try:
        key = normalize_price_lookup_key(ticker)
        code = _kr_code(key)
        if not isinstance(obj, dict) or not re.fullmatch(r"[0-9][A-Z0-9]{5}", code):
            return price
        identities = [str(obj.get(name, "") or "").strip().upper()
                      for name in ("cd", "itemCode", "stockCode", "symbolCode", "code")]
        identities = [value for value in identities if re.fullmatch(r"[0-9][A-Z0-9]{5}", value)]
        if item_code:
            identities.append(str(item_code).strip().upper())
        if not identities or any(value != code for value in identities):
            return price
        if (source not in {"naver_polling", "naver_basic"} or
                not math.isfinite(price) or price <= 0 or _coerce_naver_number(obj.get(field)) != price):
            return price
        stamp = obj.get("localTradedAt") if source == "naver_basic" and field == "closePrice" else None
        # Only the aware ISO field is established by the basic endpoint contract.
        stamp = stamp if isinstance(stamp, str) and "T" in stamp else None
        result = observed_price(price, ticker=key, source=source, observed_at=stamp,
                                timestamp_kind="trade" if stamp else "unknown")
        if "observed_at" not in quote_provenance(result):
            return observed_price(price, ticker=key, source=source, observed_at=None, timestamp_kind="unknown")
        session_value = obj.get("marketSessionType")
        session = ({"regularMarket": "regular", "preMarket": "pre", "afterMarket": "post"}.get(
            session_value, "unknown") if isinstance(session_value, str) else "unknown")
        return observed_price(price, ticker=key, source=source, observed_at=stamp, session=session)
    except Exception:
        # Evidence parsing must never turn a previously usable quote into failure.
        return price


def _observe_naver_text_price(price, text, ticker, source, field):
    """Keep legacy regex selection; ambiguous/malformed payloads stay untimed."""
    try:
        data = json.loads(text)
        matches = list(re.finditer(rf'"{re.escape(field)}"\s*:', text))
        if len(matches) != 1:
            return price
        if source == "naver_basic":
            # Never borrow a nested quote's field or a same-valued other symbol.
            return _observe_naver_selected_price(price, ticker, data, source, field)
        objects = list(_walk_naver_quote_objects(data))
        # The walker may yield a keyed object twice; deduplicate by object identity.
        unique = {id(obj): (code, obj) for code, obj in objects}
        if len(unique) == 1 and len({code for code, _ in objects}) == 1:
            code, obj = next(iter(unique.values()))
            return _observe_naver_selected_price(price, ticker, obj, source, field, item_code=code)
    except Exception:
        pass
    return price


def _extract_naver_quote_from_obj(obj: dict, *, ticker="", source="", item_code="") -> dict:
    if not isinstance(obj, dict):
        return {}
    price = 0.0
    for field in ("nv", "closePrice", "stockEndPrice", "currentPrice", "tradePrice"):
        price = _coerce_naver_number(obj.get(field))
        if price > 0:
            break
    change_pct = None
    for field in ("cr", "fluctuationsRatio", "changeRate", "rate"):
        raw = obj.get(field)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            value = float(str(raw).replace(",", "").replace("%", "").strip())
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            change_pct = value
            break
    change_abs = 0.0
    for field in ("cv", "compareToPreviousClosePrice", "changePrice"):
        change_abs = _coerce_naver_number(obj.get(field))
        if change_abs:
            break
    sign = _naver_quote_sign(obj)
    if sign < 0:
        if change_pct is not None and change_pct > 0:
            change_pct = -change_pct
        if change_abs > 0:
            change_abs = -change_abs
    quote = {}
    if price > 0:
        # The field loop above selected this exact scalar. Change fields are separate.
        price_field = next(name for name in ("nv", "closePrice", "stockEndPrice", "currentPrice", "tradePrice")
                           if _coerce_naver_number(obj.get(name)) > 0)
        quote["price"] = _observe_naver_selected_price(price, ticker, obj, source, price_field, item_code=item_code)
    if change_pct is not None:
        quote["change_pct"] = change_pct
    if change_abs:
        quote["change_abs"] = change_abs
    return quote


def _naver_obj_code(obj: dict) -> str:
    for field in ("cd", "itemCode", "stockCode", "symbolCode", "code"):
        value = str(obj.get(field, "") or "").strip()
        if re.fullmatch(r"[0-9][A-Z0-9]{5}", value.upper()):
            return value.upper()
    return ""


def _walk_naver_quote_objects(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_text = str(key or "")
            if key_text.startswith("SERVICE_ITEM:") and isinstance(value, dict):
                code = key_text.split("SERVICE_ITEM:", 1)[1].strip()
                yield code, value
        code = _naver_obj_code(obj)
        if code and any(field in obj for field in ("nv", "closePrice", "stockEndPrice", "currentPrice")):
            yield code, obj
        for value in obj.values():
            yield from _walk_naver_quote_objects(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk_naver_quote_objects(value)


def _parse_naver_realtime_quotes(text: str, kr_tickers: list) -> dict:
    code_to_key = {_kr_code(t): normalize_price_lookup_key(t) for t in kr_tickers if _kr_code(t)}
    quotes: dict[str, dict] = {}
    if not code_to_key:
        return quotes

    try:
        data = json.loads(text)
        for code, obj in _walk_naver_quote_objects(data):
            key = code_to_key.get(str(code or "").strip())
            if not key or key in quotes:
                continue
            quote = _extract_naver_quote_from_obj(obj, ticker=key, source="naver_polling", item_code=code)
            if quote:
                quotes[key] = quote
    except Exception:
        pass

    for code, key in code_to_key.items():
        if key in quotes:
            continue
        block_match = re.search(rf'"SERVICE_ITEM:{re.escape(code)}"\s*:\s*\{{(.*?)\}}', text, flags=re.S)
        if not block_match:
            continue
        block = block_match.group(1)
        obj = {}
        for field in ("nv", "cv", "cr", "rf"):
            m = re.search(rf'"{field}"\s*:\s*"?([^",}}]+)"?', block)
            if m:
                obj[field] = m.group(1)
        quote = _extract_naver_quote_from_obj(obj, ticker=key, source="naver_polling", item_code=code)
        if quote:
            quotes[key] = quote
    return quotes


def _fetch_naver_quotes_bulk(kr_tickers: list) -> dict:
    """Naver realtime quote API: {ticker: {price, change_pct, change_abs}}."""
    if not kr_tickers:
        return {}
    codes = list(dict.fromkeys(_kr_code(t) for t in kr_tickers if _kr_code(t)))
    try:
        if not codes:
            return {}
        # Repeating SERVICE_ITEM areas with '|' returns only the final area.
        query = "SERVICE_ITEM:" + ",".join(codes)
        url = f"https://polling.finance.naver.com/api/realtime?query={urllib.parse.quote(query)}"
        req = urllib.request.Request(url, headers=_NAVER_HEADERS)
        _quote_transport_event("naver_bulk", "request")
        with urllib.request.urlopen(req, timeout=6) as response:
            raw = response.read()
        _quote_transport_event("naver_bulk", "response")
        text = raw.decode("utf-8", errors="ignore")
        return _parse_naver_realtime_quotes(text, kr_tickers)
    except Exception as exc:
        _quote_transport_event("naver_bulk", "error", exc)
        return {}


@timed_call("prices")
@cache_result(ttl=15, failure_ttl=3, is_success=lambda quote: bool(quote) and quote.get("price", 0) > 0)
def _fetch_naver_realtime_quote(ticker: str) -> dict:
    code = _kr_code(ticker)
    if not code:
        return {}
    try:
        query = urllib.parse.quote(f"SERVICE_ITEM:{code}")
        url = f"https://polling.finance.naver.com/api/realtime?query={query}"
        req = urllib.request.Request(url, headers=_NAVER_HEADERS)
        _quote_transport_event("naver_realtime", "request")
        raw = urllib.request.urlopen(req, timeout=4).read()
        _quote_transport_event("naver_realtime", "response")
        text = raw.decode("utf-8", errors="ignore")
        return _parse_naver_realtime_quotes(text, [ticker]).get(normalize_price_lookup_key(ticker), {})
    except Exception as exc:
        _quote_transport_event("naver_realtime", "error", exc)
        return {}


@timed_call("prices")
@cache_result(ttl=15, failure_ttl=3, is_success=lambda quote: bool(quote) and quote.get("price", 0) > 0)
def _fetch_naver_basic_quote(ticker: str) -> dict:
    code = _kr_code(ticker)
    if not code:
        return {}
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/basic"
        req = urllib.request.Request(url, headers=_NAVER_HEADERS)
        _quote_transport_event("naver_basic", "request")
        raw = urllib.request.urlopen(req, timeout=5).read()
        _quote_transport_event("naver_basic", "response")
        text = raw.decode("utf-8", errors="ignore")
        try:
            data = json.loads(text)
            quote = _extract_naver_quote_from_obj(data, ticker=ticker, source="naver_basic")
            if quote:
                return quote
        except Exception:
            pass

        obj = {}
        field_map = {
            "closePrice": "closePrice",
            "stockEndPrice": "stockEndPrice",
            "compareToPreviousClosePrice": "compareToPreviousClosePrice",
            "fluctuationsRatio": "fluctuationsRatio",
            "compareToPreviousClosePriceCode": "compareToPreviousClosePriceCode",
        }
        for json_field, quote_field in field_map.items():
            m = re.search(rf'"{json_field}"\s*:\s*"([^"]+)"', text)
            if m:
                obj[quote_field] = m.group(1)
        return _extract_naver_quote_from_obj(obj)
    except Exception as exc:
        _quote_transport_event("naver_basic", "error", exc)
        return {}


def _fetch_naver_prices_bulk(kr_tickers: list) -> dict:
    """
    네이버 시세 bulk API: 한 번 요청으로 여러 종목 조회.
    반환: {NORMALIZED_TICKER: price}
    """
    if not kr_tickers:
        return {}
    quotes = _fetch_naver_quotes_bulk(kr_tickers)
    if quotes:
        return {
            key: quote.get("price", 0.0)
            for key, quote in quotes.items()
            if float(quote.get("price", 0.0) or 0.0) > 0
        }
    return {}


@timed_call("prices")
@_reuse_prefetched_history
@cache_result(ttl=300, failure_ttl=15, is_success=lambda frame: frame is not None and not frame.empty,
              trace_name="price_history")
def load_price_df(ticker, period="1y"):
    """
    일봉 OHLCV 다운로드 (TTL=5분).
    Missing-volume provenance revision v2; numeric TA inputs unchanged.
    _YF_LOCK으로 yfinance 동시 호출 직렬화 — prefetch_price_data_parallel 같은
    멀티스레드 환경에서 SQLite tz-cache 충돌("database is locked") 방지.
    """
    if _is_kr_ticker(ticker):
        df = _fetch_pykrx_ohlcv(ticker, period)
        if df is not None and not df.empty:
            return df
        # Streamlit Cloud에서 pykrx가 비거나 일시 실패하면 한국 종목 전체가
        # 오늘점검 판단불가로 밀리므로 Yahoo .KS/.KQ 히스토리로 보완한다.
        return _fetch_yfinance_ohlcv(ticker, period)

    return _fetch_yfinance_ohlcv(ticker, period)


@cache_result(ttl=3600, failure_ttl=15, is_success=lambda value: value > 0)
def load_usdkrw_rate():
    try:
        with _YF_LOCK:
            df = yf.download(
                "USDKRW=X", period="5d", interval="1d",
                progress=False, auto_adjust=False, threads=False,
                **yahoo_session_kwargs(),
            )
        if df is None or df.empty:
            return 0.0
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.ffill().dropna()
        if df.empty or "Close" not in df.columns:
            return 0.0
        return float(df["Close"].iloc[-1])
    except Exception:
        return 0.0


def normalize_price_lookup_key(ticker):
    return str(ticker or "").strip().upper()


def get_latest_close_from_series(series):
    if isinstance(series, pd.DataFrame):
        if series.empty:
            return 0.0
        series = series.iloc[:, 0]

    values = pd.to_numeric(series, errors="coerce").ffill().dropna()
    if values.empty:
        return 0.0
    return float(values.iloc[-1])


def find_matching_column_value(values, target):
    target = normalize_price_lookup_key(target)
    for value in values:
        if normalize_price_lookup_key(value) == target:
            return value
    return None


def extract_download_close_series(data, ticker):
    if data is None or data.empty:
        return pd.Series(dtype=float)

    if not isinstance(data.columns, pd.MultiIndex):
        if "Close" in data.columns:
            return data["Close"]
        return pd.Series(dtype=float)

    for level_no in range(data.columns.nlevels):
        matched_ticker = find_matching_column_value(data.columns.get_level_values(level_no), ticker)
        if matched_ticker is None:
            continue

        sub = data.xs(matched_ticker, axis=1, level=level_no)
        if isinstance(sub, pd.Series):
            return sub
        if "Close" in sub.columns:
            return sub["Close"]

    for level_no in range(data.columns.nlevels):
        matched_close = find_matching_column_value(data.columns.get_level_values(level_no), "Close")
        if matched_close is None:
            continue

        sub = data.xs(matched_close, axis=1, level=level_no)
        matched_ticker = find_matching_column_value(sub.columns, ticker)
        if matched_ticker is not None:
            return sub[matched_ticker]

    return pd.Series(dtype=float)


_YQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://finance.yahoo.com/",
}


_PYTH_BENCHMARKS_BASE_URL = "https://benchmarks.pyth.network/v1"
_PYTH_HERMES_BASE_URL = "https://hermes.pyth.network/v2"
_PYTH_PRICE_MAX_AGE_SECONDS = 180
_PYTH_CONFIDENCE_MAX_RATIO = 0.05
_LATEST_PRICE_CACHE_TTL_SECONDS = 15
_US_INTRADAY_QUOTE_MAX_AGE_SECONDS = 16 * 60 * 60
_US_UNTIMED_QUOTE_MAX_CLOSE_DEVIATION = 0.20
_US_LEVERAGED_UNTIMED_QUOTE_MAX_CLOSE_DEVIATION = 0.35
_KIS_TOKEN_CACHE = {"cache_key": "", "token": "", "expires_at": 0.0}
_KIS_TOKEN_LOCK = threading.Lock()


def _secret_or_env(*names: str) -> str:
    for name in names:
        for key in {name, name.upper(), name.lower()}:
            value = os.getenv(key, "")
            if value:
                return str(value).strip()
            try:
                value = st.secrets.get(key, "")
                if value:
                    return str(value).strip()
            except Exception:
                pass
    return ""


def _is_recent_epoch(ts, max_age: int = _US_INTRADAY_QUOTE_MAX_AGE_SECONDS) -> bool:
    try:
        epoch = int(float(ts))
    except Exception:
        return False
    age = time.time() - epoch
    return -300 <= age <= max_age


def _parse_epoch(value) -> int:
    if value in (None, ""):
        return 0
    try:
        text = str(value).strip()
        if re.fullmatch(r"\d{13,}", text):
            return int(float(text) / 1000)
        if re.fullmatch(r"\d{10}", text):
            return int(text)
        ts = pd.to_datetime(text, utc=True, errors="coerce")
        if pd.isna(ts):
            return 0
        return int(ts.timestamp())
    except Exception:
        return 0


def _observed_us_fixed_holiday(year: int, month: int, day: int) -> date:
    holiday = date(year, month, day)
    if holiday.weekday() == 5:
        return holiday - timedelta(days=1)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    return holiday


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    current = date(year, month, 1)
    days_until = (weekday - current.weekday()) % 7
    return current + timedelta(days=days_until + (nth - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    current = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return current - timedelta(days=(current.weekday() - weekday) % 7)


def _easter_date(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _us_equity_market_holidays(year: int) -> set[date]:
    return {
        _observed_us_fixed_holiday(year, 1, 1),
        _nth_weekday(year, 1, 0, 3),   # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),   # Presidents' Day
        _easter_date(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),     # Memorial Day
        _observed_us_fixed_holiday(year, 6, 19),
        _observed_us_fixed_holiday(year, 7, 4),
        _nth_weekday(year, 9, 0, 1),   # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed_us_fixed_holiday(year, 12, 25),
    }


def _us_equity_market_closed_today() -> bool:
    try:
        today = pd.Timestamp.now(tz="America/New_York").date()
    except Exception:
        today = date.today()
    return today.weekday() >= 5 or today in _us_equity_market_holidays(today.year)


def _us_equity_regular_session_active() -> bool:
    try:
        now = pd.Timestamp.now(tz="America/New_York")
    except Exception:
        return False
    if now.date().weekday() >= 5 or now.date() in _us_equity_market_holidays(now.year):
        return False
    minutes = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= minutes < (16 * 60)


def _us_equity_after_hours_active() -> bool:
    try:
        now = pd.Timestamp.now(tz="America/New_York")
    except Exception:
        return False
    if now.date().weekday() >= 5 or now.date() in _us_equity_market_holidays(now.year):
        return False
    minutes = now.hour * 60 + now.minute
    return (16 * 60) <= minutes < (20 * 60)


def _us_equity_premarket_active() -> bool:
    """US business-day pre-market, 04:00–09:30 ET; NY timezone handles DST."""
    try:
        now = pd.Timestamp.now(tz="America/New_York")
    except Exception:
        return False
    if now.date().weekday() >= 5 or now.date() in _us_equity_market_holidays(now.year):
        return False
    minutes = now.hour * 60 + now.minute
    return (4 * 60) <= minutes < (9 * 60 + 30)


def _us_equity_extended_session_active() -> bool:
    # Pre-market must try live candles before the previous overnight session.
    # Keep the legacy after-hours helper's meaning for existing callers.
    return _us_equity_after_hours_active() or _us_equity_premarket_active()


def _latest_recent_close_from_series(series, max_age: int = _US_INTRADAY_QUOTE_MAX_AGE_SECONDS) -> float:
    if isinstance(series, pd.DataFrame):
        if series.empty:
            return 0.0
        series = series.iloc[:, 0]
    if series is None or series.empty:
        return 0.0
    values = pd.to_numeric(series, errors="coerce").dropna()
    if values.empty:
        return 0.0
    try:
        idx = values.index[-1]
        ts = pd.to_datetime(idx, utc=True, errors="coerce")
        if pd.isna(ts) or not _is_recent_epoch(int(ts.timestamp()), max_age=max_age):
            return 0.0
    except Exception:
        return 0.0
    return float(values.iloc[-1])


def _pyth_headers() -> dict:
    headers = dict(_YQ_HEADERS)
    headers["Referer"] = "https://app.pyth.network/"
    token = os.getenv("PYTH_API_KEY") or os.getenv("PYTH_HERMES_API_KEY")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _looks_like_us_equity_ticker(ticker: str) -> bool:
    t = normalize_price_lookup_key(ticker)
    if not t or _is_kr_ticker(t):
        return False
    if any(marker in t for marker in ("=", "^", "/")) or t.endswith("-USD"):
        return False
    return bool(re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,11}", t))


def _pyth_ticker_variants(ticker: str) -> set[str]:
    t = normalize_price_lookup_key(ticker)
    variants = {t, t.replace("-", "."), t.replace(".", "-")}
    if t.endswith(".US"):
        base = t[:-3]
        variants.update({base, base.replace("-", "."), base.replace(".", "-")})
    return {v for v in variants if v}


def _pyth_symbol_matches_ticker(feed: dict, variants: set[str]) -> bool:
    attrs = feed.get("attributes") or {}
    symbol_values = [
        attrs.get("base"),
        attrs.get("cms_symbol"),
        attrs.get("cqs_symbol"),
        attrs.get("nasdaq_symbol"),
    ]
    display_symbol = str(attrs.get("display_symbol") or "")
    if "/" in display_symbol:
        symbol_values.append(display_symbol.split("/", 1)[0])

    normalized = {
        normalize_price_lookup_key(v)
        for v in symbol_values
        if str(v or "").strip()
    }
    normalized |= {v.replace("-", ".") for v in normalized}
    normalized |= {v.replace(".", "-") for v in normalized}
    return bool(normalized & variants)


def _pyth_session_rank(feed: dict) -> int:
    attrs = feed.get("attributes") or {}
    text = f"{attrs.get('symbol', '')} {attrs.get('display_symbol', '')}".upper()
    if ".ON" in text or "OVERNIGHT" in text:
        return 0
    if ".PRE" in text or "PRE MARKET" in text:
        return 1
    if ".POST" in text or "POST MARKET" in text:
        return 2
    return 3


@st.cache_data(ttl=60, show_spinner=False)
def _fetch_pyth_us_feed_candidates(ticker: str) -> list:
    if not _looks_like_us_equity_ticker(ticker):
        return []

    queries: list[str] = []
    for q in _pyth_ticker_variants(ticker):
        if q not in queries:
            queries.append(q)

    feeds: list[dict] = []
    seen_ids: set[str] = set()
    for query in queries:
        try:
            params = urllib.parse.urlencode({"query": query, "asset_type": "equity"})
            url = f"{_PYTH_BENCHMARKS_BASE_URL}/price_feeds/?{params}"
            req = urllib.request.Request(url, headers=_pyth_headers())
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read())
            if not isinstance(data, list):
                continue
            for feed in data:
                feed_id = str((feed or {}).get("id") or "").lower().removeprefix("0x")
                if not feed_id or feed_id in seen_ids:
                    continue
                seen_ids.add(feed_id)
                feeds.append(feed)
        except Exception:
            continue
    return feeds


def _find_pyth_active_us_feed(ticker: str) -> dict:
    variants = _pyth_ticker_variants(ticker)
    matches = []
    for feed in _fetch_pyth_us_feed_candidates(ticker):
        if not _pyth_symbol_matches_ticker(feed, variants):
            continue
        market_hours = feed.get("market_hours") or {}
        if market_hours.get("is_open") is True:
            matches.append(feed)
    if not matches:
        return {}
    matches.sort(key=_pyth_session_rank)
    return matches[0]


def _parse_pyth_price(price_obj: dict) -> float:
    try:
        raw_price = float(price_obj.get("price"))
        expo = int(price_obj.get("expo", 0))
        price = raw_price * (10 ** expo)
        if price <= 0:
            return 0.0

        publish_time = int(price_obj.get("publish_time") or 0)
        if publish_time:
            age = time.time() - publish_time
            if age > _PYTH_PRICE_MAX_AGE_SECONDS or age < -300:
                return 0.0

        raw_conf = price_obj.get("conf")
        if raw_conf is not None:
            conf = abs(float(raw_conf)) * (10 ** expo)
            if conf > 0 and (conf / price) > _PYTH_CONFIDENCE_MAX_RATIO:
                return 0.0
        return float(price)
    except Exception:
        return 0.0


def _fetch_pyth_prices_by_feed_id(feed_ids: list[str]) -> dict:
    clean_ids = []
    for feed_id in feed_ids:
        fid = str(feed_id or "").strip().lower().removeprefix("0x")
        if re.fullmatch(r"[0-9a-f]{64}", fid) and fid not in clean_ids:
            clean_ids.append(fid)
    if not clean_ids:
        return {}

    try:
        params = urllib.parse.urlencode([("ids[]", f"0x{fid}") for fid in clean_ids])
        url = f"{_PYTH_HERMES_BASE_URL}/updates/price/latest?{params}"
        req = urllib.request.Request(url, headers=_pyth_headers())
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        out = {}
        for item in data.get("parsed") or []:
            feed_id = str((item or {}).get("id") or "").lower().removeprefix("0x")
            price = _parse_pyth_price((item or {}).get("price") or {})
            if feed_id and price > 0:
                out[feed_id] = price
        return out
    except Exception:
        return {}


@st.cache_data(ttl=45, show_spinner=False)
def _load_latest_kr_quotes_batch_cached(ticker_keys: tuple[str, ...]) -> dict:
    kr_tickers = [t for t in ticker_keys if _is_kr_ticker(str(t))]
    if not kr_tickers:
        return {}
    quotes = _fetch_naver_quotes_bulk(kr_tickers)
    missing = [ticker for ticker in kr_tickers if not (
        quotes.get(normalize_price_lookup_key(ticker), {}).get("price", 0.0)
        and "change_pct" in quotes.get(normalize_price_lookup_key(ticker), {})
    )]

    @timed_call("prices", "kr_quote_fallback")
    def fallback(ticker):
        # The shared cap also bounds simultaneous sessions; providers are unchanged.
        with _NAVER_QUOTE_FALLBACK_SLOTS:
            direct = _fetch_naver_realtime_quote(ticker)
            if not direct or "change_pct" not in direct:
                direct = _fetch_naver_basic_quote(ticker)
        return direct

    with measure("phase", "kr_quote_fallback_wait"):
        if len(missing) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(4, len(missing))) as executor:
                futures = [submit_with_context(executor, fallback, ticker) for ticker in missing]
                direct_quotes = [future.result() for future in futures]
        else:
            direct_quotes = [fallback(ticker) for ticker in missing]
    for ticker, direct in zip(missing, direct_quotes):
        if direct:
            key = normalize_price_lookup_key(ticker)
            quote = quotes.get(key, {})
            merged = dict(quote)
            merged.update({k: v for k, v in direct.items()
                           if v not in ("", None, 0.0) or (k == "change_pct" and v == 0.0)})
            quotes[key] = merged
    return quotes


@timed_call("prices")
def load_latest_kr_quotes_batch(tickers) -> dict:
    kr_tickers = [t for t in (tickers or []) if _is_kr_ticker(str(t))]
    if not kr_tickers:
        return {}
    ticker_keys = tuple(sorted(dict.fromkeys(normalize_price_lookup_key(t) for t in kr_tickers)))
    return _load_latest_kr_quotes_batch_cached(ticker_keys)


def _fetch_pyth_us_live_prices_batch(tickers: list) -> dict:
    feed_by_ticker = {}
    for ticker in tickers or []:
        feed = _find_pyth_active_us_feed(ticker)
        feed_id = str((feed or {}).get("id") or "").lower().removeprefix("0x")
        if feed_id:
            feed_by_ticker[normalize_price_lookup_key(ticker)] = feed_id

    id_to_price = _fetch_pyth_prices_by_feed_id(list(feed_by_ticker.values()))
    return {
        ticker_key: id_to_price[feed_id]
        for ticker_key, feed_id in feed_by_ticker.items()
        if feed_id in id_to_price
    }


def _fetch_pyth_us_live_price(ticker: str) -> float:
    prices = _fetch_pyth_us_live_prices_batch([ticker])
    try:
        return float(prices.get(normalize_price_lookup_key(ticker), 0.0) or 0.0)
    except Exception:
        return 0.0


def _fetch_configured_us_quote_price(ticker: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0

    endpoints = []
    fmp_key = _secret_or_env("FMP_API_KEY", "fmp_api_key")
    if fmp_key:
        endpoints.append((
            f"https://financialmodelingprep.com/api/v3/quote-short/{urllib.parse.quote(t)}?apikey={urllib.parse.quote(fmp_key)}",
            lambda data: (data[0] if isinstance(data, list) and data else data or {}).get("price"),
        ))
        endpoints.append((
            f"https://financialmodelingprep.com/stable/quote-short?symbol={urllib.parse.quote(t)}&apikey={urllib.parse.quote(fmp_key)}",
            lambda data: (data[0] if isinstance(data, list) and data else data or {}).get("price"),
        ))

    finnhub_key = _secret_or_env("FINNHUB_API_KEY", "finnhub_api_key")
    if finnhub_key:
        endpoints.append((
            f"https://finnhub.io/api/v1/quote?symbol={urllib.parse.quote(t)}&token={urllib.parse.quote(finnhub_key)}",
            lambda data: (data or {}).get("c"),
        ))

    twelve_key = _secret_or_env("TWELVEDATA_API_KEY", "TWELVE_DATA_API_KEY", "twelvedata_api_key")
    if twelve_key:
        endpoints.append((
            f"https://api.twelvedata.com/price?symbol={urllib.parse.quote(t)}&apikey={urllib.parse.quote(twelve_key)}",
            lambda data: (data or {}).get("price"),
        ))

    av_key = _secret_or_env("AV_API_KEY", "ALPHAVANTAGE_API_KEY", "alpha_vantage_api_key")
    if av_key:
        endpoints.append((
            f"https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={urllib.parse.quote(t)}&apikey={urllib.parse.quote(av_key)}",
            lambda data: ((data or {}).get("Global Quote") or {}).get("05. price"),
        ))

    for url, extractor in endpoints:
        try:
            req = urllib.request.Request(url, headers=_YQ_HEADERS)
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
            price = float(str(extractor(data)).replace(",", ""))
            if price > 0:
                return price
        except Exception:
            continue
    return 0.0


def _kis_base_url() -> str:
    base = _secret_or_env("KIS_BASE_URL", "kis_base_url")
    return (base or "https://openapi.koreainvestment.com:9443").rstrip("/")


def _kis_credentials() -> tuple[str, str]:
    app_key = _secret_or_env(
        "KIS_APP_KEY",
        "KIS_APPKEY",
        "KIS_APP_KEY_REAL",
        "kis_app_key",
        "kis_appkey",
    )
    app_secret = _secret_or_env(
        "KIS_APP_SECRET",
        "KIS_APPSECRET",
        "KIS_APP_SECRET_REAL",
        "kis_app_secret",
        "kis_appsecret",
    )
    return app_key, app_secret


def _kis_access_token() -> str:
    app_key, app_secret = _kis_credentials()
    if not app_key or not app_secret:
        return ""

    base = _kis_base_url()
    cache_key = f"{base}|{app_key[:8]}"
    now = time.time()
    with _KIS_TOKEN_LOCK:
        if (
            _KIS_TOKEN_CACHE.get("cache_key") == cache_key
            and _KIS_TOKEN_CACHE.get("token")
            and float(_KIS_TOKEN_CACHE.get("expires_at") or 0) > now + 60
        ):
            return str(_KIS_TOKEN_CACHE.get("token") or "")

        try:
            url = f"{base}/oauth2/tokenP"
            body = json.dumps({
                "grant_type": "client_credentials",
                "appkey": app_key,
                "appsecret": app_secret,
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read())
            token = str(data.get("access_token") or "").strip()
            expires_in = int(float(data.get("expires_in") or 0))
            if token:
                _KIS_TOKEN_CACHE.update({
                    "cache_key": cache_key,
                    "token": token,
                    "expires_at": now + max(expires_in - 120, 300),
                })
                return token
        except Exception:
            return ""
    return ""


def _kis_us_exchange_candidates(ticker: str) -> list[str]:
    t = normalize_price_lookup_key(ticker)
    override = _secret_or_env(f"KIS_EXCD_{t}", f"KIS_EXCHANGE_{t}", f"kis_excd_{t}", f"kis_exchange_{t}")
    if override:
        return [x.strip().upper() for x in re.split(r"[,;/\s]+", override) if x.strip()]
    if t == "RAM":
        return ["BAA", "AMS", "BAQ", "BAY", "NAS", "NYS"]
    # BAQ/BAY/BAA: US daytime trading. NAS/NYS/AMS: regular US exchange quote.
    return ["BAQ", "BAY", "BAA", "NAS", "NYS", "AMS"]


def _is_live_priority_us_ticker(ticker: str) -> bool:
    return normalize_price_lookup_key(ticker) in LIVE_PRIORITY_US_TICKERS


def _extract_kis_quote_price(payload, *, allow_base: bool = True) -> float:
    output = (payload or {}).get("output") if isinstance(payload, dict) else {}
    if not isinstance(output, dict):
        return 0.0

    price_keys = [
        "last",
        "t_xprc",
        "p_xprc",
        "ovrs_nmix_prpr",
        "stck_prpr",
        "prpr",
        "price",
    ]
    if allow_base:
        price_keys.append("base")
    for key in price_keys:
        try:
            value = str(output.get(key, "")).strip().replace(",", "")
            if not value:
                continue
            price = float(value)
            if price > 0:
                return price
        except Exception:
            continue
    return 0.0


def _extract_kis_intraday_price(payload) -> float:
    if not isinstance(payload, dict):
        return 0.0
    rows = payload.get("output2") or payload.get("output") or payload.get("output1") or []
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return 0.0

    price_keys = (
        "last",
        "clos",
        "close",
        "stck_prpr",
        "ovrs_nmix_prpr",
        "prpr",
        "price",
        "t_xprc",
        "p_xprc",
    )
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in price_keys:
            try:
                value = str(row.get(key, "")).strip().replace(",", "")
                if not value:
                    continue
                price = float(value)
                if price > 0:
                    return price
            except Exception:
                continue
    return 0.0


def _fetch_kis_us_intraday_price(ticker: str, exchange: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t) or not str(exchange).upper().startswith("BA"):
        return 0.0

    app_key, app_secret = _kis_credentials()
    token = _kis_access_token()
    if not app_key or not app_secret or not token:
        return 0.0

    try:
        base = _kis_base_url()
        params = {
            "AUTH": "",
            "EXCD": str(exchange).upper(),
            "SYMB": t,
            "NMIN": "1",
            "PINC": "1",
            "NEXT": "",
            "NREC": "5",
            "FILL": "",
            "KEYB": "",
        }
        url = f"{base}/uapi/overseas-price/v1/quotations/inquire-time-itemchartprice?{urllib.parse.urlencode(params)}"
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "authorization": f"Bearer {token}",
            "appkey": app_key,
            "appsecret": app_secret,
            "tr_id": "HHDFS76950200",
            "custtype": "P",
        }
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read())
        if str(payload.get("rt_cd", "0")) not in {"0", ""}:
            return 0.0
        return _extract_kis_intraday_price(payload)
    except Exception:
        return 0.0


def _fetch_kis_us_quote_price(
    ticker: str,
    *,
    daytime_only: bool = False,
    regular_only: bool = False,
) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0

    app_key, app_secret = _kis_credentials()
    token = _kis_access_token()
    if not app_key or not app_secret or not token:
        return 0.0

    base = _kis_base_url()
    for exchange in _kis_us_exchange_candidates(t):
        exchange = str(exchange).upper()
        is_daytime_exchange = exchange.startswith("BA")
        if daytime_only and not is_daytime_exchange:
            continue
        if regular_only and is_daytime_exchange:
            continue
        try:
            if is_daytime_exchange:
                price = _fetch_kis_us_intraday_price(t, exchange)
                if price > 0:
                    return price
            query = urllib.parse.urlencode({"AUTH": "", "EXCD": exchange, "SYMB": t})
            url = f"{base}/uapi/overseas-price/v1/quotations/price?{query}"
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "authorization": f"Bearer {token}",
                "appkey": app_key,
                "appsecret": app_secret,
                "tr_id": "HHDFS00000300",
                "custtype": "P",
            }
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read())
            if str(payload.get("rt_cd", "0")) not in {"0", ""}:
                continue
            # BA daytime endpoints and newly listed leveraged ETFs often expose
            # `base` as a stale reference price. Treat only true live fields as
            # current price there; regular KIS quotes remain a fallback later.
            price = _extract_kis_quote_price(
                payload,
                allow_base=(not is_daytime_exchange and not _is_live_priority_us_ticker(t)),
            )
            if price > 0:
                return price
        except Exception:
            continue
    return 0.0


@timed_call("prices")
@_reuse_realtime_quote
def _fetch_us_realtime_price(ticker: str) -> float:
    """
    Prefer timestamped US prices before untimed brokerage/reference quotes.

    KIS/fast_info values can be stale or exchange-mapped incorrectly during
    pre/day/holiday sessions. Yahoo chart/overnight data carries fresher
    timestamps, so it becomes the primary source for the displayed current
    price. Untimed sources remain fallbacks and are sanity-checked on holidays.
    """
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0

    def _first_price(source_calls) -> float:
        for source in source_calls:
            try:
                selected = source() or 0.0
                price = selected if isinstance(selected, QuoteObservation) else float(selected)
            except Exception:
                price = 0.0
            if price > 0:
                return price
        return 0.0

    def _kis_daytime_price() -> float:
        price = _fetch_kis_us_quote_price(t, daytime_only=True)
        return _accept_us_untimed_quote_price(t, price)

    regular_session_active = _us_equity_regular_session_active()
    after_hours_active = _us_equity_extended_session_active()
    if regular_session_active:
        price = _first_price([
            lambda: _fetch_yahoo_quote(t),
            lambda: _fetch_yf_download_price(t, interval="1m", prepost=True),
            lambda: _fetch_yf_download_price(t, interval="5m", prepost=True),
            lambda: _fetch_robinhood_us_quote(t),
        ])
        if price > 0:
            return price
        return _first_price([
            lambda: _accept_us_untimed_quote_price(t, _fetch_kis_us_quote_price(t, regular_only=True)),
            lambda: _accept_us_untimed_quote_price(t, _fetch_configured_us_quote_price(t)),
            lambda: _accept_us_untimed_quote_price(t, _fetch_pyth_us_live_price(t)),
            lambda: _accept_us_untimed_quote_price(t, _fetch_cboe_book_price(t)),
        ])

    if after_hours_active:
        non_regular_sources = [
            lambda: _fetch_yahoo_quote(t),
            lambda: _fetch_yf_download_price(t, interval="1m", prepost=True),
            lambda: _fetch_yf_download_price(t, interval="5m", prepost=True),
            lambda: _fetch_robinhood_us_quote(t),
            lambda: _fetch_yahoo_overnight_page_price(t),
        ]
    else:
        non_regular_sources = [lambda: _fetch_yahoo_overnight_page_price(t)]
    if _is_live_priority_us_ticker(t) and after_hours_active:
        non_regular_sources.append(_kis_daytime_price)
    if not after_hours_active:
        non_regular_sources.extend([
            lambda: _fetch_yahoo_quote(t),
            lambda: _fetch_yf_download_price(t, interval="1m", prepost=True),
            lambda: _fetch_yf_download_price(t, interval="5m", prepost=True),
            lambda: _fetch_robinhood_us_quote(t),
        ])
    if not _is_live_priority_us_ticker(t) or not after_hours_active:
        non_regular_sources.append(_kis_daytime_price)
    non_regular_sources.extend([
        lambda: _accept_us_untimed_quote_price(t, _fetch_configured_us_quote_price(t)),
        lambda: _accept_us_untimed_quote_price(t, _fetch_pyth_us_live_price(t)),
        lambda: _accept_us_untimed_quote_price(t, _fetch_cboe_book_price(t)),
        lambda: _accept_us_untimed_quote_price(t, _fetch_kis_us_quote_price(t, regular_only=True)),
    ])
    return _first_price(non_regular_sources)


def _fetch_live_priority_us_price(ticker: str) -> float:
    """Backward-compatible wrapper for RAM-style live-priority tickers."""
    if not _is_live_priority_us_ticker(ticker):
        return 0.0
    return _fetch_us_realtime_price(ticker)


def _fetch_cboe_book_price(ticker: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0

    headers = dict(_YQ_HEADERS)
    headers["Referer"] = f"https://www.cboe.com/us/equities/market_statistics/book/{urllib.parse.quote(t)}/"
    best_time = ""
    best_price = 0.0
    for market in ("edgx", "bzx", "byx", "edga"):
        try:
            url = f"https://www.cboe.com/{market}/book/{urllib.parse.quote(t)}/data/"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                payload = json.loads(resp.read())
            data = (payload or {}).get("data") or {}
            trades = data.get("trades") or []
            if trades:
                trade = trades[0]
                trade_time = str(trade[0] if len(trade) > 0 else "")
                price = float(str(trade[2] if len(trade) > 2 else 0).replace(",", ""))
                if price > 0 and trade_time >= best_time:
                    best_time = trade_time
                    best_price = price
                    continue
            price = float(str(data.get("last") or 0).replace(",", ""))
            if price > 0 and not best_price:
                best_price = price
        except Exception:
            continue
    return best_price if best_price > 0 else 0.0


def _fetch_robinhood_us_quote(ticker: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0
    try:
        url = f"https://api.robinhood.com/marketdata/quotes/{urllib.parse.quote(t)}/"
        headers = dict(_YQ_HEADERS)
        headers["Referer"] = "https://robinhood.com/"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        candidates = (
            ("last_non_reg_trade_price", "venue_last_non_reg_trade_time"),
            ("last_extended_hours_trade_price", "venue_last_non_reg_trade_time"),
            ("ask_price", "venue_ask_time"),
            ("bid_price", "venue_bid_time"),
            ("last_trade_price", "venue_last_trade_time"),
        )
        for price_key, time_key in candidates:
            price = data.get(price_key)
            ts = _parse_epoch(data.get(time_key))
            try:
                price = float(price)
            except Exception:
                price = 0.0
            if price > 0 and ts and _is_recent_epoch(ts):
                return price
    except Exception:
        pass
    return 0.0


def _extract_yahoo_overnight_price_from_html(text: str, ticker: str) -> float:
    """Reject recommendation/sidebar quotes belonging to another symbol."""
    from stock_lab_core.overnight_quote import extract_overnight_quote

    return extract_overnight_quote(text, normalize_price_lookup_key(ticker), _is_recent_epoch)


@timed_call("prices")
@_limit_overnight_quote
def _fetch_yahoo_overnight_page_price(ticker: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0
    try:
        url = f"https://finance.yahoo.com/quote/{urllib.parse.quote(t)}/"
        headers = dict(_YQ_HEADERS)
        headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        headers["Accept-Encoding"] = "gzip"
        req = urllib.request.Request(url, headers=headers)
        _quote_transport_event("yahoo_overnight", "request")
        with urllib.request.urlopen(req, timeout=8) as resp:
            _quote_transport_event("yahoo_overnight", "response")
            text = read_quote_html(resp, provider="yahoo_overnight")
        return _extract_yahoo_overnight_price_from_html(text, t)
    except Exception as exc:
        _quote_transport_event("yahoo_overnight", "error", exc)
        pass
    return 0.0


def _candle_session(meta, timestamp) -> str:
    """Use only this response's nonoverlapping supplier session intervals."""
    periods = meta.get("currentTradingPeriod") if isinstance(meta, dict) else None
    if not isinstance(periods, dict) or isinstance(timestamp, bool):
        return "unknown"
    try:
        stamp = float(timestamp)
        if not math.isfinite(stamp) or stamp <= 0:
            return "unknown"
        intervals = []
        for session in ("pre", "regular", "post"):
            if session not in periods:
                continue
            period = periods[session]
            if not isinstance(period, dict):
                return "unknown"
            start, end = period.get("start"), period.get("end")
            if isinstance(start, bool) or isinstance(end, bool):
                return "unknown"
            start, end = float(start), float(end)
            if not (math.isfinite(start) and math.isfinite(end) and 0 < start < end):
                return "unknown"
            intervals.append((start, end, session))
        intervals.sort()
        if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
            return "unknown"
        return next((session for start, end, session in intervals if start <= stamp < end), "unknown")
    except (TypeError, ValueError, OverflowError):
        return "unknown"


def _last_candle_close(result: dict, ticker: str = "", source: str = "yahoo_chart") -> float:
    """
    Yahoo v8 chart 응답에서 가장 최근 1분봉 Close 값을 꺼냅니다.
    meta.regularMarketPrice 는 종종 이전 세션 종가를 캐싱하므로 캔들이 더 정확합니다.
    """
    try:
        closes = result["indicators"]["quote"][0].get("close") or []
        # null(None) 제거 후 마지막 값
        stamps = result.get("timestamp") or []
        valid = []
        for idx, close in enumerate(closes):
            if close is None or float(close) <= 0:
                continue
            ts = stamps[idx] if idx < len(stamps) else 0
            if stamps and not _is_recent_epoch(ts):
                continue
            valid.append((close, ts))
        if valid:
            close, ts = valid[-1]
            meta = result.get("meta")
            symbol = meta.get("symbol") if isinstance(meta, dict) else None
            return QuoteObservation(float(close), source=source, symbol=symbol or ticker,
                                    observed_at=ts, session=_candle_session(meta, ts),
                                    timestamp_kind="bar_start")
    except Exception:
        pass
    return 0.0


def fetch_yahoo_display_metadata(ticker: str) -> dict:
    """Fall back to chart identity fields, without inventing sector/industry data."""
    ticker = normalize_price_lookup_key(ticker)
    if not ticker:
        return {}
    _, meta = _fetch_yahoo_chart(ticker, "1d", "5d")
    if not isinstance(meta, dict) or normalize_price_lookup_key(meta.get("symbol")) != ticker:
        return {}
    fields = {key: meta.get(key, "") for key in ("shortName", "longName", "displayName")}
    fields["quoteType"] = meta.get("instrumentType", "")
    return {key: value for key, value in fields.items() if isinstance(value, str) and value.strip()}


@timed_call("prices")
def _fetch_yahoo_chart(ticker: str, interval: str, range_: str) -> tuple[float, dict]:
    """
    Yahoo v8 chart API 단일 호출 — (캔들 마지막 Close, meta 딕셔너리) 반환.
    실패 시 (0.0, {}) 반환. 401/Rate 에러면 (−1.0, {}) 로 블록 신호 전달.
    """
    global _YAHOO_BLOCK_UNTIL
    for host in ("query1", "query2"):
        try:
            url = (
                f"https://{host}.finance.yahoo.com/v8/finance/chart/"
                f"{urllib.parse.quote(ticker)}"
                f"?interval={interval}&range={range_}&includePrePost=true"
            )
            req = urllib.request.Request(url, headers=_YQ_HEADERS)
            _quote_transport_event("yahoo_chart", "request")
            with open_yahoo_chart(req, timeout=6) as resp:
                _quote_transport_event("yahoo_chart", "response")
                data = json.loads(resp.read())
            results = (data.get("chart") or {}).get("result") or []
            if not results:
                continue
            result = results[0]
            meta = result.get("meta", {})
            return _last_candle_close(result, ticker=ticker, source="yahoo_chart"), meta
        except Exception as exc:
            _quote_transport_event("yahoo_chart", "error", exc)
            message = str(exc)
            if "401" in message or "Too Many Requests" in message or "Rate" in message:
                return -1.0, {}
            continue
    return 0.0, {}


@timed_call("prices")
@st.cache_data(ttl=60, show_spinner=False)
def _fetch_yahoo_regular_close_price(ticker: str) -> float:
    t = normalize_price_lookup_key(ticker)
    if not _looks_like_us_equity_ticker(t):
        return 0.0
    for host in ("query1", "query2"):
        try:
            url = (
                f"https://{host}.finance.yahoo.com/v8/finance/chart/"
                f"{urllib.parse.quote(t)}?interval=1d&range=5d&includePrePost=false"
            )
            req = urllib.request.Request(url, headers=_YQ_HEADERS)
            _quote_transport_event("yahoo_regular_close", "request")
            with urllib.request.urlopen(req, timeout=6) as resp:
                _quote_transport_event("yahoo_regular_close", "response")
                data = json.loads(resp.read())
            results = (data.get("chart") or {}).get("result") or []
            if not results:
                continue
            result = results[0]
            from stock_lab_core.yahoo_daily_close import missing_close_quote
            repaired = missing_close_quote(result, t)
            if repaired is not None:
                return repaired
            closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            valid = []
            for close in closes:
                try:
                    price = float(close)
                except Exception:
                    price = 0.0
                if price > 0:
                    valid.append(price)
            if valid:
                return float(valid[-1])
            meta = result.get("meta", {}) or {}
            for key in ("regularMarketPrice", "previousClose", "chartPreviousClose"):
                try:
                    price = float(meta.get(key) or 0)
                except Exception:
                    price = 0.0
                if price > 0:
                    return price
        except Exception as exc:
            _quote_transport_event("yahoo_regular_close", "error", exc)
            continue
    return 0.0


def _repair_us_untimed_quote_scale(price: float, reference_price: float, allowed_deviation: float) -> float:
    if price <= 0 or reference_price <= 0:
        return 0.0
    for factor in (0.1, 0.01, 10.0, 100.0):
        adjusted = price * factor
        if adjusted <= 0:
            continue
        deviation = abs((adjusted / reference_price) - 1.0)
        if deviation <= allowed_deviation:
            return round(float(adjusted), 6)
    return 0.0


def _accept_us_untimed_quote_price(ticker: str, price: float) -> float:
    try:
        price = float(price or 0.0)
    except Exception:
        return 0.0
    if price <= 0:
        return 0.0

    regular_close = _fetch_yahoo_regular_close_price(ticker)
    if regular_close <= 0:
        # 기준가가 막히는 시간대에도 판정 화면은 유지되어야 한다.
        # Yahoo/분봉/장외 가격을 먼저 시도한 뒤의 최후 폴백이므로 여기서는 값을 살린다.
        return price

    allowed_deviation = (
        _US_LEVERAGED_UNTIMED_QUOTE_MAX_CLOSE_DEVIATION
        if _is_live_priority_us_ticker(ticker)
        else _US_UNTIMED_QUOTE_MAX_CLOSE_DEVIATION
    )
    deviation = abs((price / regular_close) - 1.0)
    if deviation <= allowed_deviation:
        return price
    repaired = _repair_us_untimed_quote_scale(price, regular_close, allowed_deviation)
    return repaired if repaired > 0 else 0.0


def _meta_best_price(meta: dict, ticker: str = "", source: str = "yahoo_chart") -> float:
    """meta 필드에서 timestamp 기준 가장 최근 가격을 뽑는다."""
    best_price, best_ts = 0.0, 0
    best_session = "unknown"
    for price_key, time_key, session in (
        ("postMarketPrice",    "postMarketTime", "post"),
        ("preMarketPrice",     "preMarketTime", "pre"),
        ("regularMarketPrice", "regularMarketTime", "regular"),
    ):
        val = meta.get(price_key)
        ts = meta.get(time_key) or 0
        try:
            ts = int(ts)
        except Exception:
            ts = 0
        if val and float(val) > 0 and ts > best_ts and _is_recent_epoch(ts):
            best_price, best_ts = float(val), ts
            best_session = session
    if best_price > 0:
        return QuoteObservation(best_price, source=source, symbol=meta.get("symbol") or ticker,
                                observed_at=best_ts, session=best_session, timestamp_kind="trade")
    for key in ("regularMarketPrice", "currentPrice", "chartPreviousClose"):
        val = meta.get(key)
        if val and float(val) > 0:
            regular = key == "regularMarketPrice"
            return QuoteObservation(float(val), source=source, symbol=meta.get("symbol") or ticker,
                                    observed_at=meta.get("regularMarketTime") if regular else None,
                                    session="regular" if regular else "unknown",
                                    timestamp_kind="trade" if regular else "unknown")
    return 0.0


def _fetch_yahoo_quote(ticker: str) -> float:
    """
    Yahoo Finance chart API 직접 호출 — yfinance SQLite lock 없음.

    우선순위:
      1) 1분봉(range=1d) 캔들의 마지막 Close (timestamp는 봉 시작 시각)
      2) 5분봉(range=2d) 캔들의 마지막 Close  ← 1분봉 데이터 없을 때 재시도
      3) meta.postMarket/preMarket/regularMarketPrice (timestamp 최신 기준)
      4) meta.currentPrice / chartPreviousClose

    query1 실패 시 query2 로 재시도. 401/Rate 에러 시 블록 설정.
    """
    global _YAHOO_BLOCK_UNTIL
    now_ts = pd.Timestamp.now().timestamp()
    if (not _force_live_price_refresh_active()) and now_ts < _YAHOO_BLOCK_UNTIL:
        return 0.0

    # 1) 1분봉 시도
    candle_price, meta = _fetch_yahoo_chart(ticker, "1m", "1d")
    if candle_price == -1.0:
        with _YAHOO_BLOCK_LOCK:
            _YAHOO_BLOCK_UNTIL = max(
                _YAHOO_BLOCK_UNTIL,
                pd.Timestamp.now().timestamp() + _YAHOO_BLOCK_SECONDS,
            )
        return 0.0
    if candle_price > 0:
        return candle_price

    # 2) 1분봉 캔들 없음 → 5분봉(2일치)으로 재시도 (prepost 포함, 추가 지연 없음)
    candle_5m, meta_5m = _fetch_yahoo_chart(ticker, "5m", "2d")
    if candle_5m == -1.0:
        with _YAHOO_BLOCK_LOCK:
            _YAHOO_BLOCK_UNTIL = max(
                _YAHOO_BLOCK_UNTIL,
                pd.Timestamp.now().timestamp() + _YAHOO_BLOCK_SECONDS,
            )
        return 0.0
    if candle_5m > 0:
        return candle_5m

    # 3/4) 캔들 데이터 없음 → meta 필드 폴백 (1분봉 meta 우선, 없으면 5분봉 meta)
    price = _meta_best_price(meta, ticker=ticker) or _meta_best_price(meta_5m, ticker=ticker)
    return price


@timed_call("prices")
def _fetch_yf_fast_info_price(ticker: str) -> float:
    """
    yf.Ticker.fast_info 폴백.

    일부 미국 종목은 fast_info.last_price/currentPrice가 프리마켓 체결가보다
    이전 정규가로 남는 경우가 있어 Yahoo chart 1분봉 뒤에서만 사용한다.
    _YF_LOCK 으로 SQLite tz 캐시 동시 쓰기 방지.
    """
    try:
        with _YF_LOCK:
            fi = yf.Ticker(ticker, **yahoo_session_kwargs()).fast_info
        # fast_info에는 timestamp가 없어 세션 판정이 불안정하다. 최종 폴백용.
        for attr in ("last_price", "post_market_price", "pre_market_price", "regular_market_price"):
            try:
                val = getattr(fi, attr, None)
                if val is not None and float(val) > 0:
                    return float(val)
            except Exception:
                continue
    except Exception:
        pass
    return 0.0


@timed_call("prices")
def _fetch_yf_download_price(ticker: str, interval: str = "5m", prepost: bool = True) -> float:
    """_YF_LOCK 으로 SQLite tz 캐시 동시 쓰기 방지. threads=False 로 내부 병렬 차단."""
    try:
        with _YF_LOCK:
            df = yf.download(
                ticker, period="1d", interval=interval,
                progress=False, prepost=prepost, auto_adjust=False,
                threads=False,
                **yahoo_session_kwargs(),
            )
        price = _latest_recent_close_from_series(extract_download_close_series(df, ticker))
        return price if price > 0 else 0.0
    except Exception:
        return 0.0


def _fetch_price_uncached(ticker: str) -> float:
    """
    캐시 없는 현재가 조회 로직. load_latest_price 와 clear_latest_price_cache 가 공유.

    한국 주식 (.KS/.KQ):
        1차 - 네이버 모바일 API  (장중 실시간에 가까움)
        2차 - pykrx 최근 종가
        3차 - 실패 시 0 반환 (yfinance 지연/오류 로그 방지)

    미국·기타 주식:
        1차 - Pyth 실시간 피드  (지원 종목)
        2차 - Yahoo Finance chart 1분봉 + prepost
        3차 - yfinance 1분봉 + prepost
        4차 - yfinance 5분봉 + prepost
        5차 - yf.fast_info 폴백
        6차 - yfinance 일봉 폴백
    """
    if _is_kr_ticker(ticker):
        price = _fetch_naver_realtime_price(ticker)
        if price > 0:
            return price
        price = _fetch_naver_price(ticker)
        if price > 0:
            return price
        if _force_live_price_refresh_active():
            price = _fetch_yf_download_price(ticker, interval="1m", prepost=True)
            if price > 0:
                return price
            price = _fetch_yf_download_price(ticker, interval="5m", prepost=True)
            if price > 0:
                return price
        price = _fetch_pykrx_latest_close(ticker)
        if price > 0:
            return price
        return 0.0
    else:
        price = _fetch_us_realtime_price(ticker)
        if price > 0:
            return price

        if _us_equity_market_closed_today():
            price = _accept_us_untimed_quote_price(ticker, _fetch_kis_us_quote_price(ticker, regular_only=True))
            if price > 0:
                return price
            price = _fetch_yahoo_regular_close_price(ticker)
            if price > 0:
                return price

        if _us_equity_regular_session_active():
            price = _fetch_yahoo_quote(ticker)
            if price > 0:
                return price
            price = _fetch_yf_download_price(ticker, interval="1m", prepost=True)
            if price > 0:
                return price
            price = _accept_us_untimed_quote_price(ticker, _fetch_kis_us_quote_price(ticker, regular_only=True))
            if price > 0:
                return price
        else:
            after_hours_active = _us_equity_extended_session_active()
            if after_hours_active:
                price = _fetch_yahoo_quote(ticker)
                if price > 0:
                    return price
                price = _fetch_yf_download_price(ticker, interval="1m", prepost=True)
                if price > 0:
                    return price
            price = _fetch_yahoo_overnight_page_price(ticker)
            if price > 0:
                return price
            if _is_live_priority_us_ticker(ticker):
                raw_daytime_price = _fetch_kis_us_quote_price(ticker, daytime_only=True)
                price = _accept_us_untimed_quote_price(ticker, raw_daytime_price)
                if price > 0:
                    return price
            if not after_hours_active:
                price = _fetch_yahoo_quote(ticker)
                if price > 0:
                    return price
                price = _fetch_yf_download_price(ticker, interval="1m", prepost=True)
                if price > 0:
                    return price
            raw_daytime_price = _fetch_kis_us_quote_price(ticker, daytime_only=True)
            price = _accept_us_untimed_quote_price(ticker, raw_daytime_price)
            if price > 0:
                return price
        price = _accept_us_untimed_quote_price(ticker, _fetch_configured_us_quote_price(ticker))
        if price > 0:
            return price
        price = _accept_us_untimed_quote_price(ticker, _fetch_pyth_us_live_price(ticker))
        if price > 0:
            return price
        price = _accept_us_untimed_quote_price(ticker, _fetch_cboe_book_price(ticker))
        if price > 0:
            return price
        # Yahoo Finance 직접 API (SQLite lock 없음, 가장 신뢰성 높음)
        price = _fetch_robinhood_us_quote(ticker)
        if price > 0:
            return price
        price = _fetch_yahoo_quote(ticker)
        if price > 0:
            return price
        price = _fetch_yf_download_price(ticker, interval="1m", prepost=True)
        if price > 0:
            return price
        price = _fetch_yf_download_price(ticker, interval="5m", prepost=True)
        if price > 0:
            return price
        price = _accept_us_untimed_quote_price(ticker, _fetch_kis_us_quote_price(ticker, regular_only=True))
        if price > 0:
            return price
        proxy_price = _estimate_leveraged_target_etf_proxy_price(ticker)
        if proxy_price > 0:
            return proxy_price
        price = _accept_us_untimed_quote_price(ticker, _fetch_yf_fast_info_price(ticker))
        if price > 0:
            return price
        price = _fetch_yahoo_regular_close_price(ticker)
        if price > 0:
            return price

    # 공통 일봉 최종 폴백 (lock + threads=False)
    try:
        with _YF_LOCK:
            df = yf.download(
                ticker, period="5d", interval="1d",
                progress=False, auto_adjust=False, threads=False,
                **yahoo_session_kwargs(),
            )
        if df.empty:
            return 0.0
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.ffill().dropna()
        if df.empty or "Close" not in df.columns:
            return 0.0
        return float(df["Close"].iloc[-1])
    except Exception:
        return 0.0


@_overnight_policy_cache_key
@cache_result(ttl=_LATEST_PRICE_CACHE_TTL_SECONDS, failure_ttl=5, is_success=lambda value: value > 0)
def _load_latest_price_cached(ticker: str, *, overnight_policy=None) -> float:
    """Short TTL cache wrapper. Only successful prices (>0) are cached."""
    token = _SCOPED_QUOTE_USED.set(False)
    try:
        price = _fetch_price_uncached(ticker)
        if _SCOPED_QUOTE_USED.get():
            return _result_cache.UncachedValue(price)
        return price
    finally:
        _SCOPED_QUOTE_USED.reset(token)


@timed_call("prices")
def load_latest_price(ticker: str) -> float:
    """
    단일 종목 현재가 조회 (공개 API, 짧은 TTL).
    실패는 5초만 재시도를 억제하고 정상 가격 캐시와 분리한다.
    """
    # Holdings may use lower case while the watchlist uses upper case.
    # Normalize before the cache boundary so the same quote is fetched once.
    key = normalize_price_lookup_key(ticker)
    price = prefetched_quote(key)
    if price is not None:
        _quote_transport_event("naver_bulk_scope", "hit")
        return price
    return _load_latest_price_cached(key)


def fresh_kr_quote_scope(tickers):
    keys = [normalize_price_lookup_key(t) for t in tickers if _is_kr_ticker(t)]
    return fresh_quote_scope(keys, _fetch_naver_prices_bulk, ttl=_LATEST_PRICE_CACHE_TTL_SECONDS)


@timed_call("prices")
@_overnight_policy_cache_key
@st.cache_data(ttl=_LATEST_PRICE_CACHE_TTL_SECONDS, show_spinner=False)
def load_latest_prices_batch(tickers, *, overnight_policy=None) -> dict:
    """
    여러 종목 현재가 일괄 조회. 짧은 TTL.

    한국 (.KS/.KQ):  네이버 bulk API → 개별 네이버 → pykrx 최근 종가
    미국/기타:       Pyth → Yahoo chart/prepost → yfinance 분봉 → fast_info → 일봉 폴백
    """
    unique_tickers: list[str] = []
    seen: set[str] = set()
    for ticker in tickers or []:
        ticker_value = str(ticker or "").strip()
        key = normalize_price_lookup_key(ticker_value)
        if not key or key in seen:
            continue
        seen.add(key)
        unique_tickers.append(ticker_value)

    if not unique_tickers:
        return {}

    if len(unique_tickers) == 1:
        t = unique_tickers[0]
        return {normalize_price_lookup_key(t): load_latest_price(t)}

    prices: dict[str, float] = {}

    kr_tickers  = [t for t in unique_tickers if _is_kr_ticker(t)]
    us_tickers  = [t for t in unique_tickers if not _is_kr_ticker(t)]

    # ── 한국 주식: 네이버 bulk API ──────────────────────────────────────
    if kr_tickers:
        naver_prices = _fetch_naver_prices_bulk(kr_tickers)
        prices.update(naver_prices)

        # bulk 실패 종목은 개별 네이버 조회
        kr_missing = [t for t in kr_tickers if normalize_price_lookup_key(t) not in prices]
        for t in kr_missing:
            p = _fetch_naver_price(t)
            if p > 0:
                prices[normalize_price_lookup_key(t)] = p

        kr_still_missing = [t for t in kr_tickers if normalize_price_lookup_key(t) not in prices]
        if kr_still_missing and _force_live_price_refresh_active():
            try:
                with _YF_LOCK:
                    data = yf.download(
                        kr_still_missing if len(kr_still_missing) > 1 else kr_still_missing[0],
                        period="1d", interval="1m", prepost=True,
                        progress=False, group_by="ticker", threads=False, auto_adjust=False,
                        **yahoo_session_kwargs(),
                    )
                if data is not None and not data.empty:
                    for t in kr_still_missing:
                        p = get_latest_close_from_series(extract_download_close_series(data, t))
                        if p > 0:
                            prices[normalize_price_lookup_key(t)] = p
            except Exception:
                pass

        # 그래도 없으면 pykrx 최근 종가로 보완한다.
        kr_still_missing = [t for t in kr_tickers if normalize_price_lookup_key(t) not in prices]
        for t in kr_still_missing:
            p = _fetch_pykrx_latest_close(t)
            if p > 0:
                prices[normalize_price_lookup_key(t)] = p

    # ── 미국/기타: Pyth → Yahoo chart → yfinance 분봉 → fast_info 폴백 ──
    if us_tickers:
        regular_session_active = _us_equity_regular_session_active()
        after_hours_active = _us_equity_extended_session_active()
        for t in us_tickers:
            key = normalize_price_lookup_key(t)
            p = _fetch_us_realtime_price(t)
            if p > 0:
                prices[key] = p

        if _us_equity_market_closed_today():
            for t in us_tickers:
                key = normalize_price_lookup_key(t)
                if key in prices:
                    continue
                p = _accept_us_untimed_quote_price(t, _fetch_kis_us_quote_price(t, regular_only=True))
                if p > 0:
                    prices[key] = p
                    continue
                p = _fetch_yahoo_regular_close_price(t)
                if p > 0:
                    prices[key] = p

        for t in us_tickers:
            key = normalize_price_lookup_key(t)
            if key in prices:
                continue
            if regular_session_active:
                p = _fetch_yahoo_quote(t)
                if p > 0:
                    prices[key] = p
                    continue
                p = _fetch_yf_download_price(t, interval="1m", prepost=True)
                if p > 0:
                    prices[key] = p
                    continue
                p = _accept_us_untimed_quote_price(t, _fetch_kis_us_quote_price(t, regular_only=True))
            else:
                if after_hours_active:
                    p = _fetch_yahoo_quote(t)
                    if p > 0:
                        prices[key] = p
                        continue
                    p = _fetch_yf_download_price(t, interval="1m", prepost=True)
                    if p > 0:
                        prices[key] = p
                        continue
                p = _fetch_yahoo_overnight_page_price(t)
                if p > 0:
                    prices[key] = p
                    continue
                if _is_live_priority_us_ticker(t):
                    p = _accept_us_untimed_quote_price(t, _fetch_kis_us_quote_price(t, daytime_only=True))
                    if p > 0:
                        prices[key] = p
                        continue
                if not after_hours_active:
                    p = _fetch_yahoo_quote(t)
                    if p > 0:
                        prices[key] = p
                        continue
                    p = _fetch_yf_download_price(t, interval="1m", prepost=True)
                    if p > 0:
                        prices[key] = p
                        continue
                raw_daytime_price = _fetch_kis_us_quote_price(t, daytime_only=True)
                p = _accept_us_untimed_quote_price(t, raw_daytime_price)
            if p > 0:
                prices[key] = p

        us_live_needed = [t for t in us_tickers if normalize_price_lookup_key(t) not in prices]
        for key, p in _fetch_pyth_us_live_prices_batch(us_live_needed).items():
            accepted = _accept_us_untimed_quote_price(key, p)
            if accepted > 0:
                prices[key] = accepted

        us_cboe_needed = [t for t in us_tickers if normalize_price_lookup_key(t) not in prices]
        for t in us_cboe_needed:
            p = _accept_us_untimed_quote_price(t, _fetch_cboe_book_price(t))
            if p > 0:
                prices[normalize_price_lookup_key(t)] = p

        # 1차: Yahoo Finance 직접 API (캔들 기반 실시간가, SQLite lock 없음)
        us_yahoo_needed = [t for t in us_tickers if normalize_price_lookup_key(t) not in prices]
        for t in us_yahoo_needed:
            p = _fetch_yahoo_quote(t)
            if p > 0:
                prices[normalize_price_lookup_key(t)] = p

        # 2차: Yahoo 직접 실패 종목만 yfinance 5분봉으로 보완
        us_yf_needed = [t for t in us_tickers if normalize_price_lookup_key(t) not in prices]
        if us_yf_needed:
            try:
                with _YF_LOCK:
                    data = yf.download(
                        us_yf_needed if len(us_yf_needed) > 1 else us_yf_needed[0],
                        period="1d", interval="5m", prepost=True,
                        progress=False, group_by="ticker", threads=False, auto_adjust=False,
                        **yahoo_session_kwargs(),
                    )
                if data is not None and not data.empty:
                    for t in us_yf_needed:
                        p = get_latest_close_from_series(extract_download_close_series(data, t))
                        if p > 0:
                            prices[normalize_price_lookup_key(t)] = p
            except Exception:
                pass

        for t in us_tickers:
            key = normalize_price_lookup_key(t)
            proxy_price = _estimate_leveraged_target_etf_proxy_price(t) if key not in prices else 0.0
            if proxy_price > 0:
                prices[key] = proxy_price

        # 3차: 여전히 없는 종목은 fast_info
        us_still_missing = [t for t in us_tickers if normalize_price_lookup_key(t) not in prices]
        for t in us_still_missing:
            p = _accept_us_untimed_quote_price(t, _fetch_yf_fast_info_price(t))
            if p > 0:
                prices[normalize_price_lookup_key(t)] = p

    # ── 공통 일봉 최종 폴백 ────────────────────────────────────────────
    all_missing = [
        t for t in unique_tickers
        if normalize_price_lookup_key(t) not in prices and not _is_kr_ticker(t)
    ]
    if all_missing:
        try:
            with _YF_LOCK:
                fallback = yf.download(
                    all_missing if len(all_missing) > 1 else all_missing[0],
                    period="5d", interval="1d",
                    progress=False, group_by="ticker", threads=False, auto_adjust=False,
                    **yahoo_session_kwargs(),
                )
            if fallback is not None and not fallback.empty:
                for t in all_missing:
                    p = get_latest_close_from_series(extract_download_close_series(fallback, t))
                    if p > 0:
                        prices[normalize_price_lookup_key(t)] = p
        except Exception:
            pass

    return prices


def clear_latest_price_cache():
    global _REALTIME_QUOTE_GENERATION
    _REALTIME_QUOTE_GENERATION = object()
    invalidate_prefetched_quotes()
    for fn in [_load_latest_price_cached, load_latest_prices_batch,
               _load_latest_kr_quotes_batch_cached, _fetch_naver_realtime_quote, _fetch_naver_basic_quote]:
        if hasattr(fn, "clear"):
            fn.clear()


def clear_price_history_cache():
    for fn in [load_price_df, load_price_frames_batch, _fetch_pykrx_ohlcv]:
        if hasattr(fn, "clear"):
            fn.clear()


def clear_selected_price_cache():
    clear_latest_price_cache()
    clear_price_history_cache()


from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)
