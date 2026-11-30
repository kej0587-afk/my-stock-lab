"""Formatting and lightweight conversion helpers for Stock Lab.

This module is intentionally limited to pure helpers. It should not import
Streamlit, Supabase, yfinance, or scoring code.
"""

import html
import math
import re

import pandas as pd

from stock_lab_core.security_identity import verified_listing


def format_currency(val, ticker):
    if pd.isna(val):
        return "-"
    if is_kr_listed(ticker):
        return f"₩{int(val):,}"
    return f"${val:,.2f}"


def format_rr_ratio(value):
    """Keep display rounding from crossing the minimum execution threshold."""
    number = clean_float(value, math.nan)
    if not math.isfinite(number):
        return "-"
    text = f"{number:.2f}"
    if 0 < number < 1 and text == "1.00":
        precise = f"{number:.4f}"
        return precise if float(precise) < 1 else "<1.00"
    return text


def escape_html_value(value):
    return html.escape(str(value or ""))


def format_zoned_timestamp(value):
    """Format known instants only; do not invent a timezone for naive values."""
    if value is None or not pd.api.types.is_scalar(value) or pd.isna(value):
        return "미확인"
    original = str(value).strip()
    if not original or original.endswith(" KST"):
        return original or "미확인"
    try:
        stamp = pd.Timestamp(value)
        if pd.notna(stamp) and stamp.tzinfo is not None:
            return stamp.tz_convert("Asia/Seoul").strftime("%Y-%m-%d %H:%M:%S KST")
    except (TypeError, ValueError):
        pass
    return original


def normalize_text(x):
    return str(x).strip().lower()


SEARCH_TICKER_PREFIXES = ("탐색:", "탐색：", "탐색", "SEARCH:", "SEARCH：")


def strip_search_prefix(value):
    text = str(value or "").strip()
    upper = text.upper()
    for prefix in SEARCH_TICKER_PREFIXES:
        if upper.startswith(prefix.upper()):
            text = text[len(prefix):].strip()
            break
    return text.lstrip(":：").strip()


def sanitize_ticker_value(t):
    return strip_search_prefix(t).upper().replace(" ", "")


def normalize_ticker(t):
    return re.sub(r"\.(ks|kq)$", "", sanitize_ticker_value(t).lower())


def parse_num(v):
    try:
        if v is None or pd.isna(v):
            return 0.0
    except (TypeError, ValueError):
        pass
    s = str(v).replace(",", "").replace("%", "").replace("₩", "").replace("$", "").strip()
    if s == "":
        return 0.0
    parsed = pd.to_numeric(s, errors="coerce")
    return 0.0 if pd.isna(parsed) else parsed


def finite_num(value) -> bool:
    """Return True when value can be treated as a finite numeric scalar."""
    try:
        if value is None or pd.isna(value):
            return False
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def report_num(value, default=0.0):
    """Parse a scalar for report rendering, preserving the app's legacy fallback."""
    try:
        return clean_float(value, default)
    except (TypeError, ValueError, OverflowError):
        try:
            return float(value)
        except (TypeError, ValueError, OverflowError):
            return default


def format_report_money(value):
    number = report_num(value, math.nan)
    return "-" if not math.isfinite(number) else f"{number:,.0f}원"


def format_report_pct(value, digits=2):
    number = report_num(value, math.nan)
    return "-" if not math.isfinite(number) else f"{number:.{digits}f}%"


def format_report_ratio(value, digits=2):
    number = report_num(value, math.nan)
    return "-" if not math.isfinite(number) else f"{number:.{digits}f}"


def format_report_price(value):
    number = report_num(value, math.nan)
    return "-" if not math.isfinite(number) else f"{number:,.2f}"


def clean_float(value, default=0.0):
    try:
        if value is None or pd.isna(value) or str(value).strip() == "":
            return float(default)
        parsed = float(str(value).replace(",", ""))
        return parsed if math.isfinite(parsed) else float(default)
    except Exception:
        return float(default)


def clean_int(value, default=None):
    try:
        if value is None or pd.isna(value) or str(value).strip() == "":
            return default
        return int(float(value))
    except Exception:
        return default


def clean_bool(value):
    try:
        if value is None or pd.isna(value):
            return False
    except Exception:
        pass
    if isinstance(value, str):
        return value.strip().lower() in ["true", "1", "yes", "y", "t"]
    return bool(value)


def dataframe_from_rows(rows, columns):
    if isinstance(rows, pd.DataFrame):
        df = rows.copy()
    else:
        df = pd.DataFrame(rows or [])
    for col in columns:
        if col not in df.columns:
            df[col] = None
    return df[columns]


def clean_symbol(ticker: str) -> str:
    """티커에서 .KS / .KQ 접미사를 제거하고 대문자로 반환. '005930.KS' → '005930'"""
    return re.sub(r"\.(KS|KQ)$", "", sanitize_ticker_value(ticker), flags=re.IGNORECASE)


def is_kr_code_like(ticker: str) -> bool:
    """6자리 숫자/영숫자 KRX 코드 판별. 예: 005930, 0167A0, 0117V0."""
    text = sanitize_ticker_value(ticker)
    symbol = re.sub(r"\.(KS|KQ)$", "", text, flags=re.IGNORECASE)
    return len(symbol) == 6 and symbol[0].isdigit() and symbol.isalnum()


def ensure_kr_suffix_if_code(ticker: str, market_suffix: str = ".KS") -> str:
    """KRX 6자리 코드에 거래소 접미사가 없으면 기본 .KS/.KQ를 붙인다."""
    text = verified_listing(sanitize_ticker_value(ticker))
    if not text or text.endswith((".KS", ".KQ")):
        return text
    suffix = ".KQ" if str(market_suffix or "").upper().endswith(".KQ") else ".KS"
    return f"{text}{suffix}" if is_kr_code_like(text) else text


def is_ticker_like_text(value) -> bool:
    """문자열이 종목 코드처럼 생겼는지 판별 (6자리 숫자, .KS/.KQ 접미사, 영문 심볼 등)."""
    text = sanitize_ticker_value(value)
    symbol = text.replace(".KS", "").replace(".KQ", "")
    return bool(symbol) and (
        symbol.isdigit()
        or text.endswith((".KS", ".KQ"))
        or (symbol.isascii() and symbol.replace(".", "").isalnum() and " " not in str(value or ""))
    )


def is_kr_listed(ticker: str) -> bool:
    """KRX 상장 종목인지 확인 (.KS/.KQ 또는 6자리 숫자/영숫자 KRX 코드)."""
    text = sanitize_ticker_value(ticker)
    return text.endswith((".KS", ".KQ")) or is_kr_code_like(text)


def normalize_bucket(value) -> str:
    """포트폴리오 버킷값을 정규화. 알 수 없는 값은 'core'로 폴백."""
    raw = str(value or "").strip().lower()
    if raw in ["core", "swing", "reserve", "cash", "leverage"]:
        return raw
    return "core"

