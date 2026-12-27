"""ci-evidence list must not dangle.

45e5d961 deleted the orphan mega-watch module (it imported
absent intermediates and could never run) but left its test
file and its .github/workflows/ci.yml entry behind, so every
ci-evidence run died at collection with ModuleNotFoundError
(exit 2) while cancelled runs hid the red.  This guard pins
the evidence list to the tree: every listed file exists, and
every goldenswing module a listed test imports exists.
Names only in findings; no values echoed.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _listed():
    return re.findall(r"(tests/[\w./-]+\.py)", CI.read_text())


def _dangling(listed):
    errors = []
    for rel in listed:
        path = ROOT / rel
        if not path.is_file():
            errors.append(f"listed_missing:{rel}")
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            for mod in mods:
                if mod != "goldenswing" and not mod.startswith(
                        "goldenswing."):
                    continue
                parts = mod.split(".")
                cand = ROOT.joinpath(*parts)
                if not (cand.with_suffix(".py").is_file()
                        or (cand / "__init__.py").is_file()):
                    errors.append(f"dangling_import:{rel}:{mod}")
    return errors


def test_ci_evidence_listed_files_exist():
    missing = [r for r in _listed() if not (ROOT / r).is_file()]
    assert missing == []


def test_ci_evidence_no_dangling_goldenswing_imports():
    assert _dangling(_listed()) == []


def test_guard_catches_planted_dangling_entry():
    planted = _listed() + ["tests/test_no_such_evidence.py"]
    assert _dangling(planted) == [
        "listed_missing:tests/test_no_such_evidence.py"]


def test_guard_rejects_garbage_listing():
    assert _dangling(["tests/../goldenswing/nope.py"]) != []
