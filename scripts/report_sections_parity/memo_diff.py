"""pytest plugin: run the frozen build_auto_market_memo (git show $MEMO_BASE) beside the current one on
every call the test suite makes, and record any output difference (2026-11-30 split).

The frozen function is compiled into the live ``market_memo`` module namespace under another name, so it
sees the same helpers and the same test monkeypatches. Arguments are deep-copied for the frozen call.

    MEMO_BASE=<sha> MEMO_DIFF_OUT=/tmp/memo_diff.json PYTHONPATH=scripts/report_sections_parity:. \
        python -X utf8 -m pytest -q -p memo_diff -p no:cacheprovider tests
"""
import ast
import copy
import json
import os
import subprocess

import re

import pytest
from stock_lab_core import market_memo as _mm

BASE = os.environ["MEMO_BASE"]
OUT = os.environ["MEMO_DIFF_OUT"]
_text = subprocess.check_output(["git", "show", BASE + ":stock_lab_core/market_memo.py"], encoding="utf-8")
_node = next(n for n in ast.parse(_text).body if isinstance(n, ast.FunctionDef) and n.name == "build_auto_market_memo")
_node.name = "_frozen_build_auto_market_memo"
exec(compile(ast.Module(body=[_node], type_ignores=[]), "<frozen build_auto_market_memo>", "exec"), _mm.__dict__)
_frozen = _mm.__dict__["_frozen_build_auto_market_memo"]
_current = _mm.build_auto_market_memo
_rows = []
_test = {"id": None}


def _outcome(fn, args, kwargs):
    try:
        return ("ok", fn(*args, **kwargs)), None
    except Exception as exc:  # noqa: BLE001 - compared, then re-raised unchanged
        return ("raise", f"{type(exc).__name__}: {exc}"), exc


_VOLATILE = re.compile(r"생성ID [0-9a-f]+|실제 생성시각 [0-9T:+-]+")


def _normalize(outcome):
    """Per-call random generation ID and wall-clock stamp in the footer are not output content."""
    return outcome[0], _VOLATILE.sub("<volatile>", str(outcome[1]))


def _first_diff(a, b):
    if a == b:
        return None
    i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
    return {"at": i, "before": a[max(0, i - 150):i + 150], "after": b[max(0, i - 150):i + 150]}


def _wrapped(*args, **kwargs):
    before, _ = _outcome(_frozen, copy.deepcopy(args), copy.deepcopy(kwargs))
    again, _ = _outcome(_current, copy.deepcopy(args), copy.deepcopy(kwargs))
    after, error = _outcome(_current, args, kwargs)
    before, again, compared = _normalize(before), _normalize(again), _normalize(after)
    _rows.append({"test": _test["id"], "same": before == compared, "kind": after[0],
                  "report_context": kwargs.get("report_context") is not None or len(args) > 8,
                  "self_same": again == compared, "first_diff": _first_diff(str(before), str(compared))})
    if error is not None:
        raise error
    return after[1]


_mm.build_auto_market_memo = _wrapped


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    _test["id"] = item.nodeid
    yield


def pytest_sessionfinish(session):
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump({"calls": len(_rows), "different": sum(not r["same"] for r in _rows),
                   "report_context_calls": sum(r["report_context"] for r in _rows),
                   "rows": [r for r in _rows if not r["same"]]}, handle, ensure_ascii=False, indent=1)
