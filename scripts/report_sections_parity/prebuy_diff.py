"""pytest plugin: run the frozen app.build_pre_buy_final_checks (git show $PREBUY_BASE) beside the current
one on every call the test suite makes; rows, summary and the review sink must match (2026-11-30 split).

The frozen function is compiled into the live ``app`` namespace under another name (same helpers, same
monkeypatches). Arguments are deep-copied for the frozen call; a review sink gets its own empty dict.

    PREBUY_BASE=<sha> PREBUY_DIFF_OUT=/tmp/prebuy.json PYTHONPATH=scripts/report_sections_parity:. \
        python -X utf8 -m pytest -q -p prebuy_diff -p no:cacheprovider tests
"""
import ast
import copy
import json
import os
import subprocess

import pytest

NAME = "build_pre_buy_final_checks"
_state = {}
_rows = []
_test = {"id": None}


def _call(fn, args, kwargs):
    sink = kwargs.get("_review_sink")
    try:
        result = fn(*args, **kwargs)
        return ("ok", repr(result), repr(sink)), result, None
    except Exception as exc:  # noqa: BLE001 - compared, then re-raised unchanged
        return ("raise", f"{type(exc).__name__}: {exc}", repr(sink)), None, exc


def _wrapped(*args, **kwargs):
    frozen_kwargs = copy.deepcopy({k: v for k, v in kwargs.items() if k != "_review_sink"})
    if isinstance(kwargs.get("_review_sink"), dict):
        frozen_kwargs["_review_sink"] = copy.deepcopy(kwargs["_review_sink"])
    before, _, _ = _call(_state["frozen"], copy.deepcopy(args), frozen_kwargs)
    after, result, error = _call(_state["current"], args, kwargs)
    _rows.append({"test": _test["id"], "same": before == after, "kind": after[0],
                  "sink": isinstance(kwargs.get("_review_sink"), dict),
                  "diff": None if before == after else {"before": str(before)[:3000], "after": str(after)[:3000]}})
    if error is not None:
        raise error
    return result


def pytest_sessionstart(session):
    """Patch after tests/conftest.py has set the test environment (app import needs it)."""
    import app as _app
    text = subprocess.check_output(["git", "show", os.environ["PREBUY_BASE"] + ":app.py"], encoding="utf-8")
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == NAME)
    node.name = "_frozen_" + NAME
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<frozen " + NAME + ">", "exec"), _app.__dict__)
    _state.update(frozen=_app.__dict__["_frozen_" + NAME], current=getattr(_app, NAME))
    setattr(_app, NAME, _wrapped)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    _test["id"] = item.nodeid
    yield


def pytest_sessionfinish(session):
    with open(os.environ["PREBUY_DIFF_OUT"], "w", encoding="utf-8") as handle:
        json.dump({"calls": len(_rows), "different": sum(not r["same"] for r in _rows),
                   "with_sink": sum(r["sink"] for r in _rows), "rows": [r for r in _rows if not r["same"]]},
                  handle, ensure_ascii=False, indent=1)
