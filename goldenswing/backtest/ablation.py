"""Phase-3 ablation: Phase-2 baseline vs +feature families.

Method: the reader and the FeatureEngine run ONCE.  Each config then
re-scans the same states with the Phase-2 detector settings
(``require_sweep_confirmation=True``, ``daily_veto=True``, v2 swing
exits, same costs/horizon) plus ONE feature family switched on as
score backing (and finally ALL families).  A family is judged on:

- the traded book @ >=60 (return / PF vs baseline), and
- the shadow book (every signal standalone): avg-R delta vs baseline
  — dilution shows up here first, because a family that inflates weak
  signals' scores poisons the shadow grade even when the sequential
  book happens to dodge them.

Verdicts are mechanical: ADDS / DILUTES / NEUTRAL by the thresholds in
``verdict_for`` — and FEATURES.md reports the numbers either way.
"""
from __future__ import annotations

import argparse
import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType as _MappingProxy

import numpy as np
import pandas as pd

from ..features import FAMILIES, FeatureEngine
from ..frame_identity import (
    BAR_IDENTITY,
    CLAIM_IDENTITY,
    SECRET_IDENTITY,
    canonical_identity_name,
    plain_object_elements,
)
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.reader import MarketReader
from .data import (
    DEFAULT_CACHE,
    REPO_ROOT,
    _respelled_dup,
    _round15_identity,
    load_gold_h1,
    load_peers,
)
from .harness import (
    _book_geometry_ok,
    _check_run_frame,
    _fin,
    _int_ok,
    _NoDupAction,
    _pf_coherent,
    _pf_value,
    _plain_dict,
    _write_report_file,
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)

P2_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)

#: A verdict/winner needs a measured book on BOTH sides — the same
#: floor walkforward fits on.  Below it the delta is noise dressed
#: as ADDS/DILUTES (an empty baseline vs one lucky trade read ADDS).
MIN_VERDICT_TRADES = 15


def window_key(df) -> tuple:
    """Identity of the data a config ran on: (start, end, bars,
    price digest).  Two frames sharing a clock but not prices are
    different data — the old (start, end, bars) key collided them
    and verdicts compared across instruments.  Verdicts compare
    only results carrying the same key."""
    if isinstance(df, pd.DataFrame):
        # Evil object elements must not callback-mutate the
        # frame during the snapshot copy (data14c).
        try:
            evil = any(
                dtype.kind == "O" and not plain_object_elements(
                    df.iloc[:, pos].tolist())
                for pos, dtype in enumerate(df.dtypes))
        except Exception:  # noqa: BLE001 - unreadable frame
            evil = True
        if evil:
            raise ValueError(
                "window_key needs an OHLC frame on a clock")
        # Stored-record snapshot (bt8c): an index subclass whose
        # asi8 lies must not forge the window identity digest.
        from .fx_ingest import _plain_columns
        df = _plain_columns(df)
        # Honest capitalized OHLC is the same tape (data14c):
        # case variants normalize to the lowercase identity,
        # so a capitalized frame keys exactly as its twin.
        # Respelled duplicates still refuse below.
        rename = {c: c.lower() for c in df.columns
                  if type(c) is str and c != c.lower()
                  and c.lower() in ("open", "high", "low",
                                    "close", "volume")}
        if rename and not _respelled_dup(df.columns):
            df = df.rename(columns=rename)
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.isna().any() \
            or df.columns.duplicated().any() \
            or _respelled_dup(df.columns) \
            or any(c not in df.columns
                   for c in ("open", "high", "low", "close")):
        raise ValueError("window_key needs an OHLC frame on a clock")
    h = hashlib.sha256()
    h.update(df.index.asi8.tobytes())
    for c in ("open", "high", "low", "close"):
        try:
            vals = pd.to_numeric(df[c], errors="coerce") \
                .to_numpy(dtype=float)
        except (TypeError, ValueError) as exc:
            # Masked/NA prices have no digest: absent, never a
            # crash leaking out of the identity check.
            raise ValueError(
                "window_key needs finite OHLC prices") from exc
        if not (np.isfinite(vals).all() and (vals > 0).all()):
            raise ValueError("window_key needs finite OHLC prices")
        h.update(vals.tobytes())
    return (str(df.index[0]), str(df.index[-1]), len(df),
            h.hexdigest())


def window_ok(window) -> bool:
    """A well-formed window identity (see :func:`window_key`):
    exactly (start, end, bars, sha256 price digest) with a real
    start<end clock.  Absent/malformed windows are unmeasured —
    the legacy 3-tuple (clock+bars, no digest) compared across
    instruments sharing a clock, and an empty/junk digest or a
    bars count below the book counts verdicts on unknown data."""
    if isinstance(window, tuple):
        # Stored items only: a tuple subclass __getitem__ that
        # flips its clock between check and comparison is dress.
        window = tuple(tuple.__iter__(window))
    if not (isinstance(window, tuple) and len(window) == 4
            and type(window[0]) is str and type(window[1]) is str
            and _int_ok(window[2]) is not None
            and 0 < _int_ok(window[2]) <= 10 ** 8
            and type(window[3]) is str
            and re.fullmatch(r"[0-9a-f]{64}", window[3])):
        return False
    if ":" not in window[0] or ":" not in window[1]:
        return False        # date-only stamps name no bar clock
    try:
        start, end = pd.Timestamp(window[0]), pd.Timestamp(window[1])
    except (ValueError, TypeError, OverflowError):
        return False
    if pd.isna(start) or pd.isna(end) or start >= end:
        return False
    if start.tzinfo is None or end.tzinfo is None:
        return False        # naive clock: zone unknown, unmeasured
    # Coverage arithmetic: even M1 bars need a minute each — a
    # window claiming more bars than its span can hold at the
    # finest TF is forged, however well-formed the digest looks.
    if end > pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1):
        return False    # future-dated pooling is not history (bt12b)
    span_minutes = (end - start).total_seconds() / 60.0
    return _int_ok(window[2]) - 1 <= span_minutes


PEER_NAMES = ("silver", "dollar")

#: Plausible close scale per peer identity, mirroring the
#: loader bands (SI=F / DX-Y.NYB): gold-scale tape under a peer
#: label is a foreign instrument however clean its clock is.
PEER_BAND = _MappingProxy(
    {"silver": (5.0, 1000.0), "dollar": (20.0, 1000.0)})

_PEER_CLAIMS = _MappingProxy({
    "silver": frozenset({"SIF", "SI", "XAGUSD", "XAG",
                         "SILVER"}),
    "dollar": frozenset({"DXYNYB", "DXY", "USDX", "DOLLAR"}),
})
_CLAIM_VALUES = _MappingProxy({
    "currency": frozenset({"USD"}),
    "units": frozenset({"", "USD", "OZ", "OUNCE", "OUNCES",
                        "USDOZ"}),
    "unit": frozenset({"", "USD", "OZ", "OUNCE", "OUNCES",
                       "USDOZ"}),
    "timezone": frozenset({"UTC", "GMT", "Z", "0000"}),
    "tz": frozenset({"UTC", "GMT", "Z", "0000"}),
})


def _close_tape(frame):
    """(DatetimeIndex, positive finite closes) or None.  The
    close column may wear honest capitalization; a respelled
    twin beside it is ambiguous and reads as no tape."""
    try:
        if not isinstance(frame, pd.DataFrame) or not len(frame) \
                or not isinstance(frame.index, pd.DatetimeIndex):
            return None
        cols = [c for c in frame.columns if type(c) is str
                and c.lower() == "close"]
        if len(cols) != 1:
            return None
        vals = pd.to_numeric(frame[cols[0]], errors="coerce") \
            .to_numpy(dtype=float)
        if not (np.isfinite(vals).all() and (vals > 0).all()):
            return None
        return frame.index, vals
    except Exception:  # noqa: BLE001 - unreadable tape
        return None


def _same_tape(a, b, *, flat_b_exempt=False) -> bool:
    """One tape wearing two labels (data14c): identical,
    rescaled (RS ratio ROC is scale-invariant), subset /
    superset, epsilon-noised, or time-shifted closes are the
    same measurement — two legs agreeing is forged.  Judged
    on the closes the RS leg actually reads: a constant
    close ratio over >=50 common bars, or the shorter tape's
    return sequence contained in the longer's."""
    if a is None or b is None:
        return False
    if a is b:
        return True
    tape_a, tape_b = _close_tape(a), _close_tape(b)
    if tape_a is None or tape_b is None:
        return False
    (idx_a, vals_a), (idx_b, vals_b) = tape_a, tape_b
    if flat_b_exempt and float(vals_b.max()) == float(vals_b.min()):
        # Degenerate flat measured tape: no RS signal exists
        # for a peer to forge agreement with (bt6c/bt7c flat
        # fixtures).  Peer-vs-peer twins stay strict.
        return False
    try:
        common = idx_a.intersection(idx_b)
        if len(common) >= 50 and not idx_a.has_duplicates \
                and not idx_b.has_duplicates:
            ratio = vals_a[idx_a.get_indexer(common)] \
                / vals_b[idx_b.get_indexer(common)]
            mean = float(ratio.mean())
            if mean > 0 and float(ratio.max() - ratio.min()) \
                    <= 2e-6 * mean:
                return True
        rets = [np.diff(np.log(vals_a)), np.diff(np.log(vals_b))]
        short, long = sorted(rets, key=len)
        if len(short) >= 50:
            for offset in (0.0, 0.5):
                def encode(r, offset=offset):
                    return np.round(r / 1e-7 + offset) \
                        .astype(np.int64).tobytes()
                hay, needle = encode(long), encode(short)
                cut = max(50, int(len(short) * 0.9)) * 8
                if needle in hay or needle[:cut] in hay \
                        or needle[-cut:] in hay:
                    return True
    except Exception:  # noqa: BLE001 - unreadable tape: not same
        return False
    return False


def _canonical_peer(frame, name,
                    _bar=BAR_IDENTITY, _secret=SECRET_IDENTITY,
                    _claim=CLAIM_IDENTITY,
                    _canon=canonical_identity_name,
                    _plain=plain_object_elements,
                    _peer_claims=_PEER_CLAIMS,
                    _claim_values=_CLAIM_VALUES,
                    _identity=_round15_identity):
    """Plain snapshot of a peer frame with honest capitalized
    OHLC normalized to lowercase, or None when unsound:
    respelled-duplicate bar columns, secret columns, or
    identity-claim columns dissenting from the peer label
    (symbol=XAUUSD on silver, currency=EUR, encoded /
    confusable / invisible spellings included) are dress,
    never metadata.  The snapshot is a deep copy taken once:
    later mutation/rebinding of the caller's frame cannot
    change what was checked (data14c)."""
    if not isinstance(frame, pd.DataFrame):
        return None
    try:
        # Evil object elements callback-mutate during a copy.
        if any(dtype.kind == "O" and not _plain(frame.iloc[:, pos].tolist())
               for pos, dtype in enumerate(frame.dtypes)):
            return None
        from .data import _plain_columns
        out = _plain_columns(frame)
    except Exception:  # noqa: BLE001 - unreadable peer frame
        return None
    if any(type(c) is not str for c in out.columns):
        return None
    bar_seen = set()
    rename = {}
    for col in out.columns:
        # Round16 encoded/authority twin (data16a): the
        # loader judge merged in, captured by reference
        # so a permissive injected canon cannot mint it.
        # Honest extras (pass_rate, official_volume,
        # real_volume) judge None and stay.
        if _identity(col) is not None:
            return None
        if _canon(col, _secret):
            return None
        bar = _canon(col, _bar)
        if bar is not None:
            if bar in bar_seen:
                return None
            bar_seen.add(bar)
            if col.lower() == bar and col != bar:
                rename[col] = bar
        claim = _canon(col, _claim)
        if claim is not None:
            allowed = _peer_claims.get(name, frozenset()) \
                if claim in ("symbol", "instrument", "ticker") \
                else _claim_values.get(claim, frozenset())
            for value in out[col].tolist():
                if value is None or value is pd.NA \
                        or value is pd.NaT:
                    continue
                if not isinstance(value, str):
                    return None
                compact = re.sub(r"[^A-Z0-9]", "",
                                 str.__str__(value).upper())
                if compact not in allowed:
                    return None
    if rename:
        out = out.rename(columns=rename)
    return out


def _peer_sound(frame, name=None, _band=PEER_BAND) -> bool:
    """A canonical peer frame the RS leg can honestly read:
    sorted, deduped, NaT-free clock, sound close (OHLC
    geometry when present) inside the peer's scale band."""
    if not isinstance(frame, pd.DataFrame):
        return False
    if not len(frame):
        return True        # empty = unavailable, not forged
    if not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates \
            or "close" not in frame.columns \
            or frame.columns.duplicated().any() \
            or _respelled_dup(frame.columns):
        return False
    _now = pd.Timestamp.now(tz="UTC")
    _ceil = _now if frame.index.tz is not None \
        else _now.tz_localize(None)
    if frame.index.max() > _ceil:
        return False    # future peer bars are lookahead
    band = _band.get(name)
    if band is not None:
        tape = _close_tape(frame)
        if tape is None or float(tape[1].min()) < band[0] \
                or float(tape[1].max()) > band[1]:
            return False    # foreign-scale tape under this label
    from .harness import _frame_arrays
    if all(c in frame.columns
           for c in ("open", "high", "low", "close")):
        arrs = _frame_arrays(frame)
        return arrs is not None and bool(arrs[4].all())
    close = frame["close"]
    if close.dtype.kind not in "fiu":
        return False
    vals = close.to_numpy(dtype=float)
    return bool(np.isfinite(vals).all() and (vals > 0).all())


def _peer_frame_ok(frame, name=None) -> bool:
    canonical = _canonical_peer(frame, name) \
        if isinstance(frame, pd.DataFrame) else None
    return canonical is not None and _peer_sound(canonical, name)


def _peer_usable(frame, df, name=None) -> bool:
    """>100 sound bars that actually overlap the measured frame
    on a comparable clock: a peer tape from 2030, a 30-day-spaced
    tape dressed as the H1 peer, or a tz-naive tape against a
    tz-aware frame carries no RS information for this window —
    available was a lie that made RS rows read as measured."""
    if frame is None or not _peer_sound(frame, name) \
            or len(frame) <= 100:
        return False
    diffs = frame.index.to_series().diff().dropna()
    if len(diffs) and (diffs.median() > pd.Timedelta(days=2)
                       or diffs.min() < pd.Timedelta(minutes=30)):
        return False            # not an intraday/daily peer tape
    if df is None or not isinstance(df, pd.DataFrame) or not len(df) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return True
    if str(frame.index.tz) != str(df.index.tz):
        return False
    overlap = frame.index[(frame.index >= df.index[0])
                          & (frame.index <= df.index[-1])]
    return len(overlap) > 100


def _peer_snapshot(peers, _names=PEER_NAMES,
                   _canonical=_canonical_peer,
                   _sound=_peer_sound):
    """(canonical {name: frame|None}, dissent, unsound names)
    read once from stored dict entries: duplicate plain keys,
    lying/extra/confusable keys beside the honest peers are
    dissent in a second voice (data14c), never ignored."""
    canonical, unsound = {}, set()
    if peers is None:
        return canonical, False, unsound
    if not isinstance(peers, dict):
        return canonical, True, unsound
    dissent = False
    seen = set()
    for key in dict.__iter__(peers):
        value = dict.__getitem__(peers, key)
        if type(key) is not str or key in seen \
                or key not in _names:
            dissent = True
            continue
        seen.add(key)
        if value is None:
            canonical[key] = None
            continue
        frame = _canonical(value, key)
        if frame is None or not _sound(frame, key):
            unsound.add(key)
            canonical[key] = None
        else:
            canonical[key] = frame
    return canonical, dissent, unsound




def peers_available(peers, df=None, _names=PEER_NAMES,
                    _snapshot=_peer_snapshot,
                    _same=_same_tape,
                    _usable=_peer_usable) -> dict:
    """{silver, dollar} -> usable peer frame present (>100 sound
    bars overlapping ``df`` when given).  Always both keys: an
    absent peer reads UNAVAILABLE in reports, never silently
    omitted.  Same-tape twins, gold served as a peer, and
    dissenting extra keys read unavailable, never measured."""
    canonical, dissent, _unsound = _snapshot(peers)
    if dissent or _same(canonical.get("silver"),
                             canonical.get("dollar")):
        # One tape wearing both peer labels fakes two independent
        # RS legs agreeing — neither leg is measured.
        return {name: False for name in _names}
    return {name: bool(_usable(canonical.get(name), df, name)
                       and not _same(canonical.get(name), df,
                                     flat_b_exempt=True))
            for name in _names}




def check_peers_available(peers_avail,
                          _names=PEER_NAMES) -> dict:
    """Validate a peers_available mapping for a report; missing
    peers read unavailable, junk values are a named refusal."""
    if not isinstance(peers_avail, dict):
        raise ValueError("peers_available must map silver/dollar "  # noqa: TRY004
                         "to bools")
    # Stored-entry snapshot (bt8c): a flipping get()/items()
    # read junk as "available" for both peers; duplicate plain
    # keys are two voices for one peer (data14c).
    plain = {}
    for k in dict.__iter__(peers_avail):
        if type(k) is not str or k in plain:
            raise ValueError("peers_available must map "
                             "silver/dollar to bools")
        plain[k] = dict.__getitem__(peers_avail, k)
    if any(k not in _names or type(v) is not bool
           for k, v in plain.items()):
        raise ValueError("peers_available must map silver/dollar "
                         "to bools")
    return {name: plain.get(name, False)
            for name in _names}


def peers_line(peers_avail) -> str:
    avail = check_peers_available(peers_avail)
    return ("**RS peers:** " + ", ".join(
        f"{k} {'available' if v else 'UNAVAILABLE (degraded)'}"
        for k, v in avail.items())
        + ". RS rows are meaningful only for available peers.")


def check_families(families, *, allow_none: bool = True,
                   _vocab=FAMILIES):
    """Validate a feature-family set: None (features off) or a
    non-empty set/tuple of known family names.  A bare string used
    to iterate into one-letter 'families' and an unknown name
    silently scored as baseline — both are named refusals now.
    Returns the frozenset (or None)."""
    if families is None:
        if allow_none:
            return None
        raise ValueError("feature families must be named")
    if isinstance(families, str) or not isinstance(
            families, (set, frozenset, tuple, list)):
        raise ValueError(f"feature families must be a set of names, "  # noqa: TRY004 - named refusal
                         f"got {type(families).__name__}")
    fams = list(families)
    if not fams or len(set(fams)) != len(fams) or any(
            type(f) is not str or f not in _vocab for f in fams):
        # Never echo the names: a secret-shaped family name
        # rode its own refusal into the record (data14c).
        raise ValueError("unknown/duplicate feature families "
                         f"({len(fams)} named)")
    return frozenset(fams)


def check_peers(peers, _names=PEER_NAMES,
                _snapshot=_peer_snapshot,
                _same=_same_tape) -> dict:
    """Peers are {silver, dollar} -> sound frame | None.  A junk
    value (a 200-char string used to read "available" by len()),
    an unknown/confusable/duplicate peer name, a same-tape
    twin, or a dissenting claim/secret column is a named
    refusal.  Returns the canonical snapshot (plain copies,
    capitalized OHLC normalized) the caller must measure
    with — the checked frames, never a re-read of the
    caller's mapping (data14c)."""
    if peers is None:
        return {}
    if not isinstance(peers, dict):
        raise ValueError("peers must map silver/dollar to frames")  # noqa: TRY004
    canonical, dissent, unsound = _snapshot(peers)
    if dissent:
        raise ValueError("peers must map silver/dollar to frames")
    if _same(canonical.get("silver"),
                  canonical.get("dollar")):
        raise ValueError("silver and dollar peers are the same tape")
    for name in _names:
        if name in unsound:
            raise ValueError(f"peer {name!r} is not a sound frame")
    return canonical


def check_states(df, states, families=None) -> None:
    """States must BE the states read from this frame — identity,
    not just length: each state's index/timestamp/close must match
    its bar (bare/aliased namespaces and same-length states from
    another window simulated signals on bars they never saw).
    When feature ``families`` are scored, every state must carry
    its FeatureSet — a combo run on plain states silently scored
    as baseline and read as a measurement."""
    if not isinstance(states, (list, tuple)) \
            or len(states) != len(df):
        raise ValueError("states must align 1:1 with df bars")
    closes = None
    if "close" in getattr(df, "columns", []):
        closes = pd.to_numeric(df["close"], errors="coerce") \
            .to_numpy(dtype=float)
    seen: set[int] = set()
    for i, state in enumerate(states):
        if id(state) in seen:
            raise ValueError("states must align 1:1 with df bars")
        seen.add(id(state))
        stamp = getattr(state, "timestamp", None)
        atr = _fin(getattr(state, "atr", None))
        if _int_ok(getattr(state, "index", None)) != i \
                or not isinstance(stamp, pd.Timestamp) \
                or stamp != df.index[i] \
                or atr is None or atr < 0:
            raise ValueError(
                "states were not read from this frame (identity)")
        if closes is not None:
            close = _fin(getattr(state, "close", None))
            if close is None or not math.isfinite(closes[i]) \
                    or abs(close - closes[i]) > 1e-9 * max(
                        1.0, abs(closes[i])):
                raise ValueError(
                    "states were not read from this frame (close)")
        if families is not None:
            feats = getattr(state, "features", None)
            if feats is None or _int_ok(
                    getattr(feats, "index", None)) != i:
                raise ValueError(
                    "feature families scored on unfeatured states")


def _dup_plain_keys(mapping) -> bool:
    """Two stored entries under one plain key (a lying-eq str
    subclass holds both): collapsing them last-wins lets the
    second voice silently replace the first (data14c)."""
    seen = set()
    for k in dict.__iter__(mapping):
        plain = str.__str__(k) if isinstance(k, str) else None
        if plain is None or plain in seen:
            return True
        seen.add(plain)
    return False


def count_measured(book, key: str) -> bool:
    """True when a count field is present, an exact int, and at or
    above the verdict floor.  Absent counts are unmeasured — the
    legacy pass let a 1-signal result with no trades/n/window
    verdict ADDS against a measured book."""
    if not isinstance(book, dict) or _dup_plain_keys(book):
        return False
    book = _plain_dict(book)    # stored snapshot, no flip
    if book is None or key not in book:
        return False
    n = _int_ok(book.get(key))
    return n is not None and n >= MIN_VERDICT_TRADES


def book_consistent(book, count_key: str = "trades") -> bool:
    """pf / win_rate / avg_r / return_pct / max_dd_pct that can
    coexist in one book (book_metrics arithmetic): pf<1 iff avg<0,
    pf=1 iff avg=0, pf inf iff every trade won, win_rate is
    wins/count, avg<0 cannot compound to a positive return, and
    drawdown is 0 only when the curve never fell.  Fields that
    are present must agree; a forged pf=0/win=0/avg=-10 book
    claiming +5% is unmeasured.  (Counts/window/n_signals are
    checked by the caller — absent counts never reach here as
    measured.)"""
    if isinstance(book, dict) and _dup_plain_keys(book):
        return False
    book = _plain_dict(book)
    if book is None:
        return False
    count = _int_ok(book.get(count_key))
    if count is not None and not 0 <= count <= 10 ** 7:
        return False    # huge-int count: unmeasured, no crash
    # Synonym/secret twin keys beside the honest vocabulary are
    # dissent in a second language (bt11b), never metadata.
    if not set(book) <= {count_key, "trades", "n", "lo", "hi",
                         "win_rate", "pf", "return_pct",
                         "max_dd_pct", "sharpe", "avg_r",
                         "avg_hold"}:
        return False
    pf_raw = book.get("pf")
    pf = _fin(pf_raw)
    pf_inf = _pf_value(pf_raw) == float("inf")
    if "pf" in book and pf is None and not pf_inf:
        return False
    if pf is not None and pf < 0:
        return False
    win = _fin(book.get("win_rate")) if "win_rate" in book else None
    if "win_rate" in book and (win is None or not 0.0 <= win <= 100.0):
        return False
    avg = _fin(book.get("avg_r")) if "avg_r" in book else None
    if "avg_r" in book and avg is None:
        return False
    ret = _fin(book.get("return_pct")) \
        if "return_pct" in book else None
    if "return_pct" in book and (ret is None or ret < -100.0):
        return False
    dd = _fin(book.get("max_dd_pct")) \
        if "max_dd_pct" in book else None
    if "max_dd_pct" in book and (dd is None or not 0.0 <= dd <= 100.0):
        return False
    sharpe = _fin(book.get("sharpe")) if "sharpe" in book else None
    if "sharpe" in book and sharpe is None:
        return False        # NaN/inf sharpe is forged, not absent
    hold = _fin(book.get("avg_hold")) if "avg_hold" in book else None
    if "avg_hold" in book and (hold is None or hold < 0):
        return False
    if count == 0:
        # An empty book is honest zeros, not a pf<1/avg=0
        # contradiction: every present field must read zero.
        return all(v in (None, 0, 0.0) for v in
                   (pf, win, avg, ret, dd, sharpe, hold)) \
            and not pf_inf
    if (avg is not None and abs(avg) > 1e6) \
            or (sharpe is not None and abs(sharpe) > 1e6) \
            or (pf is not None and pf > 1e15) \
            or (ret is not None and ret > 1e15):
        return False        # magnitude-forged book, not a result
    if sharpe is not None and avg is not None and (
            (avg > 0 and sharpe < 0) or (avg < 0 and sharpe > 0)
            or (avg == 0 and sharpe != 0)):
        return False
    if win is not None and count:
        wins = round(win * count / 100.0)
        if abs(win - 100.0 * wins / count) > 1e-6:
            return False
    if count and win is not None and avg is not None \
            and "pf" in book and not _pf_coherent(
                count, win, avg, pf_raw):
        return False    # epsilon/capped gross geometry (bt12b)
    if pf_inf:
        if win is not None and win != 100.0:
            return False
        if avg is not None and avg <= 0:
            return False
    elif pf is not None:
        if pf == 0 and win is not None and win != 0:
            return False
        if pf > 0 and win is not None and win == 0:
            return False
        if win is not None and win == 100.0:
            return False       # no losses: pf is inf, never finite
        if avg is not None and (
                (pf < 1.0 and avg >= 0) or (pf > 1.0 and avg <= 0)
                or (pf == 1.0 and avg != 0)):
            return False
    if win is not None and avg is not None and (
            (win == 0 and avg > 0) or (win == 100.0 and avg <= 0)):
        return False
    if hold is not None and count and hold < 1.0:
        return False        # identified trades hold >= 1 bar
    if hold is not None and count and abs(
            hold * count - round(hold * count)) > 1e-6:
        return False        # mean of integer holds (bt11b)
    if sharpe is not None and abs(sharpe) > 1e6:
        return False
    if dd is not None and dd == 0 and count and win is not None \
            and win < 100.0 and pf is not None and pf > 0:
        return False        # losing trades: the curve fell
    if ret is not None and avg is not None and count:
        mean_factor = 1.0 + 0.01 * avg
        if mean_factor > 0:
            bound = min(math.expm1(min(
                count * math.log(mean_factor), 30.0)) * 100.0,
                1e15)
            if ret > bound + 1e-6 * max(1.0, abs(bound)):
                return False    # beyond Jensen bound (bt10b)
    if not _book_geometry_ok(
            count, win, pf_raw if pf_inf or pf is not None else None,
            avg, ret, dd, sharpe):
        return False    # DD/return/Sharpe geometry (bt11b)
    if ret is not None:
        if avg is not None and ((avg < 0 and ret >= 0)
                                or (avg == 0 and ret > 0)):
            return False
        if win is not None and ((win == 0 and ret > 0)
                                or (ret > 0 and win == 0)):
            return False
        if dd is not None and ((dd == 0 and ret < 0)
                               or (ret == -100.0 and dd != 100.0)):
            return False
    return True


def result_counts_ok(res) -> bool:
    """n_signals is an exact int covering every sub-book count
    (book trades and shadow n are subsets of the outcomes)."""
    n = _int_ok(getattr(res, "n_signals", None))
    if n is None or n < 0:
        return False
    for book, key in ((getattr(res, "book60", None), "trades"),
                      (getattr(res, "book50", None), "trades"),
                      (getattr(res, "shadow", None), "n"),
                      (getattr(res, "shadow60", None), "n")):
        if isinstance(book, dict):
            if _dup_plain_keys(book):
                return False
            book = _plain_dict(book)
        if isinstance(book, dict) and key in book:
            c = _int_ok(book.get(key))
            if c is None or c < 0 or c > n:
                return False
    return True


@dataclass
class ConfigResult:
    name: str
    n_signals: int
    book60: dict
    book50: dict
    shadow: dict          # slice_stats over ALL simulated outcomes
    shadow60: dict        # slice_stats over outcomes with score >= 60:
                          # the per-signal quality of what a family
                          # PROMOTES into the traded region (no lock)
    window: tuple | None = None   # window_key(df) the config ran on


def _run_config(df: pd.DataFrame, states, years: float,
                families: frozenset | None, name: str) -> ConfigResult:
    # Years are DERIVED from the frame span, never trusted from
    # the caller: years=1e-9 inflated Sharpe by ~30000x.  The
    # parameter stays for call-site compatibility and is ignored.
    # _check_run_frame returns (years, primary, thresholds);
    # years is the span float alone — the whole tuple in
    # SuiteResult/AblationResult.years failed the suite's own
    # window check and poisoned book_metrics (battery45 C).
    years, _primary, _thresholds = _check_run_frame(df, 60.0)
    families = check_families(families)
    if isinstance(states, (list, tuple)):
        states = list(states)   # one plain pass: no flipping list
    check_states(df, states, families=families)
    detector = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=60.0,
        feature_families=families, **P2_FLAGS))
    signals = detector.scan(states)
    outcomes = []
    for sig in signals:
        o = simulate_signal_v2(df, sig)
        if o is not None:
            outcomes.append(o)
    return ConfigResult(
        name=name, n_signals=len(outcomes),
        book60=book_metrics(build_book(outcomes, 60.0), years),
        book50=book_metrics(build_book(outcomes, 50.0), years),
        shadow=slice_stats(outcomes),
        shadow60=slice_stats([o for o in outcomes
                              if _fin(o.signal.score) is not None
                              and o.signal.score >= 60.0]),
        window=window_key(df),
    )


@dataclass
class AblationResult:
    bars: int
    start: str
    end: str
    years: float
    peers_available: dict = field(default_factory=dict)
    base: ConfigResult | None = None
    families: dict = field(default_factory=dict)   # name -> ConfigResult
    all_features: ConfigResult | None = None



def run_ablation(df: pd.DataFrame, peers: dict | None = None,
                 families: tuple = FAMILIES,
                 _vocab=FAMILIES, _names=PEER_NAMES,
                 _check_peers=check_peers,
                 _check_families=check_families,
                 _same=_same_tape,
                 _available=peers_available) -> AblationResult:
    # _check_run_frame returns (years, primary, thresholds);
    # years is the span float alone — the whole tuple in
    # SuiteResult/AblationResult.years failed the suite's own
    # window check and poisoned book_metrics (battery45 C).
    years, _primary, _thresholds = _check_run_frame(df, 60.0)
    if len(df) < 60:
        raise ValueError("ablation frame too short to measure")
    # One checked snapshot each (data14c): re-reading the
    # caller's peers/families after the check let a flipping
    # iterable or a mutated frame rebind the run to unchecked
    # data.  Gold served as a peer refuses before measuring.
    peers = _check_peers(peers) if peers is not None else None
    if peers:
        for name in _names:
            if _same(peers.get(name), df, flat_b_exempt=True):
                raise ValueError(
                    f"peer {name!r} is the gold tape itself")
    checked = _check_families(families, allow_none=False)
    families = tuple(f for f in _vocab if f in checked)

    plain_states = MarketReader().read(df)
    base = _run_config(df, plain_states, years, None, "Phase 2 baseline")

    featured_states = MarketReader().read(df)
    FeatureEngine().attach(df, featured_states, peers)
    fam_results = {}
    for fam in families:
        fam_results[fam] = _run_config(
            df, featured_states, years, frozenset([fam]), fam)
    all_res = _run_config(df, featured_states, years,
                          frozenset(families), "ALL families")

    peers_avail = _available(peers, df)
    return AblationResult(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=years, peers_available=peers_avail, base=base,
        families=fam_results, all_features=all_res)


def verdict_for(base: ConfigResult, res: ConfigResult) -> str:
    """Mechanical verdict from the two deltas (book return in pp,
    shadow-@>=60 avg-R).  FEATURES.md prints the numbers beside it.

    UNMEASURED — never NEUTRAL/ADDS/DILUTES — when either side is
    non-finite, carries an impossible return (<-100%: equity is
    floored), has absent/tiny/forged trade counts or window, has
    n_signals below its own book counts, carries pf/win/avg that
    cannot coexist, or ran on different data than the other side.
    Forged containers read UNMEASURED, never a crash."""
    try:
        raw_books = [getattr(res, "book60", None),
                     getattr(base, "book60", None),
                     getattr(res, "shadow60", None),
                     getattr(base, "shadow60", None)]
        if any(not isinstance(b, dict) for b in raw_books):
            return "UNMEASURED"
        if base is not res and (raw_books[0] is raw_books[1]
                                or raw_books[2] is raw_books[3]):
            return "UNMEASURED"  # one book respelled as both sides
        # Plain snapshots: a dict subclass whose get() flips its
        # story between the consistency check and the delta read
        # must not verdict on two different books.
        books = [_plain_dict(b) for b in raw_books]
        if any(b is None for b in books):
            return "UNMEASURED"
        wa, wb = getattr(base, "window", None), \
            getattr(res, "window", None)
        wa = tuple(tuple.__iter__(wa)) if isinstance(wa, tuple) else wa
        wb = tuple(tuple.__iter__(wb)) if isinstance(wb, tuple) else wb
        if not window_ok(wa) or not window_ok(wb) or wa != wb:
            return "UNMEASURED"  # absent/different data: no comparison
        # Plain stored ints only: a lying-int subclass whose
        # comparisons deny its stored value must not cover a
        # book it does not cover (bt12b).
        shadow_n = [_int_ok(books[2].get("n")),
                    _int_ok(books[3].get("n"))]
        book_n = [_int_ok(books[0].get("trades")),
                  _int_ok(books[1].get("trades"))]
        if (shadow_n[0] is not None and book_n[0] is not None
                and shadow_n[0] < book_n[0]) or (
                shadow_n[1] is not None and book_n[1] is not None
                and shadow_n[1] < book_n[1]):
            return "UNMEASURED"  # book not subset of promoted
        if not (count_measured(books[0], "trades")
                and count_measured(books[1], "trades")
                and count_measured(books[2], "n")
                and count_measured(books[3], "n")):
            return "UNMEASURED"
        if not (result_counts_ok(base) and result_counts_ok(res)):
            return "UNMEASURED"
        n_signals = [_int_ok(getattr(base, "n_signals", None)),
                     _int_ok(getattr(res, "n_signals", None))]
        if any(v is None for v in n_signals):
            return "UNMEASURED"
        if max(n_signals) > _int_ok(wa[2]):
            return "UNMEASURED"  # more signals than bars in window
        if not (book_consistent(books[0])
                and book_consistent(books[1])
                and book_consistent(books[2], "n")
                and book_consistent(books[3], "n")):
            return "UNMEASURED"
        vals = [_fin(books[0].get("return_pct")),
                _fin(books[1].get("return_pct")),
                _fin(books[2].get("avg_r")),
                _fin(books[3].get("avg_r"))]
        if any(v is None for v in vals) or vals[0] < -100.0 \
                or vals[1] < -100.0:
            return "UNMEASURED"
        d_ret = vals[0] - vals[1]
        d_shadow = vals[2] - vals[3]
        if d_ret > 1.0 and d_shadow >= -0.005:
            return "ADDS"
        if d_ret < -1.0 or d_shadow < -0.010:
            return "DILUTES"
        return "NEUTRAL"
    except Exception:  # noqa: BLE001 - verdict crash guard
        return "UNMEASURED"      # forged shape: unmeasured, no crash


def _fmt(v, spec: str) -> str:
    f = _fin(v)
    if f is not None:
        return format(f, spec)
    return "inf" if _pf_value(v) == float("inf") else "—"


def _plain_config(res):
    """Plain ConfigResult copy read once (bt12b): a property
    that flips book60 between the row check and the render
    must not print numbers no check ever saw.  Returns
    (copy, book-object ids for the shared-book guard)."""
    raw = {}
    ids = {}
    for attr in ("book60", "book50", "shadow", "shadow60"):
        value = getattr(res, attr, None)
        ids[attr] = id(value)
        if isinstance(value, dict) and _dup_plain_keys(value):
            value = {}
        plain = _plain_dict(value)
        raw[attr] = plain if plain is not None else value
    window = getattr(res, "window", None)
    if isinstance(window, tuple):
        window = tuple(tuple.__iter__(window))
    n_signals = _int_ok(getattr(res, "n_signals", None))
    name = getattr(res, "name", "")
    copy = ConfigResult(
        name if type(name) is str else "", n_signals, raw["book60"],
        raw["book50"], raw["shadow"], raw["shadow60"],
        window=window)
    return copy, ids


def check_anchor(res, return_pct: float, pf: float,
                 trades: int = 199) -> None:
    """An anchor row must reproduce its documented numbers or the
    whole comparison is invalid — a drifted anchor (-50% / 3
    trades) used to print under a "must reproduce" heading."""
    ret_f, pf_f, trades_i = _fin(return_pct), _fin(pf), _int_ok(trades)
    if ret_f is None or ret_f < -100.0 or pf_f is None or pf_f < 0 \
            or trades_i is None or trades_i <= 0:
        raise ValueError("anchor expectation itself is forged "
                         "(NaN params passed every comparison)")
    res, _ids = _plain_config(res)
    book = res.book60
    if not isinstance(book, dict) \
            or _int_ok(book.get("trades")) != trades_i \
            or _fin(book.get("return_pct")) is None \
            or abs(_fin(book["return_pct"]) - ret_f) > 0.05 \
            or _fin(book.get("pf")) is None \
            or abs(_fin(book["pf"]) - pf_f) > 0.005 \
            or not result_counts_ok(res) \
            or not book_consistent(book):
        raise ValueError(
            f"anchor does not reproduce {ret_f:+.2f}% / "
            f"PF {pf_f:.2f} / {trades_i} trades — comparison invalid")


def check_report_row(res) -> None:
    """A report row's books must be complete, typed, internally
    consistent numbers — forged/missing fields are a named
    refusal, never a KeyError or a printed nan."""
    res, _ids = _plain_config(res)
    books = [res.book60, res.book50, res.shadow60]
    if any(not isinstance(b, dict) for b in books) \
            or res.n_signals is None \
            or not result_counts_ok(res):
        raise ValueError("report row is not a measured result")
    for key in ("trades", "pf", "return_pct", "max_dd_pct", "avg_r"):
        if key not in books[0]:
            raise ValueError(f"report row book60 missing {key}")
    if _int_ok(books[0]["trades"]) is None \
            or _int_ok(books[2].get("n")) is None \
            or _fin(books[0]["return_pct"]) is None \
            or _fin(books[0]["max_dd_pct"]) is None \
            or _fin(books[0]["avg_r"]) is None \
            or _fin(books[2].get("avg_r")) is None \
            or _fin(books[1].get("return_pct")) is None \
            or not book_consistent(books[0]) \
            or not book_consistent(books[1]) \
            or not book_consistent(books[2], "n") \
            or _int_ok(books[2]["n"]) < _int_ok(books[0]["trades"]):
        raise ValueError("report row numbers are forged/inconsistent")


def _row(label: str, base: ConfigResult, res: ConfigResult) -> str:
    if type(label) is not str or "|" in label or "\n" in label:
        raise ValueError("report row label would forge table rows")
    # Snapshot once, check and render the same plain copies:
    # re-reading res.book60 for the render was a property-flip
    # TOCTOU printing forged numbers under a checked row.
    base_c, base_ids = _plain_config(base)
    res_c, res_ids = _plain_config(res)
    check_report_row(base_c)
    check_report_row(res_c)
    b, r = res_c.book60, res_c.book50
    delta = None
    if _fin(res_c.shadow60.get("avg_r")) is not None \
            and _fin(base_c.shadow60.get("avg_r")) is not None:
        delta = _fin(res_c.shadow60["avg_r"]) \
            - _fin(base_c.shadow60["avg_r"])
    shared = base is not res and (
        base_ids["book60"] == res_ids["book60"]
        or base_ids["shadow60"] == res_ids["shadow60"])
    verdict = "UNMEASURED" if shared else verdict_for(base_c, res_c)
    return (
        f"| {label} | {res_c.n_signals} | "
        f"{_int_ok(res_c.shadow60['n'])} | "
        f"{_int_ok(b['trades'])} | {_fmt(b['pf'], '.2f')} | "
        f"{_fmt(b['return_pct'], '+.2f')}% | "
        f"{_fmt(b['max_dd_pct'], '.2f')}% | "
        f"{_fmt(b['avg_r'], '+.3f')} | "
        f"{_fmt(res_c.shadow60['avg_r'], '+.3f')} | "
        f"{_fmt(delta, '+.3f')} | "
        f"{_fmt(r['return_pct'], '+.2f')}% | "
        f"{verdict} |")


def build_features_report(r: AblationResult) -> str:
    base = getattr(r, "base", None)
    if not isinstance(r, AblationResult) or base is None \
            or getattr(r, "all_features", None) is None \
            or not isinstance(getattr(r, "families", None), dict) \
            or set(r.families) != set(FAMILIES) \
            or any(not isinstance(v, ConfigResult)
                   for v in r.families.values()) \
            or not isinstance(base, ConfigResult) \
            or not isinstance(r.all_features, ConfigResult) \
            or _int_ok(getattr(r, "bars", None)) is None \
            or r.bars <= 0 or _fin(getattr(r, "years", None)) is None \
            or r.years <= 0 or not isinstance(r.start, str) \
            or not isinstance(r.end, str):
        raise ValueError("ablation report needs base + every family "
                         "+ all-features results")
    check_peers_available(r.peers_available)
    rows = [base, r.all_features, *r.families.values()]
    if len({id(getattr(x, "book60", None)) for x in rows}) != len(rows):
        raise ValueError("ablation rows share one book dict "
                         "respelled as every config")
    if len({id(x) for x in rows}) != len(rows):
        raise ValueError("ablation rows are the same result object "
                         "respelled as every config")
    if not window_ok(getattr(base, "window", None)) \
            or any(getattr(x, "window", None) != base.window
                   for x in rows) \
            or r.bars != base.window[2] or r.start != base.window[0] \
            or r.end != base.window[1]:
        raise ValueError("ablation header does not match the window "
                         "the configs ran on")
    span_years = (pd.Timestamp(r.end) - pd.Timestamp(r.start)) \
        .total_seconds() / (365.25 * 86400)
    if abs(r.years - span_years) > max(0.05, 0.1 * span_years):
        raise ValueError("ablation years do not match its window")
    check_anchor(base, 18.17, 1.16)
    lines = [
        "# GoldenSwing — Feature Layer (Phase 3)",
        "",
        f"**Data:** GC=F hourly, {r.bars:,} bars, {r.start} → {r.end} "
        f"({_fmt(r.years, '.2f')} years). Same Phase-2 "
        "entries/exits/costs; the "
        "ONLY change per row is which feature families add score "
        "backing in the detector.",
        "",
        peers_line(r.peers_available),
        "",
        f"## Baseline (Phase 2, features off) — book @ ≥60",
        "",
        f"{base.book60['trades']} trades · PF "
        f"{_fmt(base.book60['pf'], '.2f')} · "
        f"return {_fmt(base.book60['return_pct'], '+.2f')}% · maxDD "
        f"{_fmt(base.book60['max_dd_pct'], '.2f')}% · "
        f"shadow-@≥60 avg R "
        f"{_fmt(base.shadow60['avg_r'], '+.3f')} over "
        f"{base.shadow60['n']} "
        "promoted signals.",
        "This MUST reproduce BACKTEST2.md (+18.17%, PF 1.16, 199 trades) "
        "— the feature layer is flag-gated off here.",
        "",
        "## Ablation — one family at a time, then all",
        "",
        "\"Promoted\" = signals the config scores at >= 60 (the traded "
        "region); \"Shadow @≥60\" grades those signals standalone, "
        "without the sequential book lock — it measures the QUALITY of "
        "what a family promotes, which is where dilution shows up.",
        "",
        "| Config | Signals | Promoted | Book trades | PF | Return | "
        "MaxDD | Book avg R | Shadow @≥60 avg R | Δ shadow R | "
        "Book@50 return | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        _row("Phase 2 baseline", base, base).replace(
            verdict_for(base, base), "—"),
    ]
    for fam in FAMILIES:
        lines.append(_row(fam, base, r.families[fam]))
    lines.append(_row("ALL families", base, r.all_features))
    lines += [
        "",
        "Verdict rule: ADDS = book return up > 1pp without poisoning "
        "the promoted-signal grade (Δ shadow @≥60 >= -0.005R); "
        "DILUTES = book down > 1pp OR shadow @≥60 avg R down > 0.010R; "
        "else NEUTRAL.  A DILUTES family is flagged here, not silently "
        "kept: it should stay OFF in the detector config until "
        "re-designed.",
        "",
        "## Caveats",
        "",
        "- One instrument, one timeframe, one window (same in-sample "
        "window the Phase-2 design decisions were made on).  Ablation "
        "deltas are diagnostics, not out-of-sample proof.",
        "- Score deltas per family are hand-set priors (see "
        "goldenswing/golden/detector.py `_feat_*`), not fitted — a "
        "family can fail because its WEIGHT is wrong, not because the "
        "feature carries no information.  The shadow grade helps tell "
        "those apart only partly.",
        "- Feature families are correlated with the core families "
        "(e.g. MTF re-uses trend information); solo deltas do not sum "
        "to the ALL delta.",
        "",
    ]
    return "\n".join(lines)


def main3(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="GoldenSwing Phase-3 ablation",
                                 allow_abbrev=False)
    ap.add_argument("--refresh-data", action=_NoDupAction, nargs=0,
                    const=True, default=False)
    ap.add_argument("--cache", type=str, default=str(DEFAULT_CACHE),
                    action=_NoDupAction)
    args = ap.parse_args(argv)

    df = load_gold_h1(Path(args.cache), refresh=args.refresh_data)
    peers = load_peers(refresh=args.refresh_data)
    result = run_ablation(df, peers)
    report = build_features_report(result)
    out = REPO_ROOT / "FEATURES.md"
    _write_report_file(out, report)
    print(report)
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main3()
