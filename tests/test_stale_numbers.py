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

Census7c: the guard used to read only the FIRST claim of each
kind, filter unknown names out of the registry list it was
checking, count ``def test_`` inside strings, and never check
the inverse census claim ("None votes" after a family earns
one).  Every claim in the text is now checked — digit,
spelled, roman, fullwidth/zero-width respelled, split across
lines — and the registry list must be exactly the registry,
token for token.  Helpers take text so a planted scratch copy
proves the guard catches it; the honest tree passes.
"""
from __future__ import annotations

import ast
import importlib.util
import re
import sys
import unicodedata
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

_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff"
             "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"),
    None)

_ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
         "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
         "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
         "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_NUM_WORD = "|".join(sorted(
    list(_ONES) + list(_TENS) + ["hundred", "thousand", "and"],
    key=len, reverse=True))


def _spelled_value(words: str):
    total = current = 0
    seen = False
    for w in re.split(r"[\s-]+", words.lower().strip(" -")):
        if w in _ONES:
            current += _ONES[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
        elif w == "and":
            continue
        else:
            return None
        seen = True
    return total + current if seen else None


def _roman_value(token: str):
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
            "D": 500, "M": 1000}
    if len(token) < 2 or any(c not in vals for c in token):
        return None
    total, prev = 0, 0
    for c in reversed(token):
        v = vals[c]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    # Canonical form only: IIII / VX are respellings, not counts.
    canon, n = "", total
    for sym, v in (("M", 1000), ("CM", 900), ("D", 500),
                   ("CD", 400), ("C", 100), ("XC", 90),
                   ("L", 50), ("XL", 40), ("X", 10),
                   ("IX", 9), ("V", 5), ("IV", 4), ("I", 1)):
        while n >= v:
            canon, n = canon + sym, n - v
    return total if canon == token else None


def _digit_claim(raw: str):
    """(value, respelled) for a digit-shaped token, else None.

    Census8c: a plus sign, decimal point, underscore grouping,
    ordinal suffix or non-ASCII decimal digits (Arabic-Indic
    and friends — NFKC folds fullwidth but not these) are the
    same count respelled; markdown/punctuation wrappers around
    a plain count are presentation, not respelling."""
    token = raw.strip(
        "(*`_\"'[]{}<>).;:!?\u201c\u201d\u2018\u2019")
    if not token:
        return None
    cleaned = unicodedata.normalize(
        "NFKC", token.translate(_INVISIBLE))
    if re.fullmatch(r"[0-9][0-9,]*", cleaned):
        return int(cleaned.replace(",", "")), raw != cleaned \
            and token != cleaned
    digits = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c
        for c in cleaned)
    m = re.fullmatch(
        r"\+?([0-9][0-9,_]*?)(?:\.([0-9]+))?"
        r"(?:st|nd|rd|th)?", digits, re.IGNORECASE)
    if m and (digits != cleaned or cleaned != token
              or any(c in cleaned for c in "+_.")
              or re.search(r"(?:st|nd|rd|th)$", cleaned,
                           re.IGNORECASE)):
        value = int(m.group(1).replace(",", "").replace("_", ""))
        if m.group(2) and int(m.group(2)):
            return value + int(m.group(2)) / 10 ** len(
                m.group(2)), True
        return value, True
    return None


def _claims_before(text: str, noun: str):
    """Every count claim immediately before ``noun``:
    (value, raw, respelled) for digit / spelled / roman forms,
    across line breaks and hyphenation.  Fullwidth or
    zero-width digits are respelled: a count a reader cannot
    read as written is not an honest count even when the
    normalized value happens to match.  Noun-anchored: only
    the text before each noun occurrence is examined, so
    scanning every surface stays cheap."""
    claims = []
    for m in re.finditer(r"\b" + re.escape(noun) + r"\b",
                         text, re.IGNORECASE):
        tail = text[max(0, m.start() - 100):m.start()]
        token = re.search(r"([^\s]+?)(?:[\s-]+)$", tail)
        if token:
            raw = token.group(1)
            digit = _digit_claim(raw)
            if digit is not None:
                claims.append((digit[0], raw, digit[1]))
                continue
        spelled = re.search(
            r"\b((?:(?:" + _NUM_WORD + r")[\s-]+)+)$",
            tail, re.IGNORECASE)
        if spelled:
            value = _spelled_value(spelled.group(1))
            if value is not None:
                claims.append((value,
                               spelled.group(1).strip(), False))
                continue
        roman = re.search(r"\b([IVXLCDM]{2,})(?:[\s-]+)$",
                          tail)
        if roman:
            value = _roman_value(roman.group(1))
            if value is not None:
                claims.append((value, roman.group(1), False))
    return claims


def _claims_after(text: str, noun: str):
    """Count claims after the noun (census8c): "playbooks:
    31", "playbooks (31)", "playbooks = 31" — the guard read
    only before the noun, so the same false count walked past
    by moving to the other side of it."""
    claims = []
    for m in re.finditer(
            r"\b" + re.escape(noun) + r"\b\s*[:=\u2014-]\s*"
            r"([^\s,;]+)|\b" + re.escape(noun)
            + r"\b\s*\(\s*([^\s,;)]+)",
            text, re.IGNORECASE):
        raw = m.group(1) or m.group(2)
        digit = _digit_claim(raw)
        if digit is not None:
            claims.append((digit[0], raw, digit[1]))
    return claims


def _all_claims(text, noun):
    """Before, after, and singular-adjective ("31-playbook
    roster") claims for a plural noun."""
    claims = _claims_before(text, noun) + _claims_after(
        text, noun)
    if noun.endswith("s"):
        claims += _claims_before(text, noun[:-1])
    return claims


def _claim_errors(text, noun, expected, label):
    claims = _all_claims(text, noun)
    errors = [f"{label}: no count claim before {noun!r}"]
    if claims:
        errors = []
    for value, raw, respelled in claims:
        if respelled:
            errors.append(
                f"{label}: respelled count {raw!r} before "
                f"{noun!r}")
        elif value != expected:
            errors.append(
                f"{label}: claim {raw!r} ({value}) before "
                f"{noun!r}, tree carries {expected}")
    return errors


def _readme_registry_errors(text, names):
    names = list(names)
    errors = _claim_errors(text, "playbooks", len(names),
                           "registry")
    # The two count claims that do not precede the noun:
    # "registered playbooks (139, below)" and the layout line
    # "`playbook_registry.py` — the 139."
    norm = unicodedata.normalize("NFKC", text)
    for pat in (r"registered playbooks \((\d[\d,]*)",
                r"playbook_registry\.py` — the (\d[\d,]*)"):
        for m in re.finditer(pat, norm):
            if int(m.group(1).replace(",", "")) != len(names):
                errors.append(
                    f"registry: claim {m.group(1)!r} in "
                    f"{pat!r}, tree carries {len(names)}")
    # The enumerated list: exactly the registry, token for
    # token.  Unknown/fake/respelled tokens are errors, never
    # filtered out before comparing (the old blind spot).
    start_marker = "no shadow tier.**"
    end_marker = "The per-playbook kill switch"
    if start_marker not in text or end_marker not in text:
        return errors + ["registry: list markers missing"]
    start = text.index(start_marker) + len(start_marker)
    end = text.index(end_marker, start)
    tokens = [t.strip("`.,;:()[]*")
              for t in re.split(r"[\s]+", text[start:end])
              if t.strip("`.,;:()[]*")]
    if tokens != names:
        extra = [t for t in tokens if t not in names]
        missing = [n for n in names if n not in tokens]
        errors.append(
            f"registry: list is not the registry "
            f"(extra={extra[:5]} missing={missing[:5]} "
            f"listed={len(tokens)} registry={len(names)})")
    return errors


def _count_test_functions(root):
    """(functions, files) from the AST, never regex over text:
    a ``def test_`` inside a string/comment, nested in another
    function, or under ``if False:`` is not a test pytest
    collects; a top-level ``test_x = factory`` alias is.

    Census8c: match what pytest actually collects — duplicate
    defs in one scope are one test (the second overwrites),
    methods of a plain non-Test class are never collected
    (unittest.TestCase subclasses are, whatever their name),
    a Test class defining __init__ is skipped, inherited
    methods collect under the subclass, and test files in
    subdirectories or named ``*_test.py`` collect too."""
    root = Path(root)
    files = sorted(
        p for p in root.rglob("*.py")
        if (p.name.startswith("test_")
            or p.name.endswith("_test.py"))
        and "__pycache__" not in p.relative_to(root).parts)
    funcs = 0
    for p in files:
        tree = ast.parse(p.read_text(errors="ignore"),
                         filename=str(p))
        defined = set()
        classes = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef,
                                 ast.AsyncFunctionDef)) \
                    and node.name.startswith("test_"):
                defined.add(node.name)
            elif isinstance(node, ast.ClassDef):
                classes[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets \
                    if isinstance(node, ast.Assign) \
                    else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name) \
                            and t.id.startswith("test_"):
                        defined.add(t.id)
        funcs += len(defined)

        def _base_names(node):
            names = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    names.append(base.id)
                elif isinstance(base, ast.Attribute):
                    names.append(base.attr)
            return names

        def _testcase_derived(node, seen=(), classes=classes):
            for base in _base_names(node):
                if base == "TestCase":
                    return True
                parent = classes.get(base)
                if parent is not None and base not in seen \
                        and _testcase_derived(
                            parent, seen + (base,)):
                    return True
            return False

        def _collectable(node):
            if _testcase_derived(node):
                return True
            return node.name.startswith("Test") and not any(
                isinstance(s, ast.FunctionDef)
                and s.name == "__init__"
                for s in node.body)

        def _methods(node, seen=(), classes=classes):
            names = {s.name for s in node.body
                     if isinstance(s, (ast.FunctionDef,
                                       ast.AsyncFunctionDef))
                     and s.name.startswith("test_")}
            for base in _base_names(node):
                parent = classes.get(base)
                if parent is not None and base not in seen:
                    names |= _methods(parent, seen + (base,))
            return names

        for node in classes.values():
            if _collectable(node):
                funcs += len(_methods(node))
    return funcs, len(files)


def _readme_test_count_errors(text, funcs, files):
    errors = []
    norm = unicodedata.normalize("NFKC", text)
    found = list(re.finditer(
        r"\(([0-9,]+) test\s+functions in ([0-9]+) files", norm))
    if not found:
        errors.append("test-count: README line missing")
    for m in found:
        # Canonical grouping: 128,71 is a respelled count.
        if m.group(1) != f"{funcs:,}" \
                or m.group(2) != str(files):
            errors.append(
                f"test-count: claim ({m.group(1)} test "
                f"functions in {m.group(2)} files), tree "
                f"carries ({funcs:,} in {files})")
    raw_found = list(re.finditer(
        r"\(([0-9,]+) test\s+functions in ([0-9]+) files", text))
    if len(raw_found) != len(found):
        errors.append("test-count: respelled (non-ASCII) "
                      "count claim")
    for value, raw, respelled in (
            _claims_before(text, "test functions")
            + _claims_after(text, "test functions")):
        if respelled or value != funcs:
            errors.append(
                f"test-count: spelled/roman claim {raw!r} "
                f"({value}), tree carries {funcs}")
    for value, raw, respelled in (
            _claims_before(text, "test files")
            + _claims_after(text, "test files")):
        if respelled or value != files:
            errors.append(
                f"test-count: claim {raw!r} ({value}) test "
                f"files, tree carries {files}")
    return errors


def _readme_census_errors(text, recorded, voting):
    recorded, voting = set(recorded), set(voting)
    errors = []
    if recorded & voting:
        errors.append(
            f"census: families in both recorded-only and "
            f"voting sets: {sorted(recorded & voting)}")
    total = len(recorded | voting)
    errors += _claim_errors(text, "evidence families", total,
                            "census")
    none_votes = bool(re.search(r"None\s+votes\b", text))
    if voting and none_votes:
        errors.append(
            "census: README says 'None votes' but voting "
            f"families exist: {sorted(voting)}")
    if not voting and not none_votes:
        errors.append(
            "census: no voting family but README never says "
            "'None votes'")
    for noun in ("vote in the judgment",
                 "votes in the judgment"):
        for value, raw, respelled in (
                _claims_before(text, noun)
                + _claims_after(text, noun)):
            if respelled or value != len(voting):
                errors.append(
                    f"census: claim {raw!r} before {noun!r}, "
                    f"voting families: {len(voting)}")
    return errors


def _family_word_errors():
    families = set(RECORDED_ONLY_REASONS) | set(CENSUS_READ_NAMES)
    errors = []
    if set(_FAMILY_WORDS) != families:
        errors.append(
            f"family words: keys {sorted(_FAMILY_WORDS)} != "
            f"census families {sorted(families)}")
    values = list(_FAMILY_WORDS.values())
    if len(values) != len(set(values)):
        errors.append("family words: duplicate plain words "
                      "collapse two families into one row")
    for fam, words in _FAMILY_WORDS.items():
        if type(words) is not str or not words.strip() \
                or "_" in words or "\n" in words \
                or words.translate(_INVISIBLE) != words:
            errors.append(
                f"family words: {fam!r} renders as {words!r}, "
                "not plain words")
    return errors


def test_readme_registry_count_and_list_match_registry():
    assert _readme_registry_errors(README, PLAYBOOK_NAMES) == []


def test_readme_test_counts_match_tree():
    funcs, files = _count_test_functions(ROOT / "tests")
    assert _readme_test_count_errors(README, funcs, files) == []


def test_readme_census_count_matches_census_reads():
    assert _readme_census_errors(
        README, RECORDED_ONLY_REASONS, CENSUS_READ_NAMES) == []

def test_playbooks_command_count_is_computed():
    _desc, handler = MT5_COMMANDS["/playbooks"]
    res = handler(CommandContext(journal=None), [])
    assert (f"all {len(EXECUTE_PLAYBOOK_NAMES)} playbooks are "
            f"live") in res.text
    for name in PLAYBOOK_NAMES:
        assert name in res.text


def _stale_count_hits(surfaces, root, expected=None):
    """Banned stale roster counts in any respelling (census7c):
    fullwidth/zero-width digits, spelled, roman, hyphenated or
    split across lines normalize to the same claim before the
    ban reads them.  Historical accounting ("31 at step18 +3")
    names no noun and stays legal.

    Census8c: claims after the noun and singular-adjective
    claims count too, and any roster-scale plural claim that
    is not the registry is stale — the banned set alone let
    "100 playbooks" rot in a current surface.  Subset claims
    below roster scale ("3 playbooks measured") stay legal;
    singular counts of evaluations ("719 playbook
    evaluations") are not roster claims."""
    banned = {31, 33, 34, 36}
    if expected is None:
        expected = len(PLAYBOOK_NAMES)
    hits = []
    for p in surfaces:
        text = p.read_text(errors="ignore")
        playbook_claims = _claims_before(text, "playbooks") \
            + _claims_after(text, "playbooks")
        for noun, claims in (
                ("playbooks", playbook_claims),
                ("playbook",
                 _claims_before(text, "playbook")),
                ("registered",
                 _claims_before(text, "registered"))):
            for value, raw, _r in claims:
                if value in banned or (
                        noun == "playbooks" and value >= 20
                        and value != expected):
                    hits.append(
                        f"{p.relative_to(root)}: stale count "
                        f"{raw!r} {noun}")
        norm = " ".join(unicodedata.normalize(
            "NFKC", text.translate(_INVISIBLE)).split())
        for m in re.finditer(r"\ball\s+(\d[\d,]*)\s+playbooks\b",
                             norm, re.IGNORECASE):
            hits.append(
                f"{p.relative_to(root)}: hand-counted "
                f"'all {m.group(1)} playbooks'")
        for value, raw, _r in playbook_claims:
            # "all three playbooks" naming a subset is not a
            # roster count; a roster-scale spelled claim is.
            if value >= 20 and re.search(r"\ball\s+(?:"
                         + re.escape(raw) + r")\s+playbooks\b",
                         " ".join(text.split()),
                         re.IGNORECASE):
                hits.append(
                    f"{p.relative_to(root)}: hand-counted "
                    f"'all {raw} playbooks'")
    return hits


def test_no_stale_playbook_counts_in_current_surfaces():
    # Census8c: root docs (SPEC/SYSTEM/FEATURES...) and docs
    # subdirectories are current surfaces too — the guard
    # scanned only README + docs/*.md, so a stale count in
    # SPEC.md or docs/mining/ rotted silently.
    surfaces = sorted(ROOT.glob("*.md"))
    surfaces += sorted((ROOT / "docs").rglob("*.md"))
    surfaces += sorted((ROOT / "goldenswing").rglob("*.py"))
    surfaces += sorted((ROOT / "scripts").glob("*.py"))
    hits = _stale_count_hits(surfaces, ROOT)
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
    # Exact cover, unique plain words (census7c): a stale extra
    # family or two families sharing words collapses rows.
    assert _family_word_errors() == []
