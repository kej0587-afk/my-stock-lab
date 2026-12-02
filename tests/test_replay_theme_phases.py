import pandas as pd
import pytest

from scripts.replay_theme_phases import NO, UNKNOWN, YES, member_phases, theme_days, transition, trend_for_day


def stock(prices, dates):
    return pd.DataFrame({"close": prices, "index_close": 100., "volume": 10., "verified": True}, index=dates)


def test_persistence_tracks_same_members_and_complete_sessions_without_volume_requirement():
    dates = pd.bdate_range("2026-01-02", periods=4)
    leader = stock([100., 110., 104., 110.], dates)
    late = stock([100., 100., 104., 115.], dates)
    row = theme_days({"a": leader, "b": late}, dates[-1:])[0]
    assert (row["B"], row["B수"], row["B회원"]) == (NO, 1, "a")
    row = theme_days({"a": leader, "b": leader}, dates[-1:])[0]
    assert row["B"] == YES and row["A"] != YES
    missing = leader.drop(dates[2]).reindex(dates)
    assert theme_days({"a": leader, "b": missing}, dates[-1:])[0]["B"] == UNKNOWN
    for field, i, value in [("close", 2, 99.), ("close", 3, 109.), ("index_close", 3, 115.)]:
        changed = leader.copy()
        changed.iloc[i, changed.columns.get_loc(field)] = value
        assert not member_phases(changed).iloc[-1]["B"]


def test_volume_members_supply_own_five_session_outcome_and_future_is_not_a_feature():
    dates = pd.bdate_range("2026-01-02", periods=28)
    day = dates[21]
    frame = stock([100.] * len(dates), dates)
    frame.loc[day:, "close"] = 110.
    frame.at[day, "volume"] = 20.
    frame.at[dates[26], "close"] = 121.
    price_only = frame.copy()
    price_only.at[day, "volume"] = 8.
    price_only.at[dates[26], "close"] = 1.
    members = {"a": frame, "b": frame.copy(), "c": price_only}
    full = theme_days(members, dates[21:])[0]
    cut = theme_days(members, dates[21:22])[0]
    assert full["A회원"] == "a|b" and full["가격확산수"] == 3
    assert full["A 5일후 %p"] == pytest.approx(10.)
    assert cut["A 5일후 %p"] is None
    assert all(full[key] == cut[key] for key in ("A", "B", "A회원", "B회원", "가격확산"))
    members["b"].at[dates[26], "verified"] = False
    assert theme_days(members, dates[21:])[0]["A 5일후 %p"] is None


def test_proxy_uses_existing_trend_requires_unbroken_calendar_and_does_not_represent_breadth():
    dates = pd.bdate_range("2026-01-02", periods=70)
    close = pd.Series(range(100, 170), index=dates, dtype=float)
    asset = pd.DataFrame({"Close": close, "RegularBase": close.shift()})
    benchmark = pd.DataFrame({"Close": 100.}, index=dates)
    assert trend_for_day("445290", asset, benchmark, dates[-1])[:2] == (YES, "상승 추세 후보")
    broken = asset.copy()
    broken.at[dates[-40], "RegularBase"] += 1
    assert trend_for_day("445290", broken, benchmark, dates[-1])[:2] == (UNKNOWN, "ETF 기준가 불연속")
    assert trend_for_day("445290", asset.drop(dates[-31]), benchmark, dates[-1])[0] == UNKNOWN
    benchmark.at[dates[-36], "Close"] = None
    assert trend_for_day("445290", asset, benchmark, dates[-1])[0] == UNKNOWN
    assert trend_for_day(None, asset, benchmark, dates[-1])[0] == UNKNOWN


def test_transition_does_not_invent_a_date_across_missing_evidence():
    assert [transition(p, YES) for p in (None, NO, UNKNOWN, YES)] == ["첫 확인", "전환", "재확인", ""]
    assert transition(YES, NO) == "이탈"
