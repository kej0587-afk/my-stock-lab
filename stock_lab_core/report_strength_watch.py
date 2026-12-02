"""Closed-session observation from existing report frames. No additional data requests."""
from functools import lru_cache
import json
from pathlib import Path

import pandas as pd

from stock_lab_core.market_observation import _closes
from stock_lab_core.report_eventstudy import _exchange_schedule
from stock_lab_core.report_leadership import price_reading
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


@lru_cache(maxsize=32)
def sample(day=None):
    root = Path(__file__).with_name("data")
    groups = json.loads(root.joinpath("kr_strength_sample_20261105.json").read_text(encoding="utf8"))
    extra = json.loads(root.joinpath("kr_strength_bio_extension.json").read_text(encoding="utf8"))
    if day is None or str(day) >= extra["effective_from"]:
        groups["바이오·제약"]["members"].update({s:r["name"] for s,r in extra["members"].items()})
    return groups


def _series(frame, column, dates):
    return _closes(frame, column).reindex(dates)


def member_reading(ticker, frames, dates):
    frame = frames.get(ticker)
    if frame is None or frame.attrs.get("price_basis") != "KRX_regular":
        return None, None, None, None
    market = frames.get("^KS11" if ticker.endswith(".KS") else "^KQ11")
    px, ix = _series(frame, "Close", dates), _series(market, "Close", dates)
    price = volume = sustained = excess = None
    if px.tail(2).notna().all() and ix.tail(2).notna().all():
        move = px.iloc[-1] / px.iloc[-2] - 1
        excess = move - (ix.iloc[-1] / ix.iloc[-2] - 1)
        price = bool(move > 0 and excess > 0)
        if not price:
            volume = False
        elif frame.attrs.get("volume_basis") == "KRX_regular":
            vol = _series(frame, "Volume", dates).tail(21)
            if len(vol) == 21 and vol.notna().all():
                volume = bool(vol.iloc[-1] > vol.iloc[:-1].mean())
    if px.tail(4).notna().all() and ix.tail(4).notna().all():
        p0,p1,p2,p3 = px.iloc[-4:]
        i0,i1,_,i3 = ix.iloc[-4:]
        sustained = bool(p1 > p0 and p1/p0 > i1/i0 and min(p2,p3) > p0 and p3 >= p1 and p3/p0 > i3/i0)
    return price, volume, sustained, excess


def _breadth(flags):
    n = flags.count(True)
    if n >= 2:
        return f"{n}개 확인"
    return "미확인" if len(flags) < 2 or n + flags.count(None) >= 2 else "미충족"


def _proxy(ticker, frames, dates):
    frame = frames.get(ticker)
    if frame is None or frame.attrs.get("price_basis") != "KRX_regular" or "RegularBase" not in frame:
        return None, "미확인"
    px = _series(frame, "Close", dates)
    ix = _series(frames.get("^KS11"), "Close", dates)
    base = _series(frame, "RegularBase", dates)
    def continuous(n):
        return (len(dates) >= n+1 and px.tail(n+1).notna().all() and ix.tail(n+1).notna().all()
                and base.tail(n).eq(px.shift().tail(n)).all())
    if not continuous(5):
        return None, "미확인"
    def change(series, n):
        return series.iloc[-1] / series.iloc[-n-1] - 1
    rs = px / ix
    momentum = change(rs,5) if change(px,5)>0 and change(rs,5)>0 else None
    if not continuous(63):
        return momentum, "미확인"
    label = price_reading(dict(return_5d=change(px,5),return_20d=change(px,20),return_3m=change(px,63),
                               rs_5d_change=change(rs,5),rs_20d_change=change(rs,20)))[0]
    return momentum, label


def strength_lines(context, now):
    title = "**국내 강세 업종 TOP 5 · 종가 관찰**"
    day = (context.get("sessions") or {}).get("KR")
    frames = context.get("price_frames") or {}
    unavailable = [title, "국내 완료 거래일 또는 비교 가격 미확인.", ""]
    if not day or not frames:
        return unavailable
    try:
        ts = pd.Timestamp(day)
        clock = pd.Timestamp(now)
        if clock.tzinfo is None:
            clock = clock.tz_localize("Asia/Seoul")
        schedule = _exchange_schedule("KR", str((ts-pd.Timedelta(days=120)).date()), day)
        completed = schedule[schedule.market_close + pd.Timedelta(minutes=15) <= clock]
        dates = completed.index[-64:]
        if len(dates) < 4 or dates[-1] != ts:
            return unavailable
    except (TypeError, ValueError, ImportError, KeyError):
        return unavailable
    frames = {**frames, **(context.get("strength_frames") or {})}
    groups = sample(day)
    members = {s: member_reading(s,frames,dates) for s in {s for g in groups.values() for s in g["members"]}}
    ranked = []
    for theme, group in groups.items():
        names = group["members"]
        leaders = sorted((s for s in names if members[s][0] is True), key=lambda s:(-members[s][3],s))
        valid = sum(members[s][0] is not None for s in names)
        momentum, trend = _proxy(group["proxy"],frames,dates)
        if len(leaders) < 2 and momentum is None:
            continue
        ranked.append(((len(leaders)>=2,len(leaders),momentum or 0), theme, valid, names, leaders, momentum, trend))
    guard = (context.get("market_guard") or {}).get("action") or "미확인"
    count = len({s for g in groups.values() for s in g["members"]})
    extension = " · 12/2 바이오 2개 추가" if day >= "2026-12-02" else ""
    lines = [title, f"{day} 정규장 · 11/5 표본 기반 {count}종목·7개 그룹{extension} · 이미 수신한 가격 사용 · 시장방어 {guard}"]
    if extension:
        bio = groups["바이오·제약"]["members"]
        valid = sum(members[s][0] is not None for s in bio)
        lines.append(f"바이오·제약 표본 {len(bio)}개 중 동일 거래일 가격 확인 {valid}개 · "
                     "거래량 원자료가 없으면 거래량 동반은 미확인.")
    for _,theme,valid,names,leaders,momentum,trend in sorted(ranked,key=lambda row:row[0],reverse=True)[:5]:
        stocks = "·".join(names[s] for s in leaders[:3]) or "확인된 상승 회원 없음"
        proxy = f" · 대용 ETF 5일 RS {momentum:+.1%}" if momentum is not None else ""
        breadth = (f"시장보다 강한 상승 {len(leaders)}/{valid}개(표본 {len(names)}개) · {stocks}" if valid
                   else f"기업 확산 미확인(표본 {len(names)}개 중 가격 대조 0개)")
        lines.append(f"- **{theme}** · {breadth}{proxy} "
                     f"· 거래량 동반 {_breadth([members[s][1] for s in names])} "
                     f"· 회복 지속 {_breadth([members[s][2] for s in names])} · ETF 중기 {trend}")
    if not ranked:
        lines.append("확인된 상위 업종 없음. 종가·지수 결측, 기업 표본 부족 시 강세 여부 미확인.")
    lines += ["", "기업 동반 상승 2개 이상을 우선해 회원 수순, 이어서 상승한 ETF의 5일 상대강도순. "
              "ETF와 기업 확산은 별도이며 확인된 종목만 집계합니다.", ""]
    return lines
