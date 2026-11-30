"""Verified KR security listings, keyed by the exchange's six-character code.

Source: KIS public kospi_code.mst / kosdaq_code.mst, checked 2026-11-30.
The listing suffix belongs to the security, independently of an account or issuer.
"""

# code: (Yahoo listing, Korean short name, KRX ISIN)
VERIFIED_KR_LISTINGS = {
    "030530": ("030530.KQ", "원익홀딩스", "KR7030530000"),
    "044490": ("044490.KQ", "태웅", "KR7044490001"),
    "053800": ("053800.KQ", "안랩", "KR7053800009"),
    "075580": ("075580.KS", "세진중공업", "KR7075580001"),
    "217820": ("217820.KQ", "원익피앤이", "KR7217820000"),
    "278280": ("278280.KQ", "천보", "KR7278280003"),
}


def verified_listing(symbol: str) -> str:
    """Accept only a bare code or its KR exchange aliases. Preserve other symbols."""
    code = symbol.removesuffix(".KS").removesuffix(".KQ")
    if code in VERIFIED_KR_LISTINGS and symbol in (code, code + ".KS", code + ".KQ"):
        return VERIFIED_KR_LISTINGS[code][0]
    return symbol


def preserve_existing_listing_keys(rows, existing_keys):
    """Retain the database key of an existing holding across a listing correction."""
    by_account = {}
    for ticker, account in existing_keys:
        listing = verified_listing(ticker)
        if listing.split(".")[0] in VERIFIED_KR_LISTINGS:
            by_account.setdefault((listing, account), set()).add(ticker)
    saved = []
    for row in rows:
        aliases = by_account.get((row["ticker"], row["account_type"]), set())
        if len(aliases) > 1:
            raise ValueError(f"{row['ticker']} 동일 계좌의 기존 종목코드 중복")
        saved.append(dict(row, ticker=next(iter(aliases))) if aliases else row)
    return saved

