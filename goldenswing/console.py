"""Console encoding guard — emoji must never kill the engine.

Owner live report 2026-12-12: MT5 engine restarted after
UnicodeEncodeError 'charmap' codec can't encode '\\U0001f7e2'.
Windows consoles default to cp1252; status/preflight lines carry
🟢/🔴 and a strict cp1252 stdout raises on print. Every entrypoint
gets UTF-8 with errors='replace' — a mangled glyph is cosmetic, a
dead engine is not. Called from goldenswing/__init__ so any script
importing the package is covered; scripts that don't import it call
force_utf8_console() themselves. Children get PYTHONUTF8=1.
"""
from __future__ import annotations

import contextlib
import os
import sys


def force_utf8_console(streams=None) -> None:
    """Reconfigure stdout/stderr (or given streams) to UTF-8/replace.

    Never raises: a stream that cannot reconfigure (redirected,
    replaced, exotic) is left as-is rather than crashing startup.
    """
    if streams is None:
        streams = [sys.stdout, sys.stderr]
    for stream in streams:
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(Exception):
            reconfigure(encoding="utf-8", errors="replace")
        if (getattr(stream, "encoding", "") or "").lower() not in (
                "utf-8", "utf8"):
            with contextlib.suppress(Exception):
                reconfigure(errors="replace")


def child_env(base=None) -> dict:
    """Environment for spawned Python children: UTF-8 forced."""
    env = dict(os.environ if base is None else base)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    return env
