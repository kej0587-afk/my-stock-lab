"""Read-only projection of existing security, issuer, benchmark and theme records."""

from functools import lru_cache
import json
from pathlib import Path
import re

from stock_lab_core.decision_brief import text
from stock_lab_core.security_identity import VERIFIED_KR_LISTINGS, verified_listing


BENCHMARK_LABELS = {
    "069500.KS": "KODEX 200",
    "379810.KS": "나스닥100(국내상장)",
    "379800.KS": "S&P500(국내상장)",
    "QQQM": "QQQM(나스닥100)",
    "SPY": "SPY(S&P500)",
    "DRAM": "DRAM(메모리 ETF)",
    "MAGS": "MAGS(Magnificent 7)",
    "0227L0.KS": "HANARO 미국에이전틱AI TOP2+",
    "^KS11": "KOSPI 종합지수",
    "SMH": "SMH(반도체)",
    "SOXX": "SOXX(반도체)",
    "CIBR": "CIBR(사이버보안)",
    "IGV": "IGV(소프트웨어)",
    "IBB": "IBB(바이오)",
    "COPX": "COPX(구리광산)",
    "BTC-USD": "BTC(비트코인)",
    "XLK": "XLK(미국 기술)",
    "XLI": "XLI(미국 산업재)",
    "XLC": "XLC(미국 커뮤니케이션)",
    "XLV": "XLV(미국 헬스케어)",
    "XLF": "XLF(미국 금융)",
    "XLE": "XLE(미국 에너지)",
    "XLY": "XLY(미국 경기소비재)",
    "XLP": "XLP(미국 필수소비재)",
    "XLB": "XLB(미국 소재)",
    "XLU": "XLU(미국 유틸리티)",
    "VNQ": "VNQ(미국 리츠/부동산)",
    "396500.KS": "한국 반도체",
    "487240.KS": "전력인프라",
    "494670.KS": "조선",
    "449450.KS": "방산",
    "305540.KS": "2차전지",
    "139260.KS": "IT/기술",
    "434730.KS": "HANARO 원자력iSelect",
    "479850.KS": "HANARO K-뷰티",
    "139250.KS": "에너지화학",
    "139270.KS": "금융",
    "244580.KS": "바이오",
    "329200.KS": "리츠/부동산",
    "139220.KS": "건설/유틸",
    "091180.KS": "자동차",
}


def listing_key(ticker):
    raw = text(ticker, "").upper()
    return verified_listing({"005930": "005930.KS", "005935": "005935.KS", "000660": "000660.KS",
                             "BRK-B": "BRK.B", "BRK-A": "BRK.A"}.get(raw, raw))


@lru_cache(maxsize=1)
def sector_benchmarks():
    path = Path(__file__).resolve().parents[1] / "sector_map.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        import warnings
        warnings.warn(f"sector_map.json 을 찾을 수 없습니다: {path}")
        return {}
    return {key: tuple(value) for key, value in data.items() if not key.startswith("_") and isinstance(value, list)}


@lru_cache(maxsize=1)
def theme_memberships():
    from stock_lab_core.money_flow import IMAGE_THEME_UNIVERSE

    members = {}
    for row in IMAGE_THEME_UNIVERSE:
        group = (row["테마"], row["하위테마"])
        groups = members.setdefault(listing_key(row["ticker"]), [])
        if group not in groups:
            groups.append(group)
    return {symbol: tuple(groups) for symbol, groups in members.items()}


def security_record(ticker, row=None, *, sector="", name=""):
    from stock_lab_core.relative_strength import get_sector_provenance
    from stock_lab_core.leveraged_product_view import PRODUCTS

    row = row or {}
    symbol = listing_key(ticker)
    code = symbol.partition(".")[0] if symbol.endswith((".KS", ".KQ")) else ""
    verified = VERIFIED_KR_LISTINGS.get(code)
    observed = text(row.get("섹터벤치"), "")
    match = re.fullmatch(r"([A-Z0-9.^-]+)(?:\s*\(([^)]+)\))?", observed)
    mapped = [ticker for ticker, display in BENCHMARK_LABELS.items() if display == observed]
    observed_symbol = mapped[0] if len(mapped) == 1 else match.group(1) if match else ""
    entry = sector_benchmarks().get(code or symbol)
    reference, label = entry or ("", "")
    excluded = entry is not None and not reference
    conflict = bool(entry is not None and observed_symbol and reference != observed_symbol)
    benchmark = "" if conflict else reference or observed_symbol
    provenance = get_sector_provenance(symbol, benchmark) if benchmark else {}
    primary = text(sector, "")
    if primary == "업종 미연결":
        primary = ""
    product = PRODUCTS.get(code or symbol)
    product_type = text(row.get("유형"), "개별주" if verified else "")
    daily_target = {"SOXL": 3, "SOXS": -3}.get(symbol)
    if daily_target is not None:
        product_type = "레버리지 인버스 ETF" if daily_target < 0 else "레버리지 ETF"
    return {
        "id": symbol, "name": verified[1] if verified else text(row.get("종목명"), name or symbol),
        "type": product_type, "kr_code": code, "isin": verified[2] if verified else "",
        "underlying_index": "NYSE Semiconductor Index" if daily_target is not None else "",
        "daily_multiplier": daily_target, "subindustry": text(row.get("세부 업종"), ""),
        "venue": {"KS": "KOSPI", "KQ": "KOSDAQ"}.get(symbol.rpartition(".")[2], ""),
        "yahoo": {"BRK.B": "BRK-B", "BRK.A": "BRK-A"}.get(symbol, symbol), "kis_kr": code,
        "listing_source": "KIS 종목 마스터 · 2026-11-30" if verified else "",
        "sector": primary, "sector_source": "기존 대표 기업 분류" if primary else "",
        "themes": theme_memberships().get(symbol, ()), "theme_source": "돈흐름 등록 테마",
        "benchmark": benchmark, "benchmark_label": label or (match.group(2) if match else "") or "",
        "benchmark_source": text(provenance.get("섹터분류출처") or row.get("섹터분류출처"),
                                 "sector_map.json" if reference else "오늘점검 결과" if observed_symbol else ""),
        "benchmark_date": text(provenance.get("섹터검증일") or row.get("섹터검증일"), ""),
        "benchmark_status": "충돌" if conflict else "대상 제외" if excluded else "연결" if benchmark else "미연결",
        "benchmark_choices": (reference, observed_symbol),
        "product_target": product[0] if product else "", "product_source": product[3] if product else "",
    }

