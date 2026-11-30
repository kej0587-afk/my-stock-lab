import pytest

from app import resolve_display_name_for_ticker
from stock_lab_core.earnings_discovery import canonical_ticker
from stock_lab_core.formatters import ensure_kr_suffix_if_code
from stock_lab_core.prices import _yfinance_history_candidates
from stock_lab_core.security_identity import VERIFIED_KR_LISTINGS, preserve_existing_listing_keys


def test_existing_holding_keys_are_preserved_per_account():
    row = {"ticker": "053800.KQ", "account_type": "일반", "qty": 3}
    assert preserve_existing_listing_keys([row], [("053800.KS", "일반")])[0]["ticker"] == "053800.KS"
    assert preserve_existing_listing_keys([row], [("053800.KS", "연금")]) == [row]
    with pytest.raises(ValueError, match="중복"):
        preserve_existing_listing_keys([row], [("053800.KS", "일반"), ("053800.KQ", "일반")])
    assert row["ticker"] == "053800.KQ"


@pytest.mark.parametrize("code", VERIFIED_KR_LISTINGS)
def test_verified_listing_across_input_and_provider_paths(code):
    ticker, name, _ = VERIFIED_KR_LISTINGS[code]
    for alias in (code, code + ".KS", code + ".KQ"):
        assert ensure_kr_suffix_if_code(alias) == canonical_ticker(alias) == ticker
        assert _yfinance_history_candidates(alias) == [ticker]
        assert resolve_display_name_for_ticker(alias) == name


def test_unrelated_listings_and_share_classes_keep_their_provider_paths():
    assert ensure_kr_suffix_if_code("005935.KS") == "005935.KS"
    assert ensure_kr_suffix_if_code("ABCDEF") == "ABCDEF"
    assert _yfinance_history_candidates("BRK.B") == ["BRK-B"]
    assert _yfinance_history_candidates("005930") == ["005930", "005930.KS", "005930.KQ"]

