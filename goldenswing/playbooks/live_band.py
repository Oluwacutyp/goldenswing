"""Owner band for the signal_sane-only live gates (round6 slice C).

``signal_sanity.signal_sane`` deliberately invents no band or
score floor — "geometry floors and validated bands stay with
their owners".  The families whose check_live_signal is only
signal_sane never added that owner band, so a scanner regression
minting score 1e9 (score is documented 0-100), atr 0, an epsilon
first target, unsorted targets, an entry 10000 points from the
signal bar, a stop at price 1.0, a future/junk timestamp or an
empty kind sailed through the gate whose job is to catch it.

This is that band, layered after signal_sane by those owners.
Every bound is generous against the families' own emissions
(entry within a fraction of an ATR of the signal bar, risk a
few ATR, scores 0-100, timestamp the signal bar's own): it
refuses corruption, never a legitimate candidate.

Round7 slice A: the band is self-contained on ONE consistent
snapshot (a flipping property answering direction/entry
differently per read minted the opposite trade), and the
shapes round6 left open refuse here — broker stop at price
1.0 (the band never read it), targets as a
dict/generator (iterated keys/values as a ladder), ATR larger
than the price or denormal (every ATR multiple meaningless),
wrong-side invalidation, a numpy/float/future index skipping
the entry-vs-bar and timestamp checks, and a missing frame
skipping them entirely.
"""
from __future__ import annotations

import re

import pandas as pd

from .signal_sanity import (
    bar_index,
    clean_text,
    direction_of,
    fin,
    fin_pos,
    normalize_key,
    snapshot_signal,
    stamp_in_frame,
)

#: A setup kind is an identifier, never prose: every producer
#: stamps its playbook/setup name (snake_case, occasionally a
#: hyphen or an uppercase event tag).  Spaces, slashes, colons,
#: fullwidth respellings and credential assignments are not a
#: kind — they are journal injection / secret labels wearing
#: one (round10).
_KIND_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")

#: Credential-shaped text: a secret label must never ride a
#: kind/factor/context into the journal, alerts or Telegram.
_SECRET_RE = re.compile(
    r"(api[_-]?key|access[_-]?token|auth[_-]?token|"
    r"password|passwd|private[_-]?key|client[_-]?secret|"
    r"authorization|credential|secret[_-]?key)"
    r"\s*[:=]\s*\S+"
    r"|\bbearer\s+[A-Za-z0-9._-]{8,}"
    r"|\bsk-[A-Za-z0-9_-]{8,}"
    r"|\bAKIA[A-Z0-9]{16}\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE)
# Compared against normalize_key output, which folds
# separators/leet away (round10): the folded forms are the
# identities that can actually arrive — underscored-only
# entries never matched (battery59).
_SECRET_KEYS = {
    "apikey", "accesstoken", "authtoken", "token",
    "password", "passwd", "privatekey", "clientsecret",
    "authorization", "credential", "credentials", "secret",
    "secretkey",
}


def kind_ok(value) -> bool:
    """Exact setup-kind identifier (see _KIND_RE)."""
    return type(value) is str and bool(_KIND_RE.match(value))


def secret_text(value) -> bool:
    """True when text carries a credential-shaped label."""
    return type(value) is str and bool(_SECRET_RE.search(value))


def facts_secret_free(value, _budget=None) -> bool:
    """Bounded recursive scan: no secret-labelled key and no
    credential-shaped string anywhere in setup facts.  An
    unbounded/aliased payload is not setup facts either."""
    if _budget is None:
        _budget = [5000]
    _budget[0] -= 1
    if _budget[0] < 0:
        return False
    if type(value) is str:
        return not secret_text(value)
    if isinstance(value, dict):
        if len(value) > 512:
            return False
        for k, v in value.items():
            norm = normalize_key(k) if type(k) is str else None
            if norm in _SECRET_KEYS or secret_text(k) \
                    or not facts_secret_free(v, _budget):
                return False
        return True
    if isinstance(value, (list, tuple, set, frozenset)):
        return len(value) <= 512 and all(
            facts_secret_free(v, _budget) for v in value)
    return True

#: Entry/risk distance from the signal bar, in ATRs.  Own
#: emissions sit within ~1 ATR (entry) / a few ATR (risk);
#: 20 ATR is corruption territory, not a strategy band.
MAX_ENTRY_ATR = 20.0
MAX_RISK_ATR = 20.0
#: Farthest legitimate target, in ATRs.  Structural targets
#: sit a few R (a few ATR) out; 100 ATR is off-scale.
MAX_TARGET_ATR = 100.0


def live_band_ok(signal, ctx) -> tuple[bool, str]:
    """The owner band: documented score range, measured ATR,
    ordered non-epsilon targets, entry/risk reachable from the
    signal bar, timestamp the signal bar's own, readable kind.
    Assumes signal_sane already passed (exact direction/bar,
    finite positive entry/invalidation, targets ahead) — but
    re-derives every fact from one snapshot, so a signal that
    changed between the two gates is judged as it now reads,
    never as the twin sanity approved."""
    snap = snapshot_signal(signal)
    if snap is None:
        return False, "signal answers differently per read"
    score = fin(snap["score"])
    if score is None or not 0.0 <= score <= 100.0:
        return False, "signal score outside documented 0-100"
    atr = fin_pos(snap["atr"])
    if atr is None:
        return False, "signal ATR unmeasured"
    if not kind_ok(snap["kind"]):
        return False, "signal kind unreadable"
    factors = snap["factors"]
    if factors is not None and (
            type(factors) not in (list, tuple)
            or len(factors) > 32
            or not all(clean_text(f, limit=512)
                       and not secret_text(f) for f in factors)):
        return False, "signal factors degenerate"
    if not facts_secret_free(snap["live_context"]):
        return False, "signal facts carry a secret label"
    d = direction_of(snap["direction"])
    entry = fin_pos(snap["entry_ref"])
    invalidation = fin_pos(snap["invalidation"])
    if d == 0 or entry is None or invalidation is None:
        return False, "signal geometry unmeasured"
    if atr > entry or atr <= entry * 1e-9:
        return False, "signal ATR off entry scale"
    risk = (entry - invalidation) * d
    if risk <= entry * 1e-9:
        return False, "signal invalidation wrong side/epsilon"
    if risk > MAX_RISK_ATR * atr:
        return False, "signal risk beyond owner ATR band"
    broker_stop = snap["broker_stop"]
    if broker_stop is not None and fin(broker_stop) != 0.0:
        stop = fin_pos(broker_stop)
        if stop is None or (entry - stop) * d <= entry * 1e-9 \
                or (entry - stop) * d > MAX_RISK_ATR * atr:
            return False, "broker stop beyond owner ATR band"
    targets = snap["targets"]
    if targets is None:
        targets = []
    # Empty targets stay readable: sweep_reversal legitimately
    # emits no liquidity pool ahead (pinned composed canary).
    if type(targets) not in (list, tuple) or len(targets) > 32:
        return False, "signal targets degenerate"
    distances = []
    for target in targets:
        value = fin_pos(target)
        if value is None:
            return False, "epsilon/degenerate target"
        distances.append((value - entry) * d)
    if any(v <= entry * 1e-9 or v > MAX_TARGET_ATR * atr
           or v > entry for v in distances):
        return False, "epsilon/degenerate target"
    if distances != sorted(distances) \
            or len(set(distances)) != len(distances):
        return False, "signal targets not strictly ordered"
    zone = snap["entry_zone"]
    zone_unset = zone is None or (
        type(zone) in (list, tuple) and len(zone) == 2
        and all(fin(z) == 0.0 for z in zone))
    if not zone_unset:
        if type(zone) not in (list, tuple) or len(zone) != 2:
            return False, "signal entry zone degenerate"
        zlo, zhi = fin_pos(zone[0]), fin_pos(zone[1])
        if zlo is None or zhi is None or zlo > zhi \
                or zhi - zlo > entry \
                or max(zlo - entry, entry - zhi, 0.0) > atr:
            # An inverted/foreign zone (silver levels stapled
            # to a gold entry) is not this trade's zone.  The
            # entry itself may sit just outside the setup zone:
            # honest producers enter on the confirmation close
            # beyond the zone edge (sweep_reversal sr_flip,
            # trend_impulse_pullback), within an ATR of it —
            # containment dead-lived their own candidates.
            return False, "signal entry zone degenerate"
    index0 = bar_index(snap["index"])
    sweep = snap["sweep_index"]
    if sweep is not None and (
            bar_index(sweep) is None or index0 is None
            or bar_index(sweep) > index0):
        return False, "signal sweep bar degenerate"
    index = bar_index(snap["index"])
    df = getattr(ctx, "df", None) if ctx is not None else None
    if type(df) is not pd.DataFrame \
            or list(df.columns).count("close") != 1 \
            or len(list(df.columns)) != len(set(df.columns)) \
            or any(normalize_key(col) in (
                "open", "high", "low", "close", "time", "volume")
                and col not in ("open", "high", "low", "close",
                                "time", "volume")
                for col in df.columns):
        # A dict-like/evil frame (lying len/iloc, duplicate
        # close columns) fabricates the signal bar the entry
        # is measured from (round8).  Real ctx frames are
        # plain DataFrames (EngineContext owns one).
        df = None
    if index is None or df is None:
        # No frame = no signal bar to reach from: the entry /
        # timestamp checks are the band, skipping them is the
        # fail-open this module exists to close.
        return False, "signal bar frame absent"
    try:
        n = len(df)
    except Exception:  # noqa: BLE001 - unreadable frame refuses
        return False, "signal bar frame unreadable"
    if index >= n:
        return False, "signal bar beyond available chart state"
    try:
        close = fin_pos(df["close"].iloc[index])
    except Exception:  # noqa: BLE001 - unreadable bar refuses
        close = None
    if close is None:
        return False, "signal bar close unreadable"
    # The signal bar itself must be a possible bar when the
    # frame carries the rest of OHLC: an impossible bar
    # (close outside [low, high]) dressed the entry check.
    cols = list(df.columns)
    if all(cols.count(c) == 1 for c in ("open", "high", "low")):
        try:
            bar = [fin_pos(df[c].iloc[index])
                   for c in ("open", "high", "low")]
        except Exception:  # noqa: BLE001 - unreadable bar
            bar = [None]
        if any(v is None for v in bar) \
                or bar[1] < max(bar[0], close) * (1 - 1e-9) \
                or bar[2] > min(bar[0], close) * (1 + 1e-9):
            return False, "signal bar impossible"
    if abs(entry - close) > MAX_ENTRY_ATR * atr:
        return False, "signal entry far from signal bar"
    stamp = snap["timestamp"]
    # Unstamped stays readable (fvg_midline producer contract);
    # a present stamp must name a bar inside the frame.
    if stamp is not None and not stamp_in_frame(stamp, df):
        return False, "signal timestamp outside frame"
    return True, ""
