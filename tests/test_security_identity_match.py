"""Watchlist identity: ETFs must not match each other through generic words like 'ETF'.

Before 2026-12-04 the precision page treated 'iShares Biotechnology ETF' as already registered
because a different '... ETF' was in the watchlist, then overwrote that entry when refreshing it.
"""

import ast
from pathlib import Path
import re

import pytest

from stock_lab_core.constants import KNOWN_TICKER_DISPLAY_NAMES
from stock_lab_core.formatters import clean_symbol, normalize_ticker, sanitize_ticker_value, strip_search_prefix

_WANTED = {"SECURITY_NAME_ALIASES", "_security_name_key", "_security_ticker_keys",
           "_security_identity_keys", "_security_matches"}


@pytest.fixture(scope="module")
def matches():
    tree = ast.parse(Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8"))
    ns = dict(re=re, strip_search_prefix=strip_search_prefix, sanitize_ticker_value=sanitize_ticker_value,
              normalize_ticker=normalize_ticker, clean_symbol=clean_symbol,
              KNOWN_TICKER_DISPLAY_NAMES=KNOWN_TICKER_DISPLAY_NAMES)
    for node in tree.body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        if name in _WANTED:
            exec(compile(ast.Module([node], []), "app.py", "exec"), ns)
    return ns["_security_matches"]


@pytest.mark.parametrize("left, right", [
    (("XLV", "State Street Health Care Select Sector SPDR ETF"), ("IBB", "iShares Biotechnology ETF")),
    (("EWZ", "iShares MSCI Brazil ETF"), ("SCHD", "Schwab U.S. Dividend Equity ETF")),
    (("XLK", "Technology Select Sector SPDR"), ("XLE", "State Street Energy Select Sect")),
    (("CIBR", "First Trust NASDAQ Cybersecurit"), ("QQQ", "Invesco NASDAQ 100")),
    (("BITX", "2x Bitcoin ETF"), ("IAU", "금ETF")),
    (("418660.KS", "TIGER 미국나스닥100레버리지(합성)"), ("396500.KS", "TIGER 반도체TOP10")),
    (("069500.KS", "KODEX 200"), ("487240.KS", "KODEX AI전력핵심설비")),
])
def test_different_etfs_do_not_match(matches, left, right):
    assert not matches(left[0], right[0], left[1], right[1])


@pytest.mark.parametrize("left, right", [
    (("XLV", "State Street Health Care Select Sector SPDR ETF"), ("XLV", "")),
    (("", "Alphabet (GOOGL)"), ("GOOGL", "Alphabet")),
    (("", "삼성전자 005930"), ("005930.KS", "")),
    (("", "BRK.B"), ("BRK.B", "")),
    (("IBB", "iShares Biotechnology ETF"), ("IBB", "iShares Biotechnology ETF")),
])
def test_same_security_still_matches(matches, left, right):
    assert matches(left[0], right[0], left[1], right[1])
