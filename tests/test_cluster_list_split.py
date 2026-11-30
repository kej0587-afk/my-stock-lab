"""Compare the cluster aggregation, stable ordering and provider calls to the pre-split app."""

import ast
import json
from pathlib import Path
import random
import subprocess

import pandas as pd
import pytest


BASE = "562d9cdd7713dfd032c40c86f87b7a02c561bb36"
ROOT = Path(__file__).resolve().parents[1]
TICKERS = ("XLK", "SMH", "069500.KS", "229200.KS")


@pytest.fixture(scope="module")
def original_code():
    source = subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")
    node = next(n for n in ast.parse(source).body if getattr(n, "name", "") == "_build_cluster_list")
    return compile(ast.Module([node], type_ignores=[]), "<pre-split cluster list>", "exec")


def rotation_case(rng, case):
    rows = []
    for i in range(rng.randrange(8)):
        ticker = rng.choice(TICKERS)
        rows.append({
            "Ticker": ticker.lower() if i % 2 else ticker,
            "섹터": f"섹터 {i}",
            "RS_3m" if case % 2 else "RS(3M)": rng.choice([None, -.1, .08, .12, .3]),
            "RS모멘텀": rng.choice([None, -.1, .02, .12]),
            "로테이션" if case % 3 else "사분면": rng.choice(["개선", "주도", "약화", "소외", "-"]),
            "1일수익률": rng.choice([None, -.05, .0, .03]),
            "5일수익률": rng.choice([None, -.07, .0, .03]),
            "1개월수익률": rng.choice([None, -.02, .0, .1]),
            "2주수익률": rng.choice([None, -.03, .0, .1]),
            "단기가속도": rng.uniform(-.2, .2),
            "거래량증가": rng.uniform(-.5, 1),
            "가격수준": rng.choice([None, .86, .89, .90, 1.0]),
        })
    groups = {"미국": list(TICKERS[:2]), "한국": list(TICKERS[2:]), "동점": list(TICKERS[:2]),
              "중복": ["smh", "smh", "missing"], "혼합": list(TICKERS), "빈 묶음": []}
    return pd.DataFrame(rows), groups


def test_original_cluster_results_and_provider_order(app_module, monkeypatch, original_code):
    calls = []
    rng = random.Random(20261130)

    def recent(ticker):
        calls.append(("recent", ticker))
        return {"1D": .01, "5D": -.01}

    def snapshot(market, cluster, detail, *, live_prices):
        calls.append(("snapshot", market, cluster, detail, live_prices))
        return snapshots[market]

    monkeypatch.setattr(app_module, "_load_index_rotation_recent_returns", recent)
    monkeypatch.setattr(app_module, "_get_market_cluster_snapshot_cached", snapshot)
    env = vars(app_module).copy()
    exec(original_code, env)
    for case in range(1200):
        frame, groups = rotation_case(rng, case)
        before = frame.copy(deep=True)
        snapshots = {
            "US": rng.choice([{}, {"representative_returns_source": "live"}, {"warning": "미확인"}]),
            "KOSPI": rng.choice([{}, {"breadth": .39}, {"breadth": .40, "sector_avg_change_pct": .5}]),
        }
        context = {"한국": {"avg_1d": rng.choice([-.03, 0])}, "미국": {"mode": "정상"}}
        args = frame, groups, context, rng.choice(["", "미국", "한국"])
        expected = env["_build_cluster_list"](*args)
        expected_calls = list(calls)
        calls.clear()
        actual = app_module._build_cluster_list(*args)
        # JSON preserves dictionary insertion order, list order, and the distinction between NaN and null.
        assert json.dumps(actual) == json.dumps(expected), case
        assert calls == expected_calls, case
        pd.testing.assert_frame_equal(frame, before)
        calls.clear()


@pytest.mark.parametrize("failure", ["frame", "member", "recent", "snapshot"])
def test_original_cluster_exceptions(app_module, monkeypatch, original_code, failure):
    calls = []

    def recent(ticker):
        calls.append(("recent", ticker))
        if failure == "recent":
            raise RuntimeError("recent return unavailable")
        return {}

    def snapshot(*args, **kwargs):
        calls.append(("snapshot", args, kwargs))
        raise LookupError("snapshot unavailable")

    monkeypatch.setattr(app_module, "_load_index_rotation_recent_returns", recent)
    monkeypatch.setattr(app_module, "_get_market_cluster_snapshot_cached", snapshot)
    env = vars(app_module).copy()
    exec(original_code, env)
    frame = pd.DataFrame([{"Ticker": "XLK", "RS(3M)": .1, "RS모멘텀": .03}])
    args = (None if failure == "frame" else frame, {"그룹": [None if failure == "member" else "XLK"]})
    with pytest.raises(Exception) as old:
        env["_build_cluster_list"](*args)
    expected_calls = list(calls)
    calls.clear()
    with pytest.raises(type(old.value)) as new:
        app_module._build_cluster_list(*args)
    assert type(new.value) is type(old.value) and new.value.args == old.value.args
    assert calls == expected_calls
