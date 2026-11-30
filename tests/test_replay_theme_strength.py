import pandas as pd
import pytest

from scripts.replay_theme_strength import evaluate_theme


def fixture():
    dates = pd.bdate_range("2024-01-02", periods=32)
    day = dates[23]
    df = pd.DataFrame({"close": 100., "index_close": 100., "volume": 10., "verified": True}, index=dates)
    df.loc[day:, "close"] = 110.
    df.loc[day, "volume"] = 20.
    df.at[dates[28], "close"] = 99.
    return dates, day, {"A": df.copy(), "B": df.copy()}


def test_observation_uses_only_prior_volume_and_outcome_uses_fifth_future_session():
    dates, day, data = fixture()
    def row(dates):
        return evaluate_theme(data, data, dates, start=day, end=day)[0]
    full, truncated = row(dates), row(dates[:24])
    for key in ("관찰 회원", "동반 상승", "거래량 동반"):
        assert full[key] == truncated[key]
    assert full["거래량 동반"] == "관찰"
    assert full["5일 후 상대수익률 %p"] == pytest.approx(-10.)
    assert pd.isna(truncated["5일 후 상대수익률 %p"])


def test_disputed_price_and_volume_are_distinguished():
    dates, day, data = fixture()
    data["A"]["volume_verified"] = True
    data["A"].at[day, "volume_verified"] = False
    row = evaluate_theme(data, data, dates, start=day, end=day)[0]
    assert row["동반 상승"] == "관찰" and row["거래량 동반"] == "미확인"
    data["B"].at[dates[22], "verified"] = False
    row = evaluate_theme(data, data, dates, start=day, end=day)[0]
    assert row["가격 확인"] == 1 and row["동반 상승"] == "미확인"


def test_single_member_never_supports_a_sector_breadth_claim():
    dates, day, data = fixture()
    row = evaluate_theme(["A"], data, dates, start=day, end=day)[0]
    assert row["동반 상승"] == "미확인" and pd.isna(row["5일 후 상대수익률 %p"])

