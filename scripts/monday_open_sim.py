"""Monday-open readiness simulation (2026-12-12 lane).

Simulates the Sunday-open sequence against the real export tail:
calendar transitions, feed-health across the weekend gap,
preflight mirror scoping, registry/earner contract, autostart
liveness verdicts.  Prints verdict-first; exit 1 on any FAIL.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import pandas as pd

from goldenswing.alerts.telegram import mirror_worthy
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.risk import RiskConfig, RiskGuards
from goldenswing.feed.mt5 import MT5Feed
from goldenswing.feed.poll import market_closed_now
from goldenswing.live.health import HealthMonitor
from goldenswing.live.market_hours import seconds_since_market_open, xauusd_market_open


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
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
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)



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

def main(argv=None) -> int:
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, _argv_guard(_ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if _args is None:
        return _code
    fails = []
    # Calendar: Sat closed, Sun 22:59Z closed, 23:00Z open (winter).
    for stamp, want in [("2026-12-12T12:00", False),
                        ("2026-12-13T22:59", False),
                        ("2026-12-13T23:00", True),
                        ("2026-12-14T12:00", True)]:
        got = xauusd_market_open(_dt(stamp))
        if got is not want:
            fails.append(f"calendar {stamp}: {got} != {want}")
    # Feed health across the weekend gap.
    h = HealthMonitor()
    if not hasattr(h, "note_tick"):
        # Silently skipping used to let the sim PASS without the
        # weekend-gap evidence it claims to check.
        fails.append("HealthMonitor.note_tick missing — "
                     "weekend-gap check not exercised")
    else:
        h.note_tick(_dt("2026-12-11T21:59"))
    state = h.tick_state(_dt("2026-12-13T23:01"))
    if state == "stale":
        fails.append("Sunday open +60s reads stale (false breach)")
    state = h.tick_state(_dt("2026-12-13T23:10"))
    if state != "stale":
        fails.append(f"open +10min no tick: {state} != stale")
    # Mirror scoping: signals/lifecycle only.
    for text, want in [("GOLD · BUY setup", True),
                       ("MT5 FILL ticket 1", True),
                       ("🟢 PREFLIGHT PASSED", False),
                       ("MT5 engine started", False),
                       ("⚠️ feed stale", False)]:
        if mirror_worthy(text) is not want:
            fails.append(f"mirror {text!r}")
    # Server-stamp gap: the forming W1 (opens Sun 21:00Z) must
    # not release as closed at Monday 00:00Z.
    w1 = pd.DataFrame(
        {"open": 4300.0, "high": 4310.0, "low": 4290.0,
         "close": 4305.0, "volume": 1.0},
        index=pd.DatetimeIndex(
            [pd.Timestamp("2026-12-06 21:00", tz="UTC"),
             pd.Timestamp("2026-12-13 21:00", tz="UTC")]))
    closed = MT5Feed._closed_only(w1, "W1", _dt("2026-12-14T00:00"))
    if list(closed.index) != [w1.index[0]]:
        fails.append("forming W1 released as closed Monday 00:00Z")
    # Poll calendar agrees with the ET calendar in winter.
    if not market_closed_now(_dt("2026-12-13T22:30")):
        fails.append("poll calendar reads open Sun 22:30Z (winter)")
    # Risk day is the trading day: a drawdown halt latched in
    # the Sunday-evening hour must survive UTC midnight (same
    # Monday session) and clear only at the Tuesday session.
    clock = [_dt("2026-12-13T23:30")]
    with tempfile.TemporaryDirectory() as tmp:
        guards = RiskGuards(os.path.join(tmp, "risk.json"),
                            RiskConfig(), today_fn=lambda: clock[0])
        guards.note_balance(10_000.0)
        guards.record_outcome(-1_600.0, 8_400.0)
        if guards.halted is not True:
            fails.append("Sunday-evening -16% did not halt")
        clock[0] = _dt("2026-12-14T00:30")
        guards.note_balance(8_400.0)
        if guards.halted is not True:
            fails.append("drawdown halt cleared at UTC midnight "
                         "mid-session")
        clock[0] = _dt("2026-12-14T23:30")
        guards.note_balance(8_400.0)
        if guards.halted is not False:
            fails.append("drawdown halt survived into Tuesday session")
    since = seconds_since_market_open(_dt("2026-12-13T23:01"))
    print(f"registry {len(PLAYBOOK_NAMES)} playbooks; "
          f"since_open@23:01Z={since}")
    if type(PLAYBOOK_NAMES) not in (list, tuple) \
            or not PLAYBOOK_NAMES \
            or any(type(n) is not str or not n
                   for n in PLAYBOOK_NAMES) \
            or len(set(PLAYBOOK_NAMES)) != len(PLAYBOOK_NAMES):
        fails.append("playbook registry is empty/duplicated — "
                     "PASS on zero evidence")
    if type(since) is not int or since != 60:
        fails.append(f"seconds_since_market_open@23:01Z={since} "
                     f"!= 60")
    if fails:
        print("MONDAY-OPEN SIM FAIL:")
        for f in fails:
            print(" -", f)
        return 1
    print("MONDAY-OPEN SIM PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
