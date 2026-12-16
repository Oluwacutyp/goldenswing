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

_os.environ.setdefault("PYTHONUTF8", "1")
_os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autostart_lib as lib


def _specs() -> list[lib.TaskSpec]:
    return [lib.gs_spec(), lib.devon_spec()]


def install() -> int:
    journal_dir = lib.repo_root() / "data"
    if sys.platform != "win32":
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
    for name, state in results.items():
        print(f"{name}: {state}")
    return 1 if "failed" in results.values() else 0


def uninstall() -> int:
    if sys.platform != "win32":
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
        if type(getattr(verify, "returncode", 1)) is not int \
                or getattr(verify, "returncode", 1) != 0:
            print(f"{spec.name}: verify FAILED "
                  f"(exit {getattr(verify, 'returncode', '?')}): "
                  f"{lib._result_text(verify, 'stderr').strip()[:200]}")
            failed = True
        elif current == "MISSING":
            state = ("already absent"
                     if type(getattr(res, "returncode", 1))
                     is not int
                     or getattr(res, "returncode", 1) != 0
                     else "uninstalled")
            print(f"{spec.name}: {state} (verified missing)")
        else:
            print(f"{spec.name}: still present after "
                  f"uninstall: {current[:160]}")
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
    if sys.platform != "win32":
        print("Not Windows — autostart state unverified",
              file=sys.stderr)
        return 1
    bad = False
    for spec in _specs():
        res = lib.run_ps(lib.query_ps(spec))
        if type(getattr(res, "returncode", 1)) is not int \
                or getattr(res, "returncode", 1) != 0:
            print(f"{spec.name}: query FAILED "
                  f"(exit {getattr(res, 'returncode', '?')}): "
                  f"{lib._result_text(res, 'stderr').strip()[:200]}")
            bad = True
            continue
        current = lib._clean_line(lib._result_text(res, "stdout"))
        if lib._normalize_action_line(current, spec) == \
                lib._normalize_action_line(
                    lib.expected_action_line(spec), spec):
            print(f"{spec.name}: present, conforming")
        elif spec.name == "Devon" and current == "MISSING" \
                and not lib.devon_dir().exists() \
                and not lib.devon_dir().is_symlink():
            # Absent is healthy; a FILE (or dangling link) at
            # the Devon path is a misconfiguration that
            # self_install refuses — never "ok".
            print("Devon: absent (not on this box) — ok")
        else:
            print(f"{spec.name}: drifted/missing: "
                  f"{current[:160]}")
            bad = True
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--uninstall", action="store_true")
    group.add_argument("--status", action="store_true")
    args = ap.parse_args(argv)
    if args.uninstall:
        return uninstall()
    if args.status:
        return status()
    return install()


if __name__ == "__main__":
    raise SystemExit(main())
