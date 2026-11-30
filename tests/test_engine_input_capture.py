"""Read-only engine input capture and its replay (calc_scores S1 V4, 2026-11-30).

The capture must be off unless the env var is set, must refuse a folder outside ``cache``, must refuse
Supabase writes while on, and a mock 오늘 점검 run must replay with 0 missing inputs and 0 differences
(frozen BASE engine vs current); a perturbed current engine and a tampered capture must be reported.
"""
import json
import os
from pathlib import Path
import pickle
import subprocess
import sys

import pytest

from stock_lab_core import engine_input_capture as capture

ROOT = Path(__file__).resolve().parents[1]
BASE = "a8228d00b9b5214598e65c15c4dc65194067b72c"


def test_off_without_env(monkeypatch):
    monkeypatch.delenv(capture.ENV, raising=False)
    sentinel = object()
    namespace = {"calc_scores_and_decision": sentinel}
    assert capture.install_engine_input_capture(namespace) is False
    assert namespace["calc_scores_and_decision"] is sentinel


def test_folder_must_be_inside_cache(monkeypatch, tmp_path):
    monkeypatch.setenv(capture.ENV, str(tmp_path / "outside"))
    monkeypatch.setitem(capture._state, "run_dir", None)
    with pytest.raises(RuntimeError, match="cache"):
        capture._run_dir()


def test_supabase_writes_are_refused_and_logged(monkeypatch, tmp_path):
    import httpx
    monkeypatch.setenv(capture.ENV, str(tmp_path / "cache" / "engine_inputs"))
    monkeypatch.setitem(capture._state, "run_dir", None)
    monkeypatch.setattr(httpx.Client, "send", httpx.Client.send)
    monkeypatch.setattr(httpx.AsyncClient, "send", httpx.AsyncClient.send)
    capture._block_remote_writes()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})))
    assert client.get("https://x.supabase.co/rest/v1/holdings").status_code == 200
    assert client.post("https://x.supabase.co/auth/v1/token").status_code == 200
    assert client.post("https://api.example.org/v1/data").status_code == 200
    with pytest.raises(RuntimeError, match="blocked"):
        client.post("https://x.supabase.co/rest/v1/report_latest?on_conflict=owner", json={"a": 1})
    log = next((tmp_path / "cache" / "engine_inputs").glob("run_*/blocked_writes.jsonl")).read_text(encoding="utf-8")
    assert json.loads(log)["path"] == "/rest/v1/report_latest" and "on_conflict" not in log


def _run(*args):
    env = {**os.environ, "STOCK_LAB_FORCE_AUTH_MODE": "public_demo"}
    env.pop(capture.ENV, None)
    return subprocess.run([sys.executable, "-X", "utf8", *map(str, args)], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=900)


def _replay(run, *extra):
    done = _run("scripts/replay_engine_inputs.py", run, "--base", BASE, *extra)
    return done.returncode, json.loads(done.stdout[done.stdout.index("{"):])


@pytest.fixture(scope="module")
def captured_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("capture") / "cache" / "engine_inputs"
    done = _run("tests/engine_capture_mock_driver.py", out)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "ROWS ['122630.KS', 'SOXL', 'SPY', 'TQQQ']" in done.stdout
    return next(out.glob("run_*"))


def test_mock_today_run_replays_with_no_missing_input_and_no_difference(captured_run):
    manifest = json.loads((captured_run / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == capture.SCHEMA and "계좌" in manifest["note"]
    items = [pickle.loads(p.read_bytes()) for p in sorted(captured_run.glob("*.pkl"))]
    assert len(items) == 4
    for item in items:
        assert [stage["name"] for stage in item["downstream"]] == list(capture.DOWNSTREAM)
        assert {"get_effective_weights", "build_live_rebound_context"} <= {read["name"] for read in item["reads"]}
    soxl = next(item for item in items if item["ticker"] == "SOXL")
    l3_reads = {read["name"] for stage in soxl["downstream"] for read in stage["reads"]}
    assert {"load_price_df", "load_leverage_dca_record", "current_month_monthly_plan_krw"} <= l3_reads
    code, summary = _replay(captured_run)
    assert (code, summary["incomplete"], summary["different"]) == (0, [], [])
    assert summary["items"] == 4 and summary["downstream_steps"] == 16


def test_negative_control_and_tampered_capture_are_reported(captured_run, tmp_path):
    code, summary = _replay(captured_run, "--negative")
    assert code == 1 and summary["different_count"] == 4 and summary["incomplete_count"] == 0
    tampered = tmp_path / "cache" / captured_run.name
    tampered.mkdir(parents=True)
    for path in captured_run.iterdir():
        (tampered / path.name).write_bytes(path.read_bytes())
    target = next(tampered.glob("*_SOXL.pkl"))
    item = pickle.loads(target.read_bytes())
    item["reads"] = [read for read in item["reads"] if read["name"] != "get_effective_bucket"]
    target.write_bytes(pickle.dumps(item))
    code, summary = _replay(tampered)
    assert code == 1 and [entry["ticker"] for entry in summary["incomplete"]] == ["SOXL"]
    assert any("캡처에 없음" in problem for problem in summary["incomplete"][0]["problems"])
