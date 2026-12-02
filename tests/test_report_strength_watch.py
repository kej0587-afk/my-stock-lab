import pandas as pd
from stock_lab_core.report_strength_watch import member_reading, strength_lines, _breadth, _proxy
from stock_lab_core.report_eventstudy import _exchange_schedule


def test_early_strength_shows_under_defense_and_missing_volume_stays_unknown():
    days = _exchange_schedule("KR","2026-07-01","2026-11-27").index
    base = pd.DataFrame({"Close":100.},index=days)
    asset = pd.DataFrame({"Close":list(range(200,200+len(days)))},index=days)
    asset["RegularBase"] = asset.Close.shift()
    asset.attrs["price_basis"]="KRX_regular"
    frames = {"005930.KS":asset,"000660.KS":asset,"^KS11":base,"396500.KS":asset}
    ctx = {"sessions":{"KR":"2026-11-27"},"price_frames":frames,"market_guard":{"action":"신규매수 중단"}}
    lines = "\n".join(strength_lines(ctx,"2026-11-27 18:00+09:00"))
    assert all(s in lines for s in ("HBM/메모리","2/2개","거래량 동반 미확인","회복 지속 2개 확인","신규매수 중단"))
    ctx["strength_frames"] = {s:frames.pop(s) for s in ("005930.KS","000660.KS")}
    assert lines == "\n".join(strength_lines(ctx,"2026-11-27 18:00+09:00"))
    assert "미확인" in strength_lines(ctx,"2026-11-27 12:00+09:00")[1]
    assert _proxy("396500.KS",frames,days[-64:])[1]=="상승 추세 후보"
    asset.iloc[-40,1] += 1
    assert _proxy("396500.KS",frames,days[-64:])[1]=="미확인"
    assert _breadth([True])=="미확인"
    assert member_reading("005930.KQ",frames,days)[0] is None
