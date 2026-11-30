"""Mock 오늘 점검 run with engine capture on (test driver, not a test).

Committed daily CSVs, fixed fake providers and a fake holdings table; the network is blocked. Runs the
real ``_compute_summary_item`` in worker threads so the capture sees the same call path as the app.
Usage: python tests/engine_capture_mock_driver.py <dir inside a cache folder>
"""
import os, sys, socket, threading
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT)); os.chdir(ROOT)
OUT = Path(sys.argv[1])
os.environ["STOCK_LAB_ENGINE_CAPTURE_DIR"] = str(OUT)
os.environ.setdefault("STOCK_LAB_FORCE_AUTH_MODE", "public_demo")
def blocked(*a, **k): raise RuntimeError("network disabled")
socket.socket.connect = blocked; socket.create_connection = blocked
import pandas as pd
import app
R = ROOT / "docs/research"
CASES = [("SOXL", "short_term_products_20261129/SOXL.csv", "us_etf_nasdaq", True),
         ("TQQQ", "short_term_products_20261129/TQQQ.csv", "us_etf_nasdaq", False),
         ("SPY", "qld_upro_followup_20261129/SPY.csv", "us_etf", True),
         ("122630.KS", "kr_leveraged_20261129/122630.KS.csv", "kr_etf", False)]
frames = {t: pd.read_csv(R / p, index_col=0, parse_dates=True).tail(260) for t, p, _, _ in CASES}
app.load_display_live_price = lambda t: float(frames[t]["Close"].iloc[-1]) * 1.01
app.load_fin_score_meta_fast = lambda t, e: (50, {})
app.get_rs_score = lambda *a, **k: (5.0, "강함")
app.get_rs_slope = lambda *a, **k: (0.4, "상승", 2)
bm = {"market_bench": "QQQ", "sector_bench": "SOXX", "sector_label": "반도체", "underlying_bench": "",
      "underlying_asset": "", "sector_rs_label": "강세", "sector_rs_asof": "2026-11-28", "sector_rs_change_pct": 1.2,
      "sector_provenance": {"섹터출처": "mock"}}
app.get_auto_benchmark_info = lambda *a, **k: dict(bm)
app.get_sector_flow_state = lambda *a, **k: {"state": "유입", "label": "섹터 유입"}
app.build_precision_multi_timeframe_pack = lambda *a, **k: {}
app.build_leveraged_precision_watch_rows = lambda *a, **k: []
rows = [{"티커": t, "종목명": t, "현재비중": 3.0 if h else 0.0, "목표비중": 5.0, "보유량": 10 if h else 0,
         "매입가": 20.0, "bucket": "core", "asset_class": c} for t, _, c, h in CASES]
app.holdings_table = pd.DataFrame(rows)
from stock_lab_core.engine_input_capture import install_engine_input_capture
install_engine_input_capture(vars(app))
results = {}
def work(t, c, h):
    item = {"ticker": t, "name": t, "is_etf": True, "asset_class": c}
    results[t] = app._compute_summary_item(item, "개인모드", 0.0, float("nan") if t == "TQQQ" else 1.5,
                                           10_000_000.0, 500_000.0, 200_000.0,
                                           _price_df=frames[t], _record_sink={})
ths = [threading.Thread(target=work, args=(t, c, h), name=f"w-{t}") for t, _, c, h in CASES]
[x.start() for x in ths]; [x.join() for x in ths]
print("ROWS", sorted(t for t, r in results.items() if isinstance(r, dict)))
