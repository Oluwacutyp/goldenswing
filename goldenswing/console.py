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
from collections.abc import Mapping


def force_utf8_console(streams=None) -> None:
    """Reconfigure stdout/stderr (or given streams) to UTF-8/replace.

    Never raises: a stream that cannot reconfigure (redirected,
    replaced, exotic) is left as-is rather than crashing startup.
    Junk shapes are no-ops: a bare stream (not a list — iterating
    a TextIOWrapper would consume its lines), a string, a
    non-iterable, or a stream whose ``encoding``/``reconfigure``
    attribute access itself raises.
    """
    if streams is None:
        streams = [sys.stdout, sys.stderr]
    elif isinstance(streams, (str, bytes)):
        return
    else:
        with contextlib.suppress(Exception):
            if hasattr(streams, "reconfigure"):
                streams = [streams]
    try:
        iterator = iter(streams)
    except TypeError:
        return
    while True:
        try:
            stream = next(iterator)
        except StopIteration:
            return
        except Exception:  # noqa: BLE001 - exotic iterator:
            return  # a raising stream list never kills startup
        try:
            reconfigure = getattr(stream, "reconfigure", None)
        except Exception:  # noqa: BLE001,S112 - exotic stream
            continue
        if not callable(reconfigure):
            continue
        with contextlib.suppress(Exception):
            reconfigure(encoding="utf-8", errors="replace")
        # Always re-assert errors="replace": an already-utf-8
        # STRICT stream whose encoding change was refused
        # (flushed) kept strict errors, and a lone surrogate
        # in a print still crashed it (win9c).
        with contextlib.suppress(Exception):
            reconfigure(errors="replace")


def child_env(base=None) -> dict:
    """Environment for spawned Python children: UTF-8 forced.

    Junk base shapes never reach Popen (which raises ValueError
    on a non-string key/value, an empty or ``=``-carrying key,
    or a NUL anywhere): a non-mapping base is ignored and
    unusable entries are dropped, the usable ones kept.
    """
    env: dict = {}
    source = os.environ if base is None else base
    if isinstance(source, Mapping):
        try:
            items = list(source.items())
        except Exception:  # noqa: BLE001 - lying mapping:
            items = []  # degrade to the pins, never crash spawn
        # Windows env names are case-insensitive (win9c): a
        # base carrying pythonutf8=0 beside the pin, or Path
        # beside PATH, handed Popen both spellings and the
        # child saw whichever the OS picked.  First spelling
        # wins there; POSIX names stay case-distinct.
        seen_folded: set = set()
        for key, value in items:
            if not isinstance(key, str) or not key \
                    or "=" in key or "\x00" in key:
                continue
            if not isinstance(value, str) or "\x00" in value:
                continue
            if os.name == "nt":
                folded = key.casefold()
                if folded in seen_folded:
                    continue
                seen_folded.add(folded)
            env[key] = value
        if os.name == "nt":
            for key in list(env):
                if key.casefold() in ("pythonutf8",
                                      "pythonioencoding"):
                    del env[key]
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    return env
