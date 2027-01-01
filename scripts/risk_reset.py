"""Reset a latched risk halt — the human action SYSTEM.md §7.4 describes.

Usage:
    python scripts/risk_reset.py --reason "tail event, regime intact"
    python scripts/risk_reset.py --reason "..." --kill-switch  # also clear KILL

The halt is latched by design: a halted system never resumes itself.
This script prints the current halt state, requires an explicit
--reason (journaled), and refuses to run without it.  It never touches
the trade journal.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskConfig, RiskGuards

# The live MT5 engine's state file (MT5RunnerConfig.risk_state_path =
# DATA_DIR / "mt5_risk_state.json").  The script used to default to
# data/risk_state.json — the LEGACY runner's file (execution/runner.py),
# which the live engine never writes — so on 2026-12-07 it read a stale
# file that said "not halted" while the engine was HALTED on six
# consecutive losses.  --state still overrides, for the legacy file.
DEFAULT_RISK_STATE = "mt5_risk_state.json"


def default_state_path(repo: Path | None = None) -> Path:
    """The risk state the live engine guards read.

    The engine's RiskGuards load ``data/mt5_risk_state.json``
    (mt5_runner.py), not ``data/risk_state.json`` — the old
    default here silently reset a file the engine never reads,
    printing "halted: False / nothing to reset" while the engine
    stayed halted.  This is the single source for the default;
    ``--state`` still overrides it.
    """
    root = repo or Path(__file__).resolve().parents[1]
    return root / "data" / DEFAULT_RISK_STATE


def _clean(value) -> str:
    """One terminal/journal-safe line: ANSI escapes and
    bidi/zero-width format chars in a reason or halt_reason
    must not forge terminal output or journal text."""
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", str(value))
    text = re.sub(r"\x1b.", "", text)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())


def _ancestor_symlink(path: Path) -> Path | None:
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            return ancestor
    return None



def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None


def _argv_guard(parser, argv):
    """Known flags only, stated once, values redacted
    (feed11c): argparse echoed unknown/positional/
    boolean=value secret dress, and --help swallowed junk
    (including a duplicated --kill-switch) at exit 0."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    if len(tokens) > 16:
        parser.error("too many arguments")
    _value = {"reason", "state", "journal", "kill-path"}
    _bool = {"kill-switch", "help"}
    seen = set()
    skip_next = False
    for idx, tok in enumerate(tokens):
        if type(tok) is not str or len(tok) > 8192:
            parser.error("argv must be plain strings")
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            if idx + 1 < len(tokens):
                parser.error(
                    "unrecognized arguments (value redacted)")
            break
        if tok in ("-h", "--help"):
            name = "help"
        elif tok.startswith("--") and len(tok) > 2:
            name, eq, _val = tok[2:].partition("=")
            if name not in _value and name not in _bool:
                parser.error(
                    "unrecognized arguments (value redacted)")
            if eq and name in _bool:
                parser.error(
                    f"argument --{name}: ignored explicit "
                    "argument (value redacted)")
            if name in _value and not eq \
                    and idx + 1 < len(tokens):
                nxt = tokens[idx + 1]
                if type(nxt) is str and not nxt.startswith("-"):
                    skip_next = True
        else:
            parser.error(
                "unrecognized arguments (value redacted)")
        if name in seen:
            parser.error("duplicate flag")
        seen.add(name)
    if "help" in seen and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile23): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--reason", required=True,
                    help="why the halt is being cleared (journaled)")
    ap.add_argument("--state", default=None,
                    help=f"risk state path (default: data/{DEFAULT_RISK_STATE} — "
                         "the file the live engine's guards read)")
    ap.add_argument("--journal", default=None,
                    help="trade journal path (default: data/trade_journal.jsonl)")
    ap.add_argument("--kill-switch", action="store_true",
                    help="also remove the KILL file if present")
    ap.add_argument("--kill-path", default=None,
                    help="KILL file path (default: data/KILL)")
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    for flag, value in (("--state", args.state),
                        ("--journal", args.journal),
                        ("--kill-path", args.kill_path)):
        if value is not None and (
                not value.strip()
                or value.strip() in ("-", "--")):
            # An empty --state used to fall back to the DEFAULT
            # live state file — resetting a file never named.
            print(f"{flag} must not be empty")
            return 2
    if args.kill_path is not None and not args.kill_switch:
        print("--kill-path without --kill-switch does nothing; "
              "refusing to report success for an action not taken")
        return 2
    reason = _clean(args.reason)
    from goldenswing.charts.safe_json import redact_secret_text
    from goldenswing.live.preflight import (
        _canon,
        _encoded_variants,
        _key_canons,
        _redact,
    )
    if redact_secret_text(reason) != reason \
            or _redact(reason) != reason:
        # A secret-shaped rationale (bare bot-token shape
        # included) must never reach the journal (scripts9c).
        print("--reason is secret-shaped; refusing, "
              "nothing cleared")
        return 2
    # Non-human authority (risk12c): a reason naming the
    # mirror recipient / a callback/button / auto/system
    # as the approver cleared a latched halt — the mirror
    # is signals/lifecycle only, and streak/drawdown halts
    # clear by human reset only.  A stated human operator
    # in the same reason is the authority, not the claim.
    # Authority dress (risk13c): confusable/encoded
    # mirror/callback words, mirror digits in digit
    # scripts / spaced / encoded form, and human-absent
    # dress ("operator absent", "manual review required",
    # "human unavailable") all cleared a latched halt.
    _canon_reason = _canon(_clean(reason))
    _readings = [_canon_reason]
    for _tok in re.split(r"[^A-Za-z0-9+/=_-]+",
                         _clean(reason)):
        if _tok:
            _readings.extend(
                _canon(_variant)
                for _variant in _encoded_variants(_tok))
    _mirror = "".join(["8858", "363750"])  # noqa: FLY002
    _digit_groups = re.findall(
        r"[0-9]+(?:[ -][0-9]+)*", _canon_reason)
    _mirror_claim = any(
        re.sub(r"\D", "", _group) == _mirror
        for _group in _digit_groups) or any(
        re.sub(r"\D", "", _reading) == _mirror
        for _reading in _readings)
    _tokens = set()
    for _reading in _readings:
        _tokens |= set(re.split(r"[^a-z0-9]+", _reading))
    _authority_claim = _mirror_claim or bool(
        _tokens & {"mirror", "callback", "button", "auto",
                   "system", "bot"}
        and _tokens & {"approved", "approve", "reset",
                       "cleared", "pressed", "authorized",
                       "authorised", "unlock", "resume"})
    _human_claim = bool(re.search(
        r"\b(?:operator|human|owner)\s+"
        r"(?:reviewed|approved|reset|cleared|restart|"
        r"confirmed|checked)\b|"
        r"\b(?:i reviewed|reviewed by me|"
        r"manual reset by (?:operator|human|owner))\b",
        _canon_reason)) and not re.search(
        r"\b(?:operator|human|owner|manual)\b[^.]{0,20}"
        r"\b(?:absent|unavailable|required|pending)\b",
        _canon_reason)
    if _authority_claim and not _human_claim:
        print("--reason names a non-human authority "
              "(mirror/callback/auto — signals/lifecycle "
              "only, never reset authority); refusing, "
              "nothing cleared")
        return 2
    if not reason:
        # A blank rationale defeats the journaled-reason contract.
        print("--reason must say why the halt is being cleared")
        return 2
    if len(reason) > 500:
        print("--reason is implausibly long (>500 chars); "
              "the journal note is a rationale, not a document")
        return 2

    repo = Path(__file__).resolve().parents[1]
    state_path = (Path(args.state) if args.state
                  else default_state_path(repo))
    journal_path = (Path(args.journal) if args.journal
                    else repo / "data" / "trade_journal.jsonl")
    kill_path = (Path(args.kill_path) if args.kill_path
                 else repo / "data" / "KILL")
    # Path aliasing destroys evidence: journal==state appends a
    # note into the state file, kill==state/journal unlinks it.
    named = [("state", state_path), ("journal", journal_path)]
    if args.kill_switch:
        named.append(("kill", kill_path))
    resolved = {}
    for label, path in named:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key in resolved:
            print(f"--{label} path aliases the {resolved[key]} "
                  f"path ({path}); refusing")
            return 2
        resolved[key] = label
    for label, path in named:
        # A symlinked ANCESTOR writes/unlinks through the link
        # exactly like a symlinked final component: the KILL
        # removal and journal append landed in the link target.
        ancestor = _ancestor_symlink(path)
        if ancestor is not None:
            print(f"--{label} path is under symlinked ancestor "
                  f"{ancestor}; refusing")
            return 2
    for i, (label_a, path_a) in enumerate(named):
        for label_b, path_b in named[i + 1:]:
            # Hardlink aliases share an inode under different
            # resolved spellings: journal==state appends the
            # rationale into the state file itself.
            try:
                same = (path_a.exists() and path_b.exists()
                        and os.path.samefile(path_a, path_b))
            except OSError:
                same = False
            if same:
                print(f"--{label_b} path is a hardlink alias of "
                      f"the {label_a} path; refusing")
                return 2
    if state_path.is_symlink():
        # Reading one file and atomically replacing the link
        # would report "halt cleared" while the real state
        # file the engine reads stays halted.
        print(f"risk state path is a symlink, refusing: {state_path}")
        return 2
    if journal_path.is_symlink() or (
            journal_path.exists() and not journal_path.is_file()):
        # A FIFO journal blocks the note append forever; a
        # symlinked journal appends the rationale into whatever
        # the link names.  Refuse BEFORE clearing anything.
        print(f"journal path refused (symlink or not a regular "
              f"file): {journal_path}")
        return 2
    if journal_path.parent.exists() \
            and not journal_path.parent.is_dir():
        print(f"journal parent is not a directory: "
              f"{journal_path.parent}")
        return 2
    if not state_path.is_file():
        # Missing state used to read as "not halted / nothing to
        # reset" rc0 — the operator believes a halt was checked
        # when no state file was ever read.
        print(f"risk state file not found: {state_path}")
        return 2
    # Strict pre-read BEFORE constructing RiskGuards
    # (scripts8c): construction quarantines a corrupt state
    # file (moves it aside) and voids/rolls some latched
    # halts — running this script on a corrupt file cleared
    # the halt by quarantine with no journal note, and a
    # second run found no state at all.  Degenerate state
    # refuses here, file untouched.
    try:
        raw_text = state_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"risk state unreadable: {exc}")
        return 2

    def _no_dupes(pairs):
        obj = {}
        seen_canons = set()
        for key, value in pairs:
            # Respelled duplicate (risk13c): a confusable/
            # encoded twin of "halted" beside halted is a
            # second halt read, never a new field.
            canons = _key_canons(key) \
                if type(key) is str else set()
            if key in obj or canons & seen_canons:
                raise ValueError(f"duplicate key {key!r}")
            seen_canons |= canons
            obj[key] = value
        return obj

    def _finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return value

    def _bounded_int(token):
        # An absurd int token bypassed the strict pre-read
        # and RiskGuards quarantined (moved) the state —
        # the halt cleared by quarantine (scripts9c).
        if len(token.lstrip("-")) > 30:
            raise ValueError("integer token absurdly long")
        return int(token)

    try:
        if raw_text.count("{") + raw_text.count("[") > 64:
            raise ValueError("state JSON nested absurdly deep")
        raw_state = json.loads(
            raw_text, object_pairs_hook=_no_dupes,
            parse_constant=lambda tok: (_ for _ in ()).throw(
                ValueError(tok)),
            parse_float=_finite, parse_int=_bounded_int)
        _stack = [raw_state]
        while _stack:
            _node = _stack.pop()
            if isinstance(_node, str):
                if any(0xD800 <= ord(ch) <= 0xDFFF
                       for ch in _node):
                    raise ValueError("lone surrogate in state")
            elif isinstance(_node, dict):
                _stack.extend(_node.keys())
                _stack.extend(_node.values())
            elif isinstance(_node, list):
                _stack.extend(_node)
    except ValueError as exc:
        print(f"risk state is not strict JSON ({exc}); "
              "refusing, file untouched")
        return 2
    if type(raw_state) is not dict:
        print("risk state is not a JSON object; refusing, "
              "file untouched")
        return 2
    if "halted" in raw_state and type(
            raw_state["halted"]) is not bool:
        print("risk state halted flag is not a boolean: "
              f"{raw_state['halted']!r}; refusing to guess")
        return 2
    raw_halted = raw_state.get("halted") is True
    if not raw_halted:
        # Halt evidence beside halted=False (risk11c:
        # sidelined/shutdown/needs_review/status, a 20.1%
        # drawdown, or a streak at the cap all printed
        # "halt is not latched / nothing to reset" rc0).
        # Refuse before constructing RiskGuards — its load
        # could latch/void/save over the evidence — name
        # the exact guard and numbers, file untouched.
        from goldenswing.live.preflight import _authority_fields, _contradiction_fields
        _evidence = _contradiction_fields(raw_state) \
            + _authority_fields(raw_state)
        _cfg = RiskConfig()
        _start = raw_state.get("day_start_balance")
        _equity = raw_state.get("last_equity")
        if type(_start) in (int, float) and _start > 0 \
                and type(_equity) in (int, float):
            _dd = (_start - _equity) / _start
            _limit = getattr(
                _cfg, "max_drawdown_pct", 0.15)
            if _dd >= _limit:
                _evidence.append(
                    f"drawdown {_dd:.2%} at/over the "
                    f"{_limit:.0%} limit (last_equity "
                    f"{_equity:.2f} vs day start "
                    f"{_start:.2f})")
        _streak = raw_state.get("consecutive_losses")
        _cap = getattr(_cfg, "max_consecutive_losses", 6)
        if type(_streak) is int and _streak >= _cap:
            _evidence.append(
                f"consecutive_losses {_streak}/{_cap} "
                "at/over the cap")
        if _evidence:
            print(
                "halt evidence beside not-halted: "
                f"{', '.join(_evidence)} — guard state "
                "inconsistent, refusing to clear or dismiss; "
                "manual review required, file "
                "untouched")
            return 2
    guards = RiskGuards(state_path, RiskConfig())
    st = guards.state
    if not isinstance(st.get("halted"), bool):
        print(f"risk state halted flag is not a boolean: "
              f"{st.get('halted')!r}; refusing to guess")
        return 2
    load_error = getattr(guards, "load_error", None)
    if load_error and not st.get("halted") and not raw_halted:
        # Invalid fields beside no latch: nothing here is a
        # human-resettable halt, and reporting "nothing to
        # reset" would dress an invalid state as checked-ok.
        print(f"risk state unreadable: {load_error}")
        return 2
    load_note = ""
    if load_error:
        # A field-invalid / partial state latches state_corrupt
        # fail-closed "until human reset" (risk9a) — this
        # script IS that human reset.  Refusing on load_error
        # deadlocked the exit: the engine halted forever and
        # the sanctioned reset would not clear it.  The strict
        # pre-read above still refuses degenerate JSON
        # untouched; here the operator's journaled reason
        # clears the latch and the load error is named in
        # the journal, since the reset save replaces the
        # invalid file with a well-formed one.
        load_note = redact_secret_text(
            _clean(load_error))[:300]
        print(f"risk state load error: {load_note}")
    print(f"halted: {st.get('halted')}")
    halt_reason = _redact(redact_secret_text(_clean(
        st.get("halt_reason") or "(none)")))[:300]
    print(f"halt_reason: {halt_reason}")
    actions: list[str] = []
    if st.get("halted"):
        try:
            guards.reset_halt()
        except OSError as exc:
            print(f"halt NOT cleared (state write failed): {exc}")
            return 2
        if getattr(guards, "save_error", None):
            # reset_halt's save swallows write failures into
            # save_error; claiming "halt cleared" then would
            # leave the latched file on disk behind a success
            # report and a journaled rationale.
            print("halt NOT cleared (state write failed): "
                  f"{guards.save_error}")
            return 2
        print("halt cleared.")
        actions.append(
            f"halt cleared (load error: {load_note})"
            if load_note else "halt cleared")
    elif raw_halted and getattr(guards, "save_error", None):
        # Load voided/rolled in memory but could not persist
        # it: the file still carries the latch, so journaling
        # a clearance would dress an unsaved clear as done.
        print("halt NOT cleared (state write failed): "
              f"{guards.save_error}")
        return 2
    elif raw_halted:
        # The guards load itself voided/rolled the latched
        # halt (legacy cause / new trading day): that is a
        # halt cleared during this run, never "nothing to
        # reset" — name it and journal the rationale.
        print("halt was latched in the state file and was "
              "cleared by the guards load (legacy/day roll).")
        actions.append(
            "halt cleared by load roll/void"
            + (f" (load error: {load_note})" if load_note
               else ""))
    else:
        print("halt is not latched.")

    # --kill-switch is its own operator action: it must be honored
    # even when no halt is latched (the old early return left the
    # KILL file in place while reporting success).
    kill_failed = False
    if args.kill_switch:
        kp = kill_path
        if kp.is_dir() and not kp.is_symlink():
            print(f"KILL path is a directory, not removing: {kp}")
            kill_failed = True
        elif os.path.lexists(kp):
            # lexists: a dangling KILL symlink is still a KILL
            # artifact to remove, not "no KILL present".
            try:
                kp.unlink()
            except OSError as exc:
                print(f"could not remove {kp}: {exc}")
                kill_failed = True
            else:
                print(f"removed {kp}")
                actions.append("KILL removed")
        else:
            print("no KILL file present")

    if not actions:
        print("nothing to reset.")
        return 2 if kill_failed else 0

    try:
        TradeJournal(journal_path).log_note(
            f"RISK HALT RESET by operator ({', '.join(actions)}): "
            f"{reason}")
    except Exception as exc:  # noqa: BLE001 - action taken, named
        print(f"action taken ({', '.join(actions)}) but the "
              f"rationale was NOT journaled: {exc}")
        return 2
    print(f"journaled reset rationale to {journal_path}")
    return 2 if kill_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
