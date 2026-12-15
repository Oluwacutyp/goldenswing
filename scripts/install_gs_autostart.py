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

On non-Windows, prints the PowerShell it would run, exits 0.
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
    results = lib.self_install(journal_dir)
    for name, state in results.items():
        print(f"{name}: {state}")
    return 1 if "failed" in results.values() else 0


def uninstall() -> int:
    failed = False
    for spec in _specs():
        script = ("Unregister-ScheduledTask -TaskName "
                  f"{lib._ps_quote(spec.name)} -Confirm:$false")
        if sys.platform != "win32":
            print(f"Not Windows — would run: {script}")
            continue
        res = lib.run_ps(script)
        print(f"{spec.name}: exit {res.returncode}")
        if res.returncode != 0:
            failed = True
        if res.stderr:
            print(res.stderr, end="", file=sys.stderr)
    # A failed unregister is a failed uninstall: exit 0 there
    # told the owner the tasks were gone while the watchdog
    # kept resurrecting the engine.
    return 1 if failed else 0


def status() -> int:
    # Nonzero when any task is missing, drifted, or its query
    # failed: exit 0 there told scripts/owner autostart was
    # healthy while no task existed.
    bad = False
    for spec in _specs():
        if sys.platform != "win32":
            print(f"{spec.name}: not Windows — would query "
                  f"Get-ScheduledTask -TaskName '{spec.name}'")
            continue
        res = lib.run_ps(lib.query_ps(spec))
        if res.returncode != 0:
            print(f"{spec.name}: query FAILED "
                  f"(exit {res.returncode}): "
                  f"{(res.stderr or '').strip()[:200]}")
            bad = True
            continue
        current = (res.stdout or "").strip()
        conforming = current == lib.expected_action_line(spec)
        state = ("present, conforming" if conforming
                 else f"drifted/missing: {current[:160]}")
        print(f"{spec.name}: {state}")
        bad = bad or not conforming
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
