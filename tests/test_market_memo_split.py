"""build_auto_market_memo split (2026-11-30): two branches moved verbatim into helpers.

Output parity was checked by running the frozen function beside the current one on every call the
report tests make (scripts/report_sections_parity/memo_diff.py, record in
docs/maintenance/20261130_market_memo_split.md). These tests keep the structure honest: the moved code
must not reference a name that only existed as a local import of the old function (that is exactly how
the first draft broke: `records`), and the wiring stays small.
"""

import ast
import builtins
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ("_build_report_context_memo", "_build_legacy_auto_memo")


def _tree():
    return ast.parse((ROOT / "stock_lab_core/market_memo.py").read_text(encoding="utf-8"))


def _module_names(tree):
    names = set(dir(builtins))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {a.asname or a.name.split(".")[0] for a in node.names}
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {x.id for t in targets for x in ast.walk(t) if isinstance(x, ast.Name)}
    return names


def _local_names(fn):
    names = {a.arg for a in ast.walk(fn) if isinstance(a, ast.arg)}
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {a.asname or a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.FunctionDef):
            names.add(node.name)
    return names


def test_moved_code_references_only_defined_names():
    tree = _tree()
    module = _module_names(tree)
    for fn in (n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name in (*HELPERS, "build_auto_market_memo")):
        used = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        assert not used - _local_names(fn) - module, fn.name


def test_wiring_is_small_and_helpers_are_bounded():
    sizes = {n.name: n.end_lineno - n.lineno + 1 for n in _tree().body if isinstance(n, ast.FunctionDef)}
    assert sizes["build_auto_market_memo"] < 40
    for name in HELPERS:
        assert sizes[name] < 200, name
