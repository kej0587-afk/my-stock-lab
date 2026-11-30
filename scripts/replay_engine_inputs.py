"""Replay captured real 오늘 점검 engine inputs through the frozen and the current engine (calc_scores S1-S5).

Input: a run folder written by ``stock_lab_core.engine_input_capture`` (Git-ignored ``cache/``).
For every captured ticker and for each engine (frozen ``--base`` from git show, and the current code):
1. The engine runs on the captured inputs. Each outside read it makes is answered from the capture in the
   same order; a read that is not in the capture, or comes in another order, is reported (never filled).
2. The downstream Today steps run on that engine's dict exactly as captured (higher-timeframe guard,
   leveraged overrides with replayed watch rows, decision workflow with the gate). Values the Today item
   set between steps (input basis, flow context, fallbacks) are re-applied from the capture.
Checks:
- completeness: the frozen engine reproduces the captured engine dict, branch trace and every captured
  downstream output (otherwise an input is missing and the run stops with the cause);
- equivalence: the current engine gives the same dict (values and key order), the same branch trace, the
  same outside reads in the same order, and the same downstream outputs (L3 fields, workflow, gate).
Network is blocked. Prints a JSON summary only (no account values).

Run: python -X utf8 scripts/replay_engine_inputs.py cache/engine_inputs/run_... --base <sha>
"""
import argparse
import ast
import copy
import json
import math
import os
from pathlib import Path
import pickle
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STOCK_LAB_FORCE_AUTH_MODE", "public_demo")
os.environ.pop("STOCK_LAB_ENGINE_CAPTURE_DIR", None)

from stock_lab_core import engine_input_capture as capture  # noqa: E402

# The capture proxies every listed read whichever step makes it, so the replay answers all of them in both.
ALL_READS = capture.ENGINE_READS + capture.DOWNSTREAM_READS
C_INDEX = {"apply_precision_mtf_decision_guard": 0, "apply_leveraged_dca_dashboard_override": 0,
           "apply_leveraged_precision_decision_override": 0, "build_decision_workflow": 2}


def canon(value):
    """Comparable form: NaN equal to NaN, numpy scalars as Python, dict order kept, frames by content."""
    import numpy as np
    import pandas as pd
    if isinstance(value, dict):
        return ("dict", tuple((canon(k), canon(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return (type(value).__name__, tuple(canon(v) for v in value))
    if isinstance(value, pd.DataFrame):
        return ("frame", value.to_json(orient="split", date_format="iso", double_precision=15, default_handler=str),
                tuple(map(str, value.dtypes)), canon(dict(value.attrs)))
    if isinstance(value, pd.Series):
        return ("series", value.to_json(orient="split", date_format="iso", double_precision=15, default_handler=str))
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return "nan" if math.isnan(float(value)) else float(value)
    if isinstance(value, (str, int, bool, type(None))):
        return value
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict
        return ("dataclass", type(value).__name__, canon(asdict(value)))
    return ("repr", repr(value))


def first_difference(a, b, path="$"):
    if a == b:
        return None
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            found = first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
    return path


def without_process_identity(sink):
    """The branch trace's ``implementation_id`` is a once-per-process code fingerprint (marshal of loaded
    code objects), so it is not reproducible across processes and is not an engine input or decision.
    It is left out only when checking the replay against the capture; frozen vs current (same process)
    still compares it."""
    if isinstance(sink, dict):
        return {k: v for k, v in sink.items() if k != "implementation_id"}
    return sink


class Replayer:
    """Answers outside reads from the capture, in order; records what was asked."""

    def __init__(self, reads):
        self.reads, self.asked, self.problems = list(reads), [], []

    def function(self, name):
        def answer(*args, **kwargs):
            brief = capture._brief(args, kwargs)
            self.asked.append((name, tuple(brief)))
            position = len(self.asked) - 1
            if position >= len(self.reads):
                self.problems.append(f"추가 조회 {name}: 캡처에 없음")
                raise LookupError(f"not captured: {name}")
            read = self.reads[position]
            if read["name"] != name or tuple(read["args"]) != tuple(brief):
                self.problems.append(f"조회 순서/인자 다름 #{position}: 캡처 {read['name']}{tuple(read['args'])}"
                                     f" / 재생 {name}{tuple(brief)}")
                raise LookupError(f"order differs at {position}")
            if read["status"] == "raise":
                raise RuntimeError(f"captured failure replayed: {read['error']}")
            return copy.deepcopy(read["result"])
        return answer


def install(app, decision_inputs, replayer, names):
    saved = {}
    for name in names:
        if name in ALL_READS:
            saved[("app", name)] = getattr(app, name)
            setattr(app, name, replayer.function(name))
    for module_name, attr in capture.MODULE_READS:
        saved[("mod", attr)] = getattr(decision_inputs, attr)
        setattr(decision_inputs, attr, replayer.function(attr))
    return saved


def restore(app, decision_inputs, saved):
    for (kind, name), value in saved.items():
        setattr(app if kind == "app" else decision_inputs, name, value)


def frozen_code(base):
    text = subprocess.check_output(["git", "show", base + ":app.py"], cwd=ROOT, encoding="utf-8")
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == capture.ENGINE)
    return compile(ast.Module(body=[node], type_ignores=[]), "<frozen calc_scores>", "exec")


def resolve_refs(app, value):
    """Turn captured ``CallableRef`` arguments back into the app functions of the same name."""
    if isinstance(value, capture.CallableRef):
        return getattr(app, value.name)
    if isinstance(value, dict):
        return {k: resolve_refs(app, v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(resolve_refs(app, v) for v in value)
    return value


def run_engine(app, decision_inputs, engine_factory, item):
    replayer = Replayer(item["reads"])
    saved = install(app, decision_inputs, replayer, ALL_READS)
    try:
        engine = engine_factory()
        sink = {} if item["sink_given"] else None
        kwargs = resolve_refs(app, copy.deepcopy(item["kwargs"]))
        if sink is not None:
            kwargs["_observation_sink"] = sink
        try:
            result = engine(*resolve_refs(app, copy.deepcopy(item["args"])), **kwargs)
            outcome = ("ok", result)
        except Exception as exc:  # noqa: BLE001 - compared, not swallowed
            outcome = ("raise", {"type": type(exc).__name__, "text": str(exc)[:500]})
    finally:
        restore(app, decision_inputs, saved)
    if len(replayer.asked) != len(item["reads"]) and not replayer.problems:
        replayer.problems.append(f"조회 수 다름: 캡처 {len(item['reads'])} / 재생 {len(replayer.asked)}")
    return outcome, sink, replayer


def run_downstream(app, decision_inputs, item, engine_result):
    """Re-run the captured downstream steps on ``engine_result``; returns per-step outcomes and problems."""
    outputs, problems, current = [], [], engine_result
    previous_recorded = item.get("result")
    for stage in item["downstream"]:
        name, index = stage["name"], C_INDEX[stage["name"]]
        args = list(resolve_refs(app, copy.deepcopy(stage["args"])))
        kwargs = resolve_refs(app, copy.deepcopy(stage["kwargs"]))
        if index < len(args):
            recorded_input = args[index]
        else:
            recorded_input = kwargs.get("c")
        if isinstance(recorded_input, dict) and isinstance(previous_recorded, dict) and isinstance(current, dict):
            between = {k: v for k, v in recorded_input.items()
                       if k not in previous_recorded or canon(previous_recorded[k]) != canon(v)}
            removed = [k for k in previous_recorded if k not in recorded_input]
            current = dict(current)
            for key in removed:
                current.pop(key, None)
            current.update(copy.deepcopy(between))
            # keep the captured key order of the step input
            current = {**{k: current[k] for k in recorded_input if k in current},
                       **{k: v for k, v in current.items() if k not in recorded_input}}
        if index < len(args):
            args[index] = current
        else:
            kwargs["c"] = current
        replayer = Replayer(stage["reads"])
        saved = install(app, decision_inputs, replayer, ALL_READS)
        try:
            result = ("ok", getattr(app, name)(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001
            result = ("raise", {"type": type(exc).__name__, "text": str(exc)[:500]})
        finally:
            restore(app, decision_inputs, saved)
        problems.extend(f"{name}: {p}" for p in replayer.problems)
        outputs.append((name, result))
        if result[0] == "ok" and name != "build_decision_workflow":
            current = result[1]
        if stage.get("status") == "ok" and name != "build_decision_workflow":
            previous_recorded = stage.get("result")
    return outputs, problems


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("--base", required=True)
    parser.add_argument("--negative", action="store_true", help="V6: perturb one current value; must report diffs")
    args = parser.parse_args()

    def blocked(*a, **k):
        raise RuntimeError("network disabled in replay")
    socket.socket.connect = blocked
    socket.create_connection = blocked

    import app
    from stock_lab_core import decision_inputs
    code = frozen_code(args.base)

    def frozen_factory():
        env = dict(vars(app))
        exec(code, env)
        return env[capture.ENGINE]

    original_result = app.build_decision_result

    def current_factory():
        # Same decorated function the app calls (capture is off in this process, so nothing is wrapped).
        if args.negative:
            app.build_decision_result = lambda ctx: {**original_result(ctx), "decision_code": "NEGATIVE_CONTROL"}
        return app.calc_scores_and_decision

    run = Path(args.run_dir)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    summary = {"run": run.name, "captured_commit": manifest.get("commit"), "started": manifest.get("started"),
               "items": 0, "incomplete": [], "different": [], "downstream_steps": 0, "codes": {}, "gates": {}}
    for path in sorted(run.glob("*.pkl")):
        with open(path, "rb") as handle:
            item = pickle.load(handle)
        summary["items"] += 1
        ticker = item.get("ticker")
        base_out, base_sink, base_rep = run_engine(app, decision_inputs, frozen_factory, item)
        cur_out, cur_sink, cur_rep = run_engine(app, decision_inputs, current_factory, item)
        app.build_decision_result = original_result
        captured = ("ok", item["result"]) if item["status"] == "ok" else ("raise", item["error"])
        problems = list(base_rep.problems)
        if canon(base_out) != canon(captured):
            problems.append("변경 전 엔진 재생 결과가 캡처와 다름 " + str(first_difference(canon(base_out), canon(captured))))
        if item["sink_given"] and canon(without_process_identity(base_sink)) != canon(
                without_process_identity(item.get("sink"))):
            problems.append("변경 전 엔진 관찰 기록이 캡처와 다름")
        base_down, down_problems = run_downstream(app, decision_inputs, item, base_out[1]) if base_out[0] == "ok" else ([], [])
        problems.extend(down_problems)
        for (name, out), stage in zip(base_down, item["downstream"]):
            recorded = ("ok", stage["result"]) if stage.get("status") == "ok" else ("raise", stage.get("error"))
            if canon(out) != canon(recorded):
                problems.append(f"{name} 재생 결과가 캡처와 다름 {first_difference(canon(out), canon(recorded))}")
        if problems:
            summary["incomplete"].append({"file": path.name, "ticker": ticker, "problems": problems[:5]})
        differences = []
        if canon(cur_out) != canon(base_out):
            differences.append("엔진 반환값 " + str(first_difference(canon(cur_out), canon(base_out))))
        if cur_out[0] == "ok" and base_out[0] == "ok" and list(cur_out[1]) != list(base_out[1]):
            differences.append("반환 키 순서")
        if canon(cur_sink) != canon(base_sink):
            differences.append("관찰 기록(분기 추적)")
        if cur_rep.asked != base_rep.asked:
            differences.append("외부 조회 순서·인자")
        if cur_out[0] == "ok":
            cur_down, _ = run_downstream(app, decision_inputs, item, cur_out[1])
            summary["downstream_steps"] += len(cur_down)
            for (name, a), (_, b) in zip(cur_down, base_down):
                if canon(a) != canon(b):
                    differences.append(f"{name} " + str(first_difference(canon(a), canon(b))))
            if base_out[0] == "ok":
                decision_code = base_out[1].get("decision_code")
                summary["codes"][decision_code] = summary["codes"].get(decision_code, 0) + 1
            workflow = next((out for name, out in cur_down if name == "build_decision_workflow"), None)
            if workflow and workflow[0] == "ok":
                gate = workflow[1].get("게이트상태")
                summary["gates"][gate] = summary["gates"].get(gate, 0) + 1
        if differences:
            summary["different"].append({"file": path.name, "ticker": ticker, "differences": differences[:5]})
    summary["incomplete_count"] = len(summary["incomplete"])
    summary["different_count"] = len(summary["different"])
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 1 if summary["incomplete"] or summary["different"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
