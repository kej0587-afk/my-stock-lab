"""Read-only theme coverage across report prices, mixed headlines and market defense."""

from datetime import datetime, timedelta

import pandas as pd
import pytest

from stock_lab_core.report_coverage import company_coverage_lines
from stock_lab_core.report_digest import weekly_themes
from stock_lab_core.report_robot_theme import ETF, THEME, robot_watch_lines, theme_observation

NOW = datetime.fromisoformat("2026-11-30T14:00:00+09:00")
DAY = "2026-11-27"
SESSIONS = {"KR": DAY}


def test_mixed_headline_is_counted_once_and_both_topics_retain_it():
    title = "코스닥 급등 매수 사이드카…반도체 주춤, 로봇·바이오 껑충"
    item = {"title": title, "link": "https://www.hani.co.kr/arti/economy/finance/12345.html", "publisher": "한겨레",
            "published_at": "2026-11-27T11:08:00+09:00", "market": "KR"}
    future = dict(item, title="국내 로봇 수주 급등", published_at=(NOW + timedelta(hours=3)).isoformat())
    digest = weekly_themes({"session_news": [item, future]}, [item], [], NOW)
    assert digest["headlines"] == 1
    assert {g["label"] for g in digest["themes"]} == {"헬스케어·바이오", THEME}
    assert len(digest["kr_robot_articles"]) == 1
    lines = "\n".join(robot_watch_lines({"sessions": SESSIONS}, digest))
    assert "종가 또는 비교지수 미확보" in lines and title in lines and "11/27 11:08" in lines


def test_report_membership_and_relative_use_matching_kosdaq_closes():
    obs = {"date": DAY, "previous_date": "2026-11-26", "kind": "확정 종가", "return": .137}
    summary = [{"티커": "277810.KQ", "종목명": "레인보우로보틱스"}, {"티커": "108490.KQ", "종목명": "로보티즈"},
               {"티커": "999998.KQ", "종목명": "기타기업"}]
    context = {"sessions": SESSIONS, "company_prices": {"277810.KQ": obs, "108490.KQ": dict(obs, **{"return": .0784}),
               "999998.KQ": obs}, "prices": {"^KQ11": dict(obs, **{"return": .0813})}, "market_defense": "위험"}
    rows = company_coverage_lines(context, summary, "KR")
    robot = next(line for line in rows if THEME in line)
    assert "2/2" in robot and "+5.57%p" in robot and "-0.29%p" in robot
    assert any("업종 미연결" in line and "기타기업" in line for line in rows)
    context["prices"]["^KQ11"]["previous_date"] = "2026-11-25"
    assert "KOSDAQ 대비" not in "\n".join(company_coverage_lines(context, summary, "KR"))


def observed_frames():
    dates = pd.bdate_range(end=DAY, periods=80)
    base = pd.DataFrame({"Close": range(100, 180)}, index=dates)
    etf = base.copy()
    etf["RegularBase"] = etf.Close.shift(1)
    etf.attrs.update(price_basis="KRX_regular", source="Npay KRX", report_regular_previous="2026-11-26",
                     report_regular_expected=DAY)
    return {ETF: etf, "^KS11": base}


def test_theme_observation_reuses_date_aligned_regular_prices():
    frames = observed_frames()
    obs = theme_observation(frames, SESSIONS, NOW, fetch=False)
    assert obs["date"] == DAY and obs["trend"]["rs_20d_change"] == 0 and obs["amount"] is None
    assert "추세 확인 대기" in "\n".join(robot_watch_lines({"sessions": SESSIONS, "kr_robot_observation": obs}, {}))


def test_fetched_activity_uses_only_the_matched_completed_day(monkeypatch):
    from stock_lab_core import kr_regular_history
    frames = observed_frames()
    history = frames[ETF]
    items = [{"tradingDateKst": str(day.date()), "regularMarketClosingPrice": str(row.Close),
              "basePrice": str(row.RegularBase), "tradingVolume": "1250", "tradingValue": "890000000"}
             for day, row in history.iloc[1:].iterrows()]
    items += [{"tradingDateKst": "2026-11-30", "regularMarketClosingPrice": "500",
               "basePrice": "179", "tradingVolume": "9999", "tradingValue": "1"}, None]
    monkeypatch.setattr(kr_regular_history, "load_regular_payload", lambda ticker: {"items": items})
    obs = theme_observation(frames, SESSIONS, NOW, fetch=True)
    assert obs["date"] == DAY and obs["volume"] == 1250 and obs["amount"] == 890000000
    lines = "\n".join(robot_watch_lines({"sessions": SESSIONS, "kr_robot_observation": obs}, {}))
    assert "1,250주" in lines and "8.9억원" in lines and "9,999" not in lines


@pytest.mark.parametrize("broken", ["wrong_basis", "missing_previous", "no_index", "unfinished"])
def test_missing_or_intraday_inputs_do_not_generate_theme_strength(broken):
    frames = observed_frames()
    sessions = SESSIONS
    if broken == "wrong_basis":
        frames[ETF].attrs.clear()
    elif broken == "missing_previous":
        frames["^KS11"] = frames["^KS11"].drop(pd.Timestamp("2026-11-26"))
    elif broken == "no_index":
        del frames["^KS11"]
    else:
        sessions = {"KR": "2026-11-30"}
    assert theme_observation(frames, sessions, NOW, fetch=False) == {}

