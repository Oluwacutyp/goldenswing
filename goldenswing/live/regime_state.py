"""Persisted regime / boundary state — the hysteresis clock survives restarts.

The anti-whipsaw machine (``live/range.py`` :class:`BoundaryTracker`)
counts H1 bars: breakout confirmation closes (0/1/2), regime-lock
bars remaining, per-edge cooldown bars, sweep wick / reclaim progress.
If those counters lived only in memory, a restart or failover would
reset the hysteresis clock — a half-confirmed breakout would get a
fresh 2-close allowance, a lock would evaporate, a cooldown would
vanish.  The anti-whipsaw would be useless exactly when the engine
is most fragile (restart after a crash / terminal restart).

So the counters persist to disk, journal-adjacent
(``<journal dir>/regime_state.json`` — same directory as the journal,
never ``/tmp``), on every H1 close, BEFORE any order decision that
uses the new counts (the persist happens in the TF-close refresh,
which runs before the confirm / order phases of that close).

Atomicity: write to ``regime_state.json.tmp`` in the SAME directory,
flush + ``fsync`` the file, ``os.replace`` over the live file, then
``fsync`` the directory.  A kill mid-write leaves either the old
file or the new file intact — never a torn file.  Integrity: the
payload carries a SHA-256 checksum over the canonical JSON plus a
``version``.  A load that fails checksum / version / parse is
CORRUPT: the caller rebuilds conservatively (regime re-derived from
bars, lock = 0, confirm count = 0) and logs a WARNING — counts are
never fabricated from a torn file.

``RegimeState`` is the persisted shape.  The tracker converts to /
from it (``BoundaryTracker.to_regime_state`` /
``apply_regime_state``); the runner owns the file (load once at warm
start, save on every TF-close refresh).
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..state_io import atomic_write_text, loads_state_json, read_state_text

STATE_VERSION = 1


@dataclass
class RegimeState:
    """One persisted snapshot of the regime / boundary machine."""

    # Regime as the runner reports it: TREND / RANGE /
    # BREAKOUT_TREND / HOLD.  Stored lower-case in code
    # ("trend" / "range" / "breakout_trend" / "hold").
    regime: str = "hold"
    # When the current regime started: wall timestamp + the H1 bar
    # close timestamp that switched it.
    regime_since_ts: str | None = None
    regime_since_bar: str | None = None
    # Hysteresis counters (the whole point of this file).
    lock_remaining_h1: int = 0
    breakout_confirm_count: int = 0  # 0/1/2 closes beyond the edge
    breakout_direction: int = 0
    breakout_edge: str | None = None  # "high" / "low"
    breakout_first_close_time: str | None = None
    # Pending sweep wicks: one entry per edge with a live wick:
    # {edge, wick_price, wick_ts, wick_age_m15, reclaim_bars_confirmed}.
    # "reclaim bars confirmed" = M5/M15 bars since the wick that
    # closed back inside the range.
    sweep_pending: list = field(default_factory=list)
    # Cooldown remaining per edge (H1 bars): {"high": n, "low": n}.
    cooldown_remaining_h1: dict = field(default_factory=dict)
    # Last known range (so a restart can rebuild the tracker before
    # the next live_setup refresh recomputes the range from bars).
    last_range_high: float | None = None
    last_range_low: float | None = None
    last_range_mid: float | None = None
    last_range_atr: float | None = None
    # Idempotency: last H1 / M15 bar close processed into the counts
    # above.  On restart, bars at or before these timestamps are
    # skipped — the same bar is never counted twice.
    last_processed_bar_close: str | None = None
    last_processed_m15_close: str | None = None
    # Bookkeeping (not checksummed inputs — saved_at is set at save).
    saved_at: str | None = None
    checksum: str = ""

    def payload(self) -> dict:
        """Checksum input: every field except ``checksum`` itself."""
        return {
            "version": STATE_VERSION,
            "regime": self.regime,
            "regime_since_ts": self.regime_since_ts,
            "regime_since_bar": self.regime_since_bar,
            "lock_remaining_h1": self.lock_remaining_h1,
            "breakout_confirm_count": self.breakout_confirm_count,
            "breakout_direction": self.breakout_direction,
            "breakout_edge": self.breakout_edge,
            "breakout_first_close_time":
                self.breakout_first_close_time,
            # Deep copies: payload() aliased the live lists, so
            # mutating a payload rewrote the state (and the
            # checksum input) behind the producer's back.
            "sweep_pending": copy.deepcopy(self.sweep_pending),
            "cooldown_remaining_h1": copy.deepcopy(
                self.cooldown_remaining_h1),
            "last_range_high": self.last_range_high,
            "last_range_low": self.last_range_low,
            "last_range_mid": self.last_range_mid,
            "last_range_atr": self.last_range_atr,
            "last_processed_bar_close": self.last_processed_bar_close,
            "last_processed_m15_close":
                self.last_processed_m15_close,
            "saved_at": self.saved_at,
        }

    @classmethod
    def from_payload(cls, d: dict) -> "RegimeState":
        reason = validate_payload(d)
        if reason:
            raise ValueError(reason)
        return cls(
            regime=d["regime"],
            regime_since_ts=d["regime_since_ts"],
            regime_since_bar=d["regime_since_bar"],
            lock_remaining_h1=d["lock_remaining_h1"],
            breakout_confirm_count=d["breakout_confirm_count"],
            breakout_direction=d["breakout_direction"],
            breakout_edge=d["breakout_edge"],
            breakout_first_close_time=d[
                "breakout_first_close_time"],
            sweep_pending=copy.deepcopy(d["sweep_pending"]),
            cooldown_remaining_h1=copy.deepcopy(
                d["cooldown_remaining_h1"]),
            last_range_high=d["last_range_high"],
            last_range_low=d["last_range_low"],
            last_range_mid=d["last_range_mid"],
            last_range_atr=d["last_range_atr"],
            last_processed_bar_close=d["last_processed_bar_close"],
            last_processed_m15_close=d["last_processed_m15_close"],
            saved_at=d["saved_at"],
            checksum=str(d.get("checksum", "")),
        )


# ------------------------------------------------------------ validation
# A checksum proves the file was written by *something* that knew
# the format — it does not prove the counters are possible. A
# forged/torn payload with a recomputed checksum restored
# lock=10**18, confirm=10**18, a year-2999 bar cursor (every real
# bar then skipped as already-counted) and direction=True. The
# payload is therefore validated against what the producer
# (BoundaryTracker / runner) can actually emit: vocab, exact
# types, counter bounds, range geometry, sane timestamps.
# Anything else is corrupt -> conservative rebuild, never counts
# fabricated from an impossible file.
_REGIMES = ("trend", "range", "breakout_trend", "hold")
_EDGES = ("high", "low")
# Producer bounds (live/range.py): lock REGIME_LOCK_H1=4,
# cooldown COOLDOWN_H1=2, confirm 0/1/2 closes, sweep wick
# expiry SWEEP_WICK_EXPIRY_M15=12. Caps carry headroom for
# tuning, not orders of magnitude.
_MAX_LOCK_H1 = 24
_MAX_COOLDOWN_H1 = 24
_MAX_CONFIRM = 2
_MAX_SWEEP_BARS_M15 = 96
_PAYLOAD_KEYS = {
    "version", "regime", "regime_since_ts", "regime_since_bar",
    "lock_remaining_h1", "breakout_confirm_count",
    "breakout_direction", "breakout_edge",
    "breakout_first_close_time", "sweep_pending",
    "cooldown_remaining_h1", "last_range_high", "last_range_low",
    "last_range_mid", "last_range_atr",
    "last_processed_bar_close", "last_processed_m15_close",
    "saved_at",
}
_SWEEP_KEYS = {"edge", "wick_price", "wick_ts", "wick_age_m15",
               "reclaim_bars_confirmed", "confirmed"}


def _exact_int(value, lo: int, hi: int) -> bool:
    return type(value) is int and lo <= value <= hi


def _pos_num(value) -> bool:
    # Exact plain numbers: a lying float subclass / selective
    # str vocabulary is not a producer value (intel6b).
    if type(value) not in (int, float):
        return False
    try:
        v = float(value)
    except OverflowError:
        return False  # 10**400 is not a price, not a crash
    return math.isfinite(v) and 0 < v <= 1e12


def _stamp(value):
    """Parsed aware datetime in [2000, now + 1d], else None.
    None input also returns None — callers distinguish."""
    if type(value) is not str or not value:
        return None
    try:
        stamp = _dt.datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=_dt.timezone.utc)
    floor = _dt.datetime(2000, 1, 1, tzinfo=_dt.timezone.utc)
    ceil = _dt.datetime.now(_dt.timezone.utc) \
        + _dt.timedelta(days=1)
    return stamp if floor <= stamp <= ceil else None


def _stamp_ok(value) -> bool:
    """None, or a parseable timestamp in [2000, now + 1d]."""
    return value is None or _stamp(value) is not None


def _saved_at_ok(value: str) -> bool:
    """Runner writes HH:MM:SS; older payloads an ISO stamp.
    Anything else is bookkeeping nobody wrote."""
    try:
        _dt.datetime.strptime(value, "%H:%M:%S")
        return True
    except ValueError:
        return _stamp(value) is not None


def validate_payload(d) -> str | None:
    """Reason string when a payload is impossible, else None."""
    if type(d) is not dict:
        return "regime state is not a JSON object"
    if any(type(k) is not str for k in d):
        return "regime state keys are not strings"
    keys = set(d) - {"checksum"}
    if keys != _PAYLOAD_KEYS:
        return (f"regime state keys {sorted(keys)} != "
                f"expected payload keys")
    if not _exact_int(d["version"], STATE_VERSION, STATE_VERSION):
        return f"regime state version {d['version']!r} invalid"
    if type(d["regime"]) is not str or d["regime"] not in _REGIMES:
        return f"regime state regime {d['regime']!r} unknown"
    if not _exact_int(d["lock_remaining_h1"], 0, _MAX_LOCK_H1):
        return "regime state lock_remaining_h1 out of bounds"
    if not _exact_int(d["breakout_confirm_count"], 0, _MAX_CONFIRM):
        return "regime state breakout_confirm_count out of bounds"
    if not _exact_int(d["breakout_direction"], -1, 1):
        return "regime state breakout_direction invalid"
    if d["breakout_edge"] is not None and (
            type(d["breakout_edge"]) is not str
            or d["breakout_edge"] not in _EDGES):
        return "regime state breakout_edge unknown"
    if d["breakout_confirm_count"] > 0 \
            and d["breakout_edge"] is None:
        return "regime state confirm count without an edge"
    # Producer coherence (live/range.py): direction and edge
    # are set/reset together, high <=> +1 and low <=> -1, and
    # a confirm count stands on a first close. A payload with
    # direction -1 on the high edge, or confirms with no first
    # close, is not a state the tracker can emit.
    edge_dir = {"high": 1, "low": -1}.get(d["breakout_edge"], 0)
    if d["breakout_direction"] != edge_dir:
        return "regime state breakout direction/edge mismatch"
    if d["breakout_confirm_count"] > 0 and \
            d["breakout_first_close_time"] is None:
        return "regime state confirm count without first close"
    # breakout_trend with direction 0 / no edge is a real
    # producer shape: the runner persists the setup regime
    # with a default state when no tracker exists.
    cooldowns = d["cooldown_remaining_h1"]
    if type(cooldowns) is not dict or any(
            type(k) is not str or k not in _EDGES
            or not _exact_int(v, 0, _MAX_COOLDOWN_H1)
            for k, v in cooldowns.items()):
        return "regime state cooldown_remaining_h1 invalid"
    pending = d["sweep_pending"]
    if type(pending) is not list or len(pending) > len(_EDGES):
        return "regime state sweep_pending invalid"
    seen_edges = set()
    for entry in pending:
        if type(entry) is not dict \
                or any(type(k) is not str for k in entry) \
                or set(entry) != _SWEEP_KEYS \
                or type(entry.get("edge")) is not str \
                or entry.get("edge") not in _EDGES \
                or (entry.get("confirmed") is True
                    and entry.get("reclaim_bars_confirmed") == 0) \
                or entry["edge"] in seen_edges \
                or not _pos_num(entry.get("wick_price")) \
                or not isinstance(entry.get("confirmed"), bool) \
                or not _exact_int(
                    entry.get("wick_age_m15"), 0,
                    _MAX_SWEEP_BARS_M15) \
                or not _exact_int(
                    entry.get("reclaim_bars_confirmed"), 0,
                    _MAX_SWEEP_BARS_M15) \
                or not _stamp_ok(entry.get("wick_ts")):
            return "regime state sweep_pending entry invalid"
        seen_edges.add(entry["edge"])
    range_vals = [d[k] for k in ("last_range_high", "last_range_low",
                                 "last_range_mid", "last_range_atr")]
    if any(v is not None for v in range_vals):
        if not all(_pos_num(v) for v in range_vals):
            return "regime state last range invalid"
        high, low, mid, _atr = (float(v) for v in range_vals)
        if not high > low or not low <= mid <= high:
            return "regime state last range geometry impossible"
        # Producer mid is (high + low) / 2 exactly.
        if abs(mid - (high + low) / 2.0) > 1e-6 * max(high, 1.0):
            return "regime state last range mid incoherent"
        # ATR larger than the price, or a sweep wick orders of
        # magnitude from the range it swept, is not a state the
        # tracker can emit (intel6b).
        if _atr > high:
            return "regime state last range atr incoherent"
        for entry in pending:
            wick = float(entry["wick_price"])
            if not low / 10.0 <= wick <= high * 10.0:
                return "regime state sweep wick incoherent"
    for key in ("regime_since_ts", "regime_since_bar",
                "breakout_first_close_time",
                "last_processed_bar_close",
                "last_processed_m15_close"):
        if not _stamp_ok(d[key]):
            return f"regime state {key} timestamp insane"
    # Cursor coherence: M15 closes processed cannot run days
    # ahead of the H1 cursor — both advance on the same feed.
    h1_cur = _stamp(d["last_processed_bar_close"])
    m15_cur = _stamp(d["last_processed_m15_close"])
    if h1_cur is not None and m15_cur is not None and \
            m15_cur > h1_cur + _dt.timedelta(hours=2):
        return "regime state M15 cursor ahead of H1 cursor"
    # saved_at is bookkeeping (the runner writes a time-of-day);
    # type-check only, never a clock the counts depend on.
    if d["saved_at"] is not None and (
            type(d["saved_at"]) is not str
            or not _saved_at_ok(d["saved_at"])):
        return "regime state saved_at invalid"
    return None


def checksum_of(payload: dict) -> str:
    """SHA-256 over canonical JSON (sorted keys, compact separators)."""
    canonical = json.dumps(payload, sort_keys=True,
                           separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_regime_state(path: str | Path, state: RegimeState,
                      *, saved_at: str | None = None) -> Path:
    """Atomically persist ``state`` to ``path``.

    Write temp file in the SAME directory -> flush -> fsync file ->
    ``os.replace`` -> fsync directory.  A kill at any point leaves
    either the old file or the new file intact, never a torn file.
    Returns the final path.  Raises on I/O failure — the caller
    logs a WARNING and keeps running (a persist failure must never
    crash the engine), but the failure is never silent.
    """
    path = Path(path)
    os.makedirs(path.parent, exist_ok=True)
    if saved_at is not None:
        state.saved_at = saved_at
    payload = state.payload()
    reason = validate_payload(payload)
    if reason:
        raise ValueError(f"refusing to persist: {reason}")
    payload["checksum"] = checksum_of(payload)
    # Unique mkstemp tmp via the seam (win5c): the fixed
    # "<name>.tmp" was a symlink write-through / collision.
    atomic_write_text(path, json.dumps(payload, sort_keys=True))
    return path


def load_regime_state(path: str | Path
                      ) -> tuple[RegimeState | None, str, str]:
    """Load + verify ``path``.

    Returns ``(state, status, message)`` where ``status`` is one of:
    ``"ok"`` (checksum + version verified), ``"missing"`` (no file),
    ``"corrupt"`` (unparseable / bad checksum / bad version — the
    caller rebuilds conservatively, never fabricates counts from
    this file).  Never raises on a bad file — a corrupt state file
    is a WARNING + rebuild, not a crash.
    """
    path = Path(path)
    if not path.exists():
        return None, "missing", f"no regime state file at {path}"
    try:
        data = loads_state_json(read_state_text(path))
    except Exception as exc:  # unreadable / unparseable JSON
        return None, "corrupt", f"regime state unreadable: {exc}"
    if not isinstance(data, dict):
        return None, "corrupt", "regime state is not a JSON object"
    if not _exact_int(data.get("version"),
                      STATE_VERSION, STATE_VERSION):
        return None, "corrupt", (
            f"regime state version {data.get('version')!r} != "
            f"expected {STATE_VERSION} — rebuild")
    stored = str(data.get("checksum", ""))
    payload = {k: v for k, v in data.items() if k != "checksum"}
    if checksum_of(payload) != stored:
        return None, "corrupt", (
            "regime state checksum mismatch — torn or tampered "
            "file, rebuilding")
    reason = validate_payload(data)
    if reason:
        return None, "corrupt", f"{reason} — rebuild"
    try:
        return RegimeState.from_payload(data), "ok", \
            "regime state verified"
    except Exception as exc:
        return None, "corrupt", \
            f"regime state fields invalid: {exc}"
