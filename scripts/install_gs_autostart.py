"""Install GoldenSwing + Devon autostart (self-provisioning).

The supervisor already self-installs both tasks on every start
(scripts/autostart_lib.py, opt out GS_AUTOSTART_SELF_INSTALL=0),
so this script is the manual/inspection surface, not a required
step:

    python scripts/install_gs_autostart.py            # ensure both
    python scripts/install_gs_autostart.py --status
    python scripts/install_gs_autostart.py --uninstall

Tasks: S4U (run whether logged on or not, no stored password),
Highest, startup (+1 min) / logon / 5-minute watchdog triggers.
The action is autostart_watchdog.py — liveness check first,
detached start only when dead — so repetition never restarts a
healthy engine, and both systems survive restart and RDP
disconnect.  Idempotent: a conforming task is left untouched,
a drifted one (older installer) is repaired.

Honest limit: a full user LOGOFF stops the MT5 terminal (GUI
app in the session); the engine restarts at next logon.  RDP
DISCONNECT — the common case — keeps session + terminal alive
and the detached supervisor trades through it.

On non-Windows, install prints the PowerShell it would run
and exits 0; --status/--uninstall exit nonzero there (they
cannot verify or remove anything).
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ["PYTHONUTF8"] = "1"  # force: preset 0 re-arms cp1252 crash (config9c)
_os.environ["PYTHONIOENCODING"] = "utf-8:replace"
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart_lib as lib


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    if len(tokens) > 8:
        parser.error("too many arguments")
    seen = set()
    for idx, tok in enumerate(tokens):
        if tok == "--":
            if idx + 1 < len(tokens):
                parser.error(
                    "unrecognized arguments (value redacted)")
            break
        if type(tok) is not str or len(tok) > 64:
            parser.error("argv must be plain short strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name not in ("status", "uninstall", "help"):
                # Secret-as-flag-name never echoes
                # (config11c, mirror of run_mt5).
                parser.error(
                    "unrecognized arguments (value redacted)")
            if "=" in tok:
                # Boolean=value: argparse echoed the value
                # (config10c secret dress).
                parser.error(
                    f"argument --{name}: ignored explicit "
                    "argument (value redacted)")
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(
                    "unrecognized arguments: "
                    "-(redacted) (value redacted)")
            if "h" in seen:
                parser.error("duplicate flag -h")
            seen.add("h")
        else:
            # Positional: argparse echoed it verbatim.
            parser.error(
                "unrecognized arguments (value redacted)")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens



def _specs(devon_path=None) -> list[lib.TaskSpec]:
    return [lib.gs_spec(),
            lib.devon_spec(devon_path=devon_path)]


def install() -> int:
    journal_dir = lib.repo_root() / "data"
    if not lib.is_windows_platform():
        print("Not Windows — nothing registered. PowerShell "
              "that would run on the box:")
        for spec in _specs():
            print(f"\n# {spec.name}\n{lib.register_ps(spec)}")
        return 0
    if lib.opted_out():
        # The env opt-out governs unattended self-install; an
        # explicit manual install is the owner's direct order.
        print("GS_AUTOSTART_SELF_INSTALL opt-out overridden "
              "by explicit install")
    results = lib.self_install(journal_dir, force=True)
    # Exact shape only: a partial/forged result dict
    # ({"GoldenSwing": "present"}, banana states, or
    # skipped-nonwindows on Windows) read as a healthy
    # install while a system was never provisioned.
    if type(results) is not dict or any(
            type(k) is not str for k in results) \
            or set(results) != {"GoldenSwing", "Devon"} or any(
            type(state) is not str or state not in (
                "present", "installed", "repaired",
                "skipped-absent", "failed")
            for state in results.values()) or results.get(
            "GoldenSwing") == "skipped-absent":
        # skipped-absent is Devon-only in self_install; a
        # GoldenSwing skipped-absent is a forged/partial
        # result reading as a healthy install (scripts9c).
        print("self-install returned no verifiable results",
              file=sys.stderr)
        return 1
    for name, state in results.items():
        print(f"{name}: {state}")
    return 1 if "failed" in results.values() else 0


def uninstall() -> int:
    if not lib.is_windows_platform():
        print("Not Windows — nothing uninstalled, task state "
              "unverified", file=sys.stderr)
        return 1
    failed = False
    for spec in _specs():
        script = ("Unregister-ScheduledTask -TaskName "
                  f"{lib._ps_quote(spec.name)} -TaskPath '\\' "
                  "-Confirm:$false")
        res = lib.run_ps(script)
        # Verify by re-query, never trust the unregister exit
        # code: an already-missing task errors in PowerShell
        # but IS the desired end state (idempotent rc0), and a
        # rc0 unregister that left the task behind is failure.
        verify = lib.run_ps(lib.query_ps(spec))
        current = lib._clean_line(lib._result_text(verify,
                                                   "stdout"))
        verify_rc = lib._result_rc(verify)
        if verify_rc != 0 or lib._result_text(
                verify, "stderr").strip():
            # rc0 + MISSING + stderr is a partial answer,
            # never verified-missing (scripts10c).
            # PS stderr can carry credentials; never echo it.
            print(f"{spec.name}: verify FAILED (exit {verify_rc})")
            failed = True
        elif current == "MISSING":
            state = ("already absent"
                     if lib._result_rc(res) != 0
                     else "uninstalled")
            print(f"{spec.name}: {state} (verified missing)")
        else:
            print(f"{spec.name}: still present after uninstall")
            failed = True
    if not failed:
        print("Note: the supervisor self-installs on its next "
              "start and will re-register these tasks; set "
              "GS_AUTOSTART_SELF_INSTALL=0 to keep them off.")
    return 1 if failed else 0


def status() -> int:
    # Nonzero when GoldenSwing is missing/drifted or any query
    # failed: exit 0 there told scripts/owner autostart was
    # healthy while no task existed.  Devon absent is healthy
    # (not every box runs Devon) when GoldenSwing conforms;
    # Devon present-but-drifted is not.
    if not lib.is_windows_platform():
        print("Not Windows — autostart state unverified",
              file=sys.stderr)
        return 1
    bad = False
    # One devon_dir read (config7b): env flipping between the
    # exists/is_symlink checks judged two different dirs.
    _devon_dir = lib.devon_dir()
    for spec in _specs(devon_path=_devon_dir):
        res = lib.run_ps(lib.query_ps(spec))
        rc = lib._result_rc(res)
        if rc != 0 or lib._result_text(res, "stderr").strip():
            # rc0 + conforming + stderr is partial evidence,
            # never healthy (scripts10c).
            print(f"{spec.name}: query FAILED (exit {rc})")
            bad = True
            continue
        current = lib._clean_line(lib._result_text(res, "stdout"))
        ghost = lib._ghost_reason(spec)
        if ghost is not None and not (
                spec.name == "Devon" and current == "MISSING"
                and not _devon_dir.exists()
                and not _devon_dir.is_symlink()):
            # A conforming string whose python/script/wd is
            # gone is a ghost task that can never run; status
            # blessing it hid a dead autostart.  Devon absent
            # + missing stays healthy (handled below).
            print(f"{spec.name}: ghost spec ({ghost})")
            bad = True
        elif len(current) > 8192:
            print(f"{spec.name}: drifted/missing")
            bad = True
        elif lib._normalize_action_line(current, spec) == \
                lib._normalize_action_line(
                    lib.expected_action_line(spec), spec):
            print(f"{spec.name}: present, conforming")
        elif spec.name == "Devon" and current == "MISSING" \
                and not _devon_dir.exists() \
                and not _devon_dir.is_symlink():
            # Absent is healthy; a FILE (or dangling link) at
            # the Devon path is a misconfiguration that
            # self_install refuses — never "ok".
            print("Devon: absent (not on this box) — ok")
        else:
            print(f"{spec.name}: drifted/missing")
            bad = True
    return 1 if bad else 0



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
    # allow_abbrev off: --un silently UNINSTALLED autostart.
    ap = argparse.ArgumentParser(description=__doc__,
                                 allow_abbrev=False)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--uninstall", action="store_true")
    group.add_argument("--status", action="store_true")
    _tokens = _argv_guard(ap, argv)
    if _tokens and _tokens[-1] == "--":
        _tokens = _tokens[:-1]
    args, _code = _hostile_parse(ap, _tokens)
    if args is None:
        return _code
    if args.uninstall:
        return uninstall()
    if args.status:
        return status()
    return install()


if __name__ == "__main__":
    raise SystemExit(main())
