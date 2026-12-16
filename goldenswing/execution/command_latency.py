"""GoldenSwing audit P6 — Telegram command latency + ack-then-result.

The command path was unmeasured: nothing timed receive → reply,
and no slow command ever acknowledged the operator — a slow job
kept the owner waiting in silence until the whole thing finished
(`/backtest` was the one exception, with its own hand-rolled
async ack). This module is the general mechanism:

- :func:`record_latency` — one structured journal record per
  command (``{"type": "command_latency", "command", "latency_s",
  "outcome"}``) through the journal's single write choke point
  (audit P0 provenance is auto-stamped there), plus the
  in-memory :class:`CommandLatency` ring the runner keeps.
- :func:`ack_text` — the fixed-form acknowledgement for a slow
  job. The handler never writes ack text, so an ack can never
  claim completion by construction; :func:`completion_claimed`
  is the pure detector that pins that, and the builder raises
  if the built text ever claims completion.
- :class:`CommandLatency` — per-command latency stats plus
  :meth:`unmeasured`, the commands with no measurement at all
  (the gap, named — never hidden).

Outcomes recorded: ``answered`` (fast, no ack),
``acked_then_answered`` (slow, ack then result), ``denied``
(gated out), ``unknown`` (not a command), ``error`` (dispatch
raised). A result is only ever sent after the handler returns.
"""
from __future__ import annotations

import logging
import math
import re
import threading
from collections import deque

_log = logging.getLogger(__name__)

#: A command unanswered after this long gets an acknowledgement.
#: Commands should answer in milliseconds; 0.25s is the line
#: between "fast" and "slow enough to ack" (command-latency
#: lane: the old 2.0s made every 2–30s journal-bound command
#: sit silent for two seconds before even the ack). This is the
#: ONE timer this lane adds — it IS the ack pattern, not a guard.
ACK_AFTER_S = 0.25

#: Max latency records kept in memory on the runner.
MAX_RECORDS = 500

#: Completion language, matched as whole words, case-insensitive.
#: "finishes" is deliberately NOT here — "I'll send the result
#: when it finishes" is a future-tense promise, not a claim that
#: the work is done. Past-tense / done-words are claims.
_COMPLETION_WORDS = frozenset({
    "done", "complete", "completed", "completes", "finished",
    "ready", "success", "succeeded", "successful",
})
_COMPLETION_RE = re.compile(r"[a-z]+")


def completion_claimed(text: str) -> bool:
    """True when ``text`` claims the work is complete.

    Whole-word match only: "already" does not trip on "ready",
    "incomplete" does not trip on "complete".
    """
    if not text:
        return False
    words = _COMPLETION_RE.findall(text.lower())
    return any(w in _COMPLETION_WORDS for w in words)


def state_line(feed_status=None, last_price=None,
               last_bar_time=None, n_positions=0, n_pending=0) -> str:
    """One honest line of current state, from already-known data.

    Unknowns render as "unknown", never invented. Built from the
    ``CommandContext`` the poll loop already built for dispatch —
    no extra journal read, no extra feed call.
    """
    if feed_status is None:
        feed = "feed: unknown"
    elif feed_status.get("ok"):
        feed = "feed: connected"
    else:
        reason = feed_status.get("reason") or "stale"
        feed = f"feed: stale ({reason})"
    parts = [feed]
    if last_price is not None:
        parts.append(f"last {last_price}")
    if last_bar_time:
        parts.append(f"bar {last_bar_time}")
    parts.append(
        f"{n_positions} open position"
        f"{'' if n_positions == 1 else 's'}")
    parts.append(f"{n_pending} pending")
    return " · ".join(parts)


def ack_text(command: str, state: str) -> str:
    """Fixed-form acknowledgement for a slow job.

    Names the command and the current state, and says plainly the
    result comes when the work finishes. Never claims completion —
    raises ValueError if the built text ever does (defensive:
    the caller treats it like any ack-send failure and keeps
    waiting for the real result).
    """
    text = (
        f"⏳ Working on {command} — {state}\n"
        "I'll send the result when it finishes.")
    if completion_claimed(text):
        raise ValueError(
            f"ack text claims completion: {text!r}")
    return text


class CommandLatency:
    """Bounded in-memory record of command latencies, this run."""

    def __init__(self, max_records: int = MAX_RECORDS):
        # win5b: junk bound — None was an UNBOUNDED ring,
        # negative/float crashed, huge pinned memory.
        if isinstance(max_records, bool) or not isinstance(
                max_records, int) or not 1 <= max_records <= 100_000:
            max_records = MAX_RECORDS
        self._records: deque = deque(maxlen=max_records)
        self._lock = threading.Lock()

    def record(self, command: str, latency_s: float,
               outcome: str) -> None:
        # win5b: NaN/inf latency poisoned every summary stat;
        # a junk command name crashed summary's sort.
        if not isinstance(command, str) or not command:
            command = "unknown"
        if isinstance(latency_s, bool) or not isinstance(
                latency_s, (int, float)) \
                or not math.isfinite(latency_s) or latency_s < 0:
            latency_s = 0.0
        with self._lock:
            self._records.append({
                "command": command[:128],
                "latency_s": min(float(latency_s), 86_400.0),
                "outcome": outcome if isinstance(outcome, str)
                else "unknown",
            })

    def summary(self) -> dict:
        """Per-command {n, mean_s, p95_s, max_s, last_s}."""
        by_command: dict[str, list[float]] = {}
        last: dict[str, float] = {}
        with self._lock:
            records = list(self._records)
        for rec in records:
            by_command.setdefault(rec["command"], []).append(
                rec["latency_s"])
            last[rec["command"]] = rec["latency_s"]
        out = {}
        for command, latencies in sorted(by_command.items()):
            ordered = sorted(latencies)
            n = len(ordered)
            p95 = ordered[min(n - 1, int(0.95 * (n - 1)))]
            out[command] = {
                "n": n,
                "mean_s": round(sum(ordered) / n, 3),
                "p95_s": round(p95, 3),
                "max_s": round(ordered[-1], 3),
                "last_s": round(last[command], 3),
            }
        return out

    def unmeasured(self, registry_names) -> list[str]:
        """Registry commands with no latency record at all."""
        with self._lock:
            seen = {rec["command"] for rec in self._records}
        return sorted(n for n in registry_names if n not in seen)


def record_latency(journal, recorder, command: str,
                   latency_s: float, outcome: str) -> None:
    """Write one latency record: journal + in-memory ring.

    Never raises — a journal failure must not break the command
    path (the poller never raises). The journal record rides
    the single write choke point, so audit P0 provenance is
    stamped on it like every other record.
    """
    try:
        if recorder is not None:
            recorder.record(command, latency_s, outcome)
    except Exception:  # noqa: BLE001 - measurement never breaks
        _log.debug("command latency memory record failed",
                   exc_info=True)
    try:
        if journal is not None:
            journal.append({
                "type": "command_latency",
                "command": command,
                "latency_s": round(float(latency_s), 3),
                "outcome": outcome,
            })
    except Exception:  # noqa: BLE001 - measurement never breaks
        _log.debug("command latency journal record failed",
                   exc_info=True)


def render_latency_lines(summary: dict,
                         unmeasured: list[str]) -> list[str]:
    """The /status Command latency section, from live numbers."""
    lines = []
    if not summary:
        lines.append("  no commands measured yet this run")
    for command, stats in sorted(summary.items()):
        lines.append(
            f"  `{command}`: n={stats['n']} "
            f"mean={stats['mean_s']}s p95={stats['p95_s']}s "
            f"max={stats['max_s']}s last={stats['last_s']}s")
    if unmeasured:
        lines.append(
            "  unmeasured (no latency record yet): "
            + ", ".join(f"`{name}`" for name in unmeasured))
    return lines


def render_latency_oneliner(summary: dict,
                            unmeasured: list[str]) -> str:
    """One compact latency line for the /status hub Engine
    section: last latency per measured command + how many
    registered commands have no measurement yet."""
    if not summary:
        return "commands: none measured yet this run"
    parts = [f"`{cmd}` {stats['last_s']}s"
             for cmd, stats in sorted(summary.items())]
    line = "commands: " + ", ".join(parts)
    if unmeasured:
        line += f" · {len(unmeasured)} unmeasured"
    return line
