"""Market memo parser for the Today Check tab.

The parser intentionally treats pasted market notes as unverified input.  It
extracts sector tone, source-check flags, and portfolio/watchlist links without
calling external services.
"""

from __future__ import annotations

import re
import math
import textwrap
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from stock_lab_core.report_build import register_loaded_source, report_footer

register_loaded_source(__name__, __file__)

from stock_lab_core.report_evidence import (
    curate_news, macro_components, macro_stress, report_sections,
)


@dataclass(frozen=True)
class MemoCategoryRule:
    name: str
    keywords: tuple[str, ...]
    exposure_keywords: tuple[str, ...] = ()


MARKET_MEMO_CATEGORY_RULES: tuple[MemoCategoryRule, ...] = (
    MemoCategoryRule(
        "반도체/AI",
        (
            "반도체", "ai", "nvidia", "nvda", "micron", "mu", "hbm", "openai",
            "deepseek", "eml", "cw 레이저", "coherent", "marvell", "마벨",
            "soxl", "soxx", "smh", "sandisk", "sndk", "crdo", "alab",
            "dram", "memory chip", "cxmt", "chinese memory", "ai compute",
            "excess compute", "surplus compute", "meta compute", "cloud capacity",
            "coreweave", "nebius",
        ),
        (
            "반도체", "ai", "semiconductor", "soxl", "soxx", "smh", "nvda",
            "mu", "mrvl", "sndk", "crdo", "alab", "tsm", "amd", "avgo",
            "asml", "amzn", "0167a0", "396500", "139260", "005930", "000660",
            "dram", "ram", "memory", "cxmt", "meta compute", "cloud capacity",
        ),
    ),
    MemoCategoryRule(
        "지정학",
        ("이란", "휴전", "평화", "양해각서", "대만", "필리핀", "미얀마", "우크라이나", "중동", "호르무즈"),
        ("방산", "defense", "uranium", "oil", "유가", "에너지"),
    ),
    MemoCategoryRule(
        "매크로",
        (
            "산업생산", "소매판매", "실업률", "고정자산", "rba", "boj",
            "기준금리", "인플레이션", "역레포", "인민은행", "pboC".lower(),
        ),
        ("macro", "금리", "채권", "tlt", "ief", "달러", "환율"),
    ),
    MemoCategoryRule(
        "에너지",
        ("에너지", "t1 energy", "pemex", "유가", "원유", "천연가스", "opec", "역레포"),
        ("energy", "oil", "gas", "xle", "에너지", "원유", "유가"),
    ),
    MemoCategoryRule(
        "우주/항공",
        ("spacex", "spcx", "우주", "항공", "스타링크", "위성", "레이저 링크"),
        ("space", "우주", "항공", "arkx", "ita", "spcx"),
    ),
    MemoCategoryRule(
        "소비/중국",
        ("알리바바", "baba", "홍콩", "중국", "소매판매", "소비", "위안"),
        ("china", "중국", "baba", "kweb", "fxi", "소비"),
    ),
    MemoCategoryRule(
        "외환/금리",
        ("달러", "엔", "위안", "국채", "10년물", "20년물", "30년물", "금리", "환율", "호주 달러"),
        ("금리", "채권", "달러", "환율", "tlt", "ief", "uup", "yen", "jpy"),
    ),
    MemoCategoryRule(
        "금융·은행",
        ("은행", "금융", "모건스탠리", "cftc", "트러스트", "거래 금지", "금융주"),
        ("bank", "financial", "xlf", "은행", "금융"),
    ),
    MemoCategoryRule(
        "암호화폐",
        ("비트코인", "이더리움", "bitcoin", "ethereum", "crypto", "코인", "가상자산"),
        ("bitcoin", "ethereum", "crypto", "btc", "eth", "코인", "가상자산"),
    ),
    MemoCategoryRule(
        "건설·인프라",
        ("건설", "인프라", "철도", "현대로템", "유지보수", "수주", "계약"),
        ("construction", "infrastructure", "rail", "철도", "건설", "인프라"),
    ),
    MemoCategoryRule(
        "조선/해운",
        ("조선", "해운", "선주", "호르무즈", "해협", "운임"),
        ("조선", "해운", "ship", "shipping", "운임"),
    ),
    MemoCategoryRule(
        "철강/소재",
        ("철강", "소재", "탄소 국경", "cbam", "수출 비용"),
        ("철강", "소재", "steel", "materials", "xme", "xle"),
    ),
    MemoCategoryRule(
        "규제/정책",
        ("규제", "정책", "당국", "조사", "기준 맞춤", "eu 기준", "탄소 국경"),
        ("규제", "정책", "은행", "보험", "금융"),
    ),
)


TICKER_ALIAS_MAP: dict[str, tuple[str, ...]] = {
    "NVDA": ("NVDA", "NVIDIA", "엔비디아"),
    "MU": ("MU", "MICRON", "마이크론"),
    "MRVL": ("MRVL", "MARVELL", "마벨"),
    "SNDK": ("SNDK", "SANDISK", "샌디스크"),
    "CRDO": ("CRDO", "CREDO", "크레도"),
    "ALAB": ("ALAB", "ASTERA", "아스테라"),
    "SOXL": ("SOXL",),
    "SOXX": ("SOXX",),
    "SMH": ("SMH",),
    "DRAM": ("DRAM", "ROUNDHILL MEMORY ETF", "메모리 ETF"),
    "RAM": ("RAM", "ROUNDHILL T-REX", "DRAM 2배"),
    "AAPL": ("AAPL", "APPLE", "애플"),
    "AMD": ("AMD",),
    "AVGO": ("AVGO", "BROADCOM", "브로드컴"),
    "TSM": ("TSM", "TSMC"),
    "ASML": ("ASML",),
    "AMAT": ("AMAT", "APPLIED MATERIALS"),
    "INTC": ("INTC", "INTEL", "인텔"),
    "META": ("META", "메타", "FACEBOOK"),
    "LRCX": ("LRCX", "LAM RESEARCH"),
    "KLAC": ("KLAC", "KLA"),
    "COHR": ("COHR", "COHERENT", "코히런트"),
    "LITE": ("LITE", "LUMENTUM", "루멘텀"),
    "BABA": ("BABA", "ALIBABA", "알리바바"),
    "BTC": ("BTC", "BITCOIN", "비트코인"),
    "ETH": ("ETH", "ETHEREUM", "이더리움"),
    "TE": ("TE", "T1 ENERGY"),
    "SPCX": ("SPCX", "SPACEX", "SPACE X", "스페이스X"),
    "0167A0.KS": ("0167A0", "SOL AI 반도체", "SOL AI 반도체 TOP2"),
    "005930.KS": ("005930", "삼성전자"),
    "000660.KS": ("000660", "SK하이닉스", "하이닉스"),
    "064350.KS": ("064350", "현대로템", "HYUNDAI ROTEM"),
}


DISPLAY_NAME_OVERRIDES: dict[str, str] = {
    "CIBR": "사이버보안 ETF",
    "CRWD": "크라우드스트라이크",
    "PANW": "팔로알토 네트웍스",
    "TSM": "TSMC",
    "000660.KS": "SK하이닉스",
    "064350.KS": "현대로템",
    "069500.KS": "KODEX 200",
    "379800.KS": "S&P500",
    "379810.KS": "나스닥",
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
}


POSITIVE_KEYWORDS = (
    "강세", "상승", "초과", "확보", "선점", "완료", "유지", "해소", "호재",
    "수요", "돌파", "환영", "개선", "확대", "장기 계약", "공급 계약",
)

SEVERE_BEARISH_NEWS_KEYWORDS = (
    "party may be over", "party is over", "party over",
    "craters", "cratered", "crater",
    "crumbles", "crumble", "bloodbath",
    "selloff", "sell-off", "plunges", "plunge", "tumbles", "tumble",
    "bubble burst", "bubble pops", "bubble",
    "excess ai compute", "excess compute", "surplus compute", "surplus computing",
    "surplus cloud", "offload surplus", "selling excess", "sell excess",
    "overcapacity", "oversupply", "meta compute",
    "blacklisted cxmt", "cxmt", "chinese memory chips", "chinese memory",
    "거품 터지", "거품", "폭락", "붕괴", "투매",
)

NEGATIVE_KEYWORDS = (
    "하락", "감소", "미달", "약세", "사고", "조사", "비용 상승", "위험",
    "보류", "제한", "압력", "불확실", "악화", "버블", "인플레이션 고점",
    "이탈", "매도세", "급락", "추격 금지", "추격금지",
    *SEVERE_BEARISH_NEWS_KEYWORDS,
)
CAUTION_KEYWORDS = (
    "밈", "콜옵션", "yolo", "야간거래", "급증", "논의", "예정", "계획",
    "전자 서명", "ipo", "투자 라운드", "기업 가치", "채권 발행", "양해각서",
)
SOURCE_CHECK_KEYWORDS = (
    "밈", "콜옵션", "yolo", "야간거래", "전자 서명", "예정", "논의", "계획",
    "투자 라운드", "기업 가치", "ipo", "채권 발행", "비상장", "휴전",
)

LEVERAGED_TICKERS = {
    "TQQQ", "QLD", "SOXL", "TECL", "UPRO", "SSO", "FNGU", "BULZ",
    "NVDL", "TSLL", "USD", "423920.KS", "494310.KS",
}
INVERSE_TICKERS = {
    "SOXS", "SQQQ", "SPXU", "SH", "PSQ", "DOG", "SDOW", "TECS",
    "SARK", "BITI", "SBIT", "KOLD", "DRV", "FAZ", "LABD",
}
GROWTH_ROTATION_TICKERS = {"^IXIC", "^NDX", "QQQ", "QQQM", "XLK", "SOXX", "SMH", "SOXL", "DRAM", "RAM", "TQQQ", "QLD"}
VALUE_DEFENSIVE_ROTATION_TICKERS = {"^DJI", "DIA", "XLI", "XLF", "XLP", "XLU"}
KR_MARKET_ROTATION_TICKERS = {"^KS11", "^KQ11", "069500.KS", "229200.KS"}
US_MARKET_ROTATION_TICKERS = {"^GSPC", "^IXIC", "^NDX", "^DJI", "SPY", "VOO", "IVV", "QQQ", "QQQM", "DIA"}
INDEX_ROTATION_TICKERS = GROWTH_ROTATION_TICKERS | VALUE_DEFENSIVE_ROTATION_TICKERS | {
    *US_MARKET_ROTATION_TICKERS, *KR_MARKET_ROTATION_TICKERS,
}
SEMI_NEWS_CONTEXT_TERMS = (
    "반도체", "semiconductor", "ai", "hbm", "memory", "dram",
    "soxl", "soxx", "smh", "nvda", "nvidia", "micron", "mu",
    "tsm", "tsmc", "amd", "marvell", "mrvl", "sandisk", "sndk",
    "ram", "aapl", "apple", "cxmt", "meta", "meta compute",
    "excess compute", "surplus compute", "cloud capacity", "coreweave", "nebius",
)


def _norm(text: object) -> str:
    return str(text or "").strip()


def _lower(text: object) -> str:
    return _norm(text).lower()


def _display_asset_name(name: object, ticker: object = "") -> str:
    raw = _norm(name)
    ticker_norm = _norm(ticker).upper()
    if ticker_norm in DISPLAY_NAME_OVERRIDES:
        return DISPLAY_NAME_OVERRIDES[ticker_norm]
    raw = re.sub(r"\s+", " ", raw).strip(" \t\r\n-–—:;,，、")
    raw = re.sub(r"\b(Co\.,?\s*Ltd\.?|Corporation|Corp\.?|Inc\.?|Incorporated|Limited|PLC|LLC)\b\.?", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s+", " ", raw).strip(" \t\r\n-–—:;,，、")
    low = raw.lower()
    if "taiwan semiconductor manufactur" in low:
        return "TSMC"
    if low.startswith("kodex "):
        return "KODEX " + raw[6:]
    if low.startswith("tiger "):
        return "TIGER " + raw[6:]
    return raw


def _asset_item_label(name: object, ticker: object = "") -> str:
    ticker_text = _norm(ticker)
    display_name = _display_asset_name(name, ticker_text)
    if display_name and ticker_text:
        return f"{display_name}({ticker_text})"
    return display_name or ticker_text or "-"


def _memo_news_key(title: object, publisher: object = "", link: object = "") -> str:
    link_key = re.sub(r"[#?].*$", "", _lower(link))
    if link_key and link_key not in {"#", "nan", "none"}:
        return "link:" + link_key[:180]
    text = re.sub(r"\s+", " ", _norm(title))
    pub = _norm(publisher)
    if pub:
        text = re.sub(rf"\s+-\s+{re.escape(pub)}$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+-\s+[^-]{2,80}$", "", text)
    return "title:" + re.sub(r"\W+", "", text.lower())[:160]


def _row_news_key(row: dict) -> str:
    return _memo_news_key(
        row.get("title") or row.get("제목"),
        row.get("publisher") or row.get("source") or row.get("출처"),
        row.get("link") or row.get("링크"),
    )


def _headline_sentiment_override(title: object, current: object = "") -> str:
    sentiment = _norm(current)
    text = _lower(title)
    if not text:
        return sentiment
    severe_negative = any(term in text for term in SEVERE_BEARISH_NEWS_KEYWORDS)
    positive_move = (
        re.search(
            r"(?<![a-z0-9])(stock is up|is up today|moved up|hit a new high|hits a new high|new high|record high|52-week high|all-time high|rises|rose|jumps|jumped|surges|surged|gains|gained|up\s+\d+(?:\.\d+)?%)",
            text,
        )
        or any(term in text for term in ("신고가", "주가 상승", "상승 이유", "급등 이유", "강세", "급등", "올랐"))
    )
    negative_move = (
        re.search(
            r"(?<![a-z0-9])(moved down|falls|fell|drops|dropped|declines|declined|plunges|plunged|down\s+\d+(?:\.\d+)?%)",
            text,
        )
        or any(term in text for term in ("주가 하락", "하락 이유", "급락 이유", "약세", "급락", "내렸"))
    )
    if positive_move and not severe_negative:
        return "호재"
    if negative_move and not positive_move:
        return "악재"
    return sentiment


def _strip_memo_line(line: str) -> str:
    line = re.sub(r"^[\s>*•\-–—·]+", "", _norm(line))
    line = re.sub(r"^[^\w가-힣$%]+", "", line)
    return line.strip()


def split_market_memo_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in _norm(text).splitlines():
        line = _strip_memo_line(raw)
        if not line:
            continue
        if set(line) <= {"━", "-", "─", " "}:
            continue
        if line in {"시황", "종목"}:
            continue
        if "양봉업자 뉴스픽" in line:
            continue
        lines.append(line)
    return lines


def _category_from_heading(line: str) -> str:
    low = _lower(line)
    for rule in MARKET_MEMO_CATEGORY_RULES:
        if rule.name.lower() in low:
            return rule.name
        if any(kw.lower() == low for kw in rule.keywords):
            return rule.name
    return ""


def categorize_market_memo_line(line: str, current_category: str = "") -> str:
    heading = _category_from_heading(line)
    if heading:
        return heading
    low = _lower(line)
    scores: dict[str, int] = {}
    for rule in MARKET_MEMO_CATEGORY_RULES:
        hit = sum(1 for kw in rule.keywords if kw and kw.lower() in low)
        if hit:
            scores[rule.name] = hit
    if scores:
        return max(scores, key=scores.get)
    return current_category or "기타"


CONTEXT_SENSITIVE_POSITIVES = {"상승", "초과", "유지", "확대"}


def _contextual_score_adjustment(line: str, category: str = "") -> int:
    low = _lower(line)
    category = _norm(category)
    adj = 0

    if category in {"매크로", "외환/금리"}:
        if any(term in low for term in ("ppi", "cpi", "생산자물가", "소비자물가", "인플레이션", "물가")):
            if any(term in low for term in ("상승", "상회", "초과", "목표치 상회")):
                adj -= 1
            if any(term in low for term in ("하회", "둔화", "낮아", "완화")):
                adj += 1
        if any(term in low for term in ("boj", "연준", "fomc", "fed", "금리", "달러", "환율")):
            if any(term in low for term in ("금리인상", "금리 인상", "인상 기조", "인상 가능", "매파", "긴축", "달러 강세", "환율 상승")):
                adj -= 2
            if any(term in low for term in ("인하 기대", "동결", "완화", "rate-hike expectations fade")):
                adj += 1
        if "소매판매" in low and any(term in low for term in ("상승", "초과", "상회")):
            adj += 1

    if category == "에너지":
        if any(term in low for term in ("유가", "wti", "원유", "oil")) and any(term in low for term in ("하락", "하락세", "내림")):
            adj -= 1
        if any(term in low for term in ("생산량 확대", "생산 확대", "공급 확대", "opec+", "로스네프트")):
            adj -= 1
        if any(term in low for term in ("공급 차질", "감산", "제재", "호르무즈 폐쇄")):
            adj += 1

    if category == "지정학":
        if any(term in low for term in ("평화", "휴전", "합의", "ceasefire", "risks ease")):
            adj += 1
        if any(term in low for term in ("제재", "전쟁", "공격", "긴장", "봉쇄", "폐쇄", "위험", "연장")):
            adj -= 1

    return adj


def score_market_memo_line(line: str, category: str = "") -> tuple[int, list[str]]:
    low = _lower(line)
    pos = [kw for kw in POSITIVE_KEYWORDS if kw in low]
    neg = [kw for kw in NEGATIVE_KEYWORDS if kw in low]
    caution = [kw for kw in CAUTION_KEYWORDS if kw in low]
    if category in {"매크로", "외환/금리", "에너지", "지정학"}:
        pos = [kw for kw in pos if kw not in CONTEXT_SENSITIVE_POSITIVES]
    score = len(pos) - len(neg)
    score += _contextual_score_adjustment(line, category)
    if caution and score > 1:
        score -= 1
    tags = []
    if pos or score > 0:
        tags.append("호재")
    if neg or score < 0:
        tags.append("악재")
    if caution:
        tags.append("과열/확인")
    return score, tags


def _tone_from_score(score: float, caution_count: int = 0) -> str:
    if score >= 2:
        return "호재 우위" if caution_count < 2 else "호재+과열"
    if score <= -2:
        return "악재 우위"
    if caution_count >= 2:
        return "확인 필요"
    if score > 0:
        return "소폭 호재"
    if score < 0:
        return "소폭 부담"
    return "혼조"


def _contains_alias(line: str, alias: str) -> bool:
    alias = _norm(alias)
    if not alias:
        return False
    low = _lower(line)
    alias_low = alias.lower()
    if re.fullmatch(r"[A-Za-z0-9.]{1,12}", alias):
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(alias_low)}(?![A-Za-z0-9])", low) is not None
    return alias_low in low


def _mentioned_tickers(line: str, extra_aliases: dict[str, tuple[str, ...]] | None = None) -> list[str]:
    aliases: dict[str, tuple[str, ...]] = dict(TICKER_ALIAS_MAP)
    if extra_aliases:
        aliases.update(extra_aliases)
    found: list[str] = []
    for ticker, names in aliases.items():
        if any(_contains_alias(line, alias) for alias in names):
            found.append(ticker)
    return found


def _source_check_reason(line: str) -> str:
    low = _lower(line)
    reasons = []
    if any(kw in low for kw in ("밈", "콜옵션", "yolo", "야간거래", "급증")):
        reasons.append("수급/심리성 재료")
    if any(kw in low for kw in ("예정", "논의", "계획", "전자 서명", "양해각서", "휴전")):
        reasons.append("확정 전 이벤트")
    if any(kw in low for kw in ("openai", "deepseek", "spacex", "기업 가치", "투자 라운드", "ipo")):
        reasons.append("비상장/출처 확인 필요")
    if any(kw in low for kw in ("채권 발행", "기준금리", "국채", "인민은행", "rba", "boj")):
        reasons.append("매크로/금리 수치 확인")
    if re.search(r"(\d+\.?\d*)\s*(억|조|bp|%|달러|위안)", line):
        reasons.append("숫자 데이터 확인")
    return " · ".join(dict.fromkeys(reasons)) or "출처 확인 필요"


def _iter_table_rows(table, limit: int | None = 5) -> list[dict]:
    if table is None:
        return []
    try:
        if hasattr(table, "empty") and table.empty:
            return []
        if hasattr(table, "head") and hasattr(table, "iterrows"):
            selected = table if limit is None else table.head(limit)
            return [row.to_dict() for _, row in selected.iterrows()]
    except Exception:
        return []
    if isinstance(table, dict):
        return [table]
    rows = []
    try:
        for item in list(table)[:limit]:
            rows.append(dict(item) if isinstance(item, dict) else {"value": item})
    except Exception:
        return []
    return rows


def _bearish_news_pressure(market_news_rows=None, news_rows=None) -> dict:
    hits: list[str] = []
    for rows in (market_news_rows, news_rows):
        for row in _iter_table_rows(rows, limit=80):
            title = _norm(row.get("title") or row.get("제목") or row.get("headline"))
            sentiment = _norm(row.get("sentiment") or row.get("감성"))
            category = _norm(row.get("market_category") or row.get("category") or row.get("분류"))
            ticker = _norm(row.get("ticker") or row.get("티커"))
            name = _norm(row.get("name") or row.get("종목명"))
            text = _lower(" ".join(x for x in (title, sentiment, category, ticker, name) if x))
            if not text:
                continue
            if (
                any(term in text for term in SEVERE_BEARISH_NEWS_KEYWORDS)
                and any(term in text for term in SEMI_NEWS_CONTEXT_TERMS)
            ):
                hits.append(title or category or "악재성 뉴스")
    return {"count": len(hits), "sample": hits[0] if hits else ""}


def _fmt_auto_pct(value) -> str:
    try:
        number = float(value)
    except Exception:
        return "-"
    if not (number == number):
        return "-"
    pct = number * 100
    return f"{pct:+.1f}%"


def _fmt_macro_chg_pct(value) -> str:
    try:
        number = float(value)
    except Exception:
        return "-"
    if not (number == number):
        return "-"
    return f"{number:+.1f}%"


def _fmt_auto_num(value, digits: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        return "-"
    if not (number == number):
        return "-"
    return f"{number:,.{digits}f}"


def _safe_float(value, default: float | None = None) -> float | None:
    try:
        number = float(value)
    except Exception:
        return default
    return number if number == number else default


def _flow_row_label(row: dict) -> str:
    name = _norm(row.get("섹터") or row.get("테마") or row.get("하위테마") or row.get("ETF 이름") or row.get("종목명"))
    ticker = _norm(row.get("Ticker") or row.get("티커"))
    return _asset_item_label(name, ticker)


def _flow_value(row: dict, key: str, default: float = 0.0) -> float:
    try:
        value = float(row.get(key, default))
    except Exception:
        return default
    return value if value == value else default


def _flow_score_value(row: dict, score_col: str = "돈흐름점수") -> float:
    return _flow_value(row, score_col, _flow_value(row, "돈흐름점수", _flow_value(row, "테마돈흐름점수")))


def _rankable_flow_rows(table, score_col="돈흐름점수") -> tuple[list[dict], int]:
    """Filter only the memo's medium-term ranking, never trading calculations."""
    rows = _iter_table_rows(table, limit=None)
    valid = []
    for row in rows:
        values = [_safe_float(row.get(key)) for key in (score_col, "3개월수익률")]
        if all(value is not None and math.isfinite(value) for value in values):
            valid.append(row)
    return valid, len(rows) - len(valid)


def _flow_state_hint(state: str) -> str:
    if "과열" in state:
        return "상단권/추격위험"
    if "강세 가속" in state:
        return "3M+·가속+"
    if "주도 유지" in state:
        return "3M·6M 동반+"
    if "신규 유입" in state:
        return "3M+·가속+"
    if "둔화" in state:
        return "중기 둔화"
    if "급락" in state:
        return "3M-·가속-"
    if "소외" in state:
        return "3M·6M 동반-"
    if "급반등" in state:
        return "저점권 반등"
    return ""


def _flow_divergence_note(row: dict, score_col: str = "돈흐름점수") -> str:
    ret_3m = _flow_value(row, "3개월수익률")
    score = _flow_score_value(row, score_col)
    if ret_3m >= 0.05 and score <= 0:
        return "다이버전스 가격↑·돈흐름↓"
    if ret_3m <= -0.03 and score > 0:
        return "다이버전스 가격↓·돈흐름+"
    return ""


def _flow_action_phrase(row: dict) -> str:
    state = _norm(row.get("상태") or row.get("테마판정"))
    ret_3m = _flow_value(row, "3개월수익률")
    accel = _flow_value(row, "가속도")
    score = _flow_value(row, "돈흐름점수", _flow_value(row, "테마돈흐름점수"))
    if "과열" in state or ret_3m >= 0.45 or accel >= 0.35:
        return "추격보다 눌림 확인"
    if "강세" in state or score >= 30:
        return "주도 흐름 유지"
    if accel < 0:
        return "상승은 있으나 탄력 둔화"
    if score <= 0:
        return "관찰 우선"
    return "선별 관찰"


def _flow_health_fragment(row: dict, score_col: str = "돈흐름점수") -> str:
    parts = [f"3M {_fmt_auto_pct(row.get('3개월수익률'))}"]
    if row.get(score_col) not in [None, ""]:
        parts.append(f"돈흐름 {_fmt_auto_num(row.get(score_col), 1)}점")
    state = _norm(row.get("상태") or row.get("테마판정"))
    if state:
        hint = _flow_state_hint(state)
        parts.append(f"상태 {state}" + (f"({hint})" if hint else ""))
    div_note = _flow_divergence_note(row, score_col)
    if div_note:
        parts.append(div_note)
    return ", ".join(parts)


def _is_weak_flow_leader(row: dict) -> bool:
    state = _norm(row.get("상태") or row.get("테마판정"))
    ret_3m = _flow_value(row, "3개월수익률")
    score = _flow_value(row, "돈흐름점수", _flow_value(row, "테마돈흐름점수"))
    weak_state = any(token in state for token in ("관찰", "둔화", "하락", "위험", "소외", "약세"))
    strong_state = any(token in state for token in ("주도", "강세", "과열"))
    if ret_3m < 0:
        return True
    if weak_state and not strong_state:
        return True
    if score <= 0:
        return True
    return False


def _flow_bullet(row: dict, score_col: str = "돈흐름점수") -> str:
    label = _flow_row_label(row)
    if not _rankable_flow_rows([row], score_col)[0]:
        return f"{label} 데이터 없음/이력 부족 (3M·돈흐름 비교 제외)"
    score = _fmt_auto_num(row.get(score_col), 1) if row.get(score_col) not in [None, ""] else "-"
    ret_3m = _fmt_auto_pct(row.get("3개월수익률"))
    accel = _fmt_auto_pct(row.get("가속도"))
    state = _norm(row.get("상태") or row.get("테마판정"))
    if state:
        hint = _flow_state_hint(state)
        state_text = f", 상태 {state}" + (f"({hint})" if hint else "")
    else:
        state_text = ""
    div_note = _flow_divergence_note(row, score_col)
    div_text = f", {div_note}" if div_note else ""
    result = f"{label} 3M {ret_3m}, 가속도 {accel}, 돈흐름 {score}점{state_text}{div_text}"
    if _safe_float(row.get("3개월수익률"), 0) < 0:
        result += ", 3M 절대 약세"
    if _is_inverse_or_short_row(row):
        result += ", 인버스 가격 지표(섹터 강세 아님), 1D/5D "
        result += f"{_fmt_auto_pct(_rotation_value(row, '1D'))}/{_fmt_auto_pct(_rotation_value(row, '5D'))}"
        result += " 별도 확인, 실제 헤지 수요 미확인"
    return result


def _row_ticker(row: dict) -> str:
    return _norm(row.get("Ticker") or row.get("티커") or row.get("ticker")).upper()


def _is_leveraged_row(row: dict) -> bool:
    ticker = _row_ticker(row)
    text = " ".join(
        _lower(row.get(key, ""))
        for key in ("종목명", "자산명", "name", "ETF 이름", "asset_class", "source", "type")
    )
    if ticker in LEVERAGED_TICKERS:
        return True
    return any(
        token in text
        for token in ("leveraged", "ultrapro", "ultra qqq", "bull 3x", "3x", "2x", "레버리지", "레버")
    )


def _is_inverse_or_short_row(row: dict) -> bool:
    ticker = _row_ticker(row)
    text = " ".join(
        _lower(row.get(key, ""))
        for key in ("종목명", "자산명", "name", "섹터", "ETF 이름", "asset_class", "source", "type")
    )
    if ticker in INVERSE_TICKERS:
        return True
    return any(
        token in text
        for token in ("inverse", "bear 3x", "bear 2x", "bearish", "short qqq", "short s&p", "인버스", "곱버스")
    )


def _rotation_value(row: dict, *keys: str, default: float | None = None) -> float | None:
    for key in keys:
        if key in row and row.get(key) not in (None, ""):
            try:
                value = float(row.get(key))
            except Exception:
                continue
            if value == value:
                return value
    return default


def _rotation_label(row: dict) -> str:
    label = _norm(
        row.get("지수/스타일")
        or row.get("섹터")
        or row.get("테마")
        or row.get("ETF 이름")
        or row.get("종목명")
    )
    ticker = _row_ticker(row)
    return _asset_item_label(label, ticker)


INDEX_EXPOSURES = (
    ("^GSPC", "SPY", "VOO", "IVV"),
    ("^IXIC", "^NDX", "QQQ", "QQQM"),
    ("^DJI", "DIA"),
    ("^KS11", "069500.KS"),
    ("^KQ11", "229200.KS"),
)


def _rotation_members(rows: list[dict], tickers: set[str], key: str) -> list[dict]:
    candidates = [row for row in rows if _row_ticker(row) in tickers
                  and _rotation_value(row, key) is not None]
    # Prefer an available index value for this period, then a stable proxy order.
    priorities = {ticker: (group[0], rank) for group in INDEX_EXPOSURES
                  for rank, ticker in enumerate(group)}
    selected = {}
    for row in sorted(candidates, key=lambda r: (
        priorities.get(_row_ticker(r), (_row_ticker(r), 0)),
        _row_ticker(r), _rotation_value(r, key), _rotation_label(r),
    )):
        exposure = priorities.get(_row_ticker(row), (_row_ticker(row), 0))[0]
        selected.setdefault(exposure, row)
    return list(selected.values())


def _mean_rotation(rows: list[dict], tickers: set[str], key: str) -> tuple[float | None, int]:
    values = [_rotation_value(row, key) for row in _rotation_members(rows, tickers, key)]
    if not values:
        return None, 0
    return sum(float(v) for v in values) / len(values), len(values)


def _collect_rotation_rows(index_rotation_rows=None, flow_snapshot: dict | None = None) -> list[dict]:
    rows = _iter_table_rows(index_rotation_rows, limit=None)
    if rows:
        return rows

    flow_snapshot = flow_snapshot if isinstance(flow_snapshot, dict) else {}
    collected: list[dict] = []
    seen: set[str] = set()
    for table_name in ("flow_df", "us_top5", "global_top"):
        for row in _iter_table_rows(flow_snapshot.get(table_name), limit=400):
            ticker = _row_ticker(row)
            if ticker not in INDEX_ROTATION_TICKERS or ticker in seen:
                continue
            seen.add(ticker)
            collected.append({
                "시장": _norm(row.get("구분")),
                "지수/스타일": _norm(row.get("섹터") or row.get("ETF 이름")),
                "Ticker": ticker,
                "1D": _rotation_value(row, "1D", "1일수익률"),
                "5D": _rotation_value(row, "5D", "5일수익률"),
                "2W": _rotation_value(row, "2주수익률"),
                "1M": _rotation_value(row, "1개월수익률"),
                "3M": _rotation_value(row, "3개월수익률"),
                "RS(3M)": _rotation_value(row, "RS_3m", "RS(3M)"),
                "돈흐름점수": _rotation_value(row, "돈흐름점수"),
                "상태": _norm(row.get("상태")),
                "판정": _norm(row.get("상태")),
            })
    return collected


def _rotation_labels(rows: list[dict], key: str, positive: bool, limit: int = 3) -> str:
    ranked = []
    for row in rows:
        value = _rotation_value(row, key)
        if value is None:
            continue
        if positive and value <= 0:
            continue
        if not positive and value >= 0:
            continue
        ranked.append((value, _rotation_label(row)))
    ranked.sort(key=lambda item: item[0], reverse=positive)
    return ", ".join(f"{label}({_fmt_auto_pct(value)})" for value, label in ranked[:limit])


def _rotation_market(row: dict) -> str:
    ticker = _row_ticker(row)
    market = _lower(row.get("시장") or row.get("구분"))
    if market in {"nan", "none", "<na>"}:
        market = ""
    if ticker.endswith((".KS", ".KQ")) or ticker in {"^KS11", "^KQ11"}:
        return "kr"
    if any(term in market for term in ("한국", "국내", "korea", "kr")):
        return "kr"
    if market and not any(term in market for term in ("미국", "us", "america")):
        return "other"
    return "us"


def _build_rotation_context(index_rotation_rows=None, flow_snapshot: dict | None = None) -> dict:
    rows = _collect_rotation_rows(index_rotation_rows, flow_snapshot)
    if not rows:
        return {"has_data": False, "rows": []}

    short_key = ""
    growth_avg = None
    rotation_avg = None
    us_rows = [row for row in rows if _rotation_market(row) == "us"]
    for key in ("1D", "5D", "2W", "1M"):
        growth, growth_count = _mean_rotation(us_rows, GROWTH_ROTATION_TICKERS, key)
        rotation, rotation_count = _mean_rotation(us_rows, VALUE_DEFENSIVE_ROTATION_TICKERS, key)
        if growth_count and rotation_count:
            short_key = key
            growth_avg = growth
            rotation_avg = rotation
            break

    rotation_detected = False
    growth_weak = False
    if short_key and growth_avg is not None and rotation_avg is not None:
        growth_weak = growth_avg < 0
        rotation_detected = (growth_avg < 0 <= rotation_avg) or ((rotation_avg - growth_avg) >= 0.012)

    market_context = {}
    for market, tickers, threshold in (
        ("kr", KR_MARKET_ROTATION_TICKERS, -0.03),
        ("us", US_MARKET_ROTATION_TICKERS, -0.02),
    ):
        market_rows = [row for row in rows if _rotation_market(row) == market]
        index_rows = [row for row in market_rows if _row_ticker(row) in tickers]
        period = next((key for key in ("1D", "5D", "2W", "1M")
                       if any(_rotation_value(row, key) is not None for row in (index_rows or market_rows))), "")
        members = _rotation_members(market_rows, tickers, period)
        avg, count = _mean_rotation(market_rows, tickers, period)
        market_context.update({
            f"{market}_short_key": period,
            f"{market}_market_avg": avg,
            f"{market}_market_crash": bool(count and avg <= threshold),
            f"{market}_denominator": [_row_ticker(row) for row in members],
            f"{market}_rising": _rotation_labels(market_rows, period, True),
            f"{market}_falling": _rotation_labels(market_rows, period, False),
            f"{market}_leaders_3m": _rotation_labels(
                [row for row in market_rows if not _is_inverse_or_short_row(row)], "3M", True),
        })
    kr_market_crash = market_context["kr_market_crash"]
    us_market_crash = market_context["us_market_crash"]
    if not short_key:
        short_key = market_context["us_short_key"]

    semi_short_weak = False
    primary_semi_seen = False
    primary_semi_weak = False
    leveraged_semi_weak = False
    for row in rows:
        ticker = _row_ticker(row)
        if ticker not in {"SOXX", "SMH", "SOXL", "DRAM", "RAM", "QQQ", "XLK", "TQQQ", "QLD"}:
            continue
        judgement = _norm(row.get("판정") or row.get("상태"))
        short_value = _rotation_value(row, short_key) if short_key else None
        if ticker in {"SOXX", "SMH", "DRAM"}:
            primary_semi_seen = True
            if short_value is not None:
                if short_value < -0.003:
                    primary_semi_weak = True
                continue
            if "단기 이탈" in judgement or "장기주도/단기이탈" in judgement:
                primary_semi_weak = True
            continue
        if short_value is not None:
            if short_value < -0.003:
                leveraged_semi_weak = True
            continue
        if "단기 이탈" in judgement or "장기주도/단기이탈" in judgement:
            leveraged_semi_weak = True
    semi_short_weak = primary_semi_weak if primary_semi_seen else leveraged_semi_weak

    return {
        "has_data": True,
        "rows": rows,
        "short_key": short_key,
        "growth_avg": growth_avg,
        "rotation_avg": rotation_avg,
        "growth_weak": growth_weak,
        "rotation_detected": rotation_detected,
        **market_context,
        "growth_denominator": [_row_ticker(r) for r in _rotation_members(us_rows, GROWTH_ROTATION_TICKERS, short_key)],
        "rotation_denominator": [_row_ticker(r) for r in _rotation_members(us_rows, VALUE_DEFENSIVE_ROTATION_TICKERS, short_key)],
        "kr_market_crash": kr_market_crash,
        "us_market_crash": us_market_crash,
        "semi_short_weak": semi_short_weak,
        "inflow": _rotation_labels(us_rows, short_key, True) if short_key else "",
        "outflow": _rotation_labels(us_rows, short_key, False) if short_key else "",
    }


def _active_event_names(event_rows) -> list[str]:
    return [
        _norm(row.get("이벤트"))
        for row in _iter_table_rows(event_rows, limit=12)
        if _norm(row.get("상태")) in {"임박", "당일", "잔여"} and _norm(row.get("이벤트"))
    ]


def _active_event_records(event_rows) -> list[dict]:
    records = []
    for row in _iter_table_rows(event_rows, limit=12):
        state = _norm(row.get("상태"))
        event = _norm(row.get("이벤트"))
        if state in {"임박", "당일", "잔여"} and event:
            records.append({
                "event": event,
                "state": state,
                "dday": _norm(row.get("D-Day")),
                "market": _norm(row.get("시장")),
                "impact": _norm(
                    row.get("주식시장 해석")
                    or row.get("결과")
                    or row.get("영향")
                    or row.get("해석")
                ),
            })
    return records


def _weekday_kr(dt: datetime) -> str:
    return ("월", "화", "수", "목", "금", "토", "일")[dt.weekday()]


def _format_auto_memo_time(now: datetime | None = None) -> str:
    dt = now or datetime.now()
    hour = dt.hour
    ampm = "오전" if hour < 12 else "오후"
    display_hour = hour if 1 <= hour <= 12 else (hour - 12 if hour > 12 else 12)
    return f"{dt.month}/{dt.day} ({_weekday_kr(dt)}) · {ampm} {display_hour}시"


def _macro_bullets(macro_data: dict | None) -> list[str]:
    return [
        f"{row['label']} {row['value']:.2f}, 1개월 "
        + (f"{row['change']:+.1f}%" if row['change'] is not None else "미수집")
        + f", 방향 {row['direction']}, {row['state']} · 스트레스 기여 {row['contribution']:+d}"
        + f" [{row['source']} · {row['as_of'] or '기준일 미제공'}]"
        for row in macro_components(macro_data)
    ]


def _macro_direction(info: dict) -> str:
    chg = _safe_float(info.get("chg"))
    if chg is not None:
        return "상승" if chg > 0 else ("하락" if chg < 0 else "중립")
    return {"🔺": "상승", "🔻": "하락"}.get(_norm(info.get("icon")), "미확인")


def _macro_level_pressure(name: str, info: dict) -> bool:
    val = _safe_float(info.get("val"))
    thresholds = {"10Y 금리": 4.8, "VIX": 20, "환율": 1500, "유가": 100}
    return bool(info.get("storm", False)) or (
        name in thresholds and val is not None and val >= thresholds[name]
    )


def _macro_stress_line(macro_data: dict | None) -> str:
    result = macro_stress(macro_data)
    if result['score'] is None:
        return ""
    return f"매크로 스트레스 {result['score']}/100({result['label']}) · {result['explanation']} · 보고서용 지표(매매 게이트와 별개)"


def _macro_stress_is_defensive(macro_data: dict | None) -> bool:
    stress = _macro_stress_line(macro_data)
    return "(위험)" in stress or "(경고)" in stress


def _preferred_core_candidate(items: list[str]) -> str:
    core_terms = (
        "S&P500", "S&P 500", "379800", "VOO", "SPY",
        "KODEX 200", "069500", "나스닥100", "QQQ",
    )
    for item in items:
        upper = item.upper()
        if any(term.upper() in upper for term in core_terms):
            return item
    return items[0] if items else ""


def _core_prioritized_candidates(items: list[str]) -> list[str]:
    preferred = _preferred_core_candidate(items)
    if not preferred:
        return items
    return [preferred] + [item for item in items if item != preferred]


def _summary_risk_kind(row: dict) -> str:
    label = _norm(row.get("🔥기술적 타점") or row.get("판정분류"))
    code = _norm(row.get("판정코드"))
    gate = _norm(row.get("게이트상태") or row.get("gate_state"))
    if gate.lower() in {"nan", "none", "<na>"}:
        gate = ""
    current = _rotation_value(row, "current_w", "현재비중", "current_weight")
    target = _rotation_value(row, "target_w", "목표비중", "target_weight")
    if current is not None and target is not None and current > target:
        return "hard"
    if any(term in code for term in (
        "HARD_BLOCK", "STRUCTURE_DAMAGE", "MTF_DAMAGE", "TARGET_ZERO", "LEVERAGED_DAILY_DROP", "OVERWEIGHT",
    )) or any(term in label for term in (
        "하드차단", "구조훼손", "추세훼손", "추세방어", "추매금지", "매수금지", "목표비중 0", "비중 초과",
    )):
        return "hard"
    if gate and gate not in {"실행가능", "EXECUTABLE"}:
        return "caution"
    if any(term in code for term in ("PRICE_DRAWDOWN", "SINGLE_DAY_BREAKDOWN")) or any(term in label for term in (
        "주의", "차단", "과열", "보류", "관망", "대기", "금지", "가격위험", "가격방어", "단기급락", "급락방어",
    )):
        return "caution"
    return ""


def _summary_holding(row: dict) -> bool | None:
    for key in ("qty", "보유량", "보유수량"):
        value = _safe_float(row.get(key))
        if value is not None:
            return value > 0
    for key in ("has_pos", "has_position", "holding", "holding_flag", "is_holding", "is_held", "보유여부"):
        value = str(row.get(key)).strip().lower()
        if value in {"true", "1", "1.0", "yes", "보유"}:
            return True
        if value in {"false", "0", "0.0", "no", "미보유", "관심"}:
            return False
    for key in ("current_w", "현재비중", "current_weight"):
        value = _safe_float(row.get(key))
        if value is not None:
            return value > 0
    return None


def _today_action_flag_line(summary_rows, macro_data: dict | None = None) -> str:
    rows = _iter_table_rows(summary_rows, limit=None)
    if not rows:
        stress = _macro_stress_line(macro_data)
        return f"오늘의 전략: {stress}" if stress else ""

    leveraged_block = False
    hard_count = 0
    buyish: list[str] = []
    caution: list[str] = []
    for row in rows:
        name = _norm(row.get("종목명") or row.get("자산명"))
        ticker = _norm(row.get("티커"))
        label = _norm(row.get("🔥기술적 타점") or row.get("판정분류"))
        item = _asset_item_label(name, ticker)
        risk = _summary_risk_kind(row)
        if risk == "hard":
            hard_count += 1
            if _is_leveraged_row(row):
                leveraged_block = True
            continue
        if risk == "caution":
            caution.append(item)
        elif any(term in label for term in ("매수", "진입", "DCA", "적립", "눌림")) and not _is_leveraged_row(row):
            buyish.append(item)

    actions: list[str] = []
    if leveraged_block:
        actions.append("레버리지 신규매수 금지")
    elif hard_count:
        actions.append("하드차단 종목 먼저 원인 확인")
    defensive = _macro_stress_is_defensive(macro_data)
    if buyish:
        primary = _preferred_core_candidate(buyish)
        if defensive:
            actions.append(f"{primary} 회복확인 대기")
        else:
            actions.append(f"{primary} 적립/관심 유지")
    elif caution:
        actions.append("신규매수보다 가격 안정 확인")

    stress = _macro_stress_line(macro_data)
    if stress:
        stress_label = re.search(r"\(([^)]+)\)", stress)
        if stress_label and stress_label.group(1) in {"위험", "경고"}:
            actions.append("금리·변동성 관망")
    if not actions:
        return ""
    return "오늘의 전략: " + " / ".join(list(dict.fromkeys(actions))[:4])


def _event_bullets(event_rows, market_news_rows=None, news_rows=None) -> list[str]:
    bullets = []
    fomc_result_known = _fomc_result_signal(market_news_rows, news_rows)
    fomc_result_type = _fomc_result_type(market_news_rows, news_rows)
    fed_hawkish = _fed_hawkish_signal(market_news_rows, news_rows)
    resolved_events = _resolved_event_summary_map(market_news_rows, news_rows)
    for row in _active_event_records(event_rows):
        state = row["state"]
        event = row["event"]
        dday = row["dday"]
        impact = row["impact"]
        market = row["market"]
        if event:
            is_fomc = "fomc" in _lower(event)
            is_boj = any(token in _lower(event) for token in ("boj", "일본", "일은", "금융정책결정회의"))
            state_label = "결과 소화" if is_fomc and (state == "잔여" or fomc_result_known) else state
            if state_label == "결과 소화" and is_fomc:
                impact = _fomc_result_impact_text(fomc_result_type, fed_hawkish)
            elif is_boj and resolved_events.get("boj"):
                state_label = "뉴스 확인"
                impact = resolved_events["boj"]
            suffix = f", {impact}" if impact else ""
            bullets.append(f"{event} {dday}({state_label}) · {market}{suffix}")
    return bullets[:5]


def _summary_text(row, *keys) -> str:
    for key in keys:
        value = row.get(key)
        text = "" if value is None else str(value).strip()
        if text.lower() not in {"", "-", "nan", "none", "<na>", "nat"}:
            return text
    return ""


def _summary_display_rows(summary_rows) -> list[dict]:
    """Read existing gates; do not infer permission to buy from old buy labels."""
    result, seen = [], set()
    gates = {"실행가능", "대기/관찰", "방어우선", "데이터확인", "관망"}
    for row in _iter_table_rows(summary_rows, limit=None):
        ticker = _summary_text(row, "티커", "Ticker", "ticker").upper()
        key = re.sub(r"\.(KS|KQ)$", "", ticker)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        gate = _summary_text(row, "게이트상태", "gate_state")
        gate = "실행가능" if gate == "EXECUTABLE" else gate
        if gate not in gates:
            gate = "게이트미확인"
        result.append({"row": row, "gate": gate, "held": _summary_holding(row)})
    return result


def _summary_overview(summary_rows) -> str:
    rows = _summary_display_rows(summary_rows)
    if not rows:
        return ""
    sections = []
    for held, heading in ((True, "보유"), (False, "관심"), (None, "보유여부 미확인")):
        selected = [item for item in rows if item["held"] is held]
        if not selected:
            continue
        counts = {gate: sum(item["gate"] == gate for item in selected) for gate in
                  ("실행가능", "대기/관찰", "방어우선", "데이터확인", "관망", "게이트미확인")}
        detail = " / ".join(f"{gate} {count}" for gate, count in counts.items() if count)
        sections.append(f"{heading} {len(selected)}개: {detail}")
    return "오늘점검 " + " · ".join(sections)


def _summary_detail_line(item: dict) -> str:
    row, gate, held = item["row"], item["gate"], item["held"]
    label = _asset_item_label(_summary_text(row, "종목명", "자산명"), _summary_text(row, "티커", "Ticker", "ticker").upper())
    decision = _summary_text(row, "최종읽기", "🔥기술적 타점", "판정분류") or "판정 미확인"
    reason = _summary_text(row, "게이트근거", "핵심근거")
    if not reason:
        reason = _hard_block_item("", row).removeprefix(" - ").strip() or "근거 미확인"
    prefix = ""
    if gate == "방어우선":
        prefix = "보유 리스크 · " if held is True else "미보유 진입보류 · " if held is False else "방어 확인 · "
    # Keep original decisions intact; only the supporting explanation is abbreviated.
    reason = " ".join(reason.split())
    return f"{label} | 판정: {decision} | 게이트: {gate} | {prefix}{reason[:90]}" + ("…" if len(reason) > 90 else "")


def _summary_bullets(summary_rows, macro_data: dict | None = None) -> list[str]:
    rows = _summary_display_rows(summary_rows)
    if not rows:
        return []
    bullets = []
    held = [item for item in rows if item["held"] is True]
    watch = [item for item in rows if item["held"] is False]
    unknown = [item for item in rows if item["held"] is None]
    if held:
        bullets.append(f"보유 종목 {len(held)}개")
        bullets.extend(_summary_detail_line(item) for item in held)

    # No previous-day snapshot is passed to this renderer. Do not fabricate changes.
    selected = []
    for position, item in enumerate(watch):
        row = item["row"]
        score = _safe_float(row.get("돈흐름_돈흐름점수", row.get("돈흐름점수")))
        group = _summary_text(row, "돈흐름_후보군", "돈흐름후보군")
        flow_match = score is not None and math.isfinite(score) and score > 0 and group and not any(
            term in group for term in ("관찰", "제외", "약모멘텀")
        )
        if item["gate"] == "실행가능" or flow_match:
            selected.append((item["gate"] != "실행가능", -(score or 0) if flow_match else 0, position, item))
    selected.sort(key=lambda value: value[:3])
    shown = [value[3] for value in selected[:10]]
    if watch:
        bullets.append(f"관심/미보유 주요 확인 {len(shown)}개: 실행가능 또는 돈흐름 후보 상위, 매수 승인과는 별개")
        bullets.extend(_summary_detail_line(item) for item in shown)
        bullets.append(f"관심 나머지 {len(watch) - len(shown)}개는 검토용 통합 CSV의 01/98에서 확인. 전일 비교자료 미연결: 판정 변경·신규 차단 여부는 미확인")
    if unknown:
        bullets.append(f"보유여부 미확인 {len(unknown)}개 (최대 10개 표시)")
        bullets.extend(_summary_detail_line(item) for item in unknown[:10])
    if all(item["gate"] in {"방어우선", "대기/관찰", "데이터확인"} for item in rows):
        bullets.append("분류 포화: 실행가능·관망 0개. 시장 진입 제한과 개별 종목 위험을 구분해서 확인하세요.")
    if any(item["gate"] == "게이트미확인" for item in rows):
        bullets.append("게이트 미연결 항목은 실행 여부를 추정하지 않습니다. 오늘점검 재계산 후 확인하세요.")
    if any(item["gate"] == "방어우선" or _summary_risk_kind(item["row"]) == "hard" for item in rows):
        bullets.append("하드차단 해제 기준: 비중초과=목표비중 이하, 추세방어=일봉·주봉 회복, 매크로위험=스트레스 경고 이하")
    return bullets


def _flow_command_bullets(flow_snapshot: dict | None) -> list[str]:
    snapshot = flow_snapshot if isinstance(flow_snapshot, dict) else {}
    rows = _iter_table_rows(snapshot.get("command_flow_df"), limit=80)
    if not rows:
        return []

    order = ["정밀관측", "눌림대기", "추격금지", "관심등록", "관망/제외"]
    counts = {key: 0 for key in order}
    primary = []
    for row in rows:
        action = _norm(row.get("행동"))
        if action not in counts:
            continue
        counts[action] += 1
        if action == "관망/제외" or len(primary) >= 5:
            continue
        rep = _norm(row.get("ETF/대표") or row.get("대표주") or row.get("후보군"))
        rep = re.sub(r"[★☆]", "", rep).strip()
        price_pos = _norm(row.get("가격위치"))
        flow = _norm(row.get("흐름"))
        detail = " · ".join(x for x in [price_pos, flow] if x)
        primary.append(f"{action} {rep}" + (f"({detail})" if detail else ""))

    count_text = " · ".join(f"{key} {counts[key]}개" for key in order if counts.get(key))
    bullets = []
    if count_text:
        bullets.append("돈흐름 후보판: " + count_text)
    if primary:
        bullets.append("먼저 볼 돈흐름 후보: " + " / ".join(primary))
    bullets.append("보유/관심 정밀 판정은 오늘 종목 점검 계산 후 R/R·손절·비중으로 확정합니다.")
    return bullets


def _hard_block_item(item: str, row: dict) -> str:
    code = _norm(row.get("판정코드"))
    label = _norm(row.get("🔥기술적 타점") or row.get("판정분류"))
    reason = _norm(row.get("핵심근거") or row.get("데이터상태"))
    current = _rotation_value(row, "current_w", "현재비중", "current_weight")
    target = _rotation_value(row, "target_w", "목표비중", "target_weight")
    if current is not None and target is not None and current > target:
        return f"{item} - 비중 초과"
    code_reasons = {
        "HARD_BLOCK_OVERWEIGHT": "비중 초과",
        "HARD_BLOCK_TARGET_FILLED": "목표비중 충족",
        "TARGET_ZERO_NO_ADD": "목표비중 0%",
        "LEVERAGED_DAILY_DROP_NO_ADD": "레버리지 급락",
        "PRICE_DRAWDOWN_HOLDING_CHECK": "가격방어",
        "PRICE_DRAWDOWN_NO_ENTRY": "가격방어",
        "SINGLE_DAY_BREAKDOWN_HOLDING_CHECK": "급락방어",
        "SINGLE_DAY_BREAKDOWN_NO_ENTRY": "급락방어",
        "STRUCTURE_DAMAGE_HOLDING_CHECK": "추세방어",
        "STRUCTURE_DAMAGE_NO_ENTRY": "추세방어",
        "MTF_DAMAGE_NO_ADD": "상위 시간대 추세방어",
        "HARD_BLOCK_MACRO_STORM": "매크로 위험",
    }
    for key, value in code_reasons.items():
        if key in code:
            return f"{item} - {value}"
    if ":" in label:
        tail = label.split(":", 1)[1].strip()
        if tail:
            return f"{item} - {tail[:18]}"
    if reason:
        clean = reason.replace(" / ", ", ").strip()
        return f"{item} - {clean[:18]}"
    return item


def _news_bullets(news_rows, seen_news_keys: set[str] | None = None) -> list[str]:
    bullets = []
    for row in _iter_table_rows(news_rows, limit=20):
        title = _norm(row.get("title") or row.get("제목"))
        if not title:
            continue
        if _is_event_radar_noise(row):
            continue
        key = _row_news_key(row)
        if seen_news_keys is not None and key in seen_news_keys:
            continue
        ticker = _norm(row.get("ticker") or row.get("티커"))
        name = _display_asset_name(row.get("name") or row.get("종목명"), ticker)
        sentiment = _headline_sentiment_override(title, row.get("sentiment") or row.get("감성"))
        publisher = _norm(row.get("publisher") or row.get("출처"))
        subject = name or ticker
        prefix = f"{subject}: " if subject else ""
        tail_parts = [x for x in (sentiment, publisher) if x]
        tail = f" ({', '.join(tail_parts)})" if tail_parts else ""
        bullets.append(f"{prefix}{title}{tail}")
        if seen_news_keys is not None:
            seen_news_keys.add(key)
    return bullets


def _rows_text(rows, limit: int = 40) -> str:
    parts = []
    for row in _iter_table_rows(rows, limit=limit):
        if isinstance(row, dict):
            parts.append(" ".join(str(v) for v in row.values() if v not in (None, "")))
        else:
            parts.append(str(row))
    return " ".join(parts).lower()


def _fed_hawkish_signal(market_news_rows=None, news_rows=None) -> bool:
    text = _rows_text(market_news_rows, 50) + " " + _rows_text(news_rows, 30)
    if not text:
        return False
    hawkish_terms = (
        "인상 전환", "인상 가능", "인상 시사", "rate hike", "hike by year",
        "projects hike", "possible hike", "매파", "긴축", "inflation remains elevated",
        "price stability", "raises inflation forecast",
    )
    fomc_terms = ("fomc", "fed", "federal reserve", "연준", "금리", "점도표")
    return any(term in text for term in hawkish_terms) and any(term in text for term in fomc_terms)


def _fomc_result_type(market_news_rows=None, news_rows=None) -> str:
    text = _rows_text(market_news_rows, 50) + " " + _rows_text(news_rows, 30)
    if not text:
        return ""
    fomc_terms = ("fomc", "fed", "federal reserve", "연준", "금리", "점도표")
    if not any(term in text for term in fomc_terms):
        return ""

    direct_cut = re.search(r"(?:기준금리|금리)\s*(?:\d+(?:\.\d+)?\s*%p|\d+(?:\.\d+)?\s*bp)\s*(?:인하|내렸|하향)", text)
    direct_hike = re.search(r"(?:기준금리|금리)\s*(?:\d+(?:\.\d+)?\s*%p|\d+(?:\.\d+)?\s*bp)\s*(?:인상|올렸|상향)", text)
    direct_hold = re.search(r"(?:기준금리|금리)\s*(?:동결|유지)", text)
    if direct_cut:
        return "인하"
    if direct_hike:
        return "인상"
    if direct_hold:
        return "동결"

    cut_terms = (
        "금리 인하", "기준금리 인하", "25bp 인하", "25 bp 인하",
        "cut rates", "cuts rates", "rate cut", "lowered rates", "fed cuts",
    )
    hike_terms = (
        "금리 인상", "금리인상", "기준금리 인상", "기준금리인상", "25bp 인상", "25 bp 인상",
        "raised rates", "raises rates", "hiked rates", "hikes rates",
        "fed raises", "fed hikes",
    )
    hold_terms = (
        "금리 동결", "기준금리 동결", "동결", "holds rates", "hold rates",
        "keeps rates", "left rates unchanged", "unchanged", "rates steady",
    )
    if any(term in text for term in cut_terms):
        return "인하"
    if any(term in text for term in hike_terms):
        return "인상"
    if any(term in text for term in hold_terms):
        return "동결"
    return "결과" if _fomc_result_signal(market_news_rows, news_rows) else ""


def _fomc_result_impact_text(result_type: str, fed_hawkish: bool = False) -> str:
    if result_type == "인상":
        return "금리 인상 이후 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"
    if result_type == "인하":
        return "금리 인하 이후 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"
    if result_type == "동결":
        if fed_hawkish:
            return "금리 동결 이후에도 매파적 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"
        return "금리 동결 이후 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"
    if fed_hawkish:
        return "FOMC 결과 이후에도 매파적 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"
    return "FOMC 결과 이후 점도표·기자회견 해석을 소화하는 구간. 10Y 금리·달러·성장주 종가 반응 확인"


def _fomc_result_summary_text(result_type: str, fed_hawkish: bool = False) -> str:
    if result_type == "인상":
        return "FOMC는 금리 인상 이후 결과 소화 구간입니다. 이제 일정 자체보다 10Y 금리, 달러, 성장주 종가 반응이 더 중요합니다."
    if result_type == "인하":
        return "FOMC는 금리 인하 이후 결과 소화 구간입니다. 이제 일정 자체보다 10Y 금리, 달러, 성장주 종가 반응이 더 중요합니다."
    if result_type == "동결":
        if fed_hawkish:
            return "FOMC는 금리 동결로 불확실성 일부가 해소됐지만, 연내 인상 가능성/매파 해석을 시장이 소화하는 구간입니다."
        return "FOMC는 금리 동결 이후 결과 소화 구간입니다. 이제 일정 자체보다 10Y 금리, 달러, 성장주 종가 반응이 더 중요합니다."
    if fed_hawkish:
        return "FOMC 결과는 확인됐지만 매파적 해석을 시장이 소화하는 구간입니다. 10Y 금리, 달러, 성장주 종가 반응이 더 중요합니다."
    return "FOMC 결과 소화 구간입니다. 이제 일정 자체보다 10Y 금리, 달러, 성장주 종가 반응이 더 중요합니다."


def _fomc_result_signal(market_news_rows=None, news_rows=None) -> bool:
    text = _rows_text(market_news_rows, 50) + " " + _rows_text(news_rows, 30)
    if not text:
        return False
    fomc_terms = ("fomc", "fed", "federal reserve", "연준", "금리", "점도표")
    result_terms = (
        "동결", "또 동결", "결과", "성명", "점도표", "기자회견",
        "연내 인하", "연내 인상", "인상 전환",
        "rate decision", "holds rates", "hold rates", "keeps rates",
        "left rates unchanged", "dot plot", "statement", "press conference",
        "projects hike",
    )
    return any(term in text for term in fomc_terms) and any(term in text for term in result_terms)


def _boj_result_summary_text(market_news_rows=None, news_rows=None) -> str:
    text = _rows_text(market_news_rows, 80) + " " + _rows_text(news_rows, 40)
    if not text:
        return ""
    lower_text = _lower(text)
    boj_terms = (
        "boj", "bank of japan", "日銀", "日本銀行", "일본은행", "植田", "ueda",
        "우에다", "boj gov ueda", "금융정책결정회의",
    )
    if not any(term.lower() in lower_text for term in boj_terms):
        return ""

    rate_hike_terms = (
        "금리 지속적으로 인상", "인상론 탄력", "利上げ継続", "利上げ", "rate hike",
        "keep raising rates", "raise the policy interest rate", "정책금리",
    )
    jgb_terms = ("국채매입", "국채 매입", "jgb", "government bond purchase", "outright purchases")
    yen_terms = ("엔화 급등", "yen jumps", "yen surge", "엔 급등", "yen repricing")
    wage_terms = ("실질임금", "real wages", "wages")

    parts = []
    if any(term.lower() in lower_text for term in rate_hike_terms):
        parts.append("인상 기조 확인")
    if any(term.lower() in lower_text for term in jgb_terms):
        parts.append("국채매입/수급 확인")
    if any(term.lower() in lower_text for term in yen_terms):
        parts.append("엔화 급변 확인")
    if any(term.lower() in lower_text for term in wage_terms):
        parts.append("임금 지표가 인상 명분 보강")

    if not parts:
        return "BOJ 관련 일정은 확인됐지만 새 정책 결과 단서는 제한적입니다. 엔화와 일본 금리 반응을 함께 봅니다."

    return (
        "BOJ 뉴스 확인: "
        + " · ".join(dict.fromkeys(parts))
        + ". 일본 금리 상승은 글로벌 장기금리 부담, 엔화 급변은 위험자산 변동성 요인입니다."
    )


def _resolved_event_summary_map(market_news_rows=None, news_rows=None) -> dict[str, str]:
    summaries: dict[str, str] = {}
    boj_summary = _boj_result_summary_text(market_news_rows, news_rows)
    if boj_summary:
        summaries["boj"] = boj_summary
    return summaries


def _market_news_bullets(news_rows) -> list[str]:
    bullets = []
    for row in _iter_table_rows(news_rows, limit=30):
        title = _norm(row.get("title") or row.get("제목"))
        if not title:
            continue
        if _is_market_news_noise(row):
            continue
        category = _norm(row.get("market_category") or row.get("category") or "시장")
        publisher = _norm(row.get("publisher") or row.get("source") or row.get("출처"))
        published = _norm(row.get("published"))
        meta = " · ".join(x for x in (publisher, published) if x)
        tail = f" ({meta})" if meta else ""
        bullets.append(f"[{category}] {title}{tail}")
    return bullets


def _market_news_timeline_group(row: dict) -> str:
    title = _lower(row.get("title") or row.get("제목"))
    category = _lower(row.get("market_category") or row.get("category") or "")
    current_terms = (
        "fomc", "fed", "연준", "금리", "긴축", "인상", "동결", "점도표",
        "환율", "달러", "코스피", "코스닥", "국장", "외국인", "장중",
        "빨간불", "꺾", "공포", "금리", "yield", "treasury",
    )
    us_close_terms = (
        "뉴욕증시", "nasdaq", "s&p", "dow", "다우", "마감", "closed",
        "wall street", "기술주 반등", "상승 마감", "급등", "최고치 마감",
    )
    if any(term in title or term in category for term in current_terms):
        return "🇰🇷 현재 국장/매크로"
    if any(term in title or term in category for term in us_close_terms):
        return "🇺🇸 전일 미증시 요약"
    return "🌐 기타 시장 서사"


def _market_news_grouped_bullets(news_rows, seen_news_keys: set[str] | None = None) -> dict[str, list[str]]:
    groups = {
        "🇰🇷 현재 국장/매크로": [],
        "🇺🇸 전일 미증시 요약": [],
        "🌐 기타 시장 서사": [],
    }
    for row in _iter_table_rows(news_rows, limit=30):
        title = _norm(row.get("title") or row.get("제목"))
        if not title:
            continue
        if _is_market_news_noise(row):
            continue
        key = _row_news_key(row)
        if seen_news_keys is not None and key in seen_news_keys:
            continue
        category = _norm(row.get("market_category") or row.get("category") or "시장")
        publisher = _norm(row.get("publisher") or row.get("source") or row.get("출처"))
        published = _norm(row.get("published"))
        meta = " · ".join(x for x in (publisher, published) if x)
        tail = f" ({meta})" if meta else ""
        group = _market_news_timeline_group(row)
        groups.setdefault(group, []).append(f"[{category}] {title}{tail}")
        if seen_news_keys is not None:
            seen_news_keys.add(key)
    return {key: value for key, value in groups.items() if value}


NEWS_EVENT_CATEGORY_LABELS: dict[str, str] = {
    "반도체·AI": "🖥 반도체·AI",
    "반도체/AI": "🖥 반도체·AI",
    "지정학": "🌍 지정학",
    "매크로": "📉 매크로",
    "매크로/중국": "📉 매크로",
    "외환/금리": "🌐 외환·금리",
    "에너지": "⛽ 에너지",
    "에너지/해운": "⛽ 에너지",
    "금융·은행": "🏦 금융·은행",
    "암호화폐": "🪙 암호화폐",
    "건설·인프라": "🏗 건설·인프라",
    "우주/항공": "🚀 우주·항공",
    "정책/규제": "🏛 정책·규제",
    "규제/정책": "🏛 정책·규제",
}


EVENT_IMPORTANCE_KEYWORDS = (
    "영입", "임명", "appoint", "hires", "hire", "recruits", "ceo", "cfo",
    "계약", "수주", "공급", "contract", "deal", "partnership", "order",
    "상승", "급등", "soar", "jumps", "rally", "rises", "surges",
    "제재", "금지", "ban", "sanction", "probe", "investigation",
    "peace deal", "ceasefire", "iran", "war", "pressures", "pressure",
    "cpi", "ppi", "retail sales", "생산자물가", "소매판매", "금리", "인플레",
    "opec", "oil", "wti", "유가", "비트코인", "bitcoin", "ethereum", "etf",
)

EVENT_RADAR_NOISE_KEYWORDS = (
    "stock price | quotes & news", "quotes & news", "stock forum",
    "forum and discussion", "stock chart", "technical chart",
    "finalist speech", "monte carlo", "alcaraz", "tennis",
    "youtube", "mshale", "roughnecks", "롤 통계사이트", "게임 용어",
    "robinhood token", "convert 1", "to usd", "bybit",
    "구리문화재단", "재단 신임", "대표이사에", "시장 상위 20개 기업",
    "spherical insights",
)

MARKET_NEWS_SOCIAL_NOISE_KEYWORDS = (
    "경찰서", "구리경찰서", "구리 경찰서", "청사", "소동", "출몰",
    "연예", "맛집", "날씨", "복권", "로또", "스포츠",
    "roughnecks", "롤 통계사이트", "게임 용어",
    "robinhood token", "convert 1", "to usd", "bybit",
    "구리문화재단", "재단 신임", "대표이사에", "시장 상위 20개 기업",
    "spherical insights",
)

MARKET_NEWS_RELEVANCE_KEYWORDS = (
    "증시", "시장", "주가", "주식", "코스피", "코스닥", "나스닥", "s&p",
    "금리", "환율", "달러", "국채", "유가", "원유", "lng", "천연가스",
    "반도체", "hbm", "ai", "수출", "실적", "매출", "가이던스", "공급",
    "수주", "계약", "관세", "인플레", "fomc", "fed", "연준", "boj", "ecb",
    "구리 가격", "구리가격", "copper", "원자재",
)

GENERATED_MEMO_SCORE_SKIP_TERMS = (
    "stock lab 자동 뉴스픽", "자동 생성 초안", "붙여넣은 메모",
    "핵심 해석", "뉴스 이벤트 레이더", "종목 직접",
    "오늘점검", "매수/관심 후보", "관심/회복확인 후보", "주의/차단 후보", "하드차단 우선 확인",
    "오늘의 실행 카드", "오늘 돈흐름 결론판", "시장 안전벨트",
    "시황 요약:", "돈흐름", "3m +", "가속도", "상태 과열경보",
    "r/r", "현재가", "목표비중", "중기 돈흐름 상위 축",
    "상대 순위 상위 축", "상대 상위", "주도 유지로 보기는 어렵",
    "후행 상대강도표", "후행 강도표",
)


def _event_category_label(category: object) -> str:
    raw = _norm(category) or "시장"
    return NEWS_EVENT_CATEGORY_LABELS.get(raw, raw)


def _clean_event_title(title: object, publisher: object = "") -> str:
    text = re.sub(r"\s+", " ", _norm(title))
    pub = _norm(publisher)
    if pub:
        text = re.sub(rf"\s+-\s+{re.escape(pub)}$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+-\s+(Reuters|Yahoo Finance|연합뉴스|머니투데이|Investing.com 한국어|네이트)$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _short_news_title(title: object, width: int = 58) -> str:
    return textwrap.shorten(_norm(title), width=width, placeholder="...")


def _is_event_radar_noise(row: dict) -> bool:
    text = _lower(" ".join(_norm(row.get(key)) for key in ("title", "publisher", "name", "category")))
    if any(term in text for term in EVENT_RADAR_NOISE_KEYWORDS):
        return True
    title = _lower(row.get("title"))
    if "mshale" in text and any(term in title for term in ("stock", "soxl", "soxx")):
        return True
    return False


def _is_market_news_noise(row: dict) -> bool:
    title = _lower(row.get("title") or row.get("제목"))
    publisher = _lower(row.get("publisher") or row.get("source") or row.get("출처"))
    name = _lower(row.get("name") or row.get("종목명"))
    text = " ".join(x for x in (title, publisher, name) if x)
    if _is_event_radar_noise(row):
        return True
    if "구리경찰서" in text or "구리 경찰서" in text:
        return True
    title_has_market_relevance = any(term in title for term in MARKET_NEWS_RELEVANCE_KEYWORDS)
    if any(term in title for term in MARKET_NEWS_SOCIAL_NOISE_KEYWORDS):
        return not title_has_market_relevance
    return False


def _is_generated_memo_scoring_noise(line: str) -> bool:
    low = _lower(line)
    if any(term in low for term in GENERATED_MEMO_SCORE_SKIP_TERMS):
        return True
    if re.search(r"\b\d+(?:\.\d+)?%\b", low) and any(term in low for term in ("ma20", "ma50", "고점대비", "볼린저", "rsi", "mfi")):
        return True
    return False


def _event_importance_score(row: dict) -> int:
    title = _lower(row.get("title") or row.get("제목"))
    score = 0
    score += sum(2 for kw in EVENT_IMPORTANCE_KEYWORDS if kw.lower() in title)
    if any(kw in title for kw in SEVERE_BEARISH_NEWS_KEYWORDS):
        score += 3
    if _norm(row.get("ticker") or row.get("티커")):
        score += 2
    if _mentioned_tickers(title):
        score += 2
    if _norm(row.get("sentiment") or row.get("감성")) in {"호재", "악재"}:
        score += 1
    return score


def _event_source_rows(market_news_rows=None, news_rows=None) -> list[dict]:
    rows: list[dict] = []
    for row in _iter_table_rows(market_news_rows, limit=80):
        title = _clean_event_title(row.get("title") or row.get("제목"), row.get("publisher") or row.get("출처"))
        if not title:
            continue
        rows.append({
            "category": _norm(row.get("market_category") or row.get("category") or "시장"),
            "title": title,
            "publisher": _norm(row.get("publisher") or row.get("source") or row.get("출처")),
            "published": _norm(row.get("published")),
            "ticker": _norm(row.get("ticker") or row.get("티커")),
            "name": _norm(row.get("name") or row.get("종목명")),
            "sentiment": _headline_sentiment_override(title, row.get("sentiment") or row.get("감성")),
            "source_kind": "market",
        })
    for row in _iter_table_rows(news_rows, limit=80):
        title = _clean_event_title(row.get("title") or row.get("제목"), row.get("publisher") or row.get("출처"))
        if not title:
            continue
        rows.append({
            "category": _norm(row.get("market_category") or row.get("category") or "종목"),
            "title": title,
            "publisher": _norm(row.get("publisher") or row.get("source") or row.get("출처")),
            "published": _norm(row.get("published")),
            "ticker": _norm(row.get("ticker") or row.get("티커")),
            "name": _norm(row.get("name") or row.get("종목명")),
            "sentiment": _headline_sentiment_override(title, row.get("sentiment") or row.get("감성")),
            "source_kind": "stock",
        })
    deduped: list[dict] = []
    seen: set[str] = set()
    for row in sorted(rows, key=_event_importance_score, reverse=True):
        if _is_market_news_noise(row):
            continue
        key = re.sub(r"\W+", "", _lower(row.get("title")))[:90]
        if not key or key in seen:
            continue
        if _event_importance_score(row) < 3:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _event_tickers(row: dict) -> list[str]:
    tickers: list[str] = []
    explicit = _norm(row.get("ticker")).upper()
    if explicit:
        tickers.append(explicit)
    text = " ".join(_norm(row.get(key)) for key in ("title", "name", "category"))
    tickers.extend(_mentioned_tickers(text))
    for token in re.findall(r"\(([A-Z0-9.]{2,12})\)", text):
        if token not in {"AI", "CEO", "CFO", "ETF", "PPI", "CPI"}:
            tickers.append(token)
    return list(dict.fromkeys(tickers))[:3]


def _news_event_radar_lines(
    market_news_rows=None,
    news_rows=None,
    index_rotation_rows=None,
    flow_snapshot=None,
    seen_news_keys: set[str] | None = None,
) -> list[str]:
    rows = _event_source_rows(market_news_rows, news_rows)
    rotation_ctx = _build_rotation_context(index_rotation_rows, flow_snapshot)
    synthetic_market_events: list[tuple[str, str]] = []
    if rotation_ctx.get("kr_market_crash"):
        kr_avg = rotation_ctx.get("kr_market_avg")
        synthetic_market_events.append((
            "📉 시장 급락",
            f"한국 주요지수 {rotation_ctx['kr_short_key']} 평균 {_fmt_auto_pct(kr_avg)} 급락 감지 — "
            "섹터 이동보다 지수 안정과 사이드카/서킷브레이커 공시 확인 우선. "
            "실제 발동 여부·외국인 순매매는 미확인입니다.",
        ))
    if rotation_ctx.get("us_market_crash"):
        us_avg = rotation_ctx.get("us_market_avg")
        synthetic_market_events.append((
            "📉 시장 급락",
            f"미국 주요지수 {rotation_ctx['us_short_key']} 평균 {_fmt_auto_pct(us_avg)} 급락 감지 — 미국장도 신규/추매보다 지수 안정 확인 우선",
        ))

    if not rows and not synthetic_market_events:
        return []

    market_groups: dict[str, list[str]] = defaultdict(list)
    stock_groups: dict[str, list[str]] = defaultdict(list)
    stock_seen: set[tuple[str, str]] = set()
    local_seen_news_keys: set[str] = set()

    for group, item in synthetic_market_events:
        market_groups[group].append(item)

    for row in rows:
        category = _norm(row.get("category"))
        title = _norm(row.get("title"))
        if not title:
            continue
        row_key = _row_news_key(row)
        category_label = _event_category_label(category)
        tickers = _event_tickers(row)
        if (
            row.get("source_kind") != "stock"
            and row_key not in local_seen_news_keys
            and not tickers
            and len(market_groups[category_label]) < 3
        ):
            market_groups[category_label].append(title)
            local_seen_news_keys.add(row_key)
            if seen_news_keys is not None:
                seen_news_keys.add(row_key)
        for ticker in tickers:
            if row_key in local_seen_news_keys:
                continue
            key = (ticker, title[:90])
            if key in stock_seen:
                continue
            stock_seen.add(key)
            group = category_label
            if ticker in {"BTC", "ETH"}:
                group = "🪙 암호화폐"
            item_label = _asset_item_label("", ticker)
            stock_groups[group].append(f"{item_label} - {title}")
            local_seen_news_keys.add(row_key)
            if seen_news_keys is not None:
                seen_news_keys.add(row_key)

    lines: list[str] = []
    if market_groups:
        lines.extend(["🗞 뉴스 이벤트 레이더", "▶️ 시황"])
        remaining = 12
        for group, items in market_groups.items():
            if remaining <= 0:
                break
            lines.append("")
            lines.append(group)
            for item in items[: min(3, remaining)]:
                lines.append(f"• {item}")
                remaining -= 1

    if stock_groups:
        if not lines:
            lines.append("🗞 뉴스 이벤트 레이더")
        lines.extend(["", "▶️ 종목"])
        remaining = 10
        for group, items in stock_groups.items():
            if remaining <= 0:
                break
            lines.append("")
            lines.append(group)
            for item in items[: min(3, remaining)]:
                lines.append(f"• {item}")
                remaining -= 1

    if lines:
        lines.append("")
    return lines


def _auto_insight_bullets(
    flow_snapshot,
    macro_data,
    event_rows,
    news_rows,
    summary_rows,
    market_news_rows=None,
    index_rotation_rows=None,
) -> list[str]:
    bullets: list[str] = []
    flow_snapshot = flow_snapshot if isinstance(flow_snapshot, dict) else {}
    rotation_ctx = _build_rotation_context(index_rotation_rows, flow_snapshot)
    event_records = _active_event_records(event_rows)
    events = [row["event"] for row in event_records]
    fomc_result_known = _fomc_result_signal(market_news_rows, news_rows)
    fomc_result_type = _fomc_result_type(market_news_rows, news_rows)
    resolved_events = _resolved_event_summary_map(market_news_rows, news_rows)
    post_fomc = fomc_result_known or any(
        "fomc" in _lower(row["event"]) and row["state"] == "잔여"
        for row in event_records
    )
    pre_fomc = (not fomc_result_known) and any(
        "fomc" in _lower(row["event"]) and row["state"] in {"임박", "당일"}
        for row in event_records
    )
    fed_hawkish = (fomc_result_known or post_fomc) and _fed_hawkish_signal(market_news_rows, news_rows)
    flow_df = flow_snapshot.get("flow_df")
    flow_rows = _rankable_flow_rows(flow_df)[0][:250]
    bearish_ctx = _bearish_news_pressure(market_news_rows, news_rows)
    kr_market_crash = bool(rotation_ctx.get("kr_market_crash"))
    semi_short_weak = bool(rotation_ctx.get("semi_short_weak"))
    semi_news_pressure = bool(bearish_ctx.get("count"))
    semi_shock = semi_short_weak or semi_news_pressure
    if kr_market_crash:
        short_key = rotation_ctx.get("kr_short_key") or "단기"
        bullets.append(
            f"한국 시장은 {short_key} 기준 주요지수 평균 {_fmt_auto_pct(rotation_ctx.get('kr_market_avg'))}로 급락/조정장 성격이 강합니다. "
            "오늘은 섹터 주도보다 지수 안정, 현금 비중, 보유종목 손절선 확인이 먼저입니다."
        )
    elif rotation_ctx.get("kr_market_avg") is not None:
        bullets.append(
            f"한국 주요지수 {rotation_ctx.get('kr_short_key') or '단기'} 평균 "
            f"{_fmt_auto_pct(rotation_ctx['kr_market_avg'])}: "
            f"분모 {len(rotation_ctx.get('kr_denominator', []))}개 [{', '.join(rotation_ctx.get('kr_denominator', []))}]. "
            "가격 반등·하락과 기존 매수 게이트는 별개입니다. 시세 기준시각은 원자료에서 확인해야 하며 리포트 생성시각과 같다고 가정하지 않습니다."
        )
    semi_rows = [
        row for row in flow_rows
        if any(
            key in " ".join(_lower(row.get(k, "")) for k in ("섹터", "Ticker", "ETF 이름"))
            for key in ("반도체", "semiconductor", "memory", "dram", "ram", "soxx", "soxl", "smh", "0167a0")
        )
    ]
    if semi_rows:
        inverse_semi_rows = [row for row in semi_rows if _is_inverse_or_short_row(row)]
        long_semi_rows = [row for row in semi_rows if not _is_inverse_or_short_row(row)]
        if inverse_semi_rows:
            inverse_top = sorted(inverse_semi_rows, key=lambda r: _flow_value(r, "돈흐름점수"), reverse=True)[0]
            bullets.append(
                f"반도체/AI 인버스 가격 지표는 {_flow_row_label(inverse_top)}입니다. "
                f"수치상 {_flow_health_fragment(inverse_top)}입니다. "
                "3M 가격·가속도와 1D/5D 방향은 별도입니다. 기초자산과 역방향 노출이며, 실제 헤지 수요는 미확인입니다.",
            )
        if not long_semi_rows:
            long_semi_rows = []
    if semi_rows and long_semi_rows:
        top = sorted(long_semi_rows, key=lambda r: _flow_value(r, "돈흐름점수"), reverse=True)[0]
        top_label = _flow_row_label(top)
        top_is_weak = _is_weak_flow_leader(top)
        overheated = sum(
            1 for row in long_semi_rows
            if "과열" in _norm(row.get("상태")) or _flow_value(row, "3개월수익률") >= 0.45
        )
        if top_is_weak:
            bullets.append(
                f"반도체/AI에서 상대 상위는 {top_label}지만 "
                f"{_flow_health_fragment(top)}입니다. 주도 유지로 보기는 어렵고, "
                "정밀관측소에서 하락 패턴·고점대비 낙폭·RS 회복을 먼저 확인하세요."
            )
        elif overheated >= 2:
            if kr_market_crash and semi_shock:
                sample = _norm(bearish_ctx.get("sample"))
                sample_text = f" 뉴스 단서: {_short_news_title(sample)}." if sample else ""
                short_key = rotation_ctx.get("short_key") or "단기"
                bullets.append(
                    f"반도체/AI는 {top_label} 기준 3M 돈흐름이 아직 강하게 남아 있지만, "
                    f"{short_key} 급락/이탈과 반도체 뉴스 충격이 우선입니다.{sample_text} "
                    "이 구간에서 3M 지표는 매수 신호가 아니라 후행 상대강도표로만 봅니다."
                )
            elif kr_market_crash:
                bullets.append(
                    f"반도체/AI 중기 돈흐름은 {top_label} 중심으로 아직 강하지만, "
                    "국장 급락장에서는 이 신호를 매수 주도보다 후행/상대강도 지표로만 봅니다."
                )
            elif bearish_ctx.get("count"):
                sample = _norm(bearish_ctx.get("sample"))
                sample_text = f"({_short_news_title(sample)}) " if sample else ""
                bullets.append(
                    f"반도체/AI는 {top_label} 중심의 중기 돈흐름이 매우 강하지만, "
                    f"{sample_text}같은 과열·급락 경고 뉴스가 같이 잡힙니다. "
                    "지금은 절대 추격 금지, 종가 확인과 눌림 확인이 우선입니다."
                )
            elif rotation_ctx.get("semi_short_weak"):
                short_key = rotation_ctx.get("short_key") or "단기"
                bullets.append(
                    f"반도체/AI는 {top_label} 중심의 중기 돈흐름은 강하지만 {short_key} 기준 단기 이탈이 있어, 호재 우위보다 눌림/종가 확인이 우선입니다."
                )
            else:
                bullets.append(
                    f"반도체/AI는 {top_label} 중심으로 중기 돈흐름이 강하지만 과열 표식이 많아 추격보다 눌림 확인이 우선입니다."
                )
        else:
            bullets.append(
                f"반도체/AI는 {top_label} 중심으로 중기 주도 흐름이 유지됩니다. 후보는 정밀관측소 타점과 같이 봅니다."
            )

    if rotation_ctx.get("rotation_detected"):
        short_key = rotation_ctx.get("short_key") or "단기"
        growth_avg = rotation_ctx.get("growth_avg")
        rotation_avg = rotation_ctx.get("rotation_avg")
        spread_text = ""
        if growth_avg is not None and rotation_avg is not None:
            spread_text = f" 성장주 {_fmt_auto_pct(growth_avg)} vs 다우·산업재·방어 {_fmt_auto_pct(rotation_avg)}."
        flow_text = []
        if rotation_ctx.get("inflow"):
            flow_text.append(f"미국 가격 상승: {rotation_ctx['inflow']}")
        if rotation_ctx.get("outflow"):
            flow_text.append(f"미국 가격 하락: {rotation_ctx['outflow']}")
        suffix = " / ".join(flow_text)
        bullets.append(
            f"미국 {short_key} 가격수익률은 나스닥·기술·반도체보다 다우·산업재·금융·방어 쪽이 상대적으로 강합니다.{spread_text}"
            + (f" {suffix}" if suffix else "")
        )
    elif rotation_ctx.get("growth_weak"):
        short_key = rotation_ctx.get("short_key") or "단기"
        bullets.append(
            f"{short_key} 기준 성장주/반도체가 약해진 구간입니다. 중기 주도 섹터라도 신규 추격보다 지지 확인이 우선입니다."
        )
    if post_fomc and rotation_ctx.get("short_key"):
        growth_avg = rotation_ctx.get("growth_avg")
        rotation_avg = rotation_ctx.get("rotation_avg")
        if growth_avg is not None and rotation_avg is not None:
            if growth_avg < rotation_avg - 0.002:
                reaction_text = "성장주가 상대 약하면 NVDA/TSM 같은 후보도 실행보다 회복확인으로 봅니다."
            elif growth_avg > rotation_avg + 0.002:
                reaction_text = "성장/반도체가 상대방어라도 매크로 위험이 높으면 후보는 실행보다 회복확인으로 둡니다."
            else:
                reaction_text = "양쪽이 비슷하면 방향 확정보다 다음 종가 확인을 우선합니다."
            bullets.append(
                f"FOMC 이후 {rotation_ctx.get('short_key')} 종가 반응은 성장/반도체 {_fmt_auto_pct(growth_avg)}, "
                f"방어/가치 {_fmt_auto_pct(rotation_avg)}입니다. {reaction_text}"
            )

    top_tables = [
        flow_snapshot.get("us_top5"),
        flow_snapshot.get("kr_top5"),
        flow_snapshot.get("theme_top5"),
    ]
    leader_rows = []
    for index, table in enumerate(top_tables):
        score_col = "테마돈흐름점수" if index == 2 else "돈흐름점수"
        rows = _rankable_flow_rows(table, score_col)[0][:1]
        if rows and not _is_inverse_or_short_row(rows[0]):
            leader_rows.append(rows[0])
    leaders = [_flow_row_label(row) for row in leader_rows]
    if leaders:
        weak_leaders = [row for row in leader_rows if _is_weak_flow_leader(row)]
        unique_leaders = list(dict.fromkeys(_flow_row_label(row) for row in leader_rows if not _is_weak_flow_leader(row)))
        if weak_leaders:
            leader_text = ("상대 순위 상위 축은 " + ", ".join(unique_leaders) + "입니다.") if unique_leaders else "중기 주도 유지로 읽을 상위축은 제한적입니다."
            weak_text = ", ".join(dict.fromkeys(_flow_row_label(row) for row in weak_leaders[:2]))
            leader_text += f" 별도 회복 확인 대상(약한 상위축): {weak_text}. 주도주 확정이 아니라 회복 확인 대상으로 봅니다."
        else:
            leader_text = "중기 돈흐름 상위 축은 " + ", ".join(unique_leaders) + "입니다."
        if semi_shock or kr_market_crash:
            leader_text += " 단, 1D/5D 급락 구간에서는 매수 신호가 아니라 후행 강도표로만 봅니다."
        bullets.append(leader_text)

    if isinstance(macro_data, dict) and macro_data:
        relief = []
        pressure = []
        for name, info in macro_data.items():
            if not isinstance(info, dict):
                continue
            direction = _macro_direction(info)
            if _macro_level_pressure(name, info):
                pressure.append(name + ("(고수준 부담·하락 중)" if direction == "하락" else ""))
            elif name in {"10Y 금리", "VIX", "MOVE", "유가"} and direction == "하락":
                relief.append(name)
            elif name in {"환율", "10Y 금리", "VIX", "MOVE", "유가"} and direction == "상승":
                pressure.append(name)
        if relief or pressure:
            if fed_hawkish:
                relief_text = f"{', '.join(relief[:3])} 완화 요인" if relief else "일부 지표 완화 요인"
                pressure_text = ", ".join(f"{name} 부담" for name in pressure[:3]) if pressure else "통화정책 부담"
                bullets.append(
                    f"매크로는 {relief_text}이 있지만, FOMC의 매파적 해석과 "
                    f"{pressure_text}이 겹쳐 위험자산에는 혼재/부담 우위입니다."
                )
            elif relief and pressure:
                bullets.append(
                    f"매크로는 완화({', '.join(relief[:3])})와 부담({', '.join(pressure[:3])})이 엇갈린 혼재 구간입니다."
                )
            elif pressure:
                bullets.append(f"매크로는 {', '.join(pressure[:3])} 부담이 우세합니다.")
            else:
                bullets.append(f"매크로는 {', '.join(relief[:3])} 완화 흐름입니다.")

    for summary in resolved_events.values():
        bullets.append(summary)

    non_post_events = [
        row["event"] for row in event_records
        if not ("fomc" in _lower(row["event"]) and (row["state"] == "잔여" or fomc_result_known))
        and not (resolved_events.get("boj") and any(token in _lower(row["event"]) for token in ("boj", "일본", "일은", "금융정책결정회의")))
    ]
    if post_fomc:
        bullets.append(_fomc_result_summary_text(fomc_result_type, fed_hawkish))
    if non_post_events:
        bullets.append("이벤트 리스크는 " + ", ".join(non_post_events[:3]) + " 일정 때문에 장중 변동성을 키울 수 있습니다.")
    elif events and not post_fomc and not resolved_events:
        bullets.append("이벤트 리스크는 " + ", ".join(events[:3]) + " 일정 때문에 장중 변동성을 키울 수 있습니다.")
    if pre_fomc:
        bullets.append("FOMC 전후에는 QQQ/TQQQ/QLD/SOXL 같은 성장주·레버리지 추격보다 금리 반응과 종가 확인이 우선입니다.")

    if not _summary_overview(summary_rows):
        command_lines = _flow_command_bullets(flow_snapshot)
        if command_lines:
            first_line = command_lines[0].replace("돈흐름 후보판: ", "")
            bullets.append(f"오늘 종목 정밀판정은 아직 대기 중이고, 돈흐름 후보판 기준으로는 {first_line}입니다.")

    news_count = len(_news_bullets(news_rows))
    if news_count:
        bullets.append(f"종목 뉴스는 {news_count}건을 수집했지만 RSS 제목 기준이므로 원문 확인 후 재료 강도를 판단합니다.")

    market_news_count = len(_market_news_bullets(market_news_rows))
    if market_news_count:
        bullets.append(f"시장 뉴스/서사 {market_news_count}건을 수집했습니다. 돈흐름과 같은 방향인지 확인하세요.")

    if not bullets:
        bullets.append("자동 수집 데이터가 제한적입니다. 돈흐름보다 직접 붙여넣은 뉴스/시황을 함께 확인하세요.")
    return bullets[:8]


def _build_report_context_memo(*, flow_snapshot, event_rows, index_rotation_rows, market_news_rows, news_rows,
                               summary_rows, report_context, curated, dt):
    """Publishable report (report_context given): moved verbatim from build_auto_market_memo (2026-11-30)."""
    from stock_lab_core.report_evidence import records
    from stock_lab_core.report_evidence import macro_stress, is_held, first, text, _cell
    from stock_lab_core.report_presentation import oil_explanation, macro_change, kst_time
    from stock_lab_core.today_news import partition_session_market_news
    context = dict(report_context)
    from stock_lab_core.report_news_ads import without_promotions
    for key in ("session_news", "next_session_news", "current_session_news", "other_market_news"):
        if key in context:
            context[key] = without_promotions(records(context[key]))
    # No live macro fallback: missing session data must stay missing.
    macro_data = context.get("macro_data", {})
    if context.get("news_sessions"):
        raw_news = (context.get("session_news", []) + context.get("next_session_news", []) + context.get("current_session_news", []) + context.get("other_market_news", [])
                    if "session_news" in context else records(market_news_rows) + records(news_rows))
        if "session_news" in context:
            # Optional stock RSS used to be discarded whenever market context
            # existed, making the stock-count control appear ineffective.
            raw_news = raw_news + records(news_rows)
        partition = partition_session_market_news(without_promotions(raw_news), context["news_sessions"], now=dt,
                                                  current_sessions=context.get("current_news_sessions"))
        # Source-fetch failures remain visible; old empty-bucket diagnostics
        # must not survive a fresh partition that has accepted articles.
        prior_missing = [item for item in context.get("missing", [])
                         if not re.search(r"^(KR|US):.*(?:뉴스 없음|채택 뉴스 없음)$", str(item))]
        partition["missing"] = list(dict.fromkeys(prior_missing + partition["missing"]))
        diagnostics = [item for item in partition["missing"] if re.search(r"건 제외$|종가 이후 뉴스 없음$|next_session_news.*채택 뉴스 없음$", str(item))]
        partition["news_diagnostics"] = list(dict.fromkeys(context.get("news_diagnostics", []) + diagnostics))
        partition["missing"] = [item for item in partition["missing"] if item not in diagnostics]
        context.update(partition)
    elif "session_news" not in context:
        context.update(partition_session_market_news(curated, {}, now=dt))
    curated = curate_news(context.get("session_news", []) + context.get("current_session_news", []), now=dt, limit=50, session_scoped=True)
    report_flow = {**flow_snapshot}
    if "closed_flow_rows" in context:
        aligned = {text(first(row, "Ticker", "티커")): row for row in records(context["closed_flow_rows"])}
        originals = {text(first(row, "Ticker", "티커")): row for row in records(flow_snapshot.get("flow_df"))}
        def merge_aligned(row, fresh):
            result = dict(row, **fresh)
            symbol = text(first(fresh, "Ticker", "티커"))
            for field in ("섹터", "ETF 이름", "종목명", "구분"):
                value = text(row.get(field))
                if value and (not text(fresh.get(field)) or text(fresh.get(field)) == symbol):
                    result[field] = value
            return result
        report_flow["flow_df"] = [merge_aligned(originals.get(symbol, {}), row) for symbol, row in aligned.items()]
        for key in ("us_top5", "kr_top5", "global_top"):
            report_flow[key] = [merge_aligned(row, aligned[text(first(row, "Ticker", "티커"))])
                               for row in records(flow_snapshot.get(key)) if text(first(row, "Ticker", "티커")) in aligned]
        # Themes are multi-stock aggregates, not missing single-ticker quotes.
        report_flow["theme_top5"] = [
            dict(row, 수치종류="원천 테마 집계 · 개별 ETF 종가와 별도",
                 기준일=text(first(row, "기준일", "as_of", "date")) or "원천 기준일 미제공")
            for row in records(flow_snapshot.get("theme_top5"))]
    front, missing = report_sections(context=context, news=curated,
        flow_rows=report_flow.get("flow_df"), event_rows=event_rows, summary_rows=summary_rows, now=dt)
    rows = records(summary_rows)
    held_count = sum(is_held(row) for row in rows)
    executable = sum(text(first(row, "게이트상태", "gate_state")) in {"실행가능", "EXECUTABLE"} for row in rows)
    unknown_gates = sum(not text(first(row, "게이트상태", "gate_state")) for row in rows)
    stress = macro_stress(macro_data)
    from stock_lab_core.report_input_status import report_count_status, report_scope_lines
    status = report_count_status(rows, held_count, executable)
    status += f" / 보고서 매크로 스트레스 {stress['score']} {stress['label']}(실행 여부는 종목별 게이트)" if stress["score"] is not None else " / 매크로 미수집"
    partial_references = [name for name in ("유가", "환율") if name not in macro_data or
                          (macro_data[name].get("kind") == "fixed_asof_reference" and macro_data[name].get("chg") is None)]
    if partial_references:
        status = status.replace("보고서 매크로 스트레스", "보고서 매크로 스트레스 부분합")
        status += " · 매크로 일부 조건 미확인: " + ", ".join(partial_references) + "(점수 하락을 위험 완화로 해석하지 않음)"
    if unknown_gates:
        status += f" · 게이트 미제공 {unknown_gates}개(허용으로 추정하지 않음)"
    lines = [f"# Stock Lab 자동 뉴스픽 · {dt:%Y-%m-%d %H:%M} KST", "", *report_scope_lines(rows), "", status, "", *front]
    lines.extend(["", "## 다음 세션 재료"])
    from stock_lab_core.report_catalysts import post_close_brief
    from stock_lab_core.report_evidence import citation, news_article_key
    highlighted = set(post_close_brief(context, curated, summary_rows, dt)["article_keys"])
    late = curate_news([row for row in context.get("next_session_news", [])
                        if news_article_key(row) not in highlighted], now=dt)
    for row in late:
        lines.append(f"- {row['reading_ko'] or row['title']} · {kst_time(row['published'])} {citation(dict(row, title='원문'))}")
    if not late:
        lines.append("- 채택한 기업 실적·시간외 보도는 위 핵심 재료에 표시했습니다. 추가 후속 기사 없음."
                     if highlighted else "- 출처·시각 기준을 통과한 마감 후 기사 없음/미수집")
    elsewhere = curate_news(context.get("other_market_news", []), now=dt, limit=3)
    if elsewhere:
        lines.extend(["", "## 다른 시장/다른 날짜 맥락", "한국·미국 업종의 해당 종가 원인으로 연결하지 않은 별도 보도입니다."])
        for row in elsewhere:
            lines.append(f"- {text(row.get('market'))} · {kst_time(row.get('published'))} · {citation(row)}")
    lines.extend(["", "## 매크로 수치 근거", stress["explanation"], "",
                  "지표 | 수준 | 1개월 변화 | 비교 기준일 → 종가 기준일 | 상태 | 스트레스 기여",
                  "--- | --- | --- | --- | --- | ---"])
    for item in stress["rows"]:
        original = macro_data[item["name"]]
        change = item["change"]
        lines.append(" | ".join(_cell(value) for value in (item["label"], f"{item['value']:,.2f}",
            f"{change:+.2f}%" if change is not None else "미수집", f"{original.get('base_date', '미수집')} → {item['as_of']}",
            item["state"], f"{item['contribution']:+d}")))
    lines.extend(["", oil_explanation(macro_data), macro_change(context.get("previous_macro_data"), macro_data)])
    for name, reference in macro_data.items():
        if reference.get("kind") == "fixed_asof_reference":
            lines.append(f"- {name} 고정 관측: {kst_time(reference.get('as_of_at'))} · 최초 저장 {kst_time(reference.get('captured_at'))} · {reference.get('source') or '출처 미확인'}")
            if reference.get("chg") is None:
                lines.append(f"- {name} 1개월 동일 시각 기준값 미연결: 방향 점수 미확인, 0% 변동을 뜻하지 않습니다.")
    if any(row.get("kind") == "fixed_asof_reference" for row in macro_data.values()):
        lines.append("24시간 자산은 뉴욕 16:00 완료 5분봉을 같은 기준일에 재사용합니다. 거래소 공식 정산가가 아니며, 로컬 저장은 재배포 시 소실될 수 있습니다.")
    missing_macro = set(("10Y 금리", "VIX", "MOVE", "유가", "환율")) - macro_data.keys()
    if missing_macro:
        missing.append("거래일 정렬 매크로: " + ", ".join(sorted(missing_macro)))
    rotation = _build_rotation_context(context.get("rotation_rows", index_rotation_rows), report_flow)
    if rotation.get("rows"):
        growth, defensive = rotation.get("growth_denominator", []), rotation.get("rotation_denominator", [])
        lines.extend(["", "## 스타일 비교", f"성장 [{', '.join(growth)}] / 방어 [{', '.join(defensive)}]"])
        added_growth = set(growth) - {"SOXX", "XLK", "^IXIC"}
        if added_growth:
            lines.append("바스켓 변경 참고: 기존 성장 [SOXX, XLK, ^IXIC] 대비 추가 " + ", ".join(sorted(added_growth))
                         + ". 입력 자료 확장에 따른 구성 변화로, 다른 구성일의 평균과 직접 비교하지 않습니다.")
        rotation_dates = sorted({str(row.get("기준일", "")) for row in rotation["rows"] if _rotation_market(row) == "us"})
        lines.append("미국 기준일 " + (", ".join(d for d in rotation_dates if d) or "미제공") +
                     (" · 확정 종가(장중 제외)" if "rotation_rows" in context else " · 종가/장중 구분 미확인(기존 저장 자료)"))
        if min(len(growth), len(defensive)) < 2:
            lines.append("각 스타일 독립 노출 최소 2개 미충족: 스타일 우열 판단 보류")
        else:
            lines.append(f"{rotation.get('short_key')} 평균: 성장 {_fmt_auto_pct(rotation.get('growth_avg'))}, 방어 {_fmt_auto_pct(rotation.get('rotation_avg'))}. 가격 비교이며 실제 자금 유입은 아님.")
    strategy = (f"오늘의 전략: 오늘점검 게이트 실행가능 {executable}개." if rows else
                "오늘의 전략: 오늘점검 입력 미수집으로 실행 가능 여부 미확인.")
    lines.extend(["", "## 기존 점검 · 중기 흐름 참고",
                  strategy + " 중기 순위는 별도 관찰자료이며 게이트를 우회하지 않습니다."])
    for label, key, score_key in (("돈흐름·미국 섹터", "us_top5", "돈흐름점수"),
                                  ("국내 섹터", "kr_top5", "돈흐름점수"),
                                  ("글로벌 ETF", "global_top", "돈흐름점수"),
                                  ("테마", "theme_top5", "테마돈흐름점수")):
        eligible, excluded = _rankable_flow_rows(report_flow.get(key), score_key)
        if eligible:
            lines.append(f"- {label}: " + " / ".join(_flow_bullet(row, score_key) + f" [{row.get('기준일', '기준일 미제공')} · {row.get('수치종류', '종가/장중 미확인')}]" for row in eligible[:2]))
        else:
            lines.append(f"- {label}: 비교 가능한 중기 자료 미연결")
    semis = [row for row in _rankable_flow_rows(report_flow.get("flow_df"))[0]
             if _row_ticker(row) in {"SOXX", "SMH", "DRAM"}]
    if semis:
        lines.append("- 반도체·AI: " + " / ".join(_flow_bullet(row) + f" [{row.get('기준일', '기준일 미제공')} · {row.get('수치종류', '종가/장중 미확인')}]" for row in semis[:3]))
    lines.append("해제 기준: 비중은 목표 범위 복귀, 시장방어는 해당 시장 게이트 해제, 추세는 일봉·주봉 훼손 해소 후 재계산. 가격·손익비·과열 조건도 함께 통과해야 합니다.")
    if missing:
        lines.extend(["", "데이터 누락:", *["- " + reason for reason in dict.fromkeys(missing)]])
    lines.extend(["", "---", report_footer(entrypoint=context.get("entrypoint"),
                                           queue_measurement=context.get("queue_measurement"))])
    from stock_lab_core.report_reading import compose_reading_report
    return compose_reading_report("\n".join(lines).strip(), context=context, news=curated,
                                  summary_rows=summary_rows, now=dt)


def _build_legacy_auto_memo(*, flow_snapshot, macro_data, event_rows, index_rotation_rows, market_news_rows,
                            news_rows, summary_rows, now, report_context, curated, dt):
    """Older paste-ready draft (no report_context): moved verbatim from build_auto_market_memo (2026-11-30)."""
    front, missing = report_sections(
        context=report_context, news=curated, flow_rows=flow_snapshot.get('flow_df'),
        event_rows=event_rows, summary_rows=None, now=dt,
    )
    lines = [
        "🌇 Stock Lab 자동 뉴스픽",
        _format_auto_memo_time(now),
        "━━━━━━━━━━━━",
        "📊  시 황",
        "━━━━━━━━━━━━",
        "",
    ]
    lines.extend(front)
    lines.extend(["", "━━━━━━━━━━━━", "기존 점검 · 수치 근거", "━━━━━━━━━━━━", ""])

    action_flag = _today_action_flag_line(summary_rows, macro_data)
    if action_flag:
        lines.append("🎯 실행 점검")
        lines.append(f"• {action_flag}")
        lines.append("")

    insight_lines = _auto_insight_bullets(
        flow_snapshot,
        macro_data,
        event_rows,
        news_rows,
        summary_rows,
        market_news_rows,
        index_rotation_rows,
    )
    overview = _summary_overview(summary_rows)
    if overview:
        insight_lines = [overview, *insight_lines[:7]]
    if insight_lines and report_context is None:
        lines.append("🧠 핵심 해석")
        for item in insight_lines:
            lines.append(f"• {item}")
        lines.append("")

    semis = []
    flow_df = flow_snapshot.get("flow_df")
    for row in _rankable_flow_rows(flow_df)[0][:200]:
        joined = " ".join(_lower(row.get(k, "")) for k in ("섹터", "Ticker", "ETF 이름"))
        if any(key in joined for key in ("반도체", "semiconductor", "memory", "dram", "ram", "soxx", "soxl", "smh", "0167a0")):
            semis.append(row)
    if semis:
        lines.append("🖥 반도체·AI")
        semi_longs = [row for row in semis if not _is_inverse_or_short_row(row)]
        semi_inverse = [row for row in semis if _is_inverse_or_short_row(row)]
        for row in sorted(semi_longs, key=lambda r: _flow_value(r, "돈흐름점수", -999.0), reverse=True)[:3]:
            lines.append(f"• {_flow_bullet(row)}")
        if semi_inverse:
            inverse_top = sorted(semi_inverse, key=lambda r: _flow_value(r, "돈흐름점수", -999.0), reverse=True)[0]
            lines.append(f"• 인버스 가격 지표: {_flow_bullet(inverse_top)}")
        lines.append("")

    flow_sections = [
        ("🌊 돈흐름", "미국 섹터", flow_snapshot.get("us_top5"), "돈흐름점수", 3),
        ("🇰🇷 국내 섹터", "한국 섹터", flow_snapshot.get("kr_top5"), "돈흐름점수", 3),
        ("🌐 글로벌/ETF", "글로벌", flow_snapshot.get("global_top"), "돈흐름점수", 2),
        ("🧩 테마", "테마", flow_snapshot.get("theme_top5"), "테마돈흐름점수", 3),
    ]
    used_header = set()
    for header, _, table, score_col, limit in flow_sections:
        rows, missing_count = _rankable_flow_rows(table, score_col)
        rows = rows[:limit]
        if not rows and not missing_count:
            continue
        if header not in used_header:
            lines.append(header)
            used_header.add(header)
        for row in rows:
            lines.append(f"• {_flow_bullet(row, score_col=score_col)}")
        if missing_count:
            lines.append(f"• 데이터 없음/이력 부족 {missing_count}개는 3M·돈흐름 순위에서 제외")
        lines.append("")
    if used_header:
        lines.append("※ 상태 기준: 과열=52주 상단권/급변동, 강세가속=3M 상승+가속, 둔화=상승 흐름의 감속, 약세전환=3M 음수 전환, 급락=3M 하락+가속. 가격과 돈흐름이 반대면 다이버전스로 별도 표시합니다.")
        lines.append("")

    rotation_ctx = _build_rotation_context(index_rotation_rows, flow_snapshot)
    rotation_rows = rotation_ctx.get("rows", [])
    if rotation_rows:
        short_key = rotation_ctx.get("short_key")
        lines.append("🧭 지수/스타일 로테이션")
        for market, name in (("kr", "한국"), ("us", "미국")):
            period = rotation_ctx.get(f"{market}_short_key")
            members = rotation_ctx.get(f"{market}_denominator", [])
            if members:
                lines.append(
                    f"• {name} 주요지수 {period} 평균 {_fmt_auto_pct(rotation_ctx[f'{market}_market_avg'])}: "
                    f"분모 {len(members)}개 [{', '.join(members)}]"
                )
            if rotation_ctx.get(f"{market}_market_crash"):
                lines.append(f"• {name} 시장 전체 조정/위험회피: 섹터 이동보다 지수 안정 확인이 우선입니다.")
            if period:
                lines.append(f"• {name} 세션 {period} 가격 상승: {rotation_ctx[f'{market}_rising'] or '없음'}")
                lines.append(f"• {name} 세션 {period} 가격 하락: {rotation_ctx[f'{market}_falling'] or '없음'}")
            if rotation_ctx.get(f"{market}_leaders_3m"):
                lines.append(f"• {name} 3M 중기 가격 상위: {rotation_ctx[f'{market}_leaders_3m']}")
        if short_key and rotation_ctx.get("growth_avg") is not None:
            lines.append(
                f"• 미국 스타일 {short_key} 평균 분모: 성장 [{', '.join(rotation_ctx['growth_denominator'])}], "
                f"다우·방어 [{', '.join(rotation_ctx['rotation_denominator'])}]"
            )
        if rotation_ctx.get("rotation_detected"):
            lines.append(
                f"• {short_key} 기준 성장주보다 다우·산업재·금융·방어가 강합니다 — "
                f"성장주 {_fmt_auto_pct(rotation_ctx.get('growth_avg'))}, "
                f"다우·방어 {_fmt_auto_pct(rotation_ctx.get('rotation_avg'))}"
            )
        lines.append("※ 시장별 세션의 가격수익률 비교입니다. 실제 자금 유입/유출·외국인 순매매는 미확인입니다.")
        lines.append("")

    macro_lines = _macro_bullets(macro_data)
    event_lines = _event_bullets(event_rows, market_news_rows, news_rows) if report_context is None else []
    if macro_lines or event_lines:
        lines.append("📉 매크로·이벤트")
        stress_line = _macro_stress_line(macro_data)
        if stress_line:
            lines.append(f"• {stress_line}")
        for item in macro_lines[:5]:
            lines.append(f"• {item}")
        for item in event_lines:
            lines.append(f"• {item}")
        lines.append("")

    memo_news_seen: set[str] = set()
    event_radar_lines = _news_event_radar_lines(
        market_news_rows,
        news_rows,
        index_rotation_rows,
        flow_snapshot,
        memo_news_seen,
    )
    if event_radar_lines and report_context is None:
        lines.extend(event_radar_lines)

    market_news_groups = _market_news_grouped_bullets(market_news_rows, memo_news_seen)
    if market_news_groups and report_context is None:
        lines.append("📰 시장 뉴스/서사")
        remaining = 15
        for group, items in market_news_groups.items():
            if remaining <= 0:
                break
            lines.append(f"• {group}")
            for item in items[:remaining]:
                lines.append(f"  - {item}")
                remaining -= 1
        lines.append("")

    portfolio_lines = _summary_bullets(summary_rows, macro_data)
    command_lines = _flow_command_bullets(flow_snapshot)
    lines.append("🧭 오늘점검")
    if portfolio_lines:
        for item in portfolio_lines:
            lines.append(f"• {item}")
    elif command_lines:
        lines.append("• 종목별 정밀 판정은 아직 계산 전입니다.")
        for item in command_lines:
            lines.append(f"• {item}")
    else:
        lines.append("• 오늘점검 데이터가 비어 있습니다. 오늘 종목 점검 계산/새로고침 후 매수·주의·하드차단 후보를 확인하세요.")
    lines.append("")

    news_lines = _news_bullets(news_rows, memo_news_seen)
    if news_lines and report_context is None:
        lines.append("━━━━━━━━━━━━")
        lines.append("🎯  종 목")
        lines.append("━━━━━━━━━━━━")
        lines.append("")
        for item in news_lines[:12]:
            lines.append(f"• {item}")
        lines.append("")

    if missing:
        lines.append("※ 데이터 누락이 있는 자동 생성 초안: " + " / ".join(missing))
    lines.extend(["", "---", report_footer()])
    return "\n".join(lines).strip()


def build_auto_market_memo(
    flow_snapshot: dict | None = None,
    macro_data: dict | None = None,
    event_rows=None,
    index_rotation_rows=None,
    market_news_rows=None,
    news_rows=None,
    summary_rows=None,
    now: datetime | None = None,
    report_context: dict | None = None,
) -> str:
    """Build a paste-ready market memo from existing app data.

    This produces a deterministic draft; it does not verify external facts
    beyond the data already collected by the app.
    """
    flow_snapshot = flow_snapshot if isinstance(flow_snapshot, dict) else {}
    # Strict curation is used for the publishable report. Legacy diagnostics remain
    # optional for older saved inputs that do not yet include source metadata.
    from stock_lab_core.report_evidence import KST, records
    dt = now or datetime.now(KST)
    dt = dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)
    curated = curate_news(records(market_news_rows) + records(news_rows), now=dt)
    if report_context is not None:
        return _build_report_context_memo(
            flow_snapshot=flow_snapshot, event_rows=event_rows, index_rotation_rows=index_rotation_rows,
            market_news_rows=market_news_rows, news_rows=news_rows, summary_rows=summary_rows,
            report_context=report_context, curated=curated, dt=dt)
    return _build_legacy_auto_memo(
        flow_snapshot=flow_snapshot, macro_data=macro_data, event_rows=event_rows,
        index_rotation_rows=index_rotation_rows, market_news_rows=market_news_rows, news_rows=news_rows,
        summary_rows=summary_rows, now=now, report_context=report_context, curated=curated, dt=dt)


def _build_extra_aliases(universe: Iterable[dict] | None) -> dict[str, tuple[str, ...]]:
    aliases: dict[str, tuple[str, ...]] = {}
    for item in universe or []:
        ticker = _norm(item.get("ticker", "")).upper()
        name = _norm(item.get("name", ""))
        if not ticker:
            continue
        base = re.sub(r"\.(KS|KQ)$", "", ticker, flags=re.IGNORECASE)
        item_aliases = [ticker, base]
        if name:
            item_aliases.append(name)
        aliases[ticker] = tuple(dict.fromkeys(a for a in item_aliases if a))
    return aliases


def infer_market_memo_exposures(item: dict) -> list[str]:
    text = " ".join(
        _lower(item.get(key, ""))
        for key in ("ticker", "name", "asset_class", "source", "type")
    )
    exposures: list[str] = []
    for rule in MARKET_MEMO_CATEGORY_RULES:
        if any(kw.lower() in text for kw in rule.exposure_keywords):
            exposures.append(rule.name)
    return exposures


def _action_for_link(score: float, tone: str, explicit: bool) -> str:
    if score >= 2 and "과열" in tone:
        return "관심 강화 · 추격 금지 · 눌림 확인"
    if score >= 2:
        return "정밀관측 우선 · 분할 후보"
    if score <= -2:
        return "리스크 점검 · 신규매수 보수"
    if "확인" in tone:
        return "출처 확인 후 판단"
    return "방향성 확인"


def _headline_risk_context(lines: list[str]) -> dict:
    text = " ".join(_lower(line) for line in lines)
    rotation_caution = any(
        token in text
        for token in (
            "단기 이탈", "장기주도/단기이탈", "로테이션", "다우", "산업재",
            "방어", "매도세", "추격 금지", "추격금지", "종가 확인", "눌림/종가",
        )
    )
    event_caution = any(token in text for token in ("fomc", "금리 반응", "장중 변동성", "이벤트 리스크"))
    leveraged_caution = any(token in text for token in ("tqqq", "qld", "soxl", "레버리지"))
    flow_breakdown = any(
        token in text
        for token in (
            "상대 상위", "상대 순위 상위", "주도 유지로 보기는 어렵",
            "후행 상대강도표", "후행 강도표", "하락 패턴",
            "고점대비 낙폭", "rs 회복",
        )
    )
    return {
        "rotation": rotation_caution,
        "event": event_caution,
        "leverage": leveraged_caution,
        "flow_breakdown": flow_breakdown,
        "any": rotation_caution or event_caution or leveraged_caution or flow_breakdown,
    }


def analyze_market_memo(text: str, universe: Iterable[dict] | None = None) -> dict:
    lines = split_market_memo_lines(text)
    extra_aliases = _build_extra_aliases(universe)
    current_category = ""
    line_items: list[dict] = []
    category_stats: dict[str, dict] = defaultdict(lambda: {"score": 0, "count": 0, "caution": 0, "examples": []})
    ticker_stats: dict[str, dict] = defaultdict(lambda: {"score": 0, "count": 0, "categories": set(), "examples": [], "caution": 0})
    verification_flags: list[dict] = []

    for line in lines:
        heading = _category_from_heading(line)
        if heading and len(line) <= 18:
            current_category = heading
            continue
        category = categorize_market_memo_line(line, current_category)
        if category != "기타":
            current_category = category
        if _is_generated_memo_scoring_noise(line):
            continue
        score, tags = score_market_memo_line(line, category)
        tickers = _mentioned_tickers(line, extra_aliases)

        line_item = {
            "category": category,
            "text": line,
            "score": score,
            "tone": _tone_from_score(score, int("과열/확인" in tags)),
            "tags": tags,
            "tickers": tickers,
        }
        line_items.append(line_item)

        stat = category_stats[category]
        stat["score"] += score
        stat["count"] += 1
        if "과열/확인" in tags:
            stat["caution"] += 1
        if len(stat["examples"]) < 3:
            stat["examples"].append(line)

        for ticker in tickers:
            tstat = ticker_stats[ticker]
            tstat["score"] += score
            tstat["count"] += 1
            tstat["categories"].add(category)
            if "과열/확인" in tags:
                tstat["caution"] += 1
            if len(tstat["examples"]) < 2:
                tstat["examples"].append(line)

        if any(kw in _lower(line) for kw in SOURCE_CHECK_KEYWORDS) or _source_check_reason(line) != "출처 확인 필요":
            reason = _source_check_reason(line)
            if reason != "출처 확인 필요":
                verification_flags.append({
                    "중요도": "높음" if any(x in reason for x in ("비상장", "숫자", "매크로")) else "보통",
                    "항목": line,
                    "확인사유": reason,
                })

    category_rows = []
    for category, stat in category_stats.items():
        score = float(stat["score"])
        caution = int(stat["caution"])
        category_rows.append({
            "카테고리": category,
            "톤": _tone_from_score(score, caution),
            "점수": score,
            "뉴스수": int(stat["count"]),
            "확인필요": caution,
            "대표문장": " / ".join(stat["examples"][:2]),
        })
    category_rows.sort(key=lambda row: (abs(row["점수"]), row["뉴스수"]), reverse=True)

    explicit_ticker_rows = []
    for ticker, stat in ticker_stats.items():
        score = float(stat["score"])
        tone = _tone_from_score(score, int(stat["caution"]))
        explicit_ticker_rows.append({
            "티커": ticker,
            "연결방식": "직접언급",
            "영향": tone,
            "점수": score,
            "뉴스수": int(stat["count"]),
            "카테고리": ", ".join(sorted(stat["categories"])),
            "행동": _action_for_link(score, tone, True),
            "근거": " / ".join(stat["examples"][:2]),
        })

    category_score_map = {row["카테고리"]: row for row in category_rows}
    user_link_rows: list[dict] = []
    seen_user_tickers: set[str] = set()
    for item in universe or []:
        ticker = _norm(item.get("ticker", "")).upper()
        if not ticker or ticker in seen_user_tickers:
            continue
        seen_user_tickers.add(ticker)
        name = _norm(item.get("name", ticker))
        source = _norm(item.get("source", "관심"))

        explicit = ticker in ticker_stats
        if explicit:
            stat = ticker_stats[ticker]
            score = float(stat["score"])
            categories = sorted(stat["categories"])
            tone = _tone_from_score(score, int(stat["caution"]))
            user_link_rows.append({
                "종목": name,
                "티커": ticker,
                "구분": source,
                "연결방식": "직접언급",
                "영향": tone,
                "점수": score,
                "카테고리": ", ".join(categories),
                "오늘점검": _action_for_link(score, tone, True),
                "근거": " / ".join(stat["examples"][:2]),
            })
            continue

        exposures = infer_market_memo_exposures(item)
        matched = [category_score_map[cat] for cat in exposures if cat in category_score_map]
        matched = [row for row in matched if abs(float(row.get("점수", 0))) > 0 or int(row.get("확인필요", 0)) > 0]
        if not matched:
            continue
        best = sorted(matched, key=lambda row: (abs(float(row["점수"])), int(row["뉴스수"])), reverse=True)[0]
        score = float(best["점수"])
        tone = str(best["톤"])
        user_link_rows.append({
            "종목": name,
            "티커": ticker,
            "구분": source,
            "연결방식": "테마연결",
            "영향": tone,
            "점수": score,
            "카테고리": str(best["카테고리"]),
            "오늘점검": _action_for_link(score, tone, False),
            "근거": str(best["대표문장"]),
        })

    linked_tickers = {row["티커"] for row in user_link_rows}
    for row in explicit_ticker_rows:
        if row["티커"] not in linked_tickers:
            user_link_rows.append({
                "종목": row["티커"],
                "티커": row["티커"],
                "구분": "메모언급",
                "연결방식": row["연결방식"],
                "영향": row["영향"],
                "점수": row["점수"],
                "카테고리": row["카테고리"],
                "오늘점검": row["행동"],
                "근거": row["근거"],
            })

    user_link_rows.sort(key=lambda row: (row["구분"] == "보유", abs(float(row["점수"]))), reverse=True)

    total_score = sum(float(row["점수"]) for row in category_rows)
    total_caution = sum(int(row["확인필요"]) for row in category_rows)
    hot = [row["카테고리"] for row in category_rows if float(row["점수"]) >= 2]
    weak = [row["카테고리"] for row in category_rows if float(row["점수"]) <= -2]
    risk_context = _headline_risk_context(lines)
    if risk_context["flow_breakdown"]:
        headline = "상대 상위축과 단기 훼손이 엇갈림"
        action_bias = "주도 확정 전 회복/손절선 확인"
    elif hot and risk_context["any"]:
        headline = f"{', '.join(hot[:2])} 중기 주도, 단기 로테이션/이벤트 확인 필요"
        action_bias = "레버리지 추격 금지 · 눌림/종가 확인 우선"
    elif risk_context["rotation"] and risk_context["event"]:
        headline = "중기 주도와 단기 로테이션이 엇갈림"
        action_bias = "FOMC/종가 확인 전 신규매수 보수"
    elif risk_context["leverage"] and total_caution >= 1:
        headline = "레버리지 후보는 조건부 관찰 구간"
        action_bias = "정해둔 DCA 외 추격 금지"
    elif hot and total_caution >= 2:
        headline = f"{', '.join(hot[:2])} 호재 우위지만 과열/출처 확인 필요"
        action_bias = "정밀관측 우선, 데이마켓 추격은 보수"
    elif hot:
        headline = f"{', '.join(hot[:2])} 호재 우위"
        action_bias = "강한 종목만 분할 후보"
    elif weak:
        headline = f"{', '.join(weak[:2])} 부담 우위"
        action_bias = "신규매수보다 리스크 점검"
    elif total_caution >= 2:
        headline = "재료는 많지만 확인 전 이벤트가 많음"
        action_bias = "출처 확인 후 정밀관측"
    else:
        headline = "시황 영향 혼조"
        action_bias = "가격·수급 신호 우선"

    return {
        "has_content": bool(lines),
        "headline": headline,
        "action_bias": action_bias,
        "total_score": total_score,
        "caution_count": total_caution,
        "category_rows": category_rows,
        "ticker_rows": user_link_rows,
        "verification_flags": verification_flags[:20],
        "line_items": line_items,
    }
