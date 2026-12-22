"""Simulated execution (blueprint §14, §6 lifecycle).

The setup is tracked through SIMULATED execution on replayed bars:
fill at the entry level, then stop / targets / invalidation / expiry.
This is research/replay only — it never touches the live executor
and never submits an order.  The 4bd5a5dd execution-isolation
boundary (research/replay signals refused at the submission
boundary) stays in force; this module has no executor reference.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .data import (
    MAX_PRICE,
    MIN_PRICE,
    TF_MINUTES,
    closed_bars,
    dropped_closed,
    exact_int,
    finite_number,
    grid_defects,
    plain_dict,
    plain_str,
    plain_tf,
    sound_bars,
    to_utc,
)
from .setup import Setup, _validate_geometry, validate_setup

_EXITS = ("target", "stop", "invalidated", "expired")


@dataclass
class SimulatedOutcome:
    filled: bool
    fill_price: float | None
    fill_ts: pd.Timestamp | None
    exit: str                      # target | stop | invalidated | expired
    exit_price: float | None
    exit_ts: pd.Timestamp | None
    r_net: float | None
    bars_held: int = 0

    def __post_init__(self):
        if type(self) is not SimulatedOutcome:
            # A subclass property can claim filled/target
            # while the stored fields hold another outcome.
            raise ValueError(
                f"not a SimulatedOutcome: {type(self).__name__}")
        # Capture each field ONCE and validate the captures: a
        # flipping property must not validate as one outcome
        # and store another (intel7a TOCTOU).
        filled = self.filled
        exit_ = plain_str(self.exit)
        prices = {}
        for name in ("fill_price", "exit_price"):
            v = getattr(self, name)
            if v is None:
                prices[name] = None
                continue
            f = finite_number(v)
            if f is None or not MIN_PRICE <= f <= MAX_PRICE:
                raise ValueError(f"outcome {name} malformed")
            prices[name] = f
        stamps = {}
        for name in ("fill_ts", "exit_ts"):
            v = getattr(self, name)
            stamps[name] = to_utc(v) if v is not None else None
        r_raw = self.r_net
        r_net = finite_number(r_raw) if r_raw is not None else None
        if r_raw is not None and r_net is None:
            raise ValueError("outcome r_net must be finite or None")
        bars_held = exact_int(self.bars_held, 0, 100000)
        if bars_held is None:
            raise ValueError("outcome bars_held must be an exact count")
        for _stamp in stamps.values():
            if _stamp is not None and (
                    not 2000 <= _stamp.year <= 2100
                    or _stamp.second or _stamp.microsecond
                    or _stamp.nanosecond):
                # Fill/exit stamps are bar opens: minute-aligned
                # inside the candle clock band.  A sub-second or
                # ancient/future stamp is a fabricated fill time.
                raise ValueError(
                    "outcome stamp is not a bar-open instant")
        if r_net == 0:
            r_net = 0.0  # -0.00R is boundary dressing
        if not isinstance(filled, bool) or exit_ not in _EXITS:
            raise ValueError("outcome filled/exit malformed")
        if r_net is not None and abs(r_net) > 1000:
            raise ValueError("outcome r_net beyond magnitude cap")
        fill_price, exit_price = prices["fill_price"], prices["exit_price"]
        fill_ts, exit_ts = stamps["fill_ts"], stamps["exit_ts"]
        if not filled:
            # Unfilled is exactly one shape: expired, no facts.
            if exit_ != "expired" or any(
                    v is not None for v in (
                        fill_price, fill_ts,
                        exit_price, exit_ts, r_net)) \
                    or bars_held != 0:
                raise ValueError(
                    "unfilled outcome carries fill/exit facts")
        else:
            if fill_price is None or fill_ts is None:
                raise ValueError("filled outcome lacks fill facts")
            if exit_ in ("target", "stop", "invalidated"):
                if exit_price is None or exit_ts is None \
                        or r_net is None:
                    raise ValueError(
                        f"{exit_} outcome lacks exit facts")
            elif exit_price is not None or r_net is not None:
                raise ValueError("expired outcome carries exit price/R")
            if exit_ts is not None and exit_ts < fill_ts:
                raise ValueError("outcome exit precedes its fill")
            if exit_ts is not None and (
                    (exit_ts > fill_ts) != (bars_held > 0)):
                # Held bars are the fill->exit bar span: a later
                # exit held >= 1 bar, a same-stamp exit held 0.
                # Either mismatch is forged coherence.
                raise ValueError(
                    "outcome bars_held incoherent with exit_ts")
            if exit_ts is not None and bars_held > (
                    exit_ts - fill_ts).total_seconds() // 60:
                # Held bars cannot exceed the fill->exit span on
                # the finest (M1) clock: 100000 bars in a minute
                # is a fabricated holding period.
                raise ValueError(
                    "outcome bars_held exceeds fill->exit span")
            if exit_ in ("target", "stop", "invalidated") \
                    and exit_price is not None \
                    and exit_price == fill_price:
                raise ValueError(
                    f"{exit_} outcome exits at the fill price")
            if exit_ in ("stop", "invalidated") \
                    and r_net is not None and r_net > -0.99:
                # A stop/invalidation exit sits at-or-beyond the
                # stop, so its R is -1 or worse (2dp rounding);
                # -0.01R at a stop is fabricated geometry.
                raise ValueError(
                    f"{exit_} outcome cannot pay above -0.99R")
            if exit_ == "stop" and r_net is not None and r_net > 0:
                raise ValueError("stop outcome cannot pay positive R")
            if exit_ == "target" and r_net is not None and r_net < 0:
                raise ValueError("target outcome cannot pay negative R")
            if exit_ == "invalidated" and r_net is not None \
                    and r_net > 0:
                # Invalidation is a close through the stop: loss side.
                raise ValueError(
                    "invalidated outcome cannot pay positive R")
            if exit_ == "expired" and exit_ts is not None \
                    and bars_held == 0:
                # A reached expiry held bars; a same-stamp
                # expiry is a fabricated horizon.
                raise ValueError(
                    "expired outcome exit_ts without held bars")
            if r_net is not None and exit_price is not None:
                # Price/R coherence (intel8c): R is recorded
                # to 2dp from the setup geometry, whose risk
                # sits in [entry*1e-6, entry*0.5].  An exit at
                # the fill paying +500R, or an exit most of
                # the price away paying -0.01R, implies a risk
                # no setup geometry can carry.
                if round(r_net, 2) != r_net:
                    raise ValueError(
                        "outcome r_net is not recorded to 2dp")
                if r_net == 0:
                    if abs(exit_price - fill_price) \
                            > fill_price * 0.003:
                        raise ValueError(
                            "outcome zero R with a moved exit")
                else:
                    implied = abs(exit_price - fill_price) \
                        / abs(r_net)
                    if not fill_price * 5e-7 <= implied \
                            <= fill_price * 1.05:
                        raise ValueError(
                            "outcome price/R imply impossible "
                            "risk distance")
        # Store the validated captures, plain.
        self.filled = filled
        self.exit = exit_
        self.fill_price = fill_price
        self.exit_price = exit_price
        self.fill_ts = fill_ts
        self.exit_ts = exit_ts
        self.r_net = r_net
        self.bars_held = bars_held

    def as_dict(self) -> dict:
        # Re-validate AND serialize the clean copy: forged or
        # flipping fields are refused / read underlying, never
        # serialized as the claim (intel7a).
        clean = SimulatedOutcome(**{k: getattr(self, k) for k in (
            "filled", "fill_price", "fill_ts", "exit", "exit_price",
            "exit_ts", "r_net", "bars_held")})
        return {
            "filled": clean.filled,
            "fill_price": clean.fill_price,
            "fill_ts": (clean.fill_ts.isoformat()
                        if clean.fill_ts is not None else None),
            "exit": clean.exit,
            "exit_price": clean.exit_price,
            "exit_ts": (clean.exit_ts.isoformat()
                        if clean.exit_ts is not None else None),
            "r_net": clean.r_net,
            "bars_held": clean.bars_held,
        }


def _r_multiple(px, entry, risk, direction):
    """Finite R or absent: a tiny-risk gap overflowed to -inf."""
    try:
        r = direction * (px - entry) / risk
    except (OverflowError, ZeroDivisionError):
        return None
    f = finite_number(r)
    return round(f, 2) if f is not None else None


def simulate_setup(setup: Setup, as_of: pd.Timestamp,
                   frames: dict[str, pd.DataFrame],
                   forward: pd.DataFrame | None = None,
                   max_bars: int = 96) -> SimulatedOutcome:
    """Simulate one setup forward on its entry timeframe's replayed
    bars.  A long limit fills when a bar's low reaches the entry;
    a short limit fills when a bar's high reaches it.  After the
    fill, the first of stop / first target / expiry wins.  Bars are
    replayed from the setup's formation bar onward (the entry was
    touched then); ``forward`` carries the entry timeframe's bars
    AFTER ``as_of`` so the exit can be observed — the decision
    itself never reads them.  ``r_net`` is the exit's R-multiple
    net of the entry-to-stop distance (the playbook's own
    simulation uses the same geometry).

    Honest accounting: bars_held counts bars actually examined,
    an expiry the data never reached has exit_ts None, and a
    non-finite R is absent — nothing is fabricated to fill the
    record."""
    as_of = to_utc(as_of)

    def _snapshot():
        # The facts the simulation will use, captured plain.
        role_map = setup.role_map
        return (plain_str(setup.state),
                plain_tf(getattr(role_map, "entry_tf", None)),
                to_utc(setup.formed_ts),
                _validate_geometry(setup.direction, setup.entry,
                                   setup.stop, setup.targets))

    # Snapshot-compare around validation: a flipping property
    # (entry validates at 4000, simulates at 3995) is refused,
    # and the simulation below uses only the captured facts,
    # never a later re-read (intel7a TOCTOU).
    try:
        before = _snapshot()
    except Exception:  # noqa: BLE001 - validate names it
        before = None
    validate_setup(setup)  # None/forged/True-direction/NaN stop
    after = _snapshot()
    if before is None or before != after:
        raise ValueError(
            "setup facts changed during validation; refusing "
            "to simulate a flipping setup")
    state, entry_tf, formed, geometry = after
    bars = exact_int(max_bars, 1, 100000)
    if bars is None:
        raise ValueError("max_bars must be an exact count 1..100000")
    max_bars = bars
    frames = plain_dict(frames)
    if frames is None:
        raise ValueError("frames must be a dict of timeframe frames")
    for key in frames:
        # A respelled clock key ("m5" beside "M5") is a
        # second, ambiguous truth for one clock.
        if isinstance(key, str) and plain_tf(key) is None \
                and plain_str(key).strip().upper() in TF_MINUTES:
            raise ValueError(
                f"respelled timeframe frame key {key!r}")
    if entry_tf is None:
        raise ValueError("unknown entry timeframe")
    if state in ("rejected", "invalidated", "expired",
                 "filled", "managed", "closed"):
        # A dead or already-executed setup has no execution
        # left to simulate; recording a fresh outcome for it
        # fabricates a second execution.
        raise ValueError(
            f"setup is {state}; nothing to simulate")
    if formed > as_of:
        # A setup formed after the decision instant cannot be
        # simulated from it — that is lookahead, not a replay.
        raise ValueError(
            f"setup formed {formed} after as_of {as_of}")
    frame = closed_bars(frames.get(entry_tf), entry_tf, as_of)
    # Replay stream = closed bars (to as_of) + forward bars.
    # The bar OPENING at as_of is the first forward bar: it was
    # not closed at the decision instant, so including it is
    # not lookahead — dropping it erased fills/stops in it.
    if forward is None:
        from .data import load_forward
        forward = load_forward(as_of, entry_tf, hours=8.0)
    forward_raw = forward
    if type(forward) is not pd.DataFrame:
        # Junk/subclass forward is not absent data: silently
        # dropping it fabricated an unfilled expiry.
        raise ValueError("forward bars must be a DataFrame")
    if len(forward) and not isinstance(forward.index,
                                        pd.DatetimeIndex):
        raise ValueError("forward bars carry no datetime clock")
    if len(forward) and isinstance(forward.index,
                                    pd.DatetimeIndex) \
            and forward.index.tz is not None \
            and not forward.index.is_monotonic_increasing:
        # A shuffled forward clock evaded the corrupt-bar
        # check below (which needs a monotonic clock) and
        # dropped the whole stream into a fabricated expiry.
        raise ValueError(
            "forward bars are not on a monotonic clock — "
            "outcome cannot be recorded honestly")
    if isinstance(forward, pd.DataFrame) and len(forward) \
            and isinstance(forward.index, pd.DatetimeIndex) \
            and forward.index.has_duplicates:
        # Duplicate forward stamps (two truths for one bar) used
        # to drop the whole forward stream silently and fabricate
        # an expiry (bt6a).
        raise ValueError(
            "forward bars carry duplicate timestamps — "
            "outcome cannot be recorded honestly")
    forward = sound_bars(forward)
    if len(forward):
        # Pre-as_of bars supplied as forward are lookahead into
        # the decision window: absent (the closed frame is
        # their only honest source).
        forward = forward[forward.index >= as_of]
        # A forward bar restating a closed bar with different
        # OHLC is a conflicting duplicate (bt6a): silently
        # keep-first hid which bar actually traded.
        overlap = frame.index.intersection(forward.index)
        if len(overlap):
            cols = ["open", "high", "low", "close"]
            closed_ohlc = frame.loc[overlap, cols]
            forward_ohlc = forward.loc[overlap, cols]
            if not closed_ohlc.equals(forward_ohlc):
                raise ValueError(
                    "forward bars conflict with closed bars at "
                    f"{overlap[0]} — duplicate bar, two truths")
        frame = pd.concat([frame, forward]).sort_index()
        frame = frame[~frame.index.duplicated(keep="first")]
    if entry_tf not in frames and not len(frame):
        raise ValueError(
            f"no {entry_tf} replay data supplied — an outcome "
            "cannot be recorded from no bars")
    # The replay stream must be bars OF the entry clock:
    # 1-minute bars filed as M5, subsecond opens, or a sparse
    # one-bar-a-day clock compress time into fabricated fills.
    replay = frame[frame.index >= formed] if len(frame) else frame
    if len(replay) and grid_defects(replay, entry_tf):
        raise ValueError(
            f"replay bars are not a sound {entry_tf} clock "
            "(off-grid/overlapping/sparse)")
    # A corrupt bar dropped from the replay window compresses
    # time: the stop bar vanishes and the next bar's target
    # pays a fabricated R (intel6a).  Closed part and forward
    # part alike — a known-corrupt bar in the examined horizon
    # is refused, never silently skipped.  (A genuinely missing
    # bar is a market gap; a present-but-corrupt bar is not.)
    horizon_end = formed + pd.Timedelta(
        minutes=TF_MINUTES[entry_tf]) * (2 * max_bars + 1)
    raw_closed = frames.get(entry_tf)
    dropped, _recent = dropped_closed(
        raw_closed, closed_bars(raw_closed, entry_tf, as_of),
        entry_tf, as_of)
    corrupt = [ts for ts in dropped
               if formed <= ts <= horizon_end]
    if isinstance(forward_raw, pd.DataFrame) \
            and isinstance(forward_raw.index, pd.DatetimeIndex) \
            and forward_raw.index.tz is not None \
            and forward_raw.index.is_monotonic_increasing \
            and not forward_raw.index.has_duplicates:
        try:
            fwd_idx = forward_raw.index.tz_convert("UTC")
        except Exception:  # noqa: BLE001
            fwd_idx = None
        if fwd_idx is not None:
            sound_idx = sound_bars(forward_raw).index
            corrupt += [
                ts for ts in fwd_idx.difference(sound_idx)
                if max(formed, as_of) <= ts <= horizon_end]
    # Only a corrupt bar bridged by a later sound replay bar
    # compresses a decision; a corrupt tail with no sound bar
    # after it decides nothing (honest expiry stands).
    corrupt = [ts for ts in corrupt
               if len(replay) and bool(
                   ((replay.index > ts)
                    & (replay.index <= horizon_end)).any())]
    if corrupt:
        raise ValueError(
            f"corrupt {entry_tf} bar(s) dropped in the replay "
            f"window at {corrupt[0]} — time compressed, outcome "
            "cannot be recorded honestly")
    direction, entry, stop, targets = geometry
    if len(frame):
        # Foreign-scale replay bars (FX bars for a gold setup,
        # an epsilon setup on gold bars) mint a fabricated
        # fill/stop R, never an outcome (reader10c).
        window = frame[(frame.index >= formed)
                       & (frame.index <= horizon_end)]
        lo = float(window["low"].min()) if len(window) \
            else float(frame["low"].min())
        hi = float(window["high"].max()) if len(window) \
            else float(frame["high"].max())
        # Per-bar, not just whole-frame extremes: one FX bar
        # inside a gold replay filled and stopped the setup
        # at -389R while the frame extremes looked gold
        # (reader11c).
        # Every print, not only closes: a foreign low/high
        # beside gold closes filled/stopped/targeted the
        # setup at fabricated R (reader12c).
        mixed = len(window) and bool(any(
            ((window[c] < entry / 5)
             | (window[c] > entry * 5)).any()
            for c in ("open", "high", "low", "close")))
        if mixed or hi < entry / 5 or lo > entry * 5:
            raise ValueError(
                "replay bars are at a foreign scale vs the "
                "setup entry — outcome cannot be recorded "
                "honestly")
    # A setup may carry no targets (some detector signals have no
    # pools ahead) — then the exit can only be the stop or expiry;
    # the simulation records that honestly instead of crashing.
    # Targets are nearest-first (validated/sorted), never ignored
    # because a forged order put the far one first.
    target = targets[0] if targets else None
    risk = abs(entry - stop)
    if finite_number(risk) is None or risk <= 0:
        raise ValueError("setup risk distance is not finite positive")

    # Fill: first bar at/after formation whose range touches
    # entry, inside the horizon (max_bars entry bars from
    # formation — an entry touched a year later is a different
    # trade, and a bar beyond the horizon is never examined).
    step = pd.Timedelta(minutes=TF_MINUTES[entry_tf])
    fill_deadline = formed + step * max_bars
    fill_idx = None
    for i, (ts, row) in enumerate(frame.iterrows()):
        if ts < formed:
            continue
        if ts > fill_deadline:
            break
        touched = row["low"] <= entry if direction > 0 \
            else row["high"] >= entry
        if touched:
            fill_idx = i
            break
    if fill_idx is None:
        return SimulatedOutcome(filled=False, fill_price=None,
                                fill_ts=None, exit="expired",
                                exit_price=None, exit_ts=None,
                                r_net=None, bars_held=0)
    fill_ts = frame.index[fill_idx]
    # Fill at the entry level (live parity); a gap through
    # the stop/target exits at the open, so R can exceed
    # the planned -1R / target R — slippage is recorded,
    # never tidied to the level.
    fill_price = entry
    exit_deadline = fill_ts + step * max_bars
    end_idx = fill_idx
    while end_idx < len(frame) \
            and frame.index[end_idx] <= exit_deadline \
            and end_idx - fill_idx <= max_bars:
        end_idx += 1
    for j in range(fill_idx, end_idx):
        ts, row = frame.index[j], frame.iloc[j]
        op = float(row["open"])
        stop_hit = row["low"] <= stop if direction > 0 \
            else row["high"] >= stop
        # Fill-bar target excluded (bt6a, real_trader parity):
        # the favourable extreme may precede the intrabar limit
        # touch, so booking target R on the fill bar fabricates
        # sequence.  Stop on the fill bar still books (conservative).
        target_hit = j > fill_idx and target is not None and (
            row["high"] >= target if direction > 0
            else row["low"] <= target)
        if stop_hit:
            # Gap through the stop (including the fill bar
            # itself gapping through entry AND stop, where
            # j == fill_idx): exit at the open, the first
            # tradable price — worse than -1R, honestly.
            gap = op < stop if direction > 0 else op > stop
            px = op if gap else stop
            return SimulatedOutcome(
                filled=True, fill_price=fill_price, fill_ts=fill_ts,
                exit="stop", exit_price=px, exit_ts=ts,
                r_net=_r_multiple(px, fill_price, risk, direction),
                bars_held=j - fill_idx)
        if target_hit:
            gap = j > fill_idx and (
                op > target if direction > 0 else op < target)
            px = op if gap else target
            return SimulatedOutcome(
                filled=True, fill_price=fill_price, fill_ts=fill_ts,
                exit="target", exit_price=px, exit_ts=ts,
                r_net=_r_multiple(px, fill_price, risk, direction),
                bars_held=j - fill_idx)
    # Expiry: only claim the horizon bar if the data reached it
    # in TIME (a sparse stream reaching max_bars bars a year
    # later never reached the horizon).
    examined = end_idx - 1
    reached = examined > fill_idx and \
        frame.index[examined] >= exit_deadline - step
    return SimulatedOutcome(
        filled=True, fill_price=fill_price, fill_ts=fill_ts,
        exit="expired", exit_price=None,
        exit_ts=frame.index[examined] if reached else None,
        r_net=None, bars_held=max(examined - fill_idx, 0))
