"""Offline November sector study. Input schemas and frozen criteria are in the study notes."""

import argparse
import ast
import csv
import json
import subprocess
from pathlib import Path

import pandas as pd

from scripts.replay_theme_strength import member_strength
from stock_lab_core.kr_regular_history import regular_close_frame
from stock_lab_core.market_observation import build_sector_rotation
from stock_lab_core.report_eventstudy import _exchange_schedule
from stock_lab_core.report_leadership import price_reading

START, END = "2026-11-06", "2026-11-30"
PROXIES = {
    "휴머노이드·로봇": "445290", "국내 AI 반도체·소부장": "396500",
    "바이오·제약": "244580", "전력·에너지 인프라": "487240",
    "우주항공·방산": "449450", "2차전지 밸류체인": "305540", "HBM/메모리": None,
}
METRICS = ("return_5d", "return_20d", "return_3m", "rs_5d_change", "rs_20d_change")
YES, NO, UNKNOWN = "확인", "미충족", "미확인"


def member_phases(frame):
    values = member_strength(frame)
    close, index = values["close"], values["index"]
    complete = close.rolling(4).count().eq(4) & index.rolling(4).count().eq(4)
    keep = (values.strong.shift(2) & close.shift(1).gt(close.shift(3))
            & close.gt(close.shift(3)) & close.ge(close.shift(2))
            & (close / close.shift(3)).gt(index / index.shift(3)))
    values["A"] = values.strong & values.volume_expansion
    values["B"] = keep.where(complete)
    return values


def breadth(flags):
    count = int(flags.sum())
    if count >= 2:
        return YES
    if len(flags) < 2 or count + flags.isna().sum() >= 2:
        return UNKNOWN
    return NO


def transition(previous, current):
    if previous is None:
        return "첫 확인" if current == YES else "구간 시작"
    if previous == current:
        return ""
    if current == UNKNOWN:
        return "자료 미확인"
    if current == YES:
        return "재확인" if previous == UNKNOWN else "전환"
    return "이탈" if previous == YES else "미충족 확인"


def theme_days(observations, days):
    """Columns use the supplied full calendar; outcomes stop at the study end."""
    members = {code: member_phases(frame.loc[:days[-1]]) for code, frame in observations.items()}
    results = []
    for day in days:
        row = {"거래일": day.date().isoformat(), "표본": len(members)}
        for phase in ("strong", "A", "B"):
            flags = pd.Series({code: v.at[day, phase] for code, v in members.items()}, dtype="boolean")
            names = sorted(flags.index[flags.fillna(False)])
            key = "가격확산" if phase == "strong" else phase
            row.update({key: breadth(flags), key + "회원": "|".join(names),
                        key + "수": len(names), key + "미확인수": int(flags.isna().sum())})
            if phase != "strong":
                gains = [members[s].at[day, "forward"] for s in names]
                row[key + " 5일후 %p"] = (sum(gains) / len(gains) if len(gains) >= 2
                                         and all(pd.notna(x) for x in gains) else None)
        results.append(row)
    return results


def trend_for_day(code, frame, benchmark, day):
    if not code:
        return UNKNOWN, "전용 ETF 미지정", {}
    # A benchmark row with a missing close must remain in the session calendar.
    window = benchmark.loc[:day].tail(64)
    if len(window) < 64 or window.Close.isna().any():
        return UNKNOWN, "지수 64거래일 미확인", {}
    recent = frame.reindex(window.index)
    if recent.Close.isna().any() or recent.RegularBase.iloc[1:].isna().any():
        return UNKNOWN, "ETF 64거래일 미확인", {}
    if recent.RegularBase.iloc[1:].ne(recent.Close.shift().iloc[1:]).any():
        return UNKNOWN, "ETF 기준가 불연속", {}
    ticker = code + ".KS"
    result = build_sector_rotation(
        {ticker: recent, "^KS11": window}, sessions={"KR": day.date().isoformat()},
        as_of=day.tz_localize("Asia/Seoul") + pd.Timedelta(hours=18),
        sector_map={ticker: {"kind": "sector_etf", "market": "KR"}},
    )
    rows = result["markets"].get("KR", {}).get("rows", [])
    if not rows:
        return UNKNOWN, "ETF·지수 정렬 미확인", {}
    label = price_reading(rows[0])[0]
    if label == "자료 부족":
        return UNKNOWN, label, {}
    return (YES if label == "상승 추세 후보" else NO), label, {k: rows[0][k] for k in METRICS}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def cohort(archive):
    with (archive / "한미_상장마스터.csv").open(encoding="utf-8-sig") as src:
        stocks = {r["공급처 종목코드"]: r["시장"] for r in csv.DictReader(src)
                  if r["시장"] in ("KOSPI", "KOSDAQ") and r["공급처 상품그룹"] == "ST"}
    text = subprocess.check_output(["git", "show", "c4efcd58:stock_lab_core/money_flow.py"])
    groups = next(ast.literal_eval(n.value) for n in ast.parse(text).body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "IMAGE_THEME_GROUPS" for t in n.targets))
    ledger = subprocess.check_output([
        "git", "show", "f6b30571:docs/research/individual_stocks_20261129/kr/manifest.json",
    ])
    sample = set(json.loads(ledger)["naver"])
    sample.update(("108490", "277810"))
    universe = {name: set() for name in PROXIES}
    for group in groups:
        theme = group["theme"]
        if theme not in universe:
            continue
        for subgroup, pairs in group["groups"]:
            codes = {s.split(".")[0] for _, s in pairs if s.endswith((".KS", ".KQ"))} & stocks.keys()
            universe[theme].update(codes)
            if theme == "국내 AI 반도체·소부장" and subgroup == "HBM/메모리":
                universe[subgroup].update(codes)
    return stocks, universe, {t: codes & sample for t, codes in universe.items()}


def dated_series(values):
    result = pd.Series(values, dtype=float)
    result.index = pd.to_datetime(result.index)
    return result.sort_index()


def member_frame(code, board, dates, archive, earlier, query, snapshots, schedule):
    chart = query["new_chart"].get(code, snapshots.get(code + "-J", {}))
    if chart.get("identity") != code or chart.get("rt_cd") != "0":
        chart = {}
    refs = {}
    for path in (earlier / f"sessions-{code}.json", archive / f"{code}.json"):
        if path.exists():
            data = regular_close_frame(read_json(path), END + " 18:00+09:00", schedule=schedule)
            # The previous study collected the earlier snapshot before the 11/30 close.
            if path.parent == earlier:
                data = data.loc[data.index < END]
            for d, price in data.Close.items():
                refs.setdefault(d, []).append(price)
    index = dated_series(query["indices"]["1001" if board == "KOSDAQ" else "0001"])
    rows = []
    for day in dates:
        key = day.strftime("%Y%m%d")
        hist = chart.get("bars", {}).get(key, {})
        other = query["recent"].get(code, {}).get(key, {})
        close, volume = int(hist.get("stck_clpr") or 0), int(hist.get("acml_vol") or 0)
        verified = (close > 0 and volume > 0 and close == int(other.get("stck_clpr") or 0)
                    and all(close == x for x in refs.get(day, [])))
        rows.append((close, volume, index.get(day), verified,
                     not other or volume == int(other.get("acml_vol") or 0)))
    return pd.DataFrame(rows, index=dates, columns=["close", "volume", "index_close", "verified", "volume_verified"])


def replay(archive, earlier, extra):
    schedule = _exchange_schedule("KR", "2026-07-01", END)
    dates = pd.DatetimeIndex(schedule.index).tz_localize(None)
    days = dates[(dates >= START) & (dates <= END)]
    stocks, universe, samples = cohort(archive)
    query = read_json(archive / "strength-queries.json")
    snapshots = read_json(archive / "kis-observations.json")["records"]
    observations = {s: member_frame(s, stocks[s], dates, archive, earlier, query, snapshots, schedule)
                    for s in sorted(set.union(*samples.values()))}
    index = pd.read_csv(earlier / "chart-KOSPI.txt", sep="|", header=None, dtype={0: str})
    if index[0].duplicated().any():
        raise ValueError("Duplicate KOSPI chart session")
    base = dated_series(dict(zip(index[0], index[4]))).reindex(dates)
    cross = dated_series(query["indices"]["0001"]).reindex(dates)
    base = base.where(cross.isna() | base.eq(cross))
    benchmark = base.to_frame("Close")
    results = []
    for theme, code in PROXIES.items():
        frame = pd.DataFrame(columns=["Close", "RegularBase"])
        if code:
            source = (earlier if code == "445290" else extra) / f"sessions-{code}.json"
            payload = read_json(source) if source.exists() else {}
            frame = regular_close_frame(payload, END + " 18:00+09:00", schedule=schedule)
            if code == "445290":
                frame = frame.loc[frame.index < END]  # Archive was captured during this session.
        rows = theme_days({s: observations[s] for s in sorted(samples[theme])}, days)
        prev = {}
        for day, row in zip(days, rows):
            state, label, metrics = trend_for_day(code, frame, benchmark, day)
            row.update({"테마": theme, "등록": len(universe[theme]), "ETF": code,
                        "C": state, "C 판독": label, **metrics})
            for phase in ("A", "B", "C"):
                row[phase + " 변화"] = transition(prev.get(phase), row[phase])
                prev[phase] = row[phase]
            results.append(row)
    return pd.DataFrame(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "earlier", "extra", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    replay(args.archive, args.earlier, args.extra).to_csv(
        args.output, index=False, encoding="utf-8", float_format="%.8f", lineterminator="\n")
