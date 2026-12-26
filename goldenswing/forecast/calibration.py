"""Forecast E2 — the large-move objective + LIVE calibration.

E1 journaled the ensemble's forecasts (per-horizon up/dn
PERCENTILE RANKS — a rank of 90 means the model's big-move score
for that direction sits at the 90th percentile of its reference
distribution; it is not a probability and nothing in here ever
treats it as one).  E2 adds the two things E1's records were
missing:

1. **The magnitude read.**  Direction is only half the forecast
   question; the other half is "is a LARGE move coming at all,
   whichever way it breaks?"  Derived per horizon from the same
   ranks: ``move_pressure`` (the stronger direction's rank),
   ``lean`` (up − dn), ``conviction`` (|lean|).  A horizon with
   both ranks low is a forecast of QUIET; one with either rank
   extreme is a forecast of motion.  Journaled as its own block
   so downstream consumers (the judgment evidence feed, E3)
   read magnitude and direction as separate facts.

2. **Live calibration.**  Offline walk-forward calibration
   (evaluate.calibration) describes the TRAINING distribution.
   This book describes the LIVE one: every journaled forecast is
   resolved against the bars that actually followed, under the
   label geometry it was trained on (labels.build_labels — the
   barrier race: fav × ATR reached before adv × ATR), and folded
   into rank bands.  A calibrated ranker shows empirical
   resolution rates that CLIMB with the band and a top band whose
   rate is a multiple of the base rate (lift).  The magnitude
   read calibrates the same way: how often did a clean big move
   (either direction) actually resolve, per move-pressure band?

Pure core: the runner owns cadence, journaling and persistence
calls; everything here is a function of its inputs.

F1 (2026-11-03) extends resolution: :func:`realized_outcomes`
captures the realized endpoint return and excursions per horizon
alongside the barrier-race outcome, and the state gains a bounded
``samples`` ring (one entry per resolved forecast-horizon) — the
conditioning pool the outlook (forecast/outlook.py) estimates
from, and the raw material F3 scores the outlook against.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..state_io import (
    _key_dress_criticals,
    _key_identity,
    atomic_write_json,
    loads_state_json,
    quarantine,
    read_state_text,
)
from ._guard import (
    _numeric_array,
    class_labels,
    count,
    descriptor_claim,
    fin,
    fold_text,
    frame_arrays,
    label01,
    label_array,
    metric_norm,
    pos_int,
    prob_array,
    rank100,
    restore_modules,
    snapshot_modules,
    stored_list,
    stored_str,
    text_variants,
    tz_ok,
)
from .governance import (
    _DISSENT_RE,
    _bare_secret15,
    _credential_key,
    _dissent_phrase_shaped,
    _dissent_shaped,
    _duplicate_dissent15,
    _forged15,
    _honest_key,
    _key_matches,
    _map_items15,
    _nested_dissent,
    _secret_shaped,
    _stored_map15,
    _stored_seq15,
    _variants15,
)
from .labels import (
    HORIZONS,
    _auth_stem16,
    _birth_plains16,
    _compact16,
    _dissent16,
    _honest16,
    _nested_dissent16,
    _plains16,
    _secret16,
    _secret_label16,
    _whole_identities16,
    build_labels_for_horizon,
    spec_for,
)


def _respells_field(key, known) -> bool:
    """A key that respells a known field without being it —
    NFKC, homoglyph, leet, and encoded spellings alike
    (round9, shared with the governance gate check)."""
    return type(key) is str and key not in known and (
        _key_matches(key, {metric_norm(k) for k in known})
        or bool(_whole_identities16(key) & {
            _compact16(k) for k in known}))


def _phrase_dissent(value) -> bool:
    """Plain-English verdict dissent only (b79c), in any
    dress (round13): encoded/spaced/homoglyph FAIL is the
    FAIL statement.  A secret-shaped string beside a
    calibration sample / pending entry / outcome is NOT a
    second statement of the evidence: its remedy is
    redaction at strip time (round9), and dropping the
    honest sample whole for a secret in its note erased
    resolved evidence.  The governance gate keeps the
    wider _dissent_shaped (secret beside PASS facts blocks
    promotion); a FAIL / blocked / shadow-only phrase here
    still dissents."""
    if type(value) is str and _dissent16(value, {
            "down", "dn", "up", "fail", "blocked",
            "future", "bias", "label", "target",
            "outcome", "shadow", "halted", "direction",
            "long", "short", "bullish", "bearish",
            "southbound", "northbound"}):
        return True
    return _dissent_phrase_shaped(value)


def _nested_phrase_dissent(value, known_norm, depth=0) -> bool:
    """_nested_dissent with phrase-only scalar dissent:
    verdict/metric/credential keys and container dress in a
    wrapper still dissent, a secret-shaped leaf is redacted,
    never dissent."""
    return _nested_dissent(value, known_norm, depth,
                           _phrase_only=True) or (
        depth == 0 and type(value) is not str
        and _nested_dissent16(value, {
            "down", "dn", "fail", "blocked", "future",
            "bias", "label", "target", "outcome"}))


# Direction dressed dissent (round14): a bias/lean/side/
# signal key, an encoded direction key (rot13/base64/
# homoglyph), an affix twin (usd_up / up_pct), or a plain/
# encoded direction VALUE in a note is a second statement
# of direction beside the exact ranks/outcome the read
# took.  Registry/playbook names (diamond_dn,
# bearish_engulfing_h1) and honest session/pin/token names
# are bookkeeping, not direction statements.
_DIRECTION_NORMS = frozenset({
    "direction", "bias", "lean", "side", "signal", "stance",
    "long", "short", "bullish", "bearish", "upside",
    "downside", "down", "up", "dn", "northbound",
    "southbound", "tanking", "soaring", "goingdown",
    "goingup", "buy", "sell", "longside", "shortside",
    "downtrend", "uptrend",
})


def _alnum_norm(text) -> str:
    if type(text) is not str:
        return ""
    return "".join(
        ch for ch in fold_text(text).casefold() if ch.isalnum())


def _direction_key(key) -> bool:
    if type(key) is not str or _honest_key(key) \
            or _honest16(key):
        return False
    if _auth_stem16(key) or _secret_label16(key) or (
            _whole_identities16(key) & _DIRECTION_NORMS):
        return True
    if _alnum_norm(key) in _DIRECTION_NORMS:
        return True
    if any(_alnum_norm(v) in _DIRECTION_NORMS
           for v in text_variants(key) | _variants15(key)):
        return True
    import re as _re
    spaced = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ",
                     fold_text(key))
    tokens = [t for t in _re.split(
        r"[^A-Za-z0-9]+", spaced.lower()) if t]
    direction = {"up", "dn", "down", "long", "short"}
    affix = {"usd", "xau", "gold", "ens", "rank", "prob",
             "probability", "y", "large", "pct", "percent",
             "value", "score", "side"}
    return bool(set(tokens) & direction) and all(
        t in direction or t in affix for t in tokens) \
        and len(tokens) > 1


def _direction_value(value, depth=0) -> bool:
    if depth > 4:
        return True
    if type(value) is str:
        if _forged15(value) or _dissent16(value, {
                "down", "dn", "up", "fail", "blocked",
                "future", "bias", "direction", "label",
                "target", "outcome"}):
            return True
        if any(_alnum_norm(v) in _DIRECTION_NORMS
               for v in text_variants(value)
               | _variants15(value)):
            return True
        import re as _re
        tokens = [t for t in _re.split(
            r"[^A-Za-z]+", fold_text(value).lower()) if t]
        return len(tokens) <= 4 and bool(
            set(tokens) & {"down", "up", "long", "short",
                           "bullish", "bearish",
                           "southbound", "northbound"})
    items = _map_items15(value)
    if items is not None:
        if _duplicate_dissent15(items):
            return True
        return any(
            (_direction_key(k) or _forged15(k)
             or _auth_stem16(k) or _secret_label16(k))
            and _map_items15(v) is None
            or _direction_value(v, depth + 1)
            for k, v in items)
    if isinstance(value, dict):
        return True
    seq = _stored_seq15(value)
    if seq is not None:
        return any(_direction_value(v, depth + 1)
                   for v in seq)
    return False


_HORIZON_WORDS = {
    "twelve": 12, "twentyfour": 24, "seventytwo": 72,
    "oneweek": 168, "twoweeks": 360,
}
_HORIZON_TAGS = {"12h": 12, "24h": 24, "1d": 24, "72h": 72,
                 "3d": 72, "168h": 168, "1w": 168,
                 "360h": 360, "2w": 360}


def _dressed_horizon(key) -> int | None:
    """A registered horizon in dress (round14): base64/hex/
    fullwidth/tag/word spelling beside the canonical key is
    the same horizon stated again, never decoration the
    read drops.  Canonical keys return None here."""
    from decimal import Decimal as _Dec
    from fractions import Fraction as _Frac
    if type(key) in (_Dec, _Frac):
        return int(key) if key == int(key) \
            and int(key) in HORIZONS else None
    if type(key) is float:
        return int(key) if key == int(key) \
            and int(key) in HORIZONS else None
    plain = stored_str(key)
    if plain is None:
        return None
    if _canon_horizon(plain) is not None \
            and plain == str(_canon_horizon(plain)):
        return None
    norm = _alnum_norm(plain)
    if norm in _HORIZON_TAGS:
        return _HORIZON_TAGS[norm]
    if norm in _HORIZON_WORDS:
        return _HORIZON_WORDS[norm]
    if norm.isdigit() and int(norm) in HORIZONS:
        return int(norm)
    # Exact birth identity first: transform neighbours of
    # a dressed horizon (a85 "1,J" -> caesar neighbours)
    # must not state a different registered clock.
    exact = {_compact16(x) for x in _birth_plains16(plain)} & {
        str(h) for h in HORIZONS}
    if exact:
        return int(min(exact, key=int))
    for variant in text_variants(plain) | _variants15(plain):
        vnorm = _alnum_norm(variant)
        if vnorm in _HORIZON_WORDS:
            return _HORIZON_WORDS[vnorm]
        if vnorm in _HORIZON_TAGS:
            return _HORIZON_TAGS[vnorm]
        if vnorm.isdigit() and int(vnorm) in HORIZONS:
            return int(vnorm)
    # Birth dress (round16): a base85/uu/morse/punycode/
    # caesar/NATO/braille/double-dressed registered
    # horizon beside the canonical key is the same clock.
    birth = _whole_identities16(plain) & {
        str(h) for h in HORIZONS}
    if len(birth) == 1:
        return int(min(birth, key=int))
    # Short hex dress ("3234" = "24") the token decoder's
    # length floor dropped.
    text = plain.strip()
    if len(text) >= 4 and len(text) % 2 == 0 and all(
            ch in "0123456789abcdefABCDEF" for ch in text):
        try:
            decoded = bytes.fromhex(text).decode("ascii")
        except Exception:  # noqa: BLE001 — not hex dress
            decoded = ""
        if decoded.isdigit() and int(decoded) in HORIZONS:
            return int(decoded)
    return None


def _block_dissent(block, known) -> bool:
    """Nested-wrapper / plain-phrase dissent in a block
    (round12): ``meta={"up": 10}`` beside stated ranks, or a
    note spelling FAIL, is a second statement.  Honest
    session/pin/token/sweep/target names survive."""
    items = _map_items15(block)
    if items is None or _duplicate_dissent15(items):
        return True
    known_norm = {metric_norm(k) for k in known}
    for key, value in items:
        if type(key) is str and key in known:
            continue
        if type(key) is not str:
            return True
        if _credential_key(key) or _forged15(key) \
                or _phrase_dissent(key) \
                or _respells_field(key, known) \
                or _direction_key(key) \
                or _auth_stem16(key) \
                or _secret_label16(key):
            return True
        if _honest_key(key) and _map_items15(value) is None \
                and _stored_seq15(value) is None:
            if _phrase_dissent(value) or _nested_phrase_dissent(
                    value, known_norm) \
                    or _direction_value(value):
                return True
            continue
        if _nested_phrase_dissent(value, known_norm) \
                or _direction_value(value):
            return True
    return False

#: Percentile-rank bands for calibration.  Edges follow the
#: alerting threshold (80) so the band the desk actually acts on
#: is measured on its own.
RANK_BANDS: tuple[tuple[float, float, str], ...] = (
    (0.0, 50.0, "0-50"),
    (50.0, 65.0, "50-65"),
    (65.0, 80.0, "65-80"),
    (80.0, 90.0, "80-90"),
    (90.0, 101.0, "90+"),
)


_RANK_BANDS_FROZEN = RANK_BANDS


def band_for_rank(rank: float) -> str | None:
    """The calibration band a percentile rank falls in
    (None for non-finite ranks — an unscored direction is not
    evidence and is never bucketed)."""
    r = rank100(rank)
    if r is None or RANK_BANDS != _RANK_BANDS_FROZEN:
        # A rebound band table is not the predeclared bands
        # (round12 callback dress): unscored, never re-banded.
        return None
    for lo, hi, name in RANK_BANDS:
        if lo <= r < hi:
            return name
    return None


def _canon_horizon(key) -> int | None:
    """Registered horizon under its canonical key only, read
    from stored text: "024"/fullwidth/Arabic digits and a
    str subclass whose isdigit/__eq__ lie are aliases, never
    the registered horizon (and never a crash)."""
    h = pos_int(key)
    if h is None:
        plain = stored_str(key)
        if plain is not None and len(plain) <= 4 \
                and plain.isascii() and plain.isdigit() \
                and str(int(plain)) == plain:
            h = int(plain)
    return h if h in HORIZONS else None


def _contradictory_horizons(horizons: dict) -> set:
    """Registered horizons stated more than once (int/str
    keys) with contradictory rank pairs (round9).  First-wins
    by dict order let the forger choose the statement."""
    stated: dict[int, set] = {}
    for key, pair in (_map_items15(horizons) or []):
        horizon = _canon_horizon(key)
        if horizon is None:
            continue
        snap = _stored_map15(pair) or {}
        stated.setdefault(horizon, set()).add(
            (rank100(snap.get("up")), rank100(snap.get("dn"))))
    return {h for h, values in stated.items() if len(values) > 1}


def magnitude_block(horizons: dict) -> dict[str, dict[str, Any]]:
    """The large-move read, per horizon, from up/dn ranks.

    ``horizons`` is the journaled shape ``{str(h): {"up": r,
    "dn": r}}``.  Non-finite ranks stay visible as None — a
    horizon the ensemble could not score is reported unscored,
    never as quiet."""
    out: dict[str, dict[str, Any]] = {}
    horizon_items = _map_items15(horizons)
    if horizon_items is None:
        return out
    # One horizon stated twice (int and str keys) with
    # contradictory ranks read whichever statement dict
    # order put first (round9): contradictory duplicates are
    # unscored, identical duplicates are one statement.
    statements: dict[int, list] = {}
    dressed: set[int] = set()
    poison_all = any(
        type(key) is str and _canon_horizon(key) is None
        and _dressed_horizon(key) is None and (
            _auth_stem16(key) or _secret_label16(key)
            or _dissent16(key, {
                "down", "fail", "blocked", "future",
                "bias", "direction"}))
        for key, _pair in horizon_items)
    for key, pair in horizon_items:
        # Registered horizons under canonical keys only:
        # alias keys ("024"/24.9/999) minted extra magnitude
        # reads beside the real one.  A dressed twin of a
        # registered horizon (round14) poisons that horizon:
        # it is the same clock stated again in dress.
        horizon = _canon_horizon(key)
        if horizon is None:
            twin = _dressed_horizon(key)
            if twin is not None:
                dressed.add(twin)
            continue
        statements.setdefault(horizon, []).append(pair)
    for horizon in dressed:
        statements.setdefault(horizon, [])
    for horizon, pairs in statements.items():
        key = horizon
        if horizon in dressed or not pairs or poison_all:
            out[str(key)] = {
                "move_pressure": None, "lean": None,
                "conviction": None, "side": None}
            continue
        pair = _stored_map15(pairs[0]) or {}
        stated = {
            (rank100((_stored_map15(p) or {}).get("up")),
             rank100((_stored_map15(p) or {}).get("dn")))
            for p in pairs}
        if len(stated) > 1:
            out[str(key)] = {
                "move_pressure": None, "lean": None,
                "conviction": None, "side": None}
            continue
        if any(_block_dissent(p, ("up", "dn"))
                for p in pairs):
            # A respelled rank sibling ("UP": 99 beside
            # up=50) is a second statement of the rank the
            # read never took (round7): unscored, not quiet.
            out[str(key)] = {
                "move_pressure": None, "lean": None,
                "conviction": None, "side": None}
            continue
        up_v, dn_v = rank100(pair.get("up")), rank100(pair.get("dn"))
        up_f = up_v if up_v is not None else float("nan")
        dn_f = dn_v if dn_v is not None else float("nan")
        if math.isfinite(up_f) and math.isfinite(dn_f):
            lean = up_f - dn_f
            out[str(key)] = {
                "move_pressure": max(up_f, dn_f),
                "lean": round(lean, 2),
                "conviction": round(abs(lean), 2),
                "side": "up" if lean > 0 else (
                    "dn" if lean < 0 else "flat"),
            }
        elif math.isfinite(up_f) or math.isfinite(dn_f):
            only = up_f if math.isfinite(up_f) else dn_f
            out[str(key)] = {
                "move_pressure": only,
                "lean": None, "conviction": None,
                "side": "up" if math.isfinite(up_f) else "dn",
            }
        else:
            out[str(key)] = {
                "move_pressure": None, "lean": None,
                "conviction": None, "side": None,
            }
    return out


def _bar_position(record: dict, h1: pd.DataFrame) -> int | None:
    """The forecast bar's position in the frame (None when the
    bar is not in the frame at all). Shared by the label
    resolution and the F1 realized-outcome capture so both read
    the same windows. Duplicate stamps resolve to the FIRST
    occurrence — the bar the forecast was made on; the last
    duplicate's window is a later bar's outcome. An unparseable
    or timezone-mismatched stamp is absent, never a crash."""
    record = _stored_map15(record)
    if record is None or h1 is None \
            or type(h1) is not pd.DataFrame:
        # Exact frame only (round7): a subclass whose index
        # flips between position lookup and window read
        # resolves a different bar than it stated.
        return None
    bar_time = record.get("bar_time")
    if bar_time is None or isinstance(
            bar_time, (bool, int, float, np.integer,
                       np.floating)):
        return None
    plain = stored_str(bar_time)
    if plain is None and not tz_ok(
            getattr(bar_time, "tzinfo", None)):
        # Evil tzinfo (round13): one offset to the guard,
        # another to the window read.
        return None
    if plain is None:
        # Exact stamp types only (round8, as stamps_sane):
        # a datetime subclass / claim object pd.Timestamp
        # parses through its hooks states a bar nothing
        # stored.
        import datetime as _dt
        if type(bar_time) not in (_dt.datetime, _dt.date,
                                  pd.Timestamp, np.datetime64):
            return None
    try:
        ts = pd.Timestamp(
            plain if plain is not None else bar_time)
    except Exception:  # noqa: BLE001 — absent stamp
        return None
    index = h1.index
    if pd.isna(ts) or not isinstance(index, pd.DatetimeIndex):
        return None
    if index.hasnans or not index.is_monotonic_increasing:
        # A shuffled/reversed frame's "future window" is past
        # bars: no outcome is minted from broken chronology.
        return None
    if (index.tz is None) != (ts.tzinfo is None):
        return None
    loc = index.get_loc(ts) if ts in index else None
    if loc is None:
        return None
    if isinstance(loc, (int, np.integer)):
        return int(loc)
    # Duplicated stamp: boolean mask / slice — first occurrence.
    if isinstance(loc, slice):
        return int(loc.start)
    return int(np.flatnonzero(np.asarray(loc))[0])


def resolve_record(record: dict, h1: pd.DataFrame,
                   atr_values: np.ndarray, *,
                   skip: tuple = ()) -> dict | None:
    """Resolve a journaled forecast against realized H1 bars.

    Returns None when the forecast's bar is not in the frame at
    all (the caller decides whether it fell out of the live
    window).  Otherwise returns ``{horizon: {"y_up": 0/1,
    "y_dn": 0/1}}`` for every horizon whose full label window
    has elapsed, plus ``{"void": [horizons]}`` for horizons whose
    label is unknowable (non-finite ATR at the forecast bar —
    the training pipeline calls those unknown too, never 0).
    Horizons still inside their window are simply absent.

    D7: ``skip`` names horizons already resolved (the caller's
    ``resolved`` list) — their labels are not rebuilt every
    cycle; the calibration cycle resolves 400 pending entries an
    hour and was rebuilding every elapsed horizon of every entry
    on every pass."""
    record = _stored_map15(record) or {}
    pos = _bar_position(record, h1)
    horizons = _stored_map15(record.get("horizons")) or {}
    if pos is None:
        # Broken chronology with the bar present is void (the
        # outcome is unknowable), not "fell out of window".
        if isinstance(
                getattr(h1, "index", None), pd.DatetimeIndex) \
                and not h1.index.is_monotonic_increasing:
            void0 = sorted({
                h for h in (_canon_horizon(k) for k in horizons)
                if h is not None})
            return {"void": void0} if void0 else {}
        return None

    skip_items = _stored_seq15(skip)
    skip_bad = skip_items is None or any(
        _canon_horizon(s) is None for s in skip_items)
    if skip_bad and (skip_items
                     or _stored_seq15(skip) is None):
        # A dressed/malformed skip statement (round14: a
        # dict/generator/"24h" skip) is ambiguous identity:
        # void every stated horizon, never resolve a horizon
        # the caller said was already resolved.
        void_all = sorted({
            h for h in (_canon_horizon(k) for k in horizons)
            if h is not None})
        return {"void": void_all} if void_all else {}
    skip_keys = {str(h) for h in (
        _canon_horizon(s) for s in (skip_items or []))
        if h is not None}
    # Bool/string ATR coerced under dtype=float (True->1.0,
    # "1"->1.0) and minted label wins at a fabricated scale;
    # the numeric seam maps them to absent (void).
    atr_arr = _numeric_array(atr_values)
    if atr_arr.shape != (len(h1),):
        # Misaligned ATR labels the wrong bars: void, never guess.
        void_all = sorted({
            h for h in (_canon_horizon(k) for k in horizons)
            if h is not None})
        return {"void": void_all} if void_all else {}
    out: dict[str, Any] = {}
    void: list[int] = []
    seen_h: set[int] = set()
    contradictory = _contradictory_horizons(
        record.get("horizons")) | {
        h for h in (_dressed_horizon(k) for k, _v in (
            _map_items15(record.get("horizons")) or []))
        if h is not None}
    for key in [k for k, _v in (_map_items15(record.get("horizons")) or [])]:
        # Exact horizon keys only: int(24.9)/int(True)/"024"
        # fabricated a registered horizon.
        horizon = _canon_horizon(key)
        if horizon is None or horizon in seen_h \
                or str(horizon) in skip_keys:
            continue
        seen_h.add(horizon)
        if horizon in contradictory:
            void.append(horizon)
            continue
        try:
            spec_for(horizon)
        except KeyError:
            continue  # unregistered geometry: never labelled ad hoc
        if pos + horizon >= len(h1):
            continue  # window still open
        start = max(0, pos - 2)
        end = pos + horizon + 1
        frame = h1.iloc[start:end]
        atr_slice = atr_arr[start:end]
        labels = build_labels_for_horizon(frame, atr_slice, horizon)
        row = labels.iloc[pos - start]
        if not np.isfinite(row["y_up"]) \
                or not np.isfinite(row["y_dn"]):
            void.append(horizon)
            continue
        out[str(horizon)] = {"y_up": int(row["y_up"]),
                             "y_dn": int(row["y_dn"])}
    if void:
        out["void"] = void
    return out


#: Cap on the resolved-sample ring in the calibration state —
#: the F1 outlook's conditioning pool.  Bounded so the state
#: file stays small; the oldest samples age out first.
SAMPLE_RING_CAP = 1500


# ------------------------------------------------- probability calibration
# Audit P5 fix: the gate measures ECE on the ensemble's raw mean
# probabilities, and the raw ensemble is systematically
# overconfident (ECE 0.111 on the holdout — the middle bins read
# ~0.1 above their hit rate). The rank-band book above is NOT a
# probability calibrator. Platt scaling (logistic regression on
# the log-odds of the raw probability) is the calibrator, fitted
# on FORWARD out-of-fold probs from the TRAIN rows only — never
# the holdout, never the rows the models themselves trained on
# (see mtf._forward_oof_probs). Platt is monotonic, so the live
# percentile ranks it feeds are unchanged.

def fit_platt_calibrator(probs, labels):
    """Fit a Platt calibrator: logistic regression on the log-odds
    of the raw probability. Returns the fitted classifier.

    Raises ValueError when the labels carry a single class or
    fewer than 20 usable rows — a calibrator cannot be fitted
    from one outcome or from nothing."""
    from sklearn.linear_model import LogisticRegression

    if type(probs) is pd.Series and type(labels) is pd.Series \
            and not probs.index.equals(labels.index):
        # Positional pairing of differently-indexed series
        # fits probs against other rows' labels (round8).
        raise ValueError(
            "cannot fit Platt calibrator: probs/labels indexes "
            "do not agree")
    if _stored_seq15(probs) is not None:
        probs = _stored_seq15(probs)
    if _stored_seq15(labels) is not None:
        labels = _stored_seq15(labels)
    p = prob_array(probs)
    y = label_array(labels)
    if p.ndim != 1 or y.ndim != 1:
        raise ValueError(
            "cannot fit Platt calibrator: probs/labels must be "
            "1-D series, not matrices")
    if len(p) != len(y):
        raise ValueError(
            "cannot fit Platt calibrator: probs/labels misaligned")
    mask = np.isfinite(p) & np.isfinite(y)
    p, y = p[mask], y[mask]
    if len(np.unique(y)) < 2:
        raise ValueError(
            "cannot fit Platt calibrator: labels carry a single "
            "class")
    if len(p) < 20:
        raise ValueError(
            f"cannot fit Platt calibrator: only {len(p)} usable "
            "rows")
    clipped = np.clip(p, 1e-6, 1 - 1e-6)
    logit = np.log(clipped / (1 - clipped)).reshape(-1, 1)
    clf = LogisticRegression(C=1.0, max_iter=1000)
    # y is validated {0, 1} above; fit on INT labels so
    # classes_ is [0, 1], not the float [0., 1.] the exact-int
    # class guard refused (apply read its own calibrator as
    # forged and stated NaN for every row).
    clf.fit(logit, y.astype(int))
    return clf


def apply_platt_calibrator(calibrator, probs):
    """Map raw probabilities through a fitted Platt calibrator.

    Output is clipped to [0.01, 0.99]: a calibrated probability
    is never stated as certain."""
    if _stored_seq15(probs) is not None:
        probs = _stored_seq15(probs)
    p = prob_array(probs)
    out = np.full(len(p), np.nan)
    ok = np.isfinite(p)
    if not ok.any():
        return out
    def _class_descriptor(name):
        for klass in type(calibrator).__mro__:
            if name in klass.__dict__:
                attr = klass.__dict__[name]
                if not hasattr(type(attr), "__get__") or \
                        isinstance(attr, (
                            type(lambda: None),
                            classmethod, staticmethod)):
                    return False
                fget = getattr(attr, "fget", None)
                if fget is not None and getattr(
                        fget, "__module__", "").split(
                        ".")[0] == "sklearn":
                    return False
                return type(attr).__module__.split(
                    ".")[0] != "sklearn"
        return False
    if descriptor_claim(calibrator, "classes_") \
            or descriptor_claim(calibrator, "predict_proba") \
            or _class_descriptor("classes_") \
            or _class_descriptor("predict_proba"):
        # A flipping property stated classes_/predict_proba
        # to the guard and another to the caller (round7).
        return out
    # Corrupt probabilities are absent: predict_proba on a
    # NaN logit raised in sklearn, crashing the live caller
    # instead of stating nothing for that row.
    clipped = np.clip(p[ok], 1e-6, 1 - 1e-6)
    logit = np.log(clipped / (1 - clipped)).reshape(-1, 1)
    # Snapshot the label order BEFORE the callback (round9):
    # a predict_proba that swaps classes_ mid-call inverted
    # every stated probability when the order was read after.
    classes = class_labels(
        getattr(calibrator, "classes_", None))
    # Callback dress (round12): predict_proba is external
    # code; clearing/rebinding a forecast vocabulary during
    # it must not change any verdict stated after it.
    import sys as _sys
    _snap = snapshot_modules([
        name for name in _sys.modules
        if name.startswith("goldenswing.forecast")])
    try:
        # Stored elements only (round7): evil-element rows
        # claimed a distribution over stored [0.99, 0.99],
        # masked rows read their hidden values.  The method
        # is fetched once — a second fetch is a second
        # statement.
        predict = calibrator.predict_proba
        stated = predict(logit)
        raw = _numeric_array(stated)
        # Fraction/Decimal hair rows (round14): a row
        # summing to 1+hair in exact arithmetic rounded to
        # a distribution in float64 and stated its column.
        from decimal import Decimal as _Dec
        from fractions import Fraction as _Frac
        rows = stored_list(stated)
        if rows is not None:
            for row in rows:
                cells = stored_list(row)
                if cells is not None and any(
                        type(c) in (_Dec, _Frac)
                        for c in cells):
                    exact = [_Frac(c) if type(c) in (
                        _Dec, _Frac) else None
                        for c in cells]
                    if any(e is None or e < 0 or e > 1
                           for e in exact) or sum(
                            exact, _Frac(0)) != 1:
                        return out
    except Exception:  # noqa: BLE001 — absent, never a crash
        return out
    finally:
        restore_modules(_snap)
    if class_labels(getattr(calibrator, "classes_", None)) \
            != classes:
        return out
    # Stored labels normalized: a calibrator fitted before the
    # int-label fit (or by any float-label path) carries
    # classes_ [0., 1.] and is still the honest calibrator;
    # bool/str/lying-subclass classes normalize to None.
    # No classes_ stated is no label order (round8): the
    # [0, 1] default fabricated which column was up.
    # Bool/string proba coerced under dtype=float (True->1.0
    # clipped to a stated 0.99); extra columns / rows not
    # summing to 1 / duplicate or bool classes are a forged
    # calibrator, not a probability.
    if classes is None or raw.ndim != 2 \
            or len(raw) != int(ok.sum()) \
            or raw.shape[1] != len(classes) \
            or sorted(classes) != [0, 1]:
        return out
    proba = raw
    if not np.all(np.isfinite(proba)) \
            or np.any(proba < 0.0) or np.any(proba > 1.0) \
            or np.any(np.abs(proba.sum(axis=1) - 1.0) > 1e-4):
        return out
    out[ok] = np.clip(
        prob_array(proba[:, classes.index(1)]), 0.01, 0.99)
    return out


def realized_outcomes(record: dict, h1: pd.DataFrame) -> dict:
    """F1: realized endpoint return + excursions per horizon for
    a journaled forecast — the resolution side of the outlook.

    Same windows :func:`resolve_record` labels.  Returns
    ``{str(h): {"ret_pct": float, "run_up": float, "run_dn":
    float}}`` for every registered horizon whose full window has
    elapsed: ``ret_pct`` is the endpoint return % (close[t+h] vs
    close[t]); ``run_up`` = max high in the window − close[t]
    and ``run_dn`` = close[t] − min low in the window — the two
    direction-neutral excursion primitives from which F3 derives
    direction-relative favourable/adverse and scores point
    error, interval coverage and excursion quality against the
    journaled outlook.  Horizons still inside their window are
    absent; an unknown bar returns {}."""
    pos = _bar_position(record, h1)
    if pos is None:
        return {}
    arrays, sound = frame_arrays(h1)
    if arrays is None or not sound[pos]:
        return {}
    close, high, low = arrays["close"], arrays["high"], arrays["low"]
    # Same tape discipline as labels (round14): a foreign-
    # scale (EUR/BTC) or dense-copy minute tape states no
    # gold H1 outcome, however sound its bars look.
    finite_close = close[np.isfinite(close)]
    if len(finite_close) and not 50.0 <= float(
            np.median(finite_close)) <= 20000.0:
        return {}
    index = h1.index
    if isinstance(index, pd.DatetimeIndex) and len(index) > 2:
        gaps = np.diff(index.as_unit('ns').asi8) / 1e9
        median_gap = float(np.median(gaps))
        if median_gap < 3300.0 or median_gap > 4 * 3600.0 \
                or float(np.mean(gaps < 3300.0)) > 0.02:
            return {}
    ref = close[pos]
    out: dict[str, Any] = {}
    record = _stored_map15(record) or {}
    seen_h: set[int] = set()
    contradictory = _contradictory_horizons(
        record.get("horizons")) | {
        h for h in (_dressed_horizon(k) for k, _v in (
            _map_items15(record.get("horizons")) or []))
        if h is not None}
    for key in [k for k, _v in (_map_items15(record.get("horizons")) or [])]:
        # Canonical horizon keys only: "024"/fullwidth digits
        # respelled a registered horizon and duplicate aliases
        # overwrote the first statement.
        horizon = _canon_horizon(key)
        if horizon is None or horizon in seen_h \
                or horizon in contradictory:
            continue
        seen_h.add(horizon)
        try:
            spec_for(horizon)
        except KeyError:
            continue  # unregistered geometry: never measured ad hoc
        if pos + horizon >= len(h1):
            continue  # window still open
        if not sound[pos + 1: pos + horizon + 1].all():
            continue  # corrupt bar in window: outcome unknown
        window_hi = high[pos + 1: pos + horizon + 1]
        window_lo = low[pos + 1: pos + horizon + 1]
        end_close = close[pos + horizon]
        ret_pct = fin((end_close / ref - 1.0) * 100.0)
        # Excursions are magnitudes (round7): a window that
        # never traded above the reference has run_up 0, not
        # a negative run — outlook/trained clip at 0 and
        # load_state/validation treat runs as >= 0, so the
        # negative primitive was dropped/graded as corrupt
        # downstream instead of stating no excursion.
        run_up = fin(max(0.0, window_hi.max() - ref))
        run_dn = fin(max(0.0, ref - window_lo.min()))
        if ret_pct is None or run_up is None or run_dn is None:
            continue  # overflow outcome is unknown, never inf
        out[str(horizon)] = {
            "ret_pct": round(ret_pct, 4),
            "run_up": round(run_up, 2),
            "run_dn": round(run_dn, 2),
        }
    return out


def _subset(band_slots: list[dict], base: dict,
            hit_key: str) -> bool:
    """Bands folded from a base cannot exceed it: pooled band
    n/hits within the base, and the unbanded remainder's hits
    within the remainder's n."""
    band_n = sum(s["n"] for s in band_slots)
    band_hits = sum(s[hit_key] for s in band_slots)
    return (band_n <= base["n"] and band_hits <= base[hit_key]
            and base[hit_key] - band_hits <= base["n"] - band_n)


class CalibrationBook:
    """Rank-band calibration over resolved live forecasts.

    Plain-dict backed (JSON-serializable) so the runner can
    persist it inside its state file verbatim."""

    def __init__(self, data: dict | None = None) -> None:
        # Persisted book data is untrusted after a crash/older
        # build: a list/string store used to crash view()/add()
        # far from the load.  Keep only well-shaped slots AND
        # cross-slot-consistent evidence (slice B): bands are a
        # SUBSET of their base (sum of band n/hits cannot exceed
        # the base they were folded from), hits/moves are counts
        # (a fractional 9.5 hits is forged), a band's mean rank
        # lies inside its band, horizons are registered, and
        # when all three bases are present they count the same
        # resolutions with moves == up hits + dn hits (the
        # barrier race is mutually exclusive — y_up and y_dn
        # cannot both resolve 1).  Inconsistent evidence drops
        # fail-closed; it never prints into the trust feed.
        clean: dict[str, Any] = {
            "dir": {}, "mag": {}, "base_dir": {}, "base_mag": {},
            # Resolved (bar, horizon) statements already
            # folded (round9): replaying one resolution
            # minted calibration counts from a single bar.
            "seen": []}
        data = _stored_map15(data)
        if data is None:
            self.data = clean
            return
        # Canonical identity only (round10): the writer
        # stores ``<bar_ns>|<registered horizon>`` in a
        # list.  A respelled entry (``0<ns>|24``, ``<ns>|024``)
        # never matched the replay check it claimed to
        # guard, and an impossible one (unregistered
        # horizon, negative bar) is not identity at all.
        # Set/tuple containers state the same entries.
        seen_value = data.get("seen")
        seen_raw = _stored_seq15(seen_value)
        canonical_seen = []
        for s in seen_raw or []:
            if type(s) is str and not (
                    s.count("|") == 1
                    and s.split("|")[0].isdigit()
                    and len(s.split("|")[0]) >= 10
                    and s.split("|")[1].isdigit()
                    and int(s.split("|")[1]) in HORIZONS):
                # Birth-dressed seen identity is the same
                # resolved bar (round16 dedupe).
                for plain in sorted(_birth_plains16(s)) \
                        + sorted(_plains16(s)):
                    if plain.isdigit() and len(plain) >= 12:
                        # NATO/morse digit spelling drops
                        # the "|" seam: bar digits then the
                        # registered horizon digits.
                        for cut in ((2,) if len(plain) == 21
                                    else (3, 2)):
                            if int(plain[-cut:]) in HORIZONS:
                                plain = (f"{plain[:-cut]}|"
                                         f"{plain[-cut:]}")
                                break
                    bar_p, sep, hor_p = plain.partition("|")
                    if sep and bar_p.isdigit() \
                            and hor_p.isdigit() \
                            and int(hor_p) in HORIZONS \
                            and len(bar_p) >= 10:
                        s = plain
                        break
            if type(s) is not str or s.count("|") != 1:
                continue
            bar_s, horizon_s = s.split("|")
            if not bar_s.isdigit() or not horizon_s.isdigit() \
                    or len(bar_s) > 20 or len(horizon_s) > 4:
                continue
            bar_ns, horizon = int(bar_s), int(horizon_s)
            if horizon not in HORIZONS or bar_ns <= 0:
                continue
            entry = f"{bar_ns}|{horizon}"
            if entry not in canonical_seen:
                canonical_seen.append(entry)
        clean["seen"] = canonical_seen[-4000:]
        band_span = {name: (lo, min(hi, 100.0))
                     for lo, hi, name in RANK_BANDS}

        def _slot(store: str, key: Any, slot: Any):
            """(clean_key, clean_slot) or None for one slot.
            Stored items/text only: a slot dict whose .get
            claims n=100/hits=90 over stored 1/0, or a key
            whose split/startswith lie, is forged evidence."""
            slot = _stored_map15(slot)
            key = stored_str(key)
            if slot is None or key is None:
                return None
            parts = key.split("|")
            hit_key = "moves" if store in ("mag", "base_mag") \
                else "hits"
            fields = {"n", hit_key} | (
                {"sum_rank"} if store in ("dir", "mag") else set())
            if set(slot) != fields:
                return None
            n_v, hits = count(slot.get("n")), count(slot.get(hit_key))
            if not n_v or hits is None or hits > n_v:
                return None
            out: dict[str, Any] = {"n": n_v, hit_key: hits}
            if store == "base_dir":
                if len(parts) != 2 or parts[1] not in ("up", "dn"):
                    return None
                h_s = parts[0]
            elif store == "base_mag":
                if len(parts) != 1:
                    return None
                h_s = parts[0]
            elif store == "dir":
                if len(parts) != 3 or parts[1] not in ("up", "dn") \
                        or parts[2] not in band_span:
                    return None
                h_s = parts[0]
            else:  # mag
                if len(parts) != 2 or parts[1] not in band_span:
                    return None
                h_s = parts[0]
            if not h_s.isdigit() or len(h_s) > 4 \
                    or int(h_s) not in HORIZONS \
                    or str(int(h_s)) != h_s:
                return None
            if "sum_rank" in fields:
                total = fin(slot.get("sum_rank"))
                lo, hi = band_span[parts[-1]]
                # sum_rank is rounded to 2dp on every fold; the
                # mean must lie in the band (hi exclusive except
                # the 90+ cap at 100).
                if total is None \
                        or abs(total * 100 - round(total * 100)) > 1e-6 \
                        or total < lo * n_v - 0.01 \
                        or total > hi * n_v + 0.01 \
                        or (hi < 100.0 and total >= hi * n_v + 0.01):
                    return None
                out["sum_rank"] = round(total, 2)
            return key, out

        for store in ("dir", "mag", "base_dir", "base_mag"):
            slots = _stored_map15(data.get(store))
            if slots is None:
                continue
            for key, slot in slots.items():
                got = _slot(store, key, slot)
                if got is not None:
                    clean[store][got[0]] = got[1]

        # Cross-slot: per horizon, bands subset of base; bases
        # agree with each other when all present.
        horizons = {k.split("|")[0]
                    for name in ("dir", "mag", "base_dir",
                                 "base_mag")
                    for k in clean[name]}
        for h in horizons:
            bases = {d: clean["base_dir"].get(f"{h}|{d}")
                     for d in ("up", "dn")}
            base_m = clean["base_mag"].get(h)
            # Mutual exclusion holds even when the magnitude
            # base is absent/invalid: both direction bases
            # count the same resolutions and y_up+y_dn <= 1,
            # so hits cannot sum past n (990+990 over n=1000
            # printed two 0.99 base rates for one race).
            inconsistent = False
            if all(bases.values()):
                inconsistent = (
                    bases["up"]["n"] != bases["dn"]["n"]
                    or bases["up"]["hits"] + bases["dn"]["hits"]
                    > bases["up"]["n"])
            if base_m and any(bases.values()):
                present = [b for b in bases.values() if b]
                inconsistent = inconsistent or any(
                    b["n"] != base_m["n"]
                    or base_m["moves"] < b["hits"]
                    for b in present)
            if inconsistent or (all(bases.values()) and base_m
                    and base_m["moves"] != bases["up"]["hits"]
                    + bases["dn"]["hits"]):
                for name in ("dir", "mag", "base_dir",
                             "base_mag"):
                    store = clean[name]
                    for k in [k for k in store
                              if k.split("|")[0] == h]:
                        del store[k]
                continue
            for direction in ("up", "dn"):
                band_keys = [k for k in clean["dir"]
                             if k.startswith(f"{h}|{direction}|")]
                base = bases[direction]
                if band_keys and (base is None or not _subset(
                        [clean["dir"][k] for k in band_keys],
                        base, "hits")):
                    for k in band_keys:
                        del clean["dir"][k]
            band_keys = [k for k in clean["mag"]
                         if k.startswith(f"{h}|")]
            if band_keys and (base_m is None or not _subset(
                    [clean["mag"][k] for k in band_keys],
                    base_m, "moves")):
                for k in band_keys:
                    del clean["mag"][k]
        self.data = clean

    def add(self, record: dict, resolution: dict) -> int:
        """Fold one forecast's newly resolved horizons in.
        Returns how many horizons were folded. A resolution
        whose labels are not exactly 0/1 folds NOTHING for that
        horizon — y=2 used to print a base rate of 2.0 into
        the trust feed.  Slice B: the horizon must be a
        registered geometry under its canonical key ("24" or
        24, never "024"/24.0/999), duplicate alias keys for one
        horizon fold ONCE, y_up=y_dn=1 folds nothing (the
        barrier race is mutually exclusive — both 1 is forged),
        and magnitude pressure is derived from the journaled
        ranks, never trusted from the magnitude block."""
        folded = 0
        resolution_in = resolution
        record = _stored_map15(record)
        resolution = _stored_map15(resolution)
        if record is None or resolution is None:
            return 0
        # Revalidate: data mutated post-construction is as
        # untrusted as persisted data.
        self.data = CalibrationBook(self.data).data
        if _block_dissent(record, (
                "bar_time", "horizons", "resolved", "type",
                "outlook", "magnitude", "close",
                "generated_at")):
            return 0
        for key, _value in (_map_items15(resolution_in)
                            or []):
            if key != "void" and _canon_horizon(key) is None \
                    and _dressed_horizon(key) is None and (
                        _auth_stem16(key)
                        or _secret_label16(key)
                        or _respells_field(key, ("void",))):
                return 0
        horizons = _stored_map15(record.get("horizons")) or {}
        # Void is a statement too (round8): a horizon stated
        # both resolved and void is contradictory evidence
        # and folds nothing; a respelled/malformed void is
        # ambiguous and folds nothing at all.
        void_h: set[int] = set()
        for key, value in (_map_items15(resolution_in) or []):
            if _respells_field(key, ("void",)):
                return 0
            if key == "void":
                items = _stored_seq15(value)
                if items is None or any(
                        _canon_horizon(v) is None
                        for v in items):
                    # Dressed void entry (round14): "24h"
                    # void beside a resolved 24 folded the
                    # horizon the void statement killed.
                    return 0
                void_h = {_canon_horizon(v) for v in items}
        # Duplicate statements (round9): one horizon stated
        # twice with contradictory outcomes folds nothing —
        # first-wins by dict order let the forger choose.
        # Identical duplicates are one statement (seen below).
        outcome_stated: dict[int, set] = {}
        for key, outcome in (_map_items15(resolution_in) or []):
            horizon = _canon_horizon(key)
            snap = _stored_map15(outcome)
            if horizon is None or snap is None:
                continue
            outcome_stated.setdefault(horizon, set()).add(
                (label01(snap.get("y_up")),
                 label01(snap.get("y_dn"))))
        contradictory = {
            h for h, values in outcome_stated.items()
            if len(values) > 1} | {
            h for h in (_dressed_horizon(k) for k, _v in (
                _map_items15(resolution_in) or []))
            if h is not None}
        ambiguous_pair = _contradictory_horizons(
            record.get("horizons")) | {
            h for h in (_dressed_horizon(k) for k, _v in (
                _map_items15(record.get("horizons")) or []))
            if h is not None}
        # Replay guard (round9): a bar-stamped record folds
        # each horizon once, however often it is re-presented
        # (a respelled clock is the same bar).  Records
        # without a parseable stamp keep the legacy shape.
        bar_ns = None
        raw_bar = record.get("bar_time")
        if raw_bar is not None:
            # Rotating encodings are one bar (round10): a
            # Timestamp/datetime64 stamp replayed past the
            # string-only guard and minted counts.  A stamp
            # present but unreadable (epoch int, junk) is
            # ambiguous identity — fold nothing.  Absent/
            # None keeps the legacy shape.
            import datetime as _dt

            plain_bar = stored_str(raw_bar)
            if plain_bar is None and not tz_ok(
                    getattr(raw_bar, "tzinfo", None)):
                return 0
            if plain_bar is None and type(raw_bar) not in (
                    _dt.datetime, _dt.date, pd.Timestamp,
                    np.datetime64):
                return 0
            try:
                stamp = pd.Timestamp(
                    plain_bar if plain_bar is not None
                    else raw_bar)
                if pd.isna(stamp):
                    return 0
                aware = stamp if stamp.tzinfo is not None \
                    else stamp.tz_localize("UTC")
                bar_ns = int(aware.tz_convert("UTC").value)
            except Exception:  # noqa: BLE001 — ambiguous bar
                return 0
        seen: set[int] = set()
        for key, outcome in (_map_items15(resolution_in) or []):
            if stored_str(key) == "void":
                continue
            outcome = _stored_map15(outcome)
            if outcome is None:
                continue
            if _block_dissent(outcome, ("y_up", "y_dn")):
                continue  # respelled outcome sibling (round8/9)
            horizon = _canon_horizon(key)
            if horizon is None or horizon in seen \
                    or horizon in void_h \
                    or horizon in contradictory:
                continue
            seen.add(horizon)
            y_up, y_dn = label01(outcome.get("y_up")), \
                label01(outcome.get("y_dn"))
            if y_up is None or y_dn is None or (y_up and y_dn):
                continue
            if bar_ns is not None and f"{bar_ns}|{horizon}" \
                    in self.data["seen"]:
                continue  # replayed resolution (round9)
            pair = _stored_map15(horizons.get(str(horizon)))
            if pair is None:
                pair = _stored_map15(horizons.get(horizon))
            pair = pair or {}
            if horizon in ambiguous_pair or _block_dissent(
                    pair, ("up", "dn")):
                # Respelled rank sibling (round8, as
                # magnitude_block): ranks are ambiguous, so
                # no band folds; the base resolution stands.
                pair = {}
            ranks = {}
            for direction, y in (("up", y_up), ("dn", y_dn)):
                rank = rank100(pair.get(direction))
                ranks[direction] = rank
                band = band_for_rank(rank)
                base = self.data["base_dir"].setdefault(
                    f"{horizon}|{direction}", {"n": 0, "hits": 0})
                base["n"] = int(base.get("n") or 0) + 1
                base["hits"] = int(base.get("hits") or 0) + y
                if band is not None:
                    slot = self.data["dir"].setdefault(
                        f"{horizon}|{direction}|{band}",
                        {"n": 0, "sum_rank": 0.0, "hits": 0})
                    slot["n"] = int(slot.get("n") or 0) + 1
                    slot["sum_rank"] = round(
                        float(slot.get("sum_rank") or 0.0) + rank, 2)
                    slot["hits"] = int(slot.get("hits") or 0) + y
            moved = 1 if (y_up or y_dn) else 0
            valid = [r for r in ranks.values() if r is not None]
            pressure = max(valid) if valid else None
            base_m = self.data["base_mag"].setdefault(
                str(horizon), {"n": 0, "moves": 0})
            base_m["n"] = int(base_m.get("n") or 0) + 1
            base_m["moves"] = int(base_m.get("moves") or 0) + moved
            band = band_for_rank(pressure)
            if band is not None:
                slot = self.data["mag"].setdefault(
                    f"{horizon}|{band}",
                    {"n": 0, "sum_rank": 0.0, "moves": 0})
                slot["n"] = int(slot.get("n") or 0) + 1
                slot["sum_rank"] = round(
                    float(slot.get("sum_rank") or 0.0) + pressure, 2)
                slot["moves"] = int(slot.get("moves") or 0) + moved
            if bar_ns is not None:
                self.data["seen"] = (
                    self.data["seen"]
                    + [f"{bar_ns}|{horizon}"])[-4000:]
            folded += 1
        return folded

    def view(self) -> dict[str, Any]:
        """The readable calibration: per horizon, per direction,
        band rates against the base rate (lift), and the same for
        the magnitude read."""
        def _bands(store: dict, prefix: str, hit_key: str,
                   base: dict | None) -> list[dict[str, Any]]:
            rows = []
            base_rate = None
            if base and base.get("n"):
                base_rate = float(base.get(
                    "hits" if hit_key == "hits" else "moves")
                    or 0) / base["n"]
            for _lo, _hi, name in RANK_BANDS:
                slot = store.get(f"{prefix}|{name}")
                if not slot or not slot.get("n"):
                    continue
                rate = float(slot.get(hit_key) or 0) / slot["n"]
                rows.append({
                    "band": name, "n": slot["n"],
                    "mean_rank": round(
                        float(slot.get("sum_rank") or 0.0)
                        / slot["n"], 1),
                    "rate": round(rate, 4),
                    "lift": (round(rate / base_rate, 2)
                             if base_rate else None),
                })
            return rows

        self.data = CalibrationBook(self.data).data
        horizons: dict[str, Any] = {}
        keys = set()
        for store in (self.data["dir"], self.data["mag"],
                      self.data["base_dir"],
                      self.data["base_mag"]):
            for k in store:
                keys.add(k.split("|")[0])
        for h in sorted((k for k in keys if str(k).isdigit()),
                        key=lambda x: int(x)):
            entry: dict[str, Any] = {}
            for direction in ("up", "dn"):
                base = self.data["base_dir"].get(f"{h}|{direction}")
                entry[direction] = {
                    "base_rate": (round(float(base.get("hits") or 0)
                                        / base["n"], 4)
                                  if base and base.get("n") else None),
                    "n": (base or {}).get("n", 0),
                    "bands": _bands(self.data["dir"],
                                    f"{h}|{direction}", "hits", base),
                }
            base_m = self.data["base_mag"].get(h)
            entry["magnitude"] = {
                "base_rate": (round(float(base_m.get("moves") or 0)
                                    / base_m["n"], 4)
                              if base_m and base_m.get("n") else None),
                "n": (base_m or {}).get("n", 0),
                "bands": _bands(self.data["mag"], h, "moves", base_m),
            }
            horizons[h] = entry
        return {"horizons": horizons}


def fresh_state() -> dict[str, Any]:
    return {"pending": [], "book": {}, "resolved_total": 0,
            "since_summary": 0, "last_summary_day": None,
            "last_cycle_bar": None, "dropped": 0, "void": 0,
            # F1: resolved-sample ring — one entry per resolved
            # (forecast, horizon) with its journaled ranks and
            # realized outcomes; the outlook's conditioning pool.
            "samples": [],
            # F2: the LIVE probability book (forecast/trained.py
            # ProbabilityBook data) — stated probabilities by
            # source, resolved against realized direction classes;
            # graduation reads the trained source from here.
            "prob_book": {}}


def load_state(path: Path) -> tuple[dict[str, Any], bool]:
    """(state, quarantined).  Missing file = fresh state.
    Unreadable/corrupt = the file is renamed aside (never
    overwriting an earlier quarantine) and a fresh state
    returned — calibration history is evidence, and a torn
    evidence file is quarantined, never silently overwritten.
    Well-formed JSON with poisoned field types is validated
    field by field: a string ``pending`` or ``resolved_total``
    used to crash the resolution cycle far from the load."""
    state = fresh_state()
    # lexists + strict seam (win6c): dangling symlink read as
    # fresh-unquarantined, FIFO blocked, duplicate keys and
    # 1e999 poisoned field validation downstream.
    if not os.path.lexists(path):
        return state, False
    try:
        # Non-finite field values degrade to absent for the
        # field-by-field validation below (pinned semantics);
        # duplicate keys/deep nesting still quarantine.  A
        # format-char key ("live\u200b_allowed") likewise
        # degrades to absent (b46b): it is a forged claim the
        # self-certifying filter below drops, not a reason to
        # quarantine the honest evidence beside it.  Strict
        # stores keep refusing such keys whole-file.  A
        # respelled duplicate key ("UP" beside "up") is
        # likewise judged below (battery90): the sibling is
        # dissent dropping its entry, never a whole-file
        # quarantine — exact duplicates still quarantine.
        loaded = loads_state_json(
            read_state_text(path), nonfinite_as_none=True,
            format_keys_as_absent=True,
            folded_duplicates_kept=True)
        if not isinstance(loaded, dict):
            raise TypeError("state is not an object")
    except Exception:
        quarantine(path)
        return state, True
    def _stamp_ok(value):
        """Parsed stamp inside [2000, now+1d], else None.  A
        pending/sample bar in year 2999 crashed the load on
        nanosecond overflow, and a merely-future bar is a
        forecast from bars that do not exist yet."""
        import datetime as _dt

        if not isinstance(value, str) or not value.strip():
            return None
        try:
            stamp = pd.Timestamp(value)
        except Exception:  # noqa: BLE001 — absent stamp
            return None
        if pd.isna(stamp):
            return None
        aware = stamp if stamp.tzinfo is not None \
            else stamp.tz_localize("UTC")
        now = pd.Timestamp(_dt.datetime.now(_dt.timezone.utc))
        if aware < pd.Timestamp("2000-01-01", tz="UTC") \
                or aware > now + pd.Timedelta(days=1):
            return None
        return aware

    def _self_certifying(key) -> bool:
        # Round7 respellings: trailing space, dot, camelCase
        # ("live_allowed ", "live.allowed", "liveAllowed")
        # rode into the next save as gate vocabulary.
        # Round9: homoglyph/leet/encoded spellings too.
        # Gate-vocabulary synonyms (round11): approved /
        # production / qualified and kin are the same
        # self-certifying claim as live_allowed.
        known = ("live_allowed", "status", "blockers", "gates",
                 "verdict", "live", "gate_set_version",
                 "approved", "cleared", "passed", "pass",
                 "within_band", "production", "deployable",
                 "authorized", "authorised", "qualified",
                 "eligible", "sanctioned", "promoted",
                 "graduated", "ready", "tradeable",
                 "tradable", "go_live", "live_ok",
                 "live_trading",
                 "production_ready", "ready_to_trade")
        if _honest_key(key) or _honest16(key):
            return False
        return key in known or _forged15(key) \
            or _respells_field(key, known) \
            or _auth_stem16(key) or _secret_label16(key)

    def _claim_shaped(value) -> bool:
        # A plain-English live claim riding in a note
        # (round12) is gate vocabulary in sentence dress.
        import re as _re
        # Encoded claim dress (round13): a base64/rot13
        # "gate passed, go live" note is the claim.
        if not isinstance(value, str):
            return False
        if _forged15(value) or _auth_stem16(value) or (
                _dissent16(value, {
                    "live", "liveallowed", "gatepassed",
                    "golive", "approved", "withinband"})):
            return True
        if any(_alnum_norm(v) in (
                "live", "liveallowed", "gatepassed",
                "golive", "approved", "withinband")
               for v in _variants15(value)):
            return True
        return any(
            _re.search(
                r"(?i)\b(?:gate passed|go live|live allowed|"
                r"approved for live|ready to trade|"
                r"production ready)\b", variant) is not None
            for variant in text_variants(value)
            | _variants15(value))

    def _leaves(value, depth=0):
        if depth > 12:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [leaf for v in value.values()
                    for leaf in _leaves(v, depth + 1)]
        if isinstance(value, list):
            return [leaf for v in value
                    for leaf in _leaves(v, depth + 1)]
        return []

    def _secret_dressed(value) -> bool:
        # Split/encoded/phrase credential dress (round14):
        # fragments joining to the secret, a base64 secret
        # token, and "code to get in / login details"
        # phrasing state the credential the plain phrase
        # check dropped.  Honest session/pin/token labels
        # state no credential noun with a tail.
        import re as _re
        texts = _leaves(value)
        if not texts:
            return False
        for text in texts + ["".join(texts), " ".join(texts)]:
            if _secret_shaped(text) or _bare_secret15(text) \
                    or _secret16(text):
                return True
            for variant in text_variants(text) \
                    | _variants15(text):
                low = fold_text(variant).lower()
                if _re.search(
                        r"(?:code to get in|login details|"
                        r"sign[- ]?in code|entry code|"
                        r"access code|master (?:key|password))"
                        r"\b.*\S", low):
                    return True
                compact = _re.sub(r"[^a-z0-9]+", "", low)
                if _re.search(
                        r"(?:secret|password|passcode|"
                        r"credential)[a-z]*\d", compact):
                    return True
        return False

    def _claim_dressed(value) -> bool:
        texts = _leaves(value)
        return any(_claim_shaped(t) for t in
                   texts + ["".join(texts), " ".join(texts)])

    _CRED_KEY_NORMS = {
        "logindetails", "codetogetin", "signincode",
        "entrycode", "accesscode", "masterkey",
    }

    def _twin_keys(keys) -> set:
        """Keys stating one identity/critical field twice
        (battery90): folded twins ("x"/"X") and encoded-
        dress twins ("wins"/"w1ns", "live_allowed "/
        "liveAllowed") kept by the parser for judgement.
        Both statements drop / poison — never one wins."""
        identities: dict = {}
        dresses: dict = {}
        key_list = [k for k in keys if type(k) is str]
        for k in key_list:
            for ident in _whole_identities16(k):
                for other in key_list:
                    if other != k and ident == _compact16(other):
                        identities.setdefault(
                            ("birth", ident), []).extend(
                                [k, other])
        for k in keys:
            if type(k) is not str:
                continue
            identities.setdefault(_key_identity(k), []).append(k)
            for critical in _key_dress_criticals(k):
                dresses.setdefault(critical, []).append(k)
        twins = set()
        for group in list(identities.values()) + \
                list(dresses.values()):
            if len(group) > 1:
                twins.update(group)
        return twins

    def _strip_value(value, depth=0):
        # Nested claims ride too (round8): a live_allowed
        # buried in an unknown/sample/pending sub-dict rode
        # into the next save exactly as a top-level one did.
        # Credential-shaped strings are redacted, never
        # persisted verbatim (round9).  Compound secret
        # keys, secret-shaped keys, and split fragments
        # joining to a credential statement are the same
        # dress (round10).
        if depth > 20:
            return None
        if isinstance(value, dict):
            out = {}
            # Respelled-duplicate keys kept for judgement
            # (battery90) never ride into the next save: both
            # statements of one identity drop here (the
            # writer refuses folded twins whole), so a kept
            # "x"/"X" pair in a book/unknown block cannot
            # crash the save or persist as two truths.
            # Entry-level dissent (sample/pending known
            # fields) is judged before this strip and drops
            # the entry whole, never just the sibling.
            _twins = _twin_keys(value)
            for k, v in value.items():
                if k in _twins:
                    continue
                if _self_certifying(k) or _secret_shaped(k) \
                        or _credential_key(k) \
                        or (metric_norm(k) or "") \
                        in _CRED_KEY_NORMS:
                    # Credential field names drop whole
                    # (round13); honest token_count /
                    # fencing_token / session_label exempt.
                    continue
                # Honest names survive (round12): a session
                # label / fencing token / token count is
                # bookkeeping, not a credential statement —
                # unless its value itself states one.
                if _honest_key(k) and not _dissent_shaped(v) \
                        and not _secret_dressed(v):
                    out[k] = _strip_value(v, depth + 1) \
                        if isinstance(v, (dict, list)) else v
                    continue
                key_norm = metric_norm(k) or ""
                if _secret_dressed(v) or _claim_dressed(v) or (
                        isinstance(v, str) and any(
                            word in key_norm for word in (
                                "apikey", "secret", "password",
                                "passphrase", "accesskey",
                                "passwd", "pwd", "token",
                                "credential", "session",
                                "cookie", "authorization",
                                "bearer", "private",
                                "recoveryphrase", "seedphrase",
                                "passcode", "iban", "cvv", "cvc",
                                "cardnumber", "accountnumber",
                                "mnemonic", "otp",
                                "onetimecode", "sortcode",
                                "verificationcode"))):
                    out[k] = "<redacted>"
                else:
                    out[k] = _strip_value(v, depth + 1)
            return out
        if isinstance(value, list):
            if _secret_dressed(value) \
                    or _claim_dressed(value):
                return ["<redacted>"]
            return [_strip_value(v, depth + 1) for v in value]
        return "<redacted>" if _secret_dressed(value) \
            else value

    def _strip_claims(entry: dict) -> dict:
        return _strip_value(entry)

    def _identity(value):
        if isinstance(value, dict):
            items = []
            for k, v in value.items():
                if k == "bar_time" and isinstance(v, str):
                    # Respelled clock, same bar (round10):
                    # string identity made one sample two
                    # contradictory statements and dropped
                    # both; canonical identity dedupes it.
                    stamp = _stamp_ok(v)
                    if stamp is not None:
                        items.append(
                            (str(k), ("instant",
                                      int(stamp.value))))
                        continue
                items.append((str(k), _identity(v)))
            return tuple(sorted(items))
        if isinstance(value, list):
            return tuple(_identity(v) for v in value)
        # Bounded identity (round12): repr of a huge int
        # crashes past the digit limit; hash states the
        # same identity inside this load.
        try:
            return (type(value).__name__, hash(value))
        except Exception:  # noqa: BLE001 — unhashable scalar
            return (type(value).__name__, None)

    if isinstance(loaded.get("samples"), list):
        # Present fields must be possible: a forged sample
        # (both labels won, ret +500%, future bar) entered the
        # outlook conditioning pool verbatim.  Absent fields
        # stay absent (legacy partial samples; the pool
        # filters incomplete rows itself).
        samples = []
        seen_samples = set()
        for e in loaded["samples"]:
            if not isinstance(e, dict):
                continue
            if _block_dissent(e, (
                    "bar_time", "horizon", "up", "dn", "ret_pct",
                    "run_up", "run_dn", "y_up", "y_dn")):
                # A respelled field sibling is a contradictory
                # second statement of the sample (round9).
                continue
            if "horizon" in e \
                    and _canon_horizon(e.get("horizon")) is None:
                continue
            stamp = _stamp_ok(e.get("bar_time")) \
                if "bar_time" in e else None
            if "bar_time" in e and stamp is None:
                continue
            # An exact duplicate sample is one sample
            # (round7): forged copies flooded the
            # conditioning pool with one bar's weight counted
            # a hundred times.  Only KEPT samples dedupe — a
            # forged first statement must not evict the
            # honest second one.  Same bar+horizon with
            # CONTRADICTORY outcomes is neither statement
            # (round8): one forecast resolves once, so both
            # drop rather than weighting the pool twice.
            dedupe = None
            bad = False
            for rank_key in ("up", "dn"):
                if e.get(rank_key) is not None and rank100(
                        e.get(rank_key)) is None:
                    bad = True
            ret = fin(e.get("ret_pct")) \
                if "ret_pct" in e else None
            if "ret_pct" in e and (ret is None or ret <= -100.0
                                   or ret > 1e6):
                bad = True
            runs = {}
            for run_key in ("run_up", "run_dn"):
                if run_key in e:
                    run = fin(e.get(run_key))
                    runs[run_key] = run
                    # An excursion past a million dollars on
                    # gold is poison, not a conditioning
                    # sample (round7: run_up=1e308 rode in).
                    if run is None or run < 0 or run > 1e6:
                        bad = True
            if ret is not None:
                # Endpoint geometry: a positive endpoint
                # return traded above the reference, so
                # run_up cannot be 0 (mirror for negative).
                if ret > 0 and runs.get("run_up") == 0.0:
                    bad = True
                if ret < 0 and runs.get("run_dn") == 0.0:
                    bad = True
            y_up = label01(e.get("y_up")) if "y_up" in e else None
            y_dn = label01(e.get("y_dn")) if "y_dn" in e else None
            if ("y_up" in e and e.get("y_up") is not None
                    and y_up is None) \
                    or ("y_dn" in e and e.get("y_dn") is not None
                        and y_dn is None) \
                    or (y_up == 1 and y_dn == 1):
                bad = True
            if not bad:
                clean = _strip_claims(e)
                dedupe = _identity(clean)
                if dedupe in seen_samples:
                    continue
                seen_samples.add(dedupe)
                horizon = _canon_horizon(e.get("horizon")) \
                    if "horizon" in e else None
                keyed = (int(stamp.value), horizon) \
                    if stamp is not None \
                    and horizon is not None else None
                samples.append((keyed, dedupe, clean))
        contradictory = {
            keyed for keyed, _d, _c in samples if keyed
            and len({d for k, d, _c in samples
                     if k == keyed}) > 1}
        state["samples"] = [
            clean for keyed, _d, clean in samples
            if keyed not in contradictory][-SAMPLE_RING_CAP:]
    if isinstance(loaded.get("pending"), list):
        # Pending entries the cycle dereferences whole: a
        # shapeless entry crashed it far from the load, and a
        # duplicated bar folded its resolution twice.
        pending = []
        seen_pending = set()
        for e in loaded["pending"]:
            if not isinstance(e, dict):
                continue
            if _block_dissent(e, (
                    "bar_time", "horizons", "resolved")):
                # A respelled entry field (barTime beside
                # bar_time) is a contradictory second
                # statement of the forecast (round9).
                continue
            bar = e.get("bar_time")
            if not isinstance(e.get("horizons"), dict):
                continue
            stamp = _stamp_ok(bar)
            if stamp is None:
                continue
            # Horizon statements must be possible (round8):
            # an unregistered/alias horizon, a shapeless
            # pair, a respelled rank sibling, or an
            # impossible rank rode verbatim into the cycle.
            horizons_ok = True
            for h_key, pair in e["horizons"].items():
                horizon = _canon_horizon(h_key)
                if horizon is None or h_key != str(horizon) \
                        or not isinstance(pair, dict) \
                        or _block_dissent(pair, ("up", "dn")) \
                        or any(
                            pair.get(d) is not None
                            and rank100(pair.get(d)) is None
                            for d in ("up", "dn")):
                    horizons_ok = False
                    break
            if not horizons_ok:
                continue
            resolved = e.get("resolved")
            e = _strip_claims(e)
            e["resolved"] = sorted({
                str(h) for h in (
                    _canon_horizon(r)
                    for r in (resolved if isinstance(
                        resolved, (list, tuple)) else ()))
                if h is not None}, key=int)
            identity = _identity(e)
            if identity in seen_pending:
                continue
            seen_pending.add(identity)
            pending.append((int(stamp.value), identity, e))
        # Same bar, contradictory statements (round8):
        # first-wins let a forged first entry evict the
        # honest second; neither is the forecast.
        contradictory = {
            bar_key for bar_key, _i, _e in pending
            if len({i for k, i, _e in pending
                    if k == bar_key}) > 1}
        state["pending"] = [
            e for bar_key, _i, e in pending
            if bar_key not in contradictory][-400:]
    for key in ("book", "prob_book"):
        if isinstance(loaded.get(key), dict):
            # Nested gate claims / credential-shaped strings
            # inside the books rode into the next save
            # verbatim (round9); the books' own validators
            # still judge the evidence that remains.
            state[key] = _strip_value(loaded[key])
    if isinstance(loaded.get("fresh_gate"), dict):
        # The stored gate verdict is re-earned deep by its
        # consumer (fresh_gate_live) before any live use;
        # stripping its vocabulary would weld it blocked.
        # But a secret/dissent tail inside it (round13:
        # plain or encoded) must not persist verbatim, and
        # redacting it in place could launder the claim —
        # a dressed fresh_gate drops whole, fail-closed.
        def _gate_poisoned(value, depth=0):
            if depth > 12:
                return True
            if depth == 0 and (_secret_dressed(value)
                               or _claim_dressed(value)):
                return True
            if isinstance(value, dict):
                # A respelled twin inside the gate block
                # ("LIVE_ALLOWED" / "liveAllowed" beside
                # "live_allowed") is two truths for one
                # claim (battery90): the dressed gate drops
                # whole, never persists.
                if _twin_keys(value):
                    return True
                return any(
                    _credential_key(k) or _secret_shaped(k)
                    or _forged15(k) or _auth_stem16(k)
                    or _secret_label16(k)
                    or _gate_poisoned(v, depth + 1)
                    for k, v in value.items())
            if isinstance(value, list):
                return any(_gate_poisoned(v, depth + 1)
                           for v in value)
            # Plain producer vocabulary (FAIL/blocked
            # detail) is honest evidence; encoded dissent
            # and any secret/claim tail is dress.
            return _secret_shaped(value) \
                or _secret16(value) \
                or _claim_shaped(value) or (
                    (_dissent_phrase_shaped(value)
                     or _dissent16(value, {
                         "down", "fail", "blocked"}))
                    and not (isinstance(value, str)
                             and _DISSENT_RE.search(
                                 fold_text(value))))
        if not _gate_poisoned(loaded["fresh_gate"]):
            state["fresh_gate"] = loaded["fresh_gate"]
    for key in ("resolved_total", "since_summary", "dropped",
                "void"):
        v = loaded.get(key)
        if isinstance(v, int) and not isinstance(v, bool) \
                and 0 <= v <= 10 ** 9:
            state[key] = v
    for key in ("last_summary_day", "last_cycle_bar"):
        value = loaded.get(key)
        # A day/bar stamp is a sane date or it is absent
        # (round7: "2999-01-01"/"not-a-day" rode verbatim
        # and suppressed summaries/cycles by comparison).
        if isinstance(value, str) and 0 < len(value) <= 64 \
                and _stamp_ok(value) is not None:
            state[key] = value
    # Unknown keys ride along for forward compatibility —
    # except self-certifying gate vocabulary: a forged
    # top-level live_allowed/status/verdict (or a respelled
    # variant) is not state, it is a claim, and it does not
    # ride into the next save as if the system stated it.
    # A respelled twin of a state key ("SAMPLES" beside
    # "samples", or alone) never rides beside the judged
    # field (battery90): it is a second statement of state
    # the writer would refuse whole at save.  A top-level
    # respelled pair ("foo"/"FOO") drops both statements.
    _state_identities = {_key_identity(k) for k in state}
    _state_dress = set()
    for k in state:
        _state_dress |= _key_dress_criticals(k)
    _loaded_twins = _twin_keys(loaded)
    for key, value in loaded.items():
        # fresh_gate was judged above; a poisoned one must
        # not re-enter through the unknown-key ride-along.
        if key != "fresh_gate" and key not in state \
                and key not in _loaded_twins \
                and _key_identity(key) not in _state_identities \
                and not (_key_dress_criticals(key)
                         & _state_dress) \
                and not _self_certifying(key) \
                and not _secret_shaped(key) \
                and not _credential_key(key):
            # Strip with the key in context (round10): a
            # compound secret key's plain value is the
            # credential, however plain it reads alone.
            # A credential-shaped key (note_password) is
            # dropped whole by the strip, so it must not
            # ride along — indexing the stripped dict for
            # it crashed the load with KeyError.
            stripped = _strip_value({key: value})
            if key in stripped:
                state[key] = stripped[key]
    return state, False


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Atomic strict-JSON write via the state_io seam (unique
    tmp, fsync, replace, directory fsync; non-finite -> null,
    never a bare NaN token the next load reads back as poison)."""
    atomic_write_json(path, state, separators=(",", ":"))
