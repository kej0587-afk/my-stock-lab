"""Remove only the opt-in, read-only branch trace from historical engine contracts."""
import ast
from copy import deepcopy
from functools import lru_cache
import inspect
from pathlib import Path


STAGES = (
    "_add_decision_price_context", "_add_decision_technical_context", "_add_decision_candidate_quality",
    "_add_decision_market_structure", "_add_decision_position_context", "_add_decision_entry_signals",
    "_add_decision_damage_context",
)
OUTCOME_HELPERS = ("_select_decision_outcome", "_finalize_decision_context")


@lru_cache(maxsize=1)
def app_functions():
    source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    return {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}


def before_coordinator(fn):
    """Inline S5's actual helper bodies and expand each ordered context projection."""
    from stock_lab_core import decision_context

    class ExpandFields(ast.NodeTransformer):
        def visit_DictComp(self, node):
            field_name = ast.unparse(node.generators[0].iter)
            assert field_name in {"BRANCH_CONTEXT_FIELDS", "RESULT_CONTEXT_FIELDS"}
            expected = ast.parse("{name: ctx[name] for name in " + field_name + "}", mode="eval").body
            assert ast.dump(node) == ast.dump(expected)
            fields = getattr(decision_context, field_name)
            return ast.Dict(keys=[ast.Constant(k) for k in fields],
                            values=[ast.Subscript(value=ast.Name(id="ctx", ctx=ast.Load()),
                                                  slice=ast.Constant(k), ctx=ast.Load()) for k in fields])

    seen, body = [], []
    for stmt in fn.body:
        call = stmt.value if isinstance(stmt, (ast.Assign, ast.Expr)) else None
        name = getattr(call.func, "id", None) if isinstance(call, ast.Call) else None
        if name not in OUTCOME_HELPERS:
            body.append(stmt)
            continue
        helper = app_functions()[name]
        assert not helper.decorator_list and not call.keywords
        assert ast.unparse(helper.args) == ", ".join(ast.unparse(arg) for arg in call.args)
        parts = deepcopy(helper.body)
        if isinstance(stmt, ast.Assign):
            result = parts.pop()
            assert isinstance(result, ast.Return) and ast.unparse(stmt.targets[0]) == ast.unparse(result.value)
        assert not any(isinstance(n, ast.Return) for part in parts for n in ast.walk(part))
        body.extend(parts)
        seen.append(name)
    if seen:
        assert tuple(seen) == OUTCOME_HELPERS
        fn.body = body
        fn = ast.fix_missing_locations(ExpandFields().visit(fn))
    return fn


def before_staged_context(fn):
    """Rebuild the former scalar wiring from the actual stage functions and their projected fields."""
    fn = before_coordinator(fn)
    initial = [s for s in fn.body if isinstance(s, ast.Assign) and getattr(s.targets[0], "id", "") == "ctx"]
    if not initial:
        return fn
    init, = initial
    assert isinstance(init.value, ast.Dict)
    keys = [k.value for k in init.value.keys]
    assert len(set(keys)) == len(keys) and keys == [v.id for v in init.value.values]
    available = set()

    class ScalarNames(ast.NodeTransformer):
        def visit_Subscript(self, node):
            if isinstance(node.value, ast.Name) and node.value.id == "ctx":
                assert isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)
                key = node.slice.value
                if isinstance(node.ctx, ast.Load):
                    assert key in available, key
                return ast.Name(id=key, ctx=node.ctx)
            return self.generic_visit(node)

    def expand(stmt):
        call = stmt.value if isinstance(stmt, ast.Expr) else None
        if isinstance(call, ast.Call) and getattr(call.func, "id", None) == "add_stage_fields":
            target, source, fields = call.args
            assert target.id == "ctx" and isinstance(fields, ast.Tuple) and not call.keywords
            source = ScalarNames().visit(deepcopy(source))
            out = []
            for field in fields.elts:
                assert isinstance(field, ast.Constant) and isinstance(field.value, str)
                out.append(ast.Assign(targets=[ast.Name(id=field.value, ctx=ast.Store())],
                                      value=ast.Subscript(value=deepcopy(source), slice=field, ctx=ast.Load())))
                available.add(field.value)
            return out
        written = {n.slice.value for n in ast.walk(stmt) if isinstance(n, ast.Subscript)
                   and getattr(n.value, "id", "") == "ctx" and isinstance(n.ctx, ast.Store)}
        transformed = ScalarNames().visit(deepcopy(stmt))
        available.update(written)
        return [transformed]

    body, seen = [], []
    for stmt in fn.body:
        if stmt is init:
            available.update(keys)
            continue
        call = stmt.value if isinstance(stmt, ast.Expr) else None
        name = getattr(call.func, "id", None) if isinstance(call, ast.Call) else None
        if name in STAGES:
            assert len(call.args) == 1 and call.args[0].id == "ctx" and not call.keywords
            helper = app_functions()[name]
            assert ast.unparse(helper.args) == "ctx" and not helper.decorator_list
            for part in helper.body:
                body.extend(expand(part))
            seen.append(name)
        else:
            body.extend(expand(stmt))
    assert tuple(seen) == STAGES
    fn.body = body
    return ast.fix_missing_locations(fn)


def before_runtime_and_identity(fn):
    """Inline the actual S3 helper bodies after checking parameter binding and returned names."""
    from stock_lab_core import decision_inputs

    names = ("prepare_decision_runtime_context", "normalize_decision_identity")
    expanded, seen = [], []
    for stmt in fn.body:
        call = stmt.value if isinstance(stmt, ast.Assign) else None
        name = getattr(call.func, "id", None) if isinstance(call, ast.Call) else None
        if name not in names:
            expanded.append(stmt)
            continue
        helper = ast.parse(inspect.getsource(getattr(decision_inputs, name))).body[0]
        assert [ast.unparse(a) for a in call.args] == [a.arg for a in helper.args.args]
        assert [k.arg for k in call.keywords] == [a.arg for a in helper.args.kwonlyargs]
        assert all(ast.unparse(k.value) == k.arg for k in call.keywords)
        assert len(stmt.targets) == 1 and isinstance(helper.body[-1], ast.Return)
        assert ast.unparse(stmt.targets[0]) == ast.unparse(helper.body[-1].value)
        assert ast.get_docstring(helper) is not None
        expanded.extend(helper.body[1:-1])
        seen.append(name)
    assert not seen or tuple(seen) == names
    fn.body = expanded
    return fn


def before_branch_arguments(fn):
    """Expand S2's three calls, checking the exact expressions used to supply every keyword."""
    from stock_lab_core import decision_context

    selectors = {
        "select_free_mode_decision": "FREE_MODE_ARGUMENTS",
        "select_portfolio_priority_decision": "PRIORITY_ARGUMENTS",
        "select_portfolio_followup_decision": "FOLLOWUP_ARGUMENTS",
    }
    assignments = [n for n in fn.body if isinstance(n, ast.Assign)
                   and getattr(n.targets[0], "id", "") == "branch_context"]
    if not assignments:
        return fn
    assignment, = assignments
    following = fn.body[fn.body.index(assignment) + 1]
    assert isinstance(following, ast.If) and ast.unparse(following.test) == "is_free"
    entries = assignment.value
    assert isinstance(entries, ast.Dict)
    keys = [key.value for key in entries.keys]
    assert len(keys) == len(set(keys))
    assert all(isinstance(v, ast.Name) and v.id == k for k, v in zip(keys, entries.values))

    seen, used = [], set()
    for call in ast.walk(following):
        if not isinstance(call, ast.Call) or getattr(call.func, "id", None) not in selectors:
            continue
        selector = call.func.id
        seen.append(selector)
        packed, = call.keywords
        binding = packed.value
        assert not call.args and packed.arg is None
        assert isinstance(binding, ast.Call) and ast.unparse(binding.func) == "branch_arguments"
        names, context = binding.args
        assert not binding.keywords and ast.unparse(names) == selectors[selector]
        parameters = getattr(decision_context, names.id)
        expected = "branch_context"
        if "history_days" in parameters:
            expected += " | {'history_days': len(df)}"
        assert ast.unparse(context) == expected
        call.keywords = [ast.keyword(arg=k, value=ast.parse("len(df)" if k == "history_days" else k,
                                                            mode="eval").body) for k in parameters]
        used.update(set(parameters) - {"history_days"})
    assert sorted(seen) == sorted(selectors) and used == set(keys)
    fn.body.remove(assignment)
    return fn


def before_explicit_context(fn):
    """S1 (2026-11-30): undo `_decision_context = checked_decision_context({...})` so older contracts compare.

    The dict must map every name to the local of the same name (checked here), so restoring `locals()` in
    its two uses is exactly the old code.
    """
    if not isinstance(fn, ast.FunctionDef) or fn.name != "calc_scores_and_decision":
        return fn
    fn = before_branch_arguments(before_runtime_and_identity(before_staged_context(fn)))
    kept = []
    for node in fn.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "_decision_context"):
            call = node.value
            assert isinstance(call, ast.Call) and call.func.id == "checked_decision_context"
            literal = call.args[0]
            assert all(isinstance(k, ast.Constant) and isinstance(v, ast.Name) and k.value == v.id
                       for k, v in zip(literal.keys, literal.values))
            continue
        kept.append(node)
    fn.body = kept
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            node.args = [ast.Call(func=ast.Name(id="locals", ctx=ast.Load()), args=[], keywords=[])
                         if isinstance(a, ast.Name) and a.id == "_decision_context" else a for a in node.args]
    return fn


def without_observation_capture(fn):
    if not isinstance(fn, ast.FunctionDef) or fn.name != "calc_scores_and_decision":
        return fn
    fn = before_explicit_context(fn)
    expected = ast.parse('''
if isinstance(_observation_sink, dict):
    from stock_lab_core.market_guard_observation import capture_decision_branch_trace
    _observation_sink.update(capture_decision_branch_trace(locals()))
''').body[0]
    if fn.args.args[-1].arg == "_observation_sink":
        assert ast.dump(fn.args.defaults[-1]) == ast.dump(ast.Constant(value=None))
        assert sum(ast.dump(n) == ast.dump(expected) for n in fn.body) == 1
        fn.args.args.pop()
        fn.args.defaults.pop()
        fn.body = [n for n in fn.body if ast.dump(n) != ast.dump(expected)]
    return fn
