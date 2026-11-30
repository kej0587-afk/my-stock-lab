from stock_lab_core.earnings_discovery import canonical_ticker
from stock_lab_core.report_company_prices import company_catalog
from stock_lab_core.security_master import listing_key, security_record


def test_issuer_aliases_do_not_merge_security_price_series():
    assert canonical_ticker("GOOG") == "GOOGL"
    rows = [{"티커": t, "종목명": t} for t in ("GOOG", "GOOGL", "005935.KS", "005930.KS")]
    assert {r["티커"] for r in rows} <= company_catalog(rows).keys()
    assert listing_key("BRK-B") == "BRK.B"


def test_sector_proxy_is_separate_from_themes_and_exchange():
    security = security_record("030530.KS")
    assert (security["id"], security["venue"], security["name"]) == ("030530.KQ", "KOSDAQ", "원익홀딩스")
    assert not security["sector"] and security["benchmark"] == "396500.KS"
    assert security["benchmark_source"].startswith("https://")
    assert len(security_record("NVDA")["themes"]) > 1
    assert security_record("SOXS")["daily_multiplier"] == -3
    assert security_record("SOXL")["daily_multiplier"] == 3


def test_conflict_and_explicit_exclusion_preserve_both_inputs():
    stock = security_record("ALAB", {"섹터벤치": "XLY(소비재)"})
    assert stock["benchmark_status"] == "충돌" and not stock["benchmark"]
    assert stock["benchmark_choices"] == ("SMH", "XLY")
    assert security_record("069500.KS")["benchmark_status"] == "대상 제외"
    snapshot = security_record("TOL", {"섹터벤치": "XLY(미국 경기소비재)"})
    assert snapshot["benchmark"] == "XLY" and not snapshot["sector"]
    assert security_record("302440.KS", {"섹터벤치": "바이오"})["benchmark"] == "244580.KS"

