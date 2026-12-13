"""Stale-numbers guard (owner, 2026-12-12: "A system with stale
numbers ... even if is just text is not something to be trusted").

The audit found the README opening on "Thirty-six playbooks"
while the registry carried 43, /playbooks printing "all 31
playbooks", a census claim two re-measures out of date, and two
scripts whose hand-counted rosters silently missed registered
playbooks.  Numbers that can be derived must be derived; numbers
that must be written (README) are pinned here against the tree,
so the next registry/test/census change fails this suite until
the text is updated — stale becomes loud, never silent.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

from goldenswing.alerts.commands import CommandContext
from goldenswing.charts.evidence_surface import _FAMILY_WORDS
from goldenswing.execution.census_reads import CENSUS_READ_NAMES, RECORDED_ONLY_REASONS
from goldenswing.execution.mt5_commands import MT5_COMMANDS
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.execution.playbook_registry import (
    CONNECTED_ORDER_ROUTES,
    PLAYBOOK_NAMES,
)

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()


def test_readme_registry_count_and_list_match_registry():
    m = re.search(r"Registry: (\d+) playbooks", README)
    assert m and int(m.group(1)) == len(PLAYBOOK_NAMES)
    # The enumerated list under the Registry bullet, in order.
    start = README.index("no shadow tier.**")
    end = README.index("The per-playbook kill switch", start)
    listed = [w for w in re.findall(r"[a-z][a-z0-9_]*",
                                     README[start:end])
              if w in set(PLAYBOOK_NAMES)]
    assert listed == list(PLAYBOOK_NAMES)


def test_readme_test_counts_match_tree():
    files = sorted((ROOT / "tests").glob("test_*.py"))
    funcs = sum(len(re.findall(r"^\s*(?:async )?def test_",
                                p.read_text(errors="ignore"), re.MULTILINE))
                for p in files)
    m = re.search(r"\(([\d,]+) test\s+functions in (\d+) files",
                  README)
    assert m, "README test-count line missing"
    assert int(m.group(1).replace(",", "")) == funcs
    assert int(m.group(2)) == len(files)


def test_readme_census_count_matches_census_reads():
    total = len(RECORDED_ONLY_REASONS) + len(CENSUS_READ_NAMES)
    m = re.search(r"(\d+) evidence families recorded", README)
    assert m and int(m.group(1)) == total
    if not CENSUS_READ_NAMES:
        assert "None votes" in README


def test_playbooks_command_count_is_computed():
    _desc, handler = MT5_COMMANDS["/playbooks"]
    res = handler(CommandContext(journal=None), [])
    assert (f"all {len(EXECUTE_PLAYBOOK_NAMES)} playbooks are "
            f"live") in res.text
    for name in PLAYBOOK_NAMES:
        assert name in res.text


def test_no_stale_playbook_counts_in_current_surfaces():
    # Hand-counted roster sizes from before the registry reached
    # its current size.  Historical accounting comments name the
    # growth ("31 at step18 +3 ... = 43"); a bare stale count
    # presented as current state is what this bans.
    stale = re.compile(
        r"\b(?:31|33|34|36) (?:playbooks|registered)\b"
        r"|[Tt]hirty-six playbooks"
        r"|\ball \d+ playbooks\b")
    surfaces = [ROOT / "README.md"]
    surfaces += sorted((ROOT / "docs").glob("*.md"))
    surfaces += sorted((ROOT / "goldenswing").rglob("*.py"))
    surfaces += sorted((ROOT / "scripts").glob("*.py"))
    hits = []
    for p in surfaces:
        for i, line in enumerate(
                p.read_text(errors="ignore").splitlines(), 1):
            if stale.search(line):
                hits.append(f"{p.relative_to(ROOT)}:{i}: "
                            f"{line.strip()}")
    assert not hits, "\n".join(hits)


def _load_script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_probe_and_backtest_rosters_derive_from_registry():
    probe = _load_script("family_binding_probe")
    assert set(probe.ALL_PLAYBOOKS) == (
        set(PLAYBOOK_NAMES) | set(CONNECTED_ORDER_ROUTES))
    assert len(probe.ALL_PLAYBOOKS) == len(
        set(probe.ALL_PLAYBOOKS))
    backtest = _load_script("backtest_full_engine")
    assert tuple(backtest.EXECUTE_PLAYBOOK_NAMES) == tuple(
        EXECUTE_PLAYBOOK_NAMES)


_TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".cfg", ".ini", ".yaml",
    ".yml", ".json", ".jsonl", ".rs", ".go", ".js", ".ts",
    ".html", ".mq5", ".mod", ".lock", ".csv", ".gitignore", "",
}
_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "venv",
              "node_modules", "target"}


def _conflict_marker_hits(root):
    # Markers built at runtime so this file never carries a
    # literal one and trips its own guard.  A bare seven-equals
    # line is a legal Markdown setext underline, so it counts
    # only in conflict context (same file also carries an
    # angle/diff3 marker — every real conflict does).
    hard = tuple(c * 7 for c in "<>|")
    soft = "=" * 7
    hits = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix not in _TEXT_SUFFIXES:
            continue
        if _SKIP_DIRS & set(p.relative_to(root).parts):
            continue
        lines = p.read_text(errors="ignore").splitlines()
        flagged = [(i, ln) for i, ln in enumerate(lines, 1)
                   if ln.startswith(hard)
                   and (len(ln) == 7 or ln[7] in " \t")]
        if flagged:
            flagged += [(i, ln) for i, ln in enumerate(lines, 1)
                        if ln.rstrip() == soft]
        hits += [f"{p.relative_to(root)}:{i}: {ln.strip()}"
                 for i, ln in sorted(flagged)]
    return hits


def test_no_conflict_markers_in_tracked_text():
    # Conflict markers reached main twice via cherry-pick ship
    # (README count line, 2026-12-13).  Unresolved-merge text
    # in any tracked text file fails here, loudly, at ship.
    hits = _conflict_marker_hits(ROOT)
    assert not hits, "unresolved conflict markers:\n" + \
        "\n".join(hits)


def test_conflict_marker_scanner_catches_planted(tmp_path):
    bad = tmp_path / "README.md"
    bad.write_text("\n".join([
        "before", "<" * 7 + " HEAD", "ours", "=" * 7,
        "theirs", ">" * 7 + " abc123 (lane)", "after", ""]))
    hits = _conflict_marker_hits(tmp_path)
    assert [h.split(":")[1] for h in hits] == ["2", "4", "6"]
    # Setext underline alone is not a conflict.
    bad.write_text("Title\n" + "=" * 7 + "\nbody\n")
    assert _conflict_marker_hits(tmp_path) == []


def test_evidence_surface_family_words_cover_census():
    families = set(RECORDED_ONLY_REASONS) | set(CENSUS_READ_NAMES)
    assert families <= set(_FAMILY_WORDS), (
        "census family without plain words renders as a raw "
        f"snake_case name: {families - set(_FAMILY_WORDS)}")
