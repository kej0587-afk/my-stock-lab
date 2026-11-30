import json
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kr_ledger_close_check import verify_ledger_closes

CODE = "108490"
NOW = pd.Timestamp("2026-11-30 18:00", tz="Asia/Seoul")


@pytest.mark.parametrize("failure", [None, "missing", "venue", "different_close", "disputed", "future", "volume", "duplicate"])
def test_regular_close_confirmation_preserves_input(tmp_path, monkeypatch, failure):
    dates = pd.to_datetime(["2026-11-27", "2026-11-30"])
    frame = pd.DataFrame(dict(Open=100, High=110, Low=98, Close=[100, 105], Volume=10), index=dates)
    before = frame.copy()
    evidence = dict(code=CODE, received_at=NOW.isoformat(), items=[
        dict(tradingDateKst=str(d.date()), regularMarketClosingPrice=c, basePrice=100, regularMarketChangePrice=c-100)
        for d, c in zip(dates, (100, 105))
    ], source_url=f"https://stock.naver.com/api/stockSecurity/items/v2/domestic/{CODE}/daily-prices/paged",
        krx_daily=dict(code=CODE, market="J", period="D", adjustment="1", bars={"20261130": dict(
            stck_oprc="100", stck_hgpr="110", stck_lwpr="98", stck_clpr="105", acml_vol="10")}))
    if failure == "venue":
        evidence["krx_daily"]["market"] = "UN"
    elif failure == "different_close":
        evidence["items"][0].update(regularMarketClosingPrice=98, regularMarketChangePrice=-2)
    elif failure == "disputed":
        evidence["disputed_dates"] = ["2026-11-30"]
    elif failure == "future":
        evidence["received_at"] = (NOW + pd.Timedelta(days=1)).isoformat()
    elif failure == "volume":
        evidence["krx_daily"]["bars"]["20261130"]["acml_vol"] = "11"
    elif failure == "duplicate":
        evidence["items"].append(evidence["items"][0])
    if failure != "missing":
        (tmp_path / (CODE + ".json")).write_text(json.dumps(evidence), encoding="utf-8")
    monkeypatch.setenv("STOCK_LAB_KR_CLOSE_EVIDENCE_DIR", str(tmp_path))
    if failure:
        with pytest.raises(ValueError, match="미확인"):
            verify_ledger_closes(CODE, frame, dates[0], 1, NOW)
    else:
        verify_ledger_closes(CODE, frame, dates[0], 1, NOW)
    pd.testing.assert_frame_equal(before, frame)

