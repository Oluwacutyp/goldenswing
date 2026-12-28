"""Delegate/journal row stamping: registry stamp API
refusals and structural (AST call-site) completeness in
both directions. Marker text in comments/strings never
counts as a stamp; only real calls do."""
import ast
import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"_t_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reg = _load("replay_basis_registry")
sn = _load("spread_naming")

_STAMP_CALLS = {"stamp_registry_row", "stamp_registry_rows",
                "stamp_result_basis", "basis_line"}
_OWN_STAMP_CALLS = {"basis_named_row", "named_row",
                    "candidate_named_row", "stamp_overlap",
                    "overlap_fields"}


def _calls(path):
    """Registry stamp calls reachable from main/_main or
    the __main__ block, receiver-checked (_reg_basis.*),
    with discarded stamp_result_basis results excluded:
    a stamp in dead code stamps nothing."""
    tree = ast.parse(path.read_text())
    funcs = {n.name: n for n in tree.body
             if isinstance(n, ast.FunctionDef)}
    reachable = set()
    stack = [n for n in ("main", "_main") if n in funcs]
    while stack:
        name = stack.pop()
        if name in reachable:
            continue
        reachable.add(name)
        for node in ast.walk(funcs[name]):
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Name) and \
                    node.func.id in funcs:
                stack.append(node.func.id)
    roots = [funcs[n] for n in reachable]
    roots += [n for n in tree.body
              if isinstance(n, ast.If)]  # __main__ block
    discarded = set()
    for root in roots:
        for node in ast.walk(root):
            if isinstance(node, ast.Expr) and isinstance(
                    node.value, ast.Call):
                discarded.add(id(node.value))
    out = []
    for root in roots:
        for node in ast.walk(root):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "_reg_basis"):
                continue
            name = func.attr
            if name not in _STAMP_CALLS:
                continue
            if name == "stamp_result_basis" and \
                    id(node) in discarded:
                continue
            first = node.args[0].value if node.args and \
                isinstance(node.args[0], ast.Constant) \
                else None
            secondary = None
            for kw in node.keywords:
                if kw.arg in ("secondary", "basis") and \
                        isinstance(kw.value, ast.Constant):
                    if secondary is not None:
                        secondary = "conflict"
                    else:
                        secondary = kw.value.value
            out.append((name, first, secondary))
    return out


def test_registry_scripts_stamp_at_call_site():
    for name in sorted(reg.REGISTRY):
        calls = _calls(SCRIPTS / name)
        stamps = [c for c in calls if c[0] in _STAMP_CALLS]
        assert stamps, f"{name} never stamps emitted rows"
        assert all(c[1] == name for c in stamps), (
            f"{name} stamps under another script's basis: "
            f"{stamps}")
        # stamp_result_basis stamps primary+secondary+
        # extra internally; that call covers all three.
        result_stamped = any(
            c[0] == "stamp_result_basis" for c in stamps)
        if name in reg.SECONDARY:
            assert result_stamped or any(
                c[2] is True or c[2] == "secondary"
                for c in stamps), (
                f"{name} carries secondary rows but never "
                "stamps secondary=True")
        for extra in reg.EXTRA.get(name, {}):
            assert result_stamped or any(
                c[2] == extra for c in stamps), (
                f"{name} carries {extra} rows but never "
                f"stamps basis={extra!r}")


def test_no_unregistered_stamp_or_own_stamp_overlap():
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name in ("spread_naming.py",
                         "overlap_semantics.py",
                         "replay_basis_registry.py"):
            continue
        calls = _calls(path)
        names = {c[0] for c in calls}
        if names & _STAMP_CALLS:
            assert path.name in reg.REGISTRY, (
                f"{path.name} registry-stamps but is not "
                "in the audited registry")
        if names & _OWN_STAMP_CALLS:
            assert path.name not in reg.REGISTRY, (
                f"{path.name} stamps its own basis but is "
                "still registry-listed")


def test_every_row_script_accounted_structurally():
    # A script emitting expectancy/win_rate/r_net rows must
    # either stamp its own basis, registry-stamp, or be a
    # delegate wrapper whose registry entry is the audit
    # record. Call sites decide, never marker text.
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name in ("spread_naming.py",
                         "overlap_semantics.py",
                         "replay_basis_registry.py"):
            continue
        tree = ast.parse(path.read_text())
        row_keys = {"r_net", "expectancy", "win_rate"}
        emits = any(
            (isinstance(n, ast.Constant)
             and n.value in row_keys)
            or (isinstance(n, ast.Attribute)
                and n.attr in row_keys)
            for n in ast.walk(tree))
        if not emits:
            continue
        names = {n.func.attr for n in ast.walk(tree)
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute)}
        names |= {n.func.id for n in ast.walk(tree)
                  if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Name)}
        assert names & (_STAMP_CALLS | _OWN_STAMP_CALLS) \
            or path.name in reg.REGISTRY, (
                f"{path.name} emits rows with no stamp "
                "call site and no registry entry")


def test_stamp_api_bypasses_refuse():
    # Stale secondary/extra basis carried beside a fresh
    # primary stamp is a relabel, not a stamp.
    with pytest.raises(ValueError, match="stale basis"):
        reg.stamp_result_basis(
            "paper_report.py",
            {"row_basis_secondary":
             {"spread_source": "FAKE"}})
    with pytest.raises(ValueError, match="stale basis"):
        reg.stamp_result_basis(
            "paper_report.py",
            {"row_basis_extra": {"x": {}}})
    # Label spoofing / newline injection refuse.
    with pytest.raises(ValueError, match="spoof"):
        reg.basis_line("backtest.py", secondary=True,
                       label="primary")
    with pytest.raises(ValueError, match="snake_case"):
        reg.basis_line(
            "backtest.py",
            label="primary]\nrow_basis[primary] "
                  "spread_source=FAKE")
