"""Build the §G range-family evaluation from an exported
journal — the rerunnable companion to the live cycle (the
owner-facing numbers can be regenerated per journal pull,
from the journal itself).

Usage:
    python3 scripts/evaluation_report.py <journal.jsonl>
        [--json out.json]

Method (identical to the live evaluation —
goldenswing/execution/evaluation.py, which this script
drives over the full record list):

- Only §G route-stamped judgment records count
  (judgment.authority_route naming one of the four range
  routes).  Unstamped history predates the route wiring (or
  belongs to the h1_trigger route, a different question)
  and is not evaluated: the window starts at the wiring's
  deployment.
- Outcomes pair via the S4 machinery
  (judgment_validation.build_pairs) at +4h, in each
  candidate's own geometry.  Degenerate-R pairs are excluded
  from every statistic and counted beside them.
- Per route and arm: paired n, hit rate, MEDIAN realized R —
  never a mean alone.  A route whose would-abstains outperform
  its would-takes (median or hit rate) reads INVERTED and can
  never read ready; below 20 paired outcomes per arm the
  verdict is insufficient_data with the n named.

A verdict is a MEASUREMENT only — it grants, promotes,
demotes and changes nothing (the promotion gate is deleted).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.execution.evaluation import (
    HORIZON_H,
    MIN_PAIRED_PER_ARM,
    RANGE_PLAYBOOKS,
    evaluate_records,
)

_SECRET_VALUE_RE = re.compile(
    r"(?i)[A-Za-z0-9_-]*?(?:token|secret|password|passwd|"
    r"passphrase|pwd|api[-_]?key|access[-_]?key|"
    r"private[-_]?key|authorization|auth|credential|cookie|"
    r"session|jwt|signature|otp)[A-Za-z0-9_-]*"
    r"\s*[\"']?\s*[:=]\s*[\"']?(?:(?:Basic|Bearer)\s+)?[^\s\"',}]+"
    r"|\b(?:Bearer|Basic)\s+\S+"
    r"|\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"
    r"|\b(?:token|secret|password|passwd|passphrase|"
    r"api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|"
    r"credential|session|cookie)\s+is\s+\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}")


def _redact_secrets(text: str) -> str:
    return _SECRET_VALUE_RE.sub("[redacted]", text)

def _one_line(value) -> str:
    """One markdown line fragment: journal paths and journal-born
    stamps must not inject headings, ANSI escapes, backtick
    fences or forged verdict lines; length is capped."""
    text = _redact_secrets(str(value))
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b.", "", text)
    # Format/bidi/zero-width characters (Cf) visually forge
    # verdict lines without a newline ever appearing.
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    text = text.replace("`", "'")
    return " ".join(text.split())[:300]


def _nesting_depth(line: str) -> int:
    depth = peak = 0
    in_string = escaped = False
    for ch in line:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            peak = max(peak, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
    return peak


def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def _read_journal_stream(path) -> tuple[list[dict], int]:
    """Stream the journal line by line (never whole-file): torn
    or oversized lines are counted malformed, never fatal.
    Strict JSON only — NaN/Infinity constants, duplicate keys
    (last-wins could erase a judgment's type) and absurd ints
    are malformed, never graded."""
    def reject_constant(token):
        raise ValueError(token)

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    def bounded_int(token):
        if len(token.lstrip("-")) > 18:
            raise ValueError("int too large")
        return int(token)

    def bounded_float(token):
        # 1e999 parses to inf without ever spelling Infinity:
        # a non-finite (or absurd-magnitude) float is malformed,
        # never graded as a measurement.
        value = float(token)
        if not math.isfinite(value) or abs(value) > 1e15:
            raise ValueError("float out of range")
        return value

    records: list[dict] = []
    malformed = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        while True:
            # Bounded read: a single torn line must not be loaded
            # whole before its size is judged.
            line = fh.readline(1_000_001)
            if not line:
                break
            if len(line) > 1_000_000:
                malformed += 1
                while line and not line.endswith("\n"):
                    line = fh.readline(1_000_001)
                continue
            line = line.strip()
            if not line:
                continue
            if _nesting_depth(line) > 100:
                # Deeply nested JSON recurses the evaluator /
                # renderer; a journal record is never 100 deep.
                malformed += 1
                continue
            try:
                row = _no_lone_surrogates(json.loads(line,
                                 parse_constant=reject_constant,
                                 object_pairs_hook=no_duplicates,
                                 parse_int=bounded_int,
                                 parse_float=bounded_float))
            except (ValueError, RecursionError):
                malformed += 1
                continue
            if isinstance(row, dict):
                records.append(row)
            else:
                malformed += 1
    return records, malformed


def _write_json_atomic(path, payload) -> None:
    """Strict JSON, atomically, never through a symlink (target
    or any ancestor): allow_nan=False refuses Infinity/NaN."""
    path = Path(path)
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        # A FIFO/device/socket at --json was silently replaced
        # by the atomic rename (node destroyed, rc success).
        raise ValueError(f"refusing to replace non-regular {path}")
    text = json.dumps(payload, indent=1, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=path.parent,
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _finite(value):
    # Exact types only: a float/int subclass can lie through
    # __float__/__eq__ between the check and the render.
    if type(value) not in (int, float):
        return None
    try:
        v = float(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) <= 1e15 else None


def _count(value):
    v = _finite(value)
    if v is None or v < 0 or v != int(v):
        return None
    return int(v)


def _r(value) -> str:
    v = _finite(value)
    if v is None:
        return "—"
    # Epsilon R rendered +0.00R beside a ready verdict is
    # threshold dressing; show the digits that decide it.
    if 0 < abs(v) < 0.005:
        return f"{v:+.6f}R"
    return f"{v:+.2f}R"


def _pct(value) -> str:
    v = _finite(value)
    if v is None or not 0.0 <= v <= 1.0:
        return "—"
    return f"{v:.1%}"


def _honest_verdict(row, take, abstain) -> tuple[str, str]:
    """A verdict is derived, never trusted from the snapshot:
    ready/not_ready require both arms at the paired floor, and
    ready additionally requires the discrimination reads to
    actually point the right way.  Anything else is unknown —
    a forged or corrupt snapshot must not print "ready" over
    zero paired outcomes."""
    verdict = row.get("verdict")
    reason = _one_line(row.get("verdict_reason") or "unknown")
    if type(verdict) is not str or verdict not in (
            "ready", "not_ready", "insufficient_data"):
        return "unknown", "unknown"
    if verdict == "insufficient_data":
        return verdict, reason
    take_n, abstain_n = _count(take.get("paired")), \
        _count(abstain.get("paired"))
    evaluated = _count(row.get("evaluated"))
    if take_n is not None and abstain_n is not None \
            and evaluated is not None \
            and evaluated < take_n + abstain_n:
        # Paired arms are subsets of evaluated candidates:
        # 30+30 paired out of 1 evaluated is a forged snapshot.
        return "unknown", ("verdict inconsistent with "
                           "evaluated count; no verdict stated")
    if take_n is None or abstain_n is None \
            or take_n < MIN_PAIRED_PER_ARM \
            or abstain_n < MIN_PAIRED_PER_ARM:
        return "unknown", ("verdict inconsistent with paired "
                           "counts; no verdict is stated")
    if verdict == "ready":
        take_med = _finite(take.get("median_r"))
        abstain_med = _finite(abstain.get("median_r"))
        take_hit = _finite(take.get("hit_rate"))
        abstain_hit = _finite(abstain.get("hit_rate"))
        if None in (take_med, abstain_med, take_hit, abstain_hit) \
                or take_med < 0 or abstain_med > take_med \
                or abstain_hit > take_hit \
                or not 0.0 <= take_hit <= 1.0 \
                or not 0.0 <= abstain_hit <= 1.0:
            return "unknown", ("ready verdict inconsistent with "
                               "its own arms; no verdict stated")
    return verdict, reason


def render(snapshot: dict, *, journal: str, records: int,
           malformed: int) -> str:
    snapshot = snapshot if type(snapshot) is dict else {}
    routes = snapshot.get("routes")
    routes = routes if type(routes) is dict else {}
    rec_n, mal_n = _count(records), _count(malformed)
    lines = [
        "# §G Range Family — Evaluation",
        "",
        f"Journal: {_one_line(journal)} "
        f"({rec_n if rec_n is not None else 'unknown'} records, "
        f"{mal_n if mal_n is not None else 'unknown'} "
        f"torn lines skipped). Graded at +{HORIZON_H}h; floor "
        f"{MIN_PAIRED_PER_ARM} paired outcomes per arm; "
        "degenerate-R pairs excluded and counted.",
        f"Evaluation window opened: "
        f"{_one_line(snapshot.get('window_start') or '—')} "
        "(route-stamped judgment history only — earlier history "
        "carries no stamp and is not evaluated).",
        "",
    ]
    for playbook in RANGE_PLAYBOOKS:
        row = routes.get(playbook)
        if type(row) is not dict:
            lines += [f"## {_one_line(playbook)} — unknown", "",
                      ("- route row unknown (absent or corrupt); "
                       "no verdict is stated for it"), ""]
            continue
        take = row.get("take") if type(
            row.get("take")) is dict else {}
        abstain = row.get("abstain") if type(
            row.get("abstain")) is dict else {}
        verdict, verdict_reason = _honest_verdict(row, take, abstain)
        lines += [
            f"## {_one_line(playbook)} — {verdict}",
            "",
            f"- evaluated: {_count(row.get('evaluated')) if _count(row.get('evaluated')) is not None else 'unknown'} §G candidates "
            f"({_count(row.get('pending_outcomes')) if _count(row.get('pending_outcomes')) is not None else 'unknown'} awaiting outcomes, "
            f"{_count(row.get('excluded_degenerate_r')) if _count(row.get('excluded_degenerate_r')) is not None else 'unknown'} degenerate-R "
            f"excluded, {_count(row.get('duplicate_key_records')) if _count(row.get('duplicate_key_records')) is not None else 'unknown'} "
            "duplicate-key records not double-graded)",
            f"- would-take: {_count(take.get('paired')) if _count(take.get('paired')) is not None else 'unknown'} paired · hit "
            f"{_pct(take.get('hit_rate'))} · median "
            f"{_r(take.get('median_r'))}",
            f"- would-abstain: {_count(abstain.get('paired')) if _count(abstain.get('paired')) is not None else 'unknown'} paired · "
            f"hit {_pct(abstain.get('hit_rate'))} · median "
            f"{_r(abstain.get('median_r'))}",
            f"- {verdict_reason}",
            "",
        ]
    lines.append(
        "*A verdict is a measurement only — it grants, promotes, "
        "demotes and changes nothing.*")
    return "\n".join(lines)


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile16)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile26): dict/generator
        # dispatched, generator consumed pre-guard.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(allow_abbrev=False,
        description="§G range-family evaluation "
                    "over an exported journal")
    parser.add_argument("journal", help="path to mt5_journal.jsonl")
    parser.add_argument("--json", action=_OnceAction, default=None,
                        help="also write the snapshot JSON here")
    args = parser.parse_args(_argv_guard(parser, argv))
    if args.json is not None and args.json.strip() in ("", "-"):
        # A blank --json was silently ignored: the operator
        # asked for a snapshot that was never written.
        print("--json path must not be blank")
        return 1
    journal_path = Path(args.journal)
    _journal_abs = (journal_path if journal_path.is_absolute()
                    else Path.cwd() / journal_path)
    if journal_path.is_symlink() or any(
            a.is_symlink() for a in _journal_abs.parents) or (
            journal_path.exists()
            and journal_path.stat().st_nlink > 1) \
            or not journal_path.is_file():
        # Missing, a directory, or a FIFO (open would block
        # forever): none of them is a journal to evaluate.
        print("cannot read journal: not a regular file")
        return 1
    if args.json:
        json_path = Path(args.json)
        try:
            same = json_path.resolve() == journal_path.resolve() or (
                json_path.exists()
                and os.path.samefile(json_path, journal_path))
        except OSError:
            same = False
        if same:
            # Writing the snapshot over the journal destroys the
            # evidence the report was built from.
            print("refusing to write --json over the journal itself")
            return 1
    try:
        records, malformed = _read_journal_stream(args.journal)
    except OSError as exc:
        print(f"cannot read journal: {type(exc).__name__}")
        return 1
    try:
        snapshot = evaluate_records(records)
    except Exception as exc:  # noqa: BLE001 - named failure, not a crash
        print(f"evaluation failed: {_one_line(exc)}")
        return 1
    print(render(snapshot, journal=args.journal,
                 records=len(records), malformed=malformed))
    if args.json:
        try:
            _write_json_atomic(args.json, snapshot)
        except (ValueError, OSError) as exc:
            print(f"\nJSON not written: {_one_line(exc)}")
            return 1
        print(f"\nwrote {_one_line(args.json)}")
    routes = snapshot.get("routes") if type(snapshot) is dict \
        else None
    evaluated = 0
    if type(routes) is dict:
        for row in routes.values():
            if type(row) is dict:
                n = _count(row.get("evaluated"))
                evaluated += n or 0
    if evaluated == 0:
        # Zero candidates graded is not a successful evaluation;
        # it is no evidence at all.
        print("\nINCONCLUSIVE: no route-stamped candidates were "
              "evaluated — nothing was measured.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
