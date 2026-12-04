"""Issuer-published ETF expense ratios used when Yahoo fund info is unavailable.

Each value is copied verbatim from the issuer's own page or document, with the
date that source gives. Funds whose issuer figure could not be read are left
out, so the screen keeps them as 미확인. Yahoo values win when available.
"""

from __future__ import annotations

ISSUER_EXPENSE_RATIOS = {
    "VXUS": {"pct": 0.05, "basis": "Expense ratio(최근 투자설명서 기준, ETF 클래스)", "as_of": "팩트시트 2026-09-30",
             "source": "https://workplace.vanguard.com/assets/corp/fund_communications/pdf_publish/us-products/fact-sheet/F3369.pdf"},
    "RSP": {"pct": 0.20, "basis": "Total/Net expense ratio", "as_of": "확인 2026-12-04(페이지 기준일 표기 없음)",
            "source": "https://www.invesco.com/us/en/financial-products/etfs/invesco-sp-500-equal-weight-etf.html"},
    "SCHD": {"pct": 0.06, "basis": "Total Expense Ratio", "as_of": "확인 2026-12-04(페이지 기준일 표기 없음)",
             "source": "https://www.schwabassetmanagement.com/products/SCHD"},
    "IBB": {"pct": 0.44, "basis": "Expense Ratio(현행 투자설명서 기준)", "as_of": "확인 2026-12-04",
            "source": "https://www.ishares.com/us/products/239699/ishares-biotechnology-etf-ibb"},
    "XLV": {"pct": 0.08, "basis": "Gross Expense Ratio", "as_of": "2026-12-03",
            "source": "https://www.ssga.com/us/en/intermediary/etfs/state-street-health-care-select-sector-spdr-etf-xlv"},
    "CIBR": {"pct": 0.58, "basis": "Total Expense Ratio", "as_of": "2026-02-02",
             "source": "https://www.ftportfolios.com/Retail/Etf/EtfSummary.aspx?Ticker=CIBR"},
    "VTV": {"pct": 0.03, "basis": "보수 인하 후 Expense Ratio", "as_of": "2026-02-01 시행",
            "source": "https://corporate.vanguard.com/content/dam/corp/articles/pdf/expense_ratio_reduction_jan2026.pdf"},
}


def issuer_expense(ticker):
    """Return the issuer disclosure dict for ticker, or None."""
    entry = ISSUER_EXPENSE_RATIOS.get(str(ticker or "").strip().upper())
    return dict(entry) if entry else None
