"""Inter-timeframe communication — the reader (Paul reader, slice 3).

One object owns what the hierarchy never had:

1. **Per-TF reads + TF agreement** — every TF analyzed on its own
   chart (``live/chart_read.py``), then one read saying which TFs
   agree with the setup's direction, which conflict, which are
   absent.  Agreement is EVIDENCE in the verdict, never a veto.
2. **Birth TF + descent routing** — every armed setup records the
   TF it was born on; the reader routes it to an entry-hunt TF
   (D1-born -> H4 / H1 / M30 / M15 / M5 as the confluence
   dictates; H4-born -> H1 / M30 / M15; H1-born -> M15 / M5).
   The fixed route pairs baked into playbook routes stay working;
   this is the general mechanism that subsumes them.
3. **Entry-source decision** — per setup, journaled: "use the entry
   from the setup itself" or "hunt down" (enter on the lower TF's
   confirmation at the confluence zone).
4. **Re-read at fire time** — the verdict re-reads the higher TFs
   at the moment of firing instead of reusing the arming-time bias
   stamp.
5. **The validity state** (the conviction aspect, direction update
   2026-12-01): the setup carries ONE living object — zone intact?
   thesis intact? entry moved where? stop belongs where? — journaled
   and visible.  Hold / move-stop / re-enter all read that one
   object, so the reason for a re-entry or a stop move is readable,
   not silent.  This is the aspect of the conviction idea that
   belongs in the reader, not a standalone conviction engine.

Monitor cadence: the runner re-reads all frames together on closes
(each TF's close) and at every trigger evaluation — the closest the
engine gets to "constantly monitored" without a tick-level re-read
of every frame.
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass
from datetime import datetime

from .chart_read import READER_TFS, _snapshot_frame, atr_of, read_chart
from .chart_read import _clean_text as _scrub_text

#: Descent targets per birth TF, slowest first.  The reader walks
#: this order and takes the first TF whose read confirms at the
#: confluence zone; when none confirms, the setup's own entry is
#: used.  M1 stays context, never a descent target.
DESCENT: dict[str, tuple[str, ...]] = {
    "D1": ("H4", "H1", "M30", "M15", "M5"),
    "H4": ("H1", "M30", "M15"),
    "H2": ("H1", "M30", "M15", "M5"),
    "H1": ("M15", "M5"),
    "M30": ("M15", "M5"),
    "M15": ("M5",),
    "M5": (),
    "M3": (),
    "M1": (),
}


def _stored_str(value):
    """Plain stored text of a str (subclass claims ignored)."""
    if not isinstance(value, str):
        return None
    try:
        return str.__str__(value)
    except Exception:  # noqa: BLE001
        return None


def _clean_text(value, cap=200) -> str:
    """Reader free text, secret/claim-scrubbed (reader14c):
    confusable/invisible/encoded credential dress in a setup
    id, playbook, reason or detail never rides the journal;
    honest fields (token_count=42, session_open) survive."""
    stored = _stored_str(value)
    if stored is None:
        return ""
    return _scrub_text(stored, cap).strip()


def _numpy_scalar(value):
    """A real numpy scalar (module strings are forgeable), or
    None.  ``np.bool_(True)`` is not an int and ``np.str_("3710")``
    is not a price, however they dress."""
    numpy = sys.modules.get("numpy")
    if numpy is None or not isinstance(value, numpy.generic):
        return None
    return value


def _exact_int(value):
    """Stored int value, or None (bool/float/str/lying-eq and
    numpy bool/float/string dress rejected; real numpy integers
    from measurements accepted)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        try:
            return int.__int__(value)
        except Exception:  # noqa: BLE001
            return None
    scalar = _numpy_scalar(value)
    if scalar is not None and type(scalar).__name__.startswith(
            ("int", "uint")):
        try:
            return int(scalar)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _direction(value) -> int:
    # A lying __eq__ object "equalled" 1 and was returned as the
    # direction itself; 1.0 likewise.  Exact stored int only.
    v = _exact_int(value)
    return v if v in (1, -1) else 0


def _price(value) -> float | None:
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif (_numpy_scalar(value) is not None and
                type(value).__name__.startswith(
                    ("int", "uint", "float", "longdouble"))) \
                or (type(value).__module__ == "decimal"
                    and "decimal" in sys.modules and isinstance(
                        value, sys.modules["decimal"].Decimal)):
            v = float(value)
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    # Denormal/epsilon and overflow-scale prices are not prices.
    return v if math.isfinite(v) and 1e-9 < v < 1e15 else None


def _snapshot(value) -> dict:
    """Plain dict snapshot: stored items, exact-str keys, first
    wins — a lying dict subclass / duplicate lying key / TOCTOU
    get() cannot swap the facts mid-read."""
    if not isinstance(value, dict):
        return {}
    out = {}
    try:
        # Bounded scan of the stored items: a million-key dict
        # cannot stall a read, and keys past the cap are absent
        # (fail-closed), never guessed.
        for scanned, (key, val) in enumerate(dict.items(value)):
            if scanned >= 8192:
                break
            if type(key) is str and key not in out:
                out[key] = val
    except Exception:  # noqa: BLE001
        return {}
    return out


def _seq_list(value, cap):
    """Stored items of a list/tuple, capped — an evil subclass
    ``__iter__`` (infinite, flipping, counting) never runs."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(None, cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None, cap)))
    return []


def _freeze_reads(reads, fields) -> dict:
    """One frozen plain dict per TF, or None when absent.

    Each field is read exactly ONCE (a flipping getter cannot
    tell the headline one story and the rows another), the same
    read object aliased under several TFs counts once (slowest
    TF), and a read whose own ``tf`` contradicts its key is
    missing — an M1 read in the D1 slot is not D1 evidence."""
    reads = _snapshot(reads)
    out = {}
    seen = set()
    for tf in READER_TFS:
        read = reads.get(tf)
        if read is None or id(read) in seen:
            out[tf] = None
            continue
        seen.add(id(read))
        if isinstance(read, dict):
            snap = _snapshot(read)
            if _stored_str(snap.get("tf", tf)) != tf:
                out[tf] = None
                continue
            out[tf] = {name: snap.get(name) for name in fields}
        else:
            if _stored_str(_read_field(read, "tf", tf)) != tf:
                out[tf] = None
                continue
            out[tf] = {name: _read_field(read, name)
                       for name in fields}
        # Phase/bias dissent (reader14c): a dict read bypasses
        # ChartRead validation — range+directional or
        # trend+flat is corrupt, missing, never a vote.
        if "phase" in fields and "bias" in fields:
            _phase = _stored_str(out[tf].get("phase"))
            _bias = _direction(out[tf].get("bias"))
            if (_phase == "range" and _bias) or (
                    _phase == "trend" and not _bias):
                out[tf] = None
    _restore_guarded()
    return out


def _dedupe_frames(frames) -> dict:
    """Reader-TF frames with identity aliases dropped: the same
    frame object under nine TF keys is one chart, not nine
    agreeing clocks.  Slowest TF keeps it; the rest are missing
    (named), never invented agreement."""
    frames = _snapshot(frames)
    out = {}
    seen = set()
    for tf in READER_TFS:
        frame = frames.get(tf)
        if frame is None or id(frame) in seen:
            continue
        seen.add(id(frame))
        out[tf] = frame
    return out


def _read_field(read, name, default=None):
    if read is None:
        return default
    if isinstance(read, dict):
        return _snapshot(read).get(name, default)
    try:
        return getattr(read, name, default)
    except Exception:  # noqa: BLE001 — a raising property is absent
        return default


def _zone_geometry(zone):
    """(top, bottom, tf, side) for a real zone, else Nones.

    A NaN/inf/inverted/non-positive zone is not a zone: it must
    not vote confluence, claim intact, or name a stop."""
    zone = _snapshot(zone)
    if not zone:
        return None, None, None, None
    top, bottom = _price(zone.get("top")), _price(zone.get("bottom"))
    raw_tf = _stored_str(zone.get("tf"))
    tf = raw_tf if raw_tf in READER_TFS else None
    raw_side = _stored_str(zone.get("side"))
    side = raw_side if raw_side in ("support", "resistance") \
        else None
    if top is None or bottom is None or top < bottom \
            or top > bottom * 1.25:
        # A zone wider than 25% of price is not a zone; its
        # fresh_zone piece must not vote beside a trendline.
        return None, None, tf, side
    return top, bottom, tf, side

def _parse_clock(value):
    """A pandas Timestamp from a real clock, or None.

    Only ISO text (ASCII digits, bounded) or a datetime is a
    clock (reader14c): unicode-digit / impossible-offset
    dress is junk, and a naive stamp is NEVER guessed as UTC
    — it keeps its naive basis, and the staleness check
    refuses to compare across bases (a stale server-time
    read dressed fresh across DST).  Junk fails closed."""
    import pandas as _pd
    try:
        if isinstance(value, str):
            stored = _stored_str(value)
            if stored is None or len(stored) > 64:
                return None
            stored = stored.strip()
            if not _ISO_CLOCK_RE.match(stored):
                return None
            _off = re.search(
                r"([+-])([0-9]{2}):?([0-9]{2})"
                r"(?::?([0-9]{2}))?$", stored)
            if _off and (int(_off.group(2)) > 14
                         or int(_off.group(3)) > 59
                         or (int(_off.group(2)) == 14
                             and int(_off.group(3)) > 0)
                         or int(_off.group(4) or 0) > 59):
                return None
            _sec = re.search(
                r"[T ][0-9]{2}:[0-9]{2}:([0-9]{2})", stored)
            if _sec and int(_sec.group(1)) > 59:
                return None
            ts = _pd.Timestamp(stored)
        elif isinstance(value, datetime):
            ts = _pd.Timestamp(value)
        else:
            return None
        if _pd.isna(ts) or not 2000 <= ts.year <= 2100:
            return None
        return ts.tz_convert("UTC") \
            if ts.tzinfo is not None else ts
    except Exception:  # noqa: BLE001 — junk clock
        return None


_ISO_CLOCK_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,9})?)?\s*"
    r"(Z|[+-][0-9]{2}:?[0-9]{2}(:?[0-9]{2})?)?$")

#: Confluence votes when at least this many pieces meet at the zone.
CONFLUENCE_MIN_PIECES = 2

#: A fresh zone: active and tested at most this many times.
FRESH_MAX_TOUCHES = 2

#: Re-entry attempts allowed per idea (the cap; justified in
#: live/reentry.py — two hunts is the evidence the zone is being
#: defended; a third is chasing).
MAX_REENTRY_ATTEMPTS = 2

# Callback TOCTOU (reader14c): a read getter that rebinds the
# descent map / vote thresholds mid-read cannot route or vote
# on its own vocabulary; import-time values are restored
# after every freeze and before every use.
_GUARDED = (
    ("DESCENT", tuple(
        (k, tuple(v)) for k, v in DESCENT.items())),
    ("CONFLUENCE_MIN_PIECES", CONFLUENCE_MIN_PIECES),
    ("FRESH_MAX_TOUCHES", FRESH_MAX_TOUCHES),
    ("MAX_REENTRY_ATTEMPTS", MAX_REENTRY_ATTEMPTS),
    ("READER_TFS", tuple(READER_TFS)),
)


def _restore_guarded(_guarded=_GUARDED) -> None:
    for _name, _value in _guarded:
        if _name == "DESCENT":
            _want = {k: tuple(v) for k, v in _value}
            if globals().get(_name) != _want:
                globals()[_name] = _want
        elif globals().get(_name) != _value:
            globals()[_name] = _value


@dataclass
class SetupValidity:
    """One setup's living validity state — the conviction aspect.

    The setup carries this object from arming to close.  Zone
    intact?  Thesis intact?  Entry moved where?  Stop belongs
    where?  Hold / move-stop / re-enter all read THIS object, so
    the reason for any of those moves is readable in the journal,
    not silent.  It is a state record, not an engine: it tracks
    whether the idea is still valid and whether the entry moved —
    it never decides a trade on its own (judgment still does).
    """

    setup_id: str
    playbook: str
    direction: int
    zone_top: float | None = None
    zone_bottom: float | None = None
    zone_tf: str | None = None
    entry_level: float | None = None
    stop_level: float | None = None
    invalidation: float | None = None
    zone_intact: bool = True
    thesis_intact: bool = True
    entry_moved_to: float | None = None
    stop_belongs_at: float | None = None
    reentry_attempts: int = 0
    max_reentry_attempts: int = MAX_REENTRY_ATTEMPTS
    reason: str = ""
    updated_ts: str | None = None

    def __post_init__(self) -> None:
        _restore_guarded()
        # Forged fields fail closed: truthy strings are not intact,
        # a minted max_reentry_attempts cannot grant re-entries,
        # NaN/inverted zones name no stop.
        self.setup_id = _clean_text(self.setup_id, 128)
        self.playbook = _clean_text(self.playbook, 128)
        self.direction = _direction(self.direction)
        self.zone_top = _price(self.zone_top)
        self.zone_bottom = _price(self.zone_bottom)
        if self.zone_top is not None and self.zone_bottom is not None \
                and (self.zone_top < self.zone_bottom
                     or self.zone_top > self.zone_bottom * 1.25):
            self.zone_top = self.zone_bottom = None
        raw_tf = _stored_str(self.zone_tf)
        self.zone_tf = raw_tf if raw_tf in READER_TFS else None
        self.entry_level = _price(self.entry_level)
        self.stop_level = _price(self.stop_level)
        self.invalidation = _price(self.invalidation)
        self.zone_intact = self.zone_intact is True
        self.thesis_intact = self.thesis_intact is True
        self.entry_moved_to = _price(self.entry_moved_to)
        self.stop_belongs_at = _price(self.stop_belongs_at)
        attempts = _exact_int(self.reentry_attempts)
        self.reentry_attempts = min(
            MAX_REENTRY_ATTEMPTS, max(0, attempts or 0))
        cap = _exact_int(self.max_reentry_attempts)
        self.max_reentry_attempts = min(
            MAX_REENTRY_ATTEMPTS, max(0, cap or 0))
        self.reason = _clean_text(self.reason, 500)
        updated = _stored_str(self.updated_ts)
        self.updated_ts = _clean_text(updated, 64) or None \
            if updated else None

    @property
    def holds(self) -> bool:
        """The idea is still valid: zone and thesis both intact.
        Exact bools on every read — post-construction mutation to
        a truthy string cannot re-mint a hold."""
        _restore_guarded()
        return self.zone_intact is True \
            and self.thesis_intact is True

    @property
    def reentry_left(self) -> int:
        """Re-entry attempts remaining for this idea (capped on
        every read, mutation-proof)."""
        _restore_guarded()
        cap = _exact_int(self.max_reentry_attempts) or 0
        used = _exact_int(self.reentry_attempts) or 0
        return max(0, min(MAX_REENTRY_ATTEMPTS, cap)
                   - min(MAX_REENTRY_ATTEMPTS, max(0, used)))

    def to_dict(self) -> dict:
        """Plain data for the journal — the validity, verbatim."""
        _restore_guarded()
        return {
            "setup_id": _clean_text(self.setup_id, 128),
            "playbook": _clean_text(self.playbook, 128),
            "direction": _direction(self.direction),
            "zone": {"top": _price(self.zone_top),
                     "bottom": _price(self.zone_bottom),
                     "tf": self.zone_tf
                     if _stored_str(self.zone_tf) in READER_TFS
                     else None},
            "entry_level": _price(self.entry_level),
            "stop_level": _price(self.stop_level),
            "invalidation": _price(self.invalidation),
            "zone_intact": self.zone_intact is True,
            "thesis_intact": self.thesis_intact is True,
            "holds": self.holds,
            "entry_moved_to": _price(self.entry_moved_to),
            "stop_belongs_at": _price(self.stop_belongs_at),
            "reentry_attempts": min(
                MAX_REENTRY_ATTEMPTS,
                max(0, _exact_int(self.reentry_attempts) or 0)),
            "reentry_left": self.reentry_left,
            "reason": _clean_text(self.reason, 500),
            "updated_ts": _clean_text(self.updated_ts, 64) or None,
        }


def _valid_pieces(value) -> list:
    """Real confluence piece shapes only, de-duplicated:
    forged/secret/encoded piece text never rides the journal
    as confluence evidence (reader14c)."""
    out = []
    for raw in _seq_list(value, 16):
        piece = _stored_str(raw)
        if piece is None:
            continue
        kind, _, rest = piece.partition(":")
        piece_tf, _, frac = rest.partition("@")
        if piece == "fresh_zone" or (
                kind in ("trendline", "poc")
                and piece_tf in READER_TFS and not frac) or (
                kind == "fib_flip" and piece_tf in READER_TFS
                and frac in ("0.5", "0.618", "0.786")):
            out.append(piece)
    return out


class TFReader:
    """The inter-TF communication object.  Stateless per read:
    it holds the current frames and measures from them; the
    runner owns the cadence (re-read on closes + at triggers)."""

    def __init__(self, frames: dict | None = None):
        self.frames: dict = _dedupe_frames(frames)

    def refresh(self, frames: dict | None) -> None:
        """Point the reader at the current frames (after appends).

        An empty refresh CLEARS: keeping the old frames would
        present a stale read as the standing state."""
        self.frames = _dedupe_frames(frames)

    def read_all(self, *, direction: int = 0,
                 level: float | None = None,
                 stop: float | None = None) -> dict:
        """One ChartRead per TF (None when that TF is absent).

        ``direction``/``level``/``stop`` are the candidate's own:
        each TF's reaction is measured AT the level, so a lower
        TF can answer at the confluence zone while the entry
        clock has not.  A TF with no frame reads absent.
        """
        _restore_guarded()
        direction = _direction(direction)
        level, stop = _price(level), _price(stop)
        # Snapshot + de-alias once: post-refresh mutation of
        # self.frames cannot alias one chart across TFs mid-read.
        frames = _dedupe_frames(getattr(self, "frames", None))
        out = {}
        closes = {}
        for tf in READER_TFS:
            frame = frames.get(tf)
            try:
                out[tf] = read_chart(
                    frame, tf=tf, direction=direction,
                    level=level, stop=stop)
            except Exception:  # noqa: BLE001 — one TF's failed
                # read reads absent, never invented
                out[tf] = None
            if out[tf] is not None:
                snap = _snapshot_frame(frame)
                if snap is not None and len(snap):
                    closes[tf] = _price(snap["close"].iloc[-1])
        _restore_guarded()
        # Cross-TF foreign splice (reader14c): a EURUSD-scale
        # M15 beside gold clocks is another instrument voting
        # in the agreement; a frame whose last close is off
        # the median clock scale by >2x reads missing.
        vals = sorted(v for v in closes.values() if v)
        if len(vals) >= 2:
            anchor = vals[len(vals) // 2]
            for tf, close in closes.items():
                if close and not anchor / 2 <= close <= anchor * 2:
                    out[tf] = None
        return out

    def summary(self) -> dict:
        """Standing reader state for /status + dashboard surfaces.

        Per-TF bias/phase from each TF's own chart read, the
        majority direction of the measured biases, and one plain
        line.  A TF with no frame (or a failed read) is named
        missing — never invented, never silently dropped.  This
        is the same read the trigger path measures candidates
        against; surfaces show it standing, not only at fire time.
        """
        reads = _freeze_reads(
            self.read_all(), ("bias", "phase", "bias_detail"))
        per_tf: dict[str, dict] = {}
        votes = {1: 0, -1: 0}
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                per_tf[tf] = {"available": False}
                continue
            bias = _direction(read.get("bias"))
            phase = _stored_str(read.get("phase"))
            per_tf[tf] = {"available": True, "bias": bias,
                          "phase": phase if phase in (
                              "trend", "range", "unknown")
                          else "unknown",
                          "bias_detail": _clean_text(
                              read.get("bias_detail"))}
            if bias in votes:
                votes[bias] += 1
        majority = (1 if votes[1] > votes[-1]
                    else -1 if votes[-1] > votes[1] else 0)
        word = {1: "LONG", -1: "SHORT", 0: "no majority"}[majority]
        # Structure clocks outrank an LTF majority in the headline
        # (same rule as the reader surface): a split read is named
        # split, never headlined by the fast clocks alone.
        struct = [per_tf[tf]["bias"] for tf in ("D1", "H4", "H1")
                  if per_tf[tf]["available"]]
        struct_majority = (1 if struct.count(1) > struct.count(-1)
                           else -1 if struct.count(-1) > struct.count(1)
                           else 0)
        split = bool(majority and struct_majority
                     and struct_majority != majority)
        bits = []
        for tf in READER_TFS:
            entry = per_tf[tf]
            if not entry["available"]:
                bits.append(f"{tf} missing")
            else:
                b = {1: "up", -1: "down", 0: "flat"}[entry["bias"]]
                bits.append(f"{tf} {b}/{entry['phase']}")
        available = any(e["available"] for e in per_tf.values())
        head = (f"reader: split — structure "
                f"{'LONG' if struct_majority > 0 else 'SHORT'}, "
                f"lower timeframes {word} majority"
                if split else f"reader: {word} majority")
        line = (head + " · " + " · ".join(bits)
                if available else
                "reader: no timeframe readable — no frames yet")
        return {"available": available, "per_tf": per_tf,
                "majority": majority, "votes": votes, "line": line}

    # ------------------------------------------------------- agreement
    def tf_agreement(self, reads: dict, direction: int) -> dict:
        """Which TFs agree with the setup's direction.

        One read: the majority direction of the measured TF
        biases.  A strict majority votes; a tie, or no measured
        bias at all, votes nothing (direction 0).  It is evidence
        in the verdict, never a veto.
        """
        direction = _direction(direction)
        reads = _freeze_reads(reads, ("bias", "phase"))
        agree: list[str] = []
        conflict: list[str] = []
        absent: list[str] = []
        neutral: list[str] = []
        missing: list[str] = []
        votes: dict[int, int] = {1: 0, -1: 0}
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                # No frame for this TF, or its read failed — the
                # TF is missing, not merely neutral.
                missing.append(tf)
                absent.append(tf)
                continue
            bias = _direction(read.get("bias"))  # frozen once
            if bias == 0:
                # Read fine, but no direction measured — the TF
                # is flat/neutral.  NOT missing: its bars are
                # there, they just vote nothing.
                neutral.append(tf)
                absent.append(tf)
                continue
            votes[bias] = votes.get(bias, 0) + 1
            # No candidate direction: a directional read neither
            # agrees nor conflicts — it is measured, unclassified.
            if direction and bias == direction:
                agree.append(tf)
            elif direction:
                conflict.append(tf)
        majority = 0
        if votes.get(1, 0) > votes.get(-1, 0):
            majority = 1
        elif votes.get(-1, 0) > votes.get(1, 0):
            majority = -1
        return {
            "agree": agree, "conflict": conflict, "absent": absent,
            "neutral": neutral, "missing": missing,
            "majority": majority,
            "note": (f"{len(agree)} TFs agree ({','.join(agree) or 'none'}), "
                     f"{len(conflict)} conflict "
                     f"({','.join(conflict) or 'none'}), "
                     f"{len(neutral)} no direction "
                     f"({','.join(neutral) or 'none'} — read, flat), "
                     f"{len(missing)} missing "
                     f"({','.join(missing) or 'none'} — no data)"),
        }

    # ------------------------------------------------------- confluence
    def confluence_read(self, reads: dict, *, direction: int,
                        zone: dict | None, now=None) -> dict:
        """The confluence read: where trendline + fib 0.5 flip +
        POC + a fresh zone meet.

        Pieces (each measured, never assumed):
        - ``trendline``: a TF read whose HL/LH structure runs with
          the direction (rising lows for longs, falling highs for
          shorts).
        - ``fib_flip``: the zone's mid sits within 0.5 ATR of a
          fib 0.5 / OTE level on the zone's own TF read.
        - ``poc``: a TF read's POC sits within 0.5 ATR of the zone.
        - ``fresh_zone``: the zone is active and tested at most
          FRESH_MAX_TOUCHES times.
        The read votes the direction when at least
        CONFLUENCE_MIN_PIECES pieces meet; fewer is a note, not a
        vote.  Paul's 3627/28 buy is the reference shape: the
        reader must be able to NAME such a zone (level, TFs,
        pieces) in the journal — not just take the trade.
        """
        direction = _direction(direction)
        reads = _freeze_reads(reads, (
            "bias", "phase", "trendline_low", "trendline_high",
            "fib_levels", "poc", "last_bar_time"))
        zone = _snapshot(zone) if isinstance(zone, dict) else {}
        # Staleness: a read whose last closed bar is older than
        # two TF durations at ``now`` is a dead frame — its
        # pieces must not vote as fresh confluence.  now=None
        # (backtest/replay) keeps the measured behaviour; a
        # supplied-but-junk clock fails closed (every read
        # stale, named) instead of skipping the check.
        stale: list[str] = []
        if now is not None:
            now_ts = _parse_clock(now)
            _mins = {"D1": 1440, "H4": 240, "H2": 120,
                     "H1": 60, "M30": 30, "M15": 15,
                     "M5": 5, "M3": 3, "M1": 1}
            for tf in READER_TFS:
                read = reads.get(tf)
                if read is None:
                    continue
                bar_ts = _parse_clock(read.get("last_bar_time"))
                if now_ts is None or bar_ts is None or (
                        (now_ts.tzinfo is None)
                        != (bar_ts.tzinfo is None)):
                    # No clock, or naive-vs-aware bases that
                    # must never be guessed into one another.
                    stale.append(tf)
                    continue
                dur = _mins.get(tf, 60)
                age_min = (now_ts - bar_ts).total_seconds() / 60.0
                # bar opens at bar_ts, closes dur later;
                # stale when >2 durations past its close.
                if age_min > 3 * dur or age_min < -1:
                    # Future bars are lookahead, not freshness
                    # (1 minute of clock skew tolerated).
                    stale.append(tf)
            if stale:
                reads = {tf: (None if tf in stale else r)
                         for tf, r in reads.items()}
        pieces: list[str] = []
        zone_top, zone_bottom, zone_tf, zone_side = \
            _zone_geometry(zone)
        if zone_side is not None and direction and (
                (direction > 0 and zone_side != "support")
                or (direction < 0
                    and zone_side != "resistance")):
            # Zone-side dissent (reader14c): a resistance zone
            # is not confluence for a long.
            zone_top = zone_bottom = None
        zone_mid = None
        if zone_top is not None and zone_bottom is not None:
            zone_mid = (zone_top + zone_bottom) / 2.0
        atr = None
        if zone_tf and reads.get(zone_tf) is not None:
            atr = atr_of(_dedupe_frames(
                getattr(self, "frames", None)).get(zone_tf))
        # Tolerance is capped at 5% of the zone mid: a wild-bar
        # ATR must not make a POC hundreds of points away count
        # as "at the zone".
        tol = min(0.5 * atr, 0.05 * zone_mid) \
            if atr and zone_mid else None
        # Trendline: HL structure running with the direction.
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                continue
            attr = ("trendline_low" if direction > 0
                    else "trendline_high" if direction < 0 else None)
            points = _seq_list(read.get(attr), 2) if attr else []
            if len(points) != 2:
                continue
            pair0, pair1 = (_seq_list(points[0], 2),
                            _seq_list(points[1], 2))
            if len(pair0) != 2 or len(pair1) != 2:
                continue
            p0, p1 = _price(pair0[1]), _price(pair1[1])
            i0, i1 = _exact_int(pair0[0]), _exact_int(pair1[0])
            if i0 is None or i1 is None or i1 <= i0 \
                    or i0 < 0 or i1 > 10 ** 7:
                continue  # reversed/duplicate points are no trendline
            if p0 is None or p1 is None:
                continue
            # Epsilon / foreign-scale trendline (reader14c):
            # a hair rise, or a 1.08 line beside a 4260 zone,
            # is not structure running with the trade.
            if zone_mid is not None and not (
                    zone_mid / 2 <= p0 <= zone_mid * 2
                    and zone_mid / 2 <= p1 <= zone_mid * 2):
                continue
            if abs(p1 - p0) < 0.01:
                continue
            if (direction > 0 and p1 > p0) or \
                    (direction < 0 and p1 < p0):
                pieces.append(f"trendline:{tf}")
                break
        # Fib flip: the zone mid near a 0.5 / OTE level.
        if zone_mid is not None and tol is not None:
            for tf in READER_TFS:
                read = reads.get(tf)
                if read is None:
                    continue
                by_frac = {}
                for item in _seq_list(read.get("fib_levels"), 64):
                    item = _seq_list(item, 2)
                    if len(item) != 2:
                        continue
                    f, p = item
                    if isinstance(f, (bool, str, bytes)):
                        continue
                    if isinstance(f, float):
                        frac = float.__float__(f)
                    elif isinstance(f, int):
                        frac = float(int.__int__(f))
                    elif _numpy_scalar(f) is not None and \
                            type(f).__name__.startswith(
                                ("int", "uint", "float")):
                        frac = float(f)
                    else:
                        continue
                    if not math.isfinite(frac):
                        continue
                    # Conflicting duplicate frac rows poison
                    # the level (reader14c): neither twin is
                    # the fib level.
                    _lvl = _price(p)
                    if frac in by_frac and by_frac[frac] != _lvl:
                        by_frac[frac] = None
                    elif frac not in by_frac:
                        by_frac[frac] = _lvl
                for frac in (0.5, 0.618, 0.786):
                    lvl = by_frac.get(frac)
                    if lvl is not None and abs(zone_mid - lvl) <= tol:
                        pieces.append(f"fib_flip:{tf}@{frac}")
                        break
                if any(p.startswith("fib_flip") for p in pieces):
                    break
        # POC: a TF's POC near the zone.
        if zone_mid is not None and tol is not None:
            for tf in READER_TFS:
                read = reads.get(tf)
                if read is None:
                    continue
                poc = _price(read.get("poc"))
                if poc is None:
                    continue
                if abs(poc - zone_mid) <= tol:
                    pieces.append(f"poc:{tf}")
                    break
        # Fresh zone: a REAL zone, active and lightly tested.
        # Unknown/negative/non-finite touches are not "fresh".
        if zone_mid is not None and zone_tf is not None \
                and isinstance(zone, dict) and zone:
            # Unproven fresh (reader14c): missing status or
            # touches never proves a zone fresh/active.
            raw_status = _stored_str(zone.get("status"))
            status = raw_status.strip().lower() \
                if raw_status else "active"
            touches = _exact_int(zone.get("touches"))
            if touches is not None and touches < 0:
                touches = None
            if status in ("active", "tested") and touches is not None \
                    and touches <= FRESH_MAX_TOUCHES:
                pieces.append("fresh_zone")
        direction_out = direction if len(pieces) >= CONFLUENCE_MIN_PIECES else 0
        where = (f"{zone_mid:.1f} ({zone_tf})"
                 if zone_mid is not None else "no zone")
        return {
            "zone": {"top": zone_top, "bottom": zone_bottom,
                     "tf": zone_tf},
            "pieces": pieces,
            "score": len(pieces),
            "direction": direction_out,
            "stale": stale,
            "note": (f"confluence at {where}: "
                     f"{', '.join(pieces) or 'no pieces met'}"
                     + (f"; stale reads excluded "
                        f"({','.join(stale)})" if stale else "")),
        }

    # --------------------------------------------------- descent routing
    def descent_route(self, birth_tf: str, reads: dict, *,
                      direction: int, confluence: dict,
                      first_touch_declared: bool = False,
                      first_touch_validated: bool = False) -> tuple:
        """Route a setup born on ``birth_tf`` to its entry hunt.

        Walks the descent targets slowest-first and takes the
        first TF whose read CONFIRMS at the confluence zone —
        displacement weak/strong in the direction with acceptance
        accepted or forming on that TF.  When no lower TF
        confirms, the setup WAITS FOR CONFIRMATION — it does NOT
        fall back to the setup's own entry.  The immediate-entry
        fallback is available ONLY when the originating strategy
        explicitly declares first-touch execution AND that
        declaration is validated (measured expectancy > 0 for the
        cell — see goldenswing/execution/conviction.py).
        (Owner case 2026-12-11: the old default — "no lower TF
        confirms, use the entry from the setup itself" — entered
        the Dec 2-3 OB long without confirmation and was swept.)
        One exception: when NO lower TF could be read at all
        (absent frames — a partial stack), the reader has no
        measurement, so there is nothing to wait for; the setup's
        own entry is used (degraded-data fallback, never a block
        on missing data).  "Wait" means the reads exist and none
        confirms.
        Returns (hunt_tf, decision, reason) where decision is
        "hunt", "setup" or "wait".
        """
        direction = _direction(direction)
        reads = _freeze_reads(reads, (
            "bias", "phase", "displacement",
            "displacement_direction", "acceptance",
            "acceptance_direction", "follow_through",
            "follow_through_direction"))
        birth_tf = _stored_str(birth_tf)
        if birth_tf not in DESCENT:
            # Name the refused TF (cleaned/capped: the stored
            # string is caller-controlled) — a refusal that
            # does not name its guard is itself a defect.
            named = _clean_text(birth_tf, 32) or "unknown"
            return (birth_tf or "unknown", "wait",
                    (f"unknown birth TF {named} — no descent "
                     "route measured, WAIT FOR CONFIRMATION"))
        if not direction:
            return (birth_tf, "wait",
                    ("no candidate direction — nothing to hunt, "
                     "WAIT FOR CONFIRMATION"))
        saw_read = False
        for hunt_tf in DESCENT.get(birth_tf, ()):
            read = reads.get(hunt_tf)
            if read is None:
                continue
            saw_read = True
            if _direction(read.get("bias")) not in (0, direction):
                continue
            displacement = _stored_str(read.get("displacement"))
            acceptance = _stored_str(read.get("acceptance"))
            follow = _stored_str(read.get("follow_through"))
            follow_dir = _direction(
                read.get("follow_through_direction"))
            # Acceptance/follow dissent (reader14c): accepted
            # in the opposite direction, a failed leg in the
            # trade direction, or a returned leg confirms
            # nothing, however strong the displacement.
            follow_ok = follow not in ("failed", "returned") \
                and not (follow == "held"
                         and follow_dir != direction)
            if displacement in ("weak", "strong") \
                    and _direction(read.get(
                        "displacement_direction")) == direction \
                    and acceptance in ("accepted", "forming") \
                    and _direction(read.get(
                        "acceptance_direction")) \
                    in (0, direction) \
                    and follow_ok:
                return (hunt_tf, "hunt",
                        (f"{hunt_tf} confirms at the confluence "
                         f"zone ({displacement} displacement, "
                         f"{acceptance} acceptance) — hunt "
                         f"down from {birth_tf}"))
        if not saw_read:
            return (birth_tf, "setup",
                    ("no lower TF readable at the confluence zone "
                     "(absent frames) — use the entry from the "
                     "setup itself"))
        if first_touch_declared is True \
                and first_touch_validated is True:
            return (birth_tf, "setup",
                    ("first-touch execution declared and validated "
                     "for this strategy — use the entry from the "
                     "setup itself"))
        return (birth_tf, "wait",
                ("no lower TF confirms at the confluence zone — "
                 "WAIT FOR CONFIRMATION (first-touch execution "
                 "neither declared nor validated)"))

    def entry_source_decision(self, setup: dict, reads: dict,
                              confluence: dict) -> dict:
        """Per-setup entry-source decision, journaled.

        ``setup`` carries birth_tf (default H1), direction, and
        its id/playbook — plus ``first_touch_declared`` and
        ``first_touch_validated`` (the strategy's declaration and
        its measurement).  The decision names the hunt TF (or the
        setup's own TF, or "wait"), the reason, and the TFs that
        agreed — a journaled field, never a silent branch.
        """
        setup = _snapshot(setup)
        confluence = _snapshot(confluence)
        birth_tf = _stored_str(setup.get("birth_tf")) or "H1"
        direction = _direction(setup.get("direction"))
        hunt_tf, decision, reason = self.descent_route(
            birth_tf, reads, direction=direction,
            confluence=confluence,
            first_touch_declared=setup.get(
                "first_touch_declared") is True,
            first_touch_validated=setup.get(
                "first_touch_validated") is True)
        raw_id = setup.get("setup_id")
        exact_id = _exact_int(raw_id)
        zone_top, zone_bottom, zone_tf, _side = _zone_geometry(
            confluence.get("zone"))
        return {
            # A 5000-digit "id" is not an id; the journal gets
            # a bounded int or cleaned text, never the raw value.
            "setup_id": exact_id if exact_id is not None
            and abs(exact_id) <= 10 ** 18
            else _clean_text(raw_id, 128) or None,
            "playbook": _clean_text(setup.get("playbook"), 128)
            or None,
            "birth_tf": birth_tf if birth_tf in DESCENT
            else "unknown",
            "direction": direction,
            "decision": decision,
            "hunt_tf": hunt_tf,
            "reason": reason,
            "zone": {"top": zone_top, "bottom": zone_bottom,
                     "tf": zone_tf},
            "confluence_pieces": _valid_pieces(
                confluence.get("pieces")),
        }

    # ------------------------------------------------- re-read at fire time
    def reread_at_fire(self, frames: dict | None = None, *,
                       direction: int = 0, level: float | None = None,
                       stop: float | None = None) -> dict:
        """Re-read the higher TFs at the moment of firing.

        The verdict re-reads instead of reusing the arming-time
        bias stamp: if H4 flipped between arming and firing, the
        verdict knows.  Absent TFs read absent, never the stamp.
        """
        if frames is not None:
            self.refresh(frames)
        return self.read_all(direction=direction, level=level,
                             stop=stop)

    # ------------------------------------------------------ validity state
    def validity_for(self, setup: dict, reads: dict, *, frames=None,
                     direction: int = 0, entry: float | None = None,
                     stop: float | None = None,
                     invalidation: float | None = None,
                     zone: dict | None = None,
                     reentry_attempts: int = 0,
                     reason: str = "") -> SetupValidity:
        """Build (or refresh) one setup's validity state.

        - zone_intact: no close through the zone's far edge on the
          zone TF's last closed bar (the PullbackWatch kill rule:
          a close through the far edge + 0.25 ATR buffer means the
          idea is dead, not late).
        - thesis_intact: the confluence still holds (>=
          CONFLUENCE_MIN_PIECES pieces) and the D1/H4 bias has
          not flipped against the direction.
        - stop_belongs_at: the reader-named structure the stop
          trails under — the higher (more protective) of the
          confluence zone's far edge and the last HL trendline
          extreme, for the direction.
        - entry_moved_to: the hunt TF's confirmed entry (the
          confluence zone's proximal edge) when the entry-source
          decision is "hunt".
        """
        if frames is not None:
            self.refresh(frames)
        setup = _snapshot(setup)
        reads = _freeze_reads(reads, (
            "bias", "phase", "trendline_low", "trendline_high",
            "fib_levels", "poc", "last_bar_time", "displacement",
            "displacement_direction", "acceptance",
            "acceptance_direction", "follow_through",
            "follow_through_direction"))
        direction = _direction(direction)
        entry, stop = _price(entry), _price(stop)
        invalidation = _price(invalidation)
        # Snapshot the zone once: an evil dict subclass whose
        # __bool__/__len__ lies cannot claim a degenerate zone
        # was never supplied.
        zone_supplied = zone is not None
        zone = _snapshot(zone) if isinstance(zone, dict) else {}
        zone_top, zone_bottom, zone_tf, zone_side = \
            _zone_geometry(zone)
        # A supplied-but-degenerate zone is not intact; no zone
        # at all leaves the zone leg unmeasured (intact by
        # absence, thesis still judged on confluence/bias).
        zone_intact = not (zone_supplied and zone_top is None)
        if zone_supplied and (not direction or (
                zone_side is not None and direction and (
                    (direction > 0 and zone_side != "support")
                    or (direction < 0
                        and zone_side != "resistance")))):
            zone_intact = False
        if zone_top is not None and zone_bottom is not None \
                and zone_tf:
            frame = _dedupe_frames(
                getattr(self, "frames", None)).get(zone_tf)
            atr = atr_of(frame)
            buf = 0.25 * atr if atr else 0.0
            # Last close from the frozen snapshot, never a
            # lying/mutating/read-only caller frame re-read.
            snap = _snapshot_frame(frame)
            if snap is None:
                # A present-but-corrupt frame cannot prove the
                # zone intact; an absent frame leaves the leg
                # unmeasured.
                zone_intact = frame is None
            else:
                last_close = _price(snap["close"].iloc[-1])
                if last_close is None:
                    zone_intact = False
                elif direction > 0:
                    zone_intact = not (
                        last_close < zone_bottom - buf)
                elif direction < 0:
                    zone_intact = not (
                        last_close > zone_top + buf)
        confluence = self.confluence_read(
            reads, direction=direction, zone=zone)
        # Geometry dissent (reader14c): a stop/invalidation on
        # the wrong side of entry, or a stop wider than 20%
        # of entry, is not a holding idea; no direction holds
        # nothing.
        geometry_ok = bool(direction)
        for _lvl in (stop, invalidation):
            if entry is not None and _lvl is not None and (
                    (entry - _lvl) * direction <= 0
                    or abs(entry - _lvl) > entry * 0.2):
                geometry_ok = False
        thesis_intact = geometry_ok and \
            confluence["score"] >= CONFLUENCE_MIN_PIECES \
            and confluence["direction"] == direction
        if thesis_intact:
            for tf in ("D1", "H4"):
                read = reads.get(tf)
                if read is not None and _direction(
                        read.get("bias")) not in (0, direction):
                    thesis_intact = False
                    break
        # The stop belongs under the reader-named structure: the
        # more protective of the zone's far edge and the last HL
        # trendline extreme, for the direction.
        stop_belongs_at = None
        if direction:
            _attr = "trendline_low" if direction > 0 \
                else "trendline_high"
            cands = [c for c in (
                zone_bottom if direction > 0 else zone_top,)
                if c is not None]
            for tf in ("H4", "H1"):
                read = reads.get(tf)
                points = _seq_list(
                    read.get(_attr), 2) \
                    if read is not None else []
                if len(points) != 2:
                    continue
                pair0 = _seq_list(points[0], 2)
                pair1 = _seq_list(points[1], 2)
                if len(pair0) != 2 or len(pair1) != 2:
                    continue
                i0, i1 = _exact_int(pair0[0]), _exact_int(pair1[0])
                p0, p1 = _price(pair0[1]), _price(pair1[1])
                if i0 is None or i1 is None or not 0 <= i0 < i1 \
                        or p0 is None or p1 is None \
                        or (p1 - p0) * direction < 0.01:
                    continue
                cands.append(p1)
            # A stop candidate must sit on the stop side of
            # entry at entry scale (reader14c): a 9010
            # trendline extreme is not where a long stop
            # belongs under a 4260 entry.
            anchor = entry or (
                (zone_top + zone_bottom) / 2
                if zone_top is not None
                and zone_bottom is not None else None)
            if anchor is not None:
                cands = [c for c in cands
                         if anchor / 2 <= c <= anchor * 2
                         and (entry is None
                              or (entry - c) * direction > 0)]
            if cands:
                stop_belongs_at = max(cands) if direction > 0 \
                    else min(cands)
        decision = self.entry_source_decision(
            {**setup, "direction": direction}, reads, confluence)
        entry_moved_to = None
        if decision["decision"] == "hunt" and zone_top is not None:
            # The hunted entry is the confluence zone's proximal
            # edge (the edge price meets first).
            entry_moved_to = zone_top if direction > 0 else \
                zone_bottom if direction < 0 else None
            if entry_moved_to is not None and stop is not None \
                    and (entry_moved_to - stop) * direction <= 0:
                entry_moved_to = None
        return SetupValidity(
            setup_id=_clean_text(setup.get("setup_id"), 128),
            playbook=_clean_text(setup.get("playbook"), 128),
            direction=direction,
            zone_top=zone_top, zone_bottom=zone_bottom,
            zone_tf=zone_tf,
            entry_level=entry, stop_level=stop,
            invalidation=invalidation,
            zone_intact=bool(zone_intact),
            thesis_intact=bool(thesis_intact),
            entry_moved_to=entry_moved_to,
            stop_belongs_at=stop_belongs_at,
            reentry_attempts=max(
                0, _exact_int(reentry_attempts) or 0),
            reason=reason or (
                "zone intact, thesis intact" if
                (zone_intact and thesis_intact) else
                "zone broken" if not zone_intact else
                "thesis broken"),
        )
