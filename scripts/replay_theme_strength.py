"""Offline observation counts for a fixed cohort and source-checked KRX sessions."""
import math

import pandas as pd


def member_strength(frame):
    """One stock on the supplied calendar. The forward outcome is never a feature."""
    close = frame.close.where(frame.verified.eq(True) & frame.close.gt(0) & frame.volume.gt(0))
    index = frame.index_close.where(frame.index_close.gt(0))
    daily = close.pct_change(fill_method=None)
    relative = daily - index.pct_change(fill_method=None)
    strong = (daily.gt(0) & relative.gt(0)).astype("boolean").where(relative.notna())
    volume = frame.volume.where(frame.volume.gt(0))
    if "volume_verified" in frame:
        volume = volume.where(frame.volume_verified.eq(True))
    average = volume.shift(1).rolling(20).mean()
    expansion = volume.gt(average).astype("boolean").where(average.notna() & volume.notna())
    return pd.DataFrame({
        "close": close, "index": index, "relative": relative, "strong": strong,
        "volume_expansion": expansion,
        "forward": (close.shift(-5) / close - index.shift(-5) / index) * 100,
    })


def evaluate_theme(members, observations, dates, *, start, end):
    """Each member frame uses the common trading calendar, preserving missing rows.

    Columns are close, index_close, volume and verified. Unverified closes can
    never supply a return. Only the prior twenty completed volumes set the mean.
    """
    dates = pd.DatetimeIndex(dates)
    if not dates.is_unique or not dates.is_monotonic_increasing:
        raise ValueError("Expected unique, ordered trading sessions")
    returns, leaders, volume_expansion, forward = {}, {}, {}, {}
    for code in sorted(set(members)):
        frame = observations[code].reindex(dates)
        member = member_strength(frame)
        returns[code] = member["relative"]
        leaders[code] = member["strong"]
        volume_expansion[code] = member["volume_expansion"]
        forward[code] = member["forward"]


    results = []
    for day in dates[(dates >= start) & (dates <= end)]:
        priced = [s for s in returns if pd.notna(returns[s].at[day])]
        strong = [s for s in priced if leaders[s].at[day]]
        missing = len(returns) - len(priced)
        active = [s for s in strong if pd.notna(volume_expansion[s].at[day]) and volume_expansion[s].at[day]]
        missing_volume = sum(pd.isna(volume_expansion[s].at[day]) for s in strong)

        def state(count, unknown):
            if count >= 2:
                return "관찰"
            if count + unknown >= 2 or len(returns) < 2:
                return "미확인"
            return "조건 미충족"

        future = [forward[s].at[day] for s in strong]
        excess = (sum(future) / len(future)
                  if len(future) >= 2 and all(math.isfinite(x) for x in future) else math.nan)
        results.append({"거래일": day.date().isoformat(), "표본": len(returns), "가격 확인": len(priced),
                        "상대강세 회원": len(strong), "거래량 동반 회원": len(active),
                        "동반 상승": state(len(strong), missing),
                        "거래량 동반": state(len(active), missing + missing_volume),
                        "관찰 회원": "|".join(strong), "5일 후 상대수익률 %p": excess})
    return results

