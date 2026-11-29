"""calc_scores_and_decision refactor parity on real committed daily prices (V4 substitute, 2026-11-30).

Stored production Today inputs do not contain the engine's raw inputs (ZIP14 keeps only final-check
fields), so this replays both engines on real price history already in the repository instead:
US stocks (Yahoo daily), KR stocks (Naver daily), US/KR leveraged and index ETFs. For each ticker and
every --step-th session of the last --years years, indicators are built from data up to that date and
the frozen engine (git show --base) and the current engine run on the same inputs under four account
contexts (unheld, held in profit over target, held at a loss, free mode) and macro risk missing / 1.0 /
4.5. The full result dict, the opt-in branch trace and the execution gate built from each result
(workflow -> gate state, reason) must be identical. Network is blocked; nothing is written to Git.

Run: python -X utf8 scripts/calc_scores_parity_replay.py --base <sha> [--step 20 --years 3]
"""
import argparse
import ast
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ["STOCK_LAB_FORCE_AUTH_MODE"] = "public_demo"

RESEARCH = ROOT / "docs/research"
ETFS = {  # ticker: (file, asset_class)
    "TQQQ": ("short_term_products_20261129/TQQQ.csv", "us_etf_nasdaq"),
    "SOXL": ("short_term_products_20261129/SOXL.csv", "us_etf_nasdaq"),
    "QLD": ("short_term_products_20261129/QLD.csv", "us_etf_nasdaq"),
    "UPRO": ("short_term_products_20261129/UPRO.csv", "us_etf"),
    "SOXX": ("short_term_products_20261129/SOXX.csv", "us_etf"),
    "QQQ": ("short_term_products_20261129/QQQ.csv", "us_etf_nasdaq"),
    "SPY": ("qld_upro_followup_20261129/SPY.csv", "us_etf"),
    "069500.KS": ("kr_leveraged_20261129/069500.KS.csv", "kr_etf"),
    "122630.KS": ("kr_leveraged_20261129/122630.KS.csv", "kr_etf"),
    "233740.KS": ("kr_leveraged_20261129/233740.KS.csv", "kr_etf"),
}


def build_price_dir(out):
    """Copy committed CSVs to TICKER.csv names (Date index, OHLCV) in a temp dir."""
    import pandas as pd
    entries = {}
    for ticker, (rel, ac) in ETFS.items():
        entries[ticker] = (RESEARCH / rel, True, ac)
    universe = json.loads((RESEARCH / "individual_stocks_20261129/universe.json").read_text(encoding="utf-8"))
    for path in sorted((RESEARCH / "individual_stocks_20261129/us").glob("*.csv")):
        if not path.stem.endswith("_earnings"):
            entries[path.stem] = (path, False, "us_stock")
    for path in sorted((RESEARCH / "individual_stocks_20261129/kr/naver").glob("*.csv")):
        yahoo = (universe.get(path.stem) or {}).get("yahoo") or f"{path.stem}.KS"
        entries[yahoo] = (path, False, "kr_stock")
    meta = {}
    for ticker, (src, is_etf, ac) in entries.items():
        frame = pd.read_csv(src, index_col=0, parse_dates=True)
        frame = frame[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
        frame.to_csv(Path(out) / f"{ticker}.csv")
        meta[ticker] = (is_etf, ac)
    return meta


def frozen_engine(app, base):
    text = subprocess.check_output(["git", "show", base + ":app.py"], cwd=ROOT, encoding="utf-8")
    node = next(n for n in ast.parse(text).body
                if isinstance(n, ast.FunctionDef) and n.name == "calc_scores_and_decision")
    env = dict(vars(app))
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<frozen calc_scores>", "exec"), env)
    return env["calc_scores_and_decision"]


def contexts(close):
    base = dict(user_total_asset=1e8, _total_eval=1e8, _cash_available=5e6, _reserve_available=1e7)
    return (
        ("unheld", dict(base, my_price=0.0, has_pos=False, is_free=False, user_curr_w=0.0, user_targ_w=10.0)),
        ("held_profit_over", dict(base, my_price=close * 0.7, has_pos=True, is_free=False,
                                  user_curr_w=14.0, user_targ_w=10.0)),
        ("held_loss", dict(base, my_price=close * 1.3, has_pos=True, is_free=False, user_curr_w=4.0, user_targ_w=10.0)),
        ("free", dict(base, my_price=0.0, has_pos=False, is_free=True, app_mode="자유모드",
                      user_curr_w=0.0, user_targ_w=10.0)),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--step", type=int, default=20)
    parser.add_argument("--years", type=float, default=3.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--negative", action="store_true", help="V6: perturb one current value; must report diffs")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="calc_parity_px_")
    meta = build_price_dir(tmp)
    import policy_replay as replay
    replay.PX = tmp
    import socket

    def blocked(*a, **k):
        raise RuntimeError("network disabled in parity replay")
    socket.socket.connect = blocked
    socket.create_connection = blocked
    app = replay.setup_app()
    from stock_lab_core.ta_engine import build_indicators
    from tests.test_decision_golden_snapshot import _to_jsonable
    app.get_auto_benchmark_info = lambda *a, **k: {
        "market_bench": "QQQ", "sector_bench": "", "sector_label": "-", "underlying_bench": "",
        "underlying_asset": "-", "sector_rs_label": "-"}
    frozen = frozen_engine(app, args.base)
    if args.negative:
        original = app.build_decision_result
        app.build_decision_result = lambda ctx: original({**ctx, "grade": "Z"})

    def run(engine, df, kwargs):
        sink = {}
        try:
            res = engine(df=df.copy(deep=True), _observation_sink=sink, **kwargs)
        except Exception as exc:  # noqa: BLE001 - compared, not swallowed
            return ("raise", f"{type(exc).__name__}: {exc}"), None, None
        dumped = json.loads(json.dumps(_to_jsonable(res), sort_keys=False, default=str, allow_nan=False))
        gate = replay.gate_of(res, kwargs["name"], kwargs["ticker"], kwargs["is_etf"], kwargs["has_pos"])
        return ("ok", dumped), json.dumps(_to_jsonable(sink), sort_keys=True, default=str), gate

    import pandas as pd
    tickers = sorted(meta)[: args.limit or None]
    rows = diffs = raised = 0
    codes, gates = {}, {}
    for ticker in tickers:
        is_etf, ac = meta[ticker]
        full = pd.read_csv(Path(tmp) / f"{ticker}.csv", index_col=0, parse_dates=True)
        start = full.index[-1] - pd.Timedelta(days=int(365 * args.years))
        for d in full.index[full.index >= start][:: args.step]:
            replay.ASOF["d"] = d
            hist = full[full.index <= d]
            if len(hist) < 60:
                continue
            df = build_indicators(hist.tail(252).copy())
            close = float(df["Close"].iloc[-1])
            for macro in (None, 1.0, 4.5):
                for label, extra in contexts(close):
                    kwargs = dict(name=ticker, ticker=ticker, is_etf=is_etf, asset_class=ac, fin_score=4,
                                  _macro_penalty=0.0 if macro != 4.5 else 2.0, _final_macro_risk=macro, **extra)
                    before, after = run(frozen, df, kwargs), run(app.calc_scores_and_decision, df, kwargs)
                    rows += 1
                    if before != after or (after[0][0] == "ok" and list(after[0][1]) != list(before[0][1])):
                        diffs += 1
                        print("DIFF", ticker, d.date(), macro, label, flush=True)
                    if after[0][0] == "raise":
                        raised += 1
                        continue
                    code = after[0][1]["decision_code"]
                    codes[code] = codes.get(code, 0) + 1
                    gates[after[2][0]] = gates.get(after[2][0], 0) + 1
    print(json.dumps({"tickers": len(tickers), "rows": rows, "diffs": diffs, "raised": raised,
                      "decision_codes": len(codes), "gate_states": gates,
                      "top_codes": sorted(codes.items(), key=lambda kv: -kv[1])[:15]}, ensure_ascii=False))
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
