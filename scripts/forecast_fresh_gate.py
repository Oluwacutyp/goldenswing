"""Fresh-window forecast gate measurement (forecast-gate lane).

PREDECLARED DESIGN — written before any number below was seen:

- Data: MT5 export 2025-12-01..2026-12-11 (real stack frames,
  open-stamped, tick volume + spread per bar), TFs
  M5/M15/M30/H1/H2/H4/D1.
- Features: mtf-v4 widening (M30/H2, volume/spread, session
  cyclical, composed cross-TF) vs mtf-v3-equivalent subset —
  same rows, same split, ablation reported, not selected on.
  OUTCOME (2026-12-12): v4 failed the ship rule on B and was
  reverted; this script now measures the shipped frame. Full
  numbers: ~/workspace/gs-forecast-verify/LANE_RECORD.md.
- Split: train rows with decision instant < 2026-09-21 11:00 UTC
  (the frozen gate holdout start), horizon-24 purged. Holdout A
  = 2026-09-21..2026-10-19 (the contaminated gate window,
  reported for continuity only). Holdout B = 2026-10-20..
  2026-12-11 (fresh, never measured by any lane; labels need
  24 H1 bars forward so the last labelled row is ~Dec 10).
- Models: forecast module's own _fit_on_rows, horizon 24,
  firing threshold 0.60, gates p5-gates-v1 unchanged.
- Ship rule (predeclared): mtf-v4 ships if on holdout B its
  AUCs are within 0.01 of v3-subset in both directions AND
  friction hit rate is not worse; live evidence wiring only
  if all four p5 gates PASS on B. Otherwise the wall is named
  with numbers and v4 does not ship on hope.

Usage: python scripts/forecast_fresh_gate.py [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast import mtf as mtf_mod
from goldenswing.forecast.governance import evaluate_gates
from goldenswing.forecast.labels import build_labels_for_horizon
from goldenswing.forecast.mtf import _fit_on_rows, build_mtf_frame, calibrated_probs

EXPORT = Path("/home/hatch/workspace/gs-mt5-export-20261211")
HORIZON = 24
THRESHOLD = 0.60
TRAIN_END = pd.Timestamp("2026-09-21 11:00", tz="UTC")
A_END = pd.Timestamp("2026-10-20", tz="UTC")


def _key_norms(key) -> set:
    """Every identity a key claims: plain, percent/unicode-
    escape/HTML-entity/base64/hex decoded, rot13 and reversed
    spellings, composed iteratively (round11: double-encoded
    and reversed-encoded siblings decoded only once before),
    each NFKC/casefolded with homoglyph and leet folded,
    alphanumerics only."""
    if type(key) is not str or not key or len(key) > 256:
        return set()
    import base64 as _b64
    import codecs as _codecs
    import html as _html
    import re as _re
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote

    def _decoded(text):
        out = {_unquote(text), _html.unescape(text),
               _codecs.decode(text, "rot_13"), text[::-1]}
        if "\\u" in text or "\\x" in text:
            try:
                out.add(text.encode("utf-8").decode(
                    "unicode_escape"))
            except (UnicodeDecodeError, ValueError):
                pass
        compact = text.strip()
        if len(compact) >= 4 and _re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", compact):
            padded = compact + "=" * (-len(compact) % 4)
            for decoder in (_b64.b64decode,
                            _b64.urlsafe_b64decode):
                try:
                    raw = decoder(padded, validate=False)
                    plain = raw.decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain.isprintable():
                    out.add(plain)
        if len(compact) >= 4 and len(compact) % 2 == 0 \
                and _re.fullmatch(r"[0-9a-fA-F]+", compact):
            try:
                plain = bytes.fromhex(compact).decode("utf-8")
                if plain.isprintable():
                    out.add(plain)
            except (UnicodeDecodeError, ValueError):
                pass
        return {t for t in out if t and len(t) <= 256}

    candidates = {key}
    frontier = {key}
    for _ in range(3):
        nxt = set()
        for text in frontier:
            nxt |= _decoded(text)
        nxt -= candidates
        if not nxt or len(candidates) > 64:
            break
        candidates |= nxt
        frontier = nxt
    confusable = {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "х": "x", "у": "y", "к": "k", "м": "m", "н": "h",
        "т": "t", "в": "b", "α": "a", "ο": "o", "ρ": "p",
        "ε": "e", "τ": "t", "υ": "u", "χ": "x", "ι": "i",
        "κ": "k", "ν": "v", "ѕ": "s", "і": "i", "ј": "j",
        "һ": "h", "ԁ": "d", "ɡ": "g", "ℓ": "l",
        "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
        "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
        "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
        "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
        "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
        "ˣ": "x",
    }
    leet = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
            "7": "t", "8": "b", "9": "g", "@": "a", "$": "s",
            "€": "e", "+": "t", "!": "i", "|": "l"}
    out = set()
    for cand in candidates:
        norm = _ud.normalize("NFKC", cand).casefold()
        norm = "".join(confusable.get(ch, leet.get(ch, ch))
                       for ch in norm)
        norm = "".join(ch for ch in norm if ch.isalnum())
        if norm:
            out.add(norm)
    return out

def _respelled_key(key, known) -> bool:
    """True when ``key`` is not an exact known field but
    claims a known field's identity under any respelling."""
    if type(key) is str and key in known:
        return False
    known_norms = set()
    for name in known:
        known_norms |= _key_norms(name)
    return bool(_key_norms(key) & known_norms)

def _check_frame(df, name):
    """Corrupt/shuffled/future OHLCV is not a forecast sample:
    sorting hid shuffles, NaN/high<low flowed into features.
    Bool/string columns coerced under to_numeric (True->1.0,
    "4000"->4000) and duplicate columns hid a second claim
    on the same bar field (intel6c)."""
    import math as _math
    from datetime import datetime, timedelta, timezone
    # Exact export vocabulary only (intel7c): a respelled
    # duplicate ("Close", " close", zero-width) is a second
    # claim on a bar field, and an arbitrary extra column
    # is not an MT5 export field.
    _allowed = {"open", "high", "low", "close", "volume",
                "tick_volume", "real_volume", "spread"}
    import re as _re_name
    if type(name) is not str or not _re_name.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
        name = "frame"
    if type(df) is not pd.DataFrame or len(df) == 0 \
            or df.columns.duplicated().any() \
            or any(type(c) is not str or c not in _allowed
                   for c in df.columns) \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None \
            or df.index.hasnans or df.index.has_duplicates:
        raise ValueError(f"{name}: corrupt/respelled frame shape")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{name}: timestamps not increasing")
    # Never mutate the caller's frame: df[col]=vals on a
    # slice is a silent no-op for the parent under
    # Copy-on-Write and a dtype rewrite without it (8a).
    df = df.copy()
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError(f"{name}: future-stamped bars")
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            raise ValueError(f"{name}: missing {col}")
        if df[col].dtype.kind not in "fiu":
            raise ValueError(f"{name}: corrupt {col}")
        vals = df[col].astype(float)
        if vals.isna().any() or not vals.map(_math.isfinite).all():
            raise ValueError(f"{name}: corrupt {col}")
        df[col] = vals
    for _extra in ("spread", "tick_volume", "real_volume"):
        if _extra not in df.columns:
            continue
        if df[_extra].dtype.kind not in "fiu":
            raise ValueError(f"{name}: corrupt {_extra}")
        _vals = df[_extra].astype(float)
        # Negative/infinite spread is fabricated friction;
        # NaN spread stays unknown (refused downstream).
        if (_vals < 0).any() or (_vals > 1e7).any() or _vals.map(
                lambda v: v == float("inf")).any():
            raise ValueError(f"{name}: corrupt {_extra}")
    # Foreign-scale / epsilon prices are not gold bars:
    # 1e11 or 1e-9 "close" graded a different instrument.
    if (df[["open", "high", "low", "close"]] < 0.01).any().any() \
            or (df[["open", "high", "low", "close"]]
                > 1e6).any().any() \
            or (df[["open", "high", "low", "close"]]
                <= 0).any().any() \
            or (df["volume"] < 0).any() \
            or (df["volume"] > 1e12).any() \
            or (df["high"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{name}: impossible OHLCV")
    return df

_TF_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60,
               "H2": 120, "H4": 240, "D1": 1440}


def _check_cadence(df, tf, name):
    """The export's median bar spacing must be its named
    timeframe (round8): a minute tape in the H1 file (or
    an H2 tape wearing H1) grades a different clock than
    the gate design states.  Median, so weekend/holiday
    gaps on an honest tape do not trip it."""
    if len(df) > 2 and tf in _TF_MINUTES:
        gaps = np.diff(df.index.asi8) / 60e9
        median = float(np.median(gaps))
        expected = _TF_MINUTES[tf]
        # Dense-copy dressing (round9): a 31-minute H1 tape
        # and an alternating tape whose median dresses as
        # the named TF both grade a different clock.
        # 55-65min per H1 bar (round10): a 54/66-minute
        # tape dressed as H1 inside the old 10% tolerance.
        if not expected * 55 / 60 <= median \
                <= expected * 65 / 60 \
                or float(np.mean(
                    gaps < expected * 55 / 60)) > 0.02:
            raise ValueError(
                f"{name}: bar cadence {median:g}min is "
                f"not {tf}")
    return df


def _open_no_follow(path):
    """Descriptor-relative open refusing every symlink
    component (round11 ancestor-swap race)."""
    absolute = Path(path).absolute()
    parts = absolute.parts
    fd = os.open(parts[0], os.O_RDONLY
                 | getattr(os, "O_DIRECTORY", 0))
    try:
        for part in parts[1:-1]:
            nxt = os.open(
                part,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NONBLOCK", 0),
                dir_fd=fd)
            os.close(fd)
            fd = nxt
        leaf = os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=fd)
        os.close(fd)
        return leaf
    except BaseException:
        os.close(fd)
        raise

def load_frames() -> dict:
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        path = EXPORT / f"mt5-{tf}-20251201-20261211.csv"
        import stat as _stat
        if path.is_symlink() or any(
                a.is_symlink() for a in path.absolute().parents) \
                or not _stat.S_ISREG(path.lstat().st_mode) \
                or path.lstat().st_nlink > 1:
            raise ValueError(f"{path.name}: not a regular file")
        # Read the opened descriptor (TOCTOU, intel7c):
        # a path swapped after the link check cannot
        # redirect the measurement to another export.
        _fd = _open_no_follow(path)
        try:
            import stat as _st2
            _fst = os.fstat(_fd)
            if not _st2.S_ISREG(_fst.st_mode) \
                    or _fst.st_nlink > 1:
                raise ValueError(
                    f"{path.name}: not a regular file")
            with os.fdopen(os.dup(_fd), "rb") as _fh:
                df = pd.read_csv(_fh)
        finally:
            os.close(_fd)
        _norm = ["".join(c for c in col if c.isalnum()).casefold()
                 if type(col) is str else ""
                 for col in df.columns]
        if len(set(_norm)) != len(_norm) or any(
                type(col) is str and col.strip() != col
                for col in df.columns):
            raise ValueError(
                f"{path.name}: respelled/corrupt columns")
        if "time" not in df.columns \
                or df.columns.duplicated().any() \
                or any(type(c) is not str or "." in c
                       for c in df.columns) \
                or df["time"].dtype.kind in "fiu" \
                or df["time"].astype(str).str.fullmatch(
                    r"[+-]?\d+(\.\d+)?").all():
            # Numeric epoch stamps are not bar times; a
            # duplicated time column is a corrupt export.
            raise ValueError(f"{path.name}: no timestamp column")
        df["time"] = pd.to_datetime(df["time"], utc=True,
                                    errors="coerce")
        if df.empty or df["time"].isna().any():
            raise ValueError(f"{path.name}: empty/NaT bars")
        if df["time"].duplicated().any():
            raise ValueError(f"{path.name}: duplicate timestamps")
        df = df.set_index("time")
        df.index = pd.DatetimeIndex(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames[tf] = _check_cadence(
            _check_frame(df, path.name), tf, path.name)
    return frames


def _strict_floats(values):
    """1-D plain floats or None.  Bool/str/complex elements
    coerced under dtype=float (True->1.0, "0.9"->0.9), a 2-D
    array ravelled into alignment, and a huge int crashed
    the conversion — corrupt is unmeasured, never coerced."""
    try:
        raw = np.asarray(values, dtype=object)
    except (TypeError, ValueError):
        return None
    if raw.ndim != 1:
        return None
    out = np.empty(len(raw), dtype=float)
    for i, v in enumerate(raw):
        if type(v) not in (int, float) and not (
                isinstance(v, (np.integer, np.floating))
                and type(v).__module__ == "numpy"):
            return None
        try:
            out[i] = float(v)
        except OverflowError:
            return None
    return out


def _prob_label_arrays(probs, labels):
    """(probs, labels) as finite float arrays, or None.

    Empty/NaN/out-of-range probs and non-binary labels are
    UNMEASURED — ece([]) used to return 0.0, perfect
    calibration on zero samples."""
    probs = _strict_floats(probs)
    labels = _strict_floats(labels)
    if probs is None or labels is None:
        return None
    if len(probs) == 0 or len(probs) != len(labels):
        return None
    if not np.isfinite(probs).all() \
            or (probs < 0).any() or (probs > 1).any():
        return None
    if not set(np.unique(labels)) <= {0.0, 1.0}:
        return None
    return probs, labels


def ece(probs, labels, n_bins=10):
    if isinstance(n_bins, bool) \
            or not isinstance(n_bins, (int, np.integer)) \
            or not 1 <= int(n_bins) <= 1000:
        return None
    n_bins = int(n_bins)
    pair = _prob_label_arrays(probs, labels)
    if pair is None:
        return None
    probs, labels = pair
    edges = np.linspace(0, 1, n_bins + 1)
    total = 0.0
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (probs >= lo) & (probs < hi if b < n_bins - 1
                                else probs <= hi)
        if mask.sum():
            total += abs(probs[mask].mean()
                         - labels[mask].mean()) * mask.mean()
    return float(total)


def auc(y, p):
    pair = _prob_label_arrays(p, y)
    if pair is None or len(np.unique(pair[1])) < 2:
        return None
    return float(roc_auc_score(pair[1], pair[0]))


def _friction_refused(fired, spread, atr):
    """Fired signals refused by the friction gate.

    Unknown spread (NaN/negative) or unknown/non-positive ATR
    refuses: NaN comparisons are False, so a fired signal with
    no spread measurement used to SURVIVE the friction gate
    and count toward the hit rate.  Shape/type junk raises:
    "False" coerced to a fired signal under dtype=bool and a
    short spread array broadcast over every signal."""
    fired_arr = np.asarray(fired)
    spread_arr = _strict_floats(spread)
    atr_arr = _strict_floats(atr)
    if fired_arr.dtype.kind != "b" or fired_arr.ndim != 1 \
            or spread_arr is None or atr_arr is None \
            or not (len(fired_arr) == len(spread_arr)
                    == len(atr_arr)):
        raise ValueError(
            "friction inputs are not aligned bool/float arrays")
    # Zero/epsilon spread is a corrupt quote, not free
    # execution: below one XAUUSDm point refuses.
    known = np.isfinite(spread_arr) & (spread_arr >= 0.001) \
        & np.isfinite(atr_arr) & (atr_arr > 0)
    ratio = np.where(known,
                     spread_arr / np.where(known, atr_arr, 1.0),
                     np.inf)
    return fired_arr & (~known | (ratio > 0.10))


def measure(X, y_up, y_dn, atr_row, spread_row, train_mask,
            hold_mask, label,
            spread_source="h1_bar_spread_points_x_"
            "hardcoded_xauusdm_point"):
    # Closed label vocabulary: an arbitrary string never
    # prints/journals as the measured system (intel7c).
    if label not in ("A_gate_window", "B_fresh", "B_expanding"):
        label = "measure"
    if type(X) is not pd.DataFrame or len(X.columns) == 0 \
            or X.columns.duplicated().any() \
            or any(type(c) is not str for c in X.columns) \
            or any(X[c].dtype.kind not in "fiu"
                   for c in X.columns):
        raise ValueError("measure: X is not a clean numeric frame")
    _synonym_cols = {
        "islive", "golive", "live", "approved", "cleared",
        "shadowmode", "gatepassed", "pass", "verdict",
        "graduated", "promoted", "passes", "verdicts",
        "promotions", "approvals", "gatepasses", "livevotes",
        "islivenow", "allowedlive", "shadowdisabled",
        "noshadow", "unblocked", "enabled", "tradable",
        "bullish", "bearish", "longs", "shorts", "upranks"}
    _roots = ("live", "pass", "shadow", "verdict", "approv",
              "promot", "graduat", "tradable", "bullish",
              "bearish", "unblocked", "enabled")
    if any(norm in _synonym_cols
           or any(root in norm for root in _roots)
           for c in X.columns for norm in _key_norms(c)):
        raise ValueError("measure: X is not a clean numeric frame")
    _col_norms = [_key_norms(c) for c in X.columns]
    if any(not norms for norms in _col_norms) or any(
            _col_norms[i] & _col_norms[j]
            for i in range(len(_col_norms))
            for j in range(i + 1, len(_col_norms))):
        raise ValueError("measure: X is not a clean numeric frame")
    if not isinstance(X.index, pd.DatetimeIndex):
        # A positional index states no clock (round9): the
        # gate window graded live on rows that could be
        # any tape at any time.
        raise ValueError(  # noqa: TRY004 — guard channel
            "measure: X index states no clock")
    for mask, name in ((train_mask, "train"), (hold_mask, "hold")):
        arr = np.asarray(mask)
        if arr.dtype.kind != "b" or arr.shape != (len(X),):
            raise ValueError(
                f"measure: {name} mask is not exact booleans "
                "aligned with X")
    train_mask = np.asarray(train_mask)
    hold_mask = np.asarray(hold_mask)
    if (train_mask & hold_mask).any():
        # Overlapping train/holdout is leakage by construction:
        # the gate would grade rows the fit already saw.
        raise ValueError("measure: train/holdout masks overlap")
    if train_mask.any() and hold_mask.any():
        # Purge: a train row whose 24-bar label window
        # reaches the holdout leaked its outcome into the
        # fit, however the masks are stated (intel7c).
        _train_pos = np.flatnonzero(train_mask)
        _hold_pos = np.flatnonzero(hold_mask)
        if _train_pos.max() + HORIZON >= _hold_pos.min() \
                or _hold_pos.max() < _train_pos.min():
            raise ValueError(
                "measure: train/holdout not purged/chronological")
    if isinstance(X.index, pd.DatetimeIndex) and len(X) \
            and (X.index.has_duplicates
                 or not X.index.is_monotonic_increasing):
        raise ValueError("measure: X index is not a clean timeline")
    if isinstance(X.index, pd.DatetimeIndex) and len(X) > 2:
        # Dense/future tape (round8): the gate window is
        # H1 bars that have happened — a minute tape (or a
        # future tape) graded as the H1 holdout went live
        # on perfect scores.  Median spacing, so weekend
        # gaps on an honest H1 tape do not trip it.
        gaps = np.diff(X.index.asi8) / 1e9
        if float(np.median(gaps)) < 3300.0 \
                or float(np.median(gaps)) > 4 * 3600.0 \
                or float(np.mean(gaps < 3300.0)) > 0.02:
            raise ValueError(
                "measure: X is a dense tape, not H1 bars")
        last = X.index[-1]
        if last.tzinfo is None:
            last = last.tz_localize("UTC")
        if last > pd.Timestamp.now(tz="UTC") \
                + pd.Timedelta(days=1):
            raise ValueError(
                "measure: X carries future-stamped bars")
    if _strict_floats(atr_row) is None \
            or len(_strict_floats(atr_row)) != len(X) \
            or _strict_floats(spread_row) is None \
            or len(_strict_floats(spread_row)) != len(X):
        raise ValueError(
            "measure: atr/spread do not align with X")
    atr_row = _strict_floats(atr_row)
    spread_row = _strict_floats(spread_row)
    for labels, name in ((y_up, "y_up"), (y_dn, "y_dn")):
        # A stamped label series grades by its stamps or not
        # at all: reversed stamps read positionally graded
        # outcomes against the wrong bars (intel6c).
        if type(labels) is pd.Series and not labels.index.equals(
                X.index):
            raise ValueError(
                f"measure: {name} stamps do not align with X")
        vals = labels.to_numpy() if type(labels) is pd.Series \
            else labels
        if _strict_floats(vals) is None \
                or len(_strict_floats(vals)) != len(X):
            raise ValueError(
                f"measure: {name} does not align with X")
        _finite = _strict_floats(vals)
        _finite = _finite[np.isfinite(_finite)]
        if not set(np.unique(_finite)) <= {0.0, 1.0}:
            raise ValueError(
                f"measure: {name} labels are not binary")
    # Up/down outcomes are mutually exclusive: both-1 rows
    # make every fired signal hit by construction.
    _yu = _strict_floats(
        y_up.to_numpy() if type(y_up) is pd.Series else y_up)
    _yd = _strict_floats(
        y_dn.to_numpy() if type(y_dn) is pd.Series else y_dn)
    if np.isfinite(_yu).any() and bool(
            ((_yu == 1.0) & (_yd == 1.0)).any()):
        raise ValueError("measure: labels claim both outcomes")
    Xv = X.to_numpy(dtype=float, copy=True)
    if np.isinf(Xv).any() or (
            np.abs(Xv[np.isfinite(Xv)]) > 1e12).any():
        raise ValueError("measure: X carries infinite features")
    if (np.isfinite(atr_row)
            & ((atr_row < 1e-4) | (atr_row > 1e6))).any() \
            or (np.isfinite(spread_row)
                & ((spread_row < 0)
                   | (spread_row > 1e6))).any():
        raise ValueError("measure: atr/spread magnitudes junk")
    if not np.asarray(train_mask).sum() \
            or not np.asarray(hold_mask).sum():
        # Zero-sample side: UNMEASURED verdict, never a crash
        # and never a fabricated 0.0 ECE / AUC.
        verdict = evaluate_gates(
            system=f"forecast-{label}",
            oos={"n_holdout": int(np.asarray(hold_mask).sum()),
                 "auc_up": None, "auc_dn": None,
                 "horizon": HORIZON},
            calibration={"n": int(np.asarray(hold_mask).sum()),
                         "ece": None},
            friction={"n_signals": 0, "n_refused": 0,
                      "hit_rate": None,
                      "spread_source": spread_source,
                      "n_tick_median": 0, "n_bar_spread": 0},
            stability={"chunks": [{"n": 0, "auc": None}] * 3,
                       "pooled_auc": None})
        print(f"[{label}] n={int(np.asarray(hold_mask).sum())} "
              "UNMEASURED (zero train/holdout rows) "
              f"live={verdict['live_allowed']} "
              f"blockers={verdict['blockers']}")
        return {"label": label,
                "n_holdout": int(np.asarray(hold_mask).sum()),
                "auc_up": None, "auc_dn": None, "ece_up": None,
                "fired": 0, "fired_up": 0, "fired_dn": 0,
                "refused": 0, "hit_rate": None,
                "base_up": None, "base_dn": None,
                "verdict": verdict}
    fitted = _fit_on_rows(Xv, y_up, y_dn, HORIZON, train_mask,
                          list(X.columns))
    # Gate convention: raw probs drive AUC/stability/firing
    # (threshold defined on raw); calibrated drives ECE only.
    # A Platt calibrator with negative slope would invert the
    # ranking if read as the score — conflating the two was
    # this script's first-run bug, caught against the gate.
    def raw(dname):
        parts = []
        for m in fitted["models"][dname].values():
            proba = np.asarray(m.predict_proba(Xv[hold_mask]))
            classes = list(getattr(m, "classes_", [0, 1]))
            if proba.dtype.kind in "fiu" and proba.ndim == 2 \
                    and 1 in classes \
                    and len(proba) == int(hold_mask.sum()):
                col = proba[:, classes.index(1)].astype(float)
                parts.append(np.where(
                    np.isfinite(col) & (col >= 0) & (col <= 1),
                    col, np.nan))
            else:
                parts.append(np.full(int(hold_mask.sum()), np.nan))
        return np.nanmean(parts, axis=0) if parts else np.full(
            int(hold_mask.sum()), np.nan)
    p_up, p_dn = raw("up"), raw("dn")
    p_up_cal = calibrated_probs(fitted, "up", Xv[hold_mask])
    yu = y_up.to_numpy(dtype=float)[hold_mask]
    yd = y_dn.to_numpy(dtype=float)[hold_mask]
    # Exact tie states no direction (intel6c).
    fired = (np.maximum(p_up, p_dn) >= THRESHOLD) \
        & (np.abs(p_up - p_dn) > 1e-9)
    direction_up = p_up > p_dn
    hit = np.where(direction_up, yu, yd)
    hit_known = np.isfinite(hit) & np.isin(hit, (0.0, 1.0))
    atr_h = atr_row[hold_mask]
    spread_h = spread_row[hold_mask]
    refused = _friction_refused(fired, spread_h, atr_h)
    surviving = fired & ~refused
    chunks = []
    idx = np.flatnonzero(hold_mask)
    for part in np.array_split(np.arange(len(idx)), 3):
        a_up = auc(yu[part], p_up[part])
        a_dn = auc(yd[part], p_dn[part])
        # The weaker direction governs: a direction with no
        # measurable AUC makes the chunk unmeasured, never
        # silently governed by the other direction alone.
        chunks.append({"n": len(part),
                       "auc": min(a_up, a_dn)
                       if a_up is not None and a_dn is not None
                       else None})
    verdict = evaluate_gates(
        system=f"forecast-{label}",
        oos={"n_holdout": int(hold_mask.sum()),
             "auc_up": auc(yu, p_up), "auc_dn": auc(yd, p_dn),
             "horizon": HORIZON},
        calibration={"n": int(hold_mask.sum()),
                     "ece": ece(p_up_cal, yu)},
        friction={"n_signals": int(fired.sum()),
                  "n_refused": int(refused.sum()),
                  "hit_rate": float(hit[surviving].mean())
                  if surviving.sum()
                  and hit_known[surviving].all() else None,
                  "spread_source": spread_source,
                  "n_tick_median": 0,
                  "n_bar_spread": int(
                      (fired & ~refused).sum()
                      + (fired & refused
                         & np.isfinite(spread_h)
                         & (spread_h >= 0.001)).sum())
                  if "hardcoded" in spread_source else 0},
        stability={"chunks": chunks,
                   "pooled_auc": (min(auc(yu, p_up), auc(yd, p_dn))
                                  if auc(yu, p_up) is not None
                                  and auc(yd, p_dn) is not None
                                  else None)})
    out = {
        "label": label, "n_holdout": int(hold_mask.sum()),
        "auc_up": auc(yu, p_up), "auc_dn": auc(yd, p_dn),
        "ece_up": ece(p_up_cal, yu), "fired": int(fired.sum()),
        "fired_up": int((fired & direction_up).sum()),
        "fired_dn": int((fired & ~direction_up).sum()),
        "refused": int(refused.sum()),
        "hit_rate": float(hit[surviving].mean())
        if surviving.sum() and hit_known[surviving].all()
        else None,
        "base_up": float(yu.mean()) if len(yu) else None,
        "base_dn": float(yd.mean()) if len(yd) else None,
        "verdict": verdict,
    }
    def _fmt(v):
        # Truncated (round10): AUC 0.5996 printed 0.600
        # dressed a failing gate as passing in print.
        return f"{int(v * 1000) / 1000:.3f}" \
            if v is not None else "unmeasured"
    print(f"[{label}] n={out['n_holdout']} AUC up "
          f"{_fmt(out['auc_up'])} dn {_fmt(out['auc_dn'])} ECE "
          f"{_fmt(out['ece_up'])} fired {out['fired']} "
          f"({out['fired_up']}up/{out['fired_dn']}dn) hit "
          f"{out['hit_rate']} live={verdict['live_allowed']} "
          f"blockers={verdict['blockers']}")
    return out


def _out_overwrites_input(out: Path | None) -> bool:
    """True when --out resolves onto an input CSV (directly or via
    symlink): writing the JSON report there destroys the export
    the measurement reads."""
    if out is None:
        return False
    resolved = out.resolve()
    input_paths = [EXPORT / f"mt5-{tf}-20251201-20261211.csv"
                   for tf in ("M5", "M15", "M30", "H1", "H2",
                              "H4", "D1")]
    if EXPORT.is_dir():
        input_paths += list(EXPORT.glob("mt5-*.csv"))
    if resolved in {p.resolve() for p in input_paths} \
            or out.is_dir():
        return True
    # A hardlink alias resolves to a different path but
    # truncating it truncates the input's inode.
    if out.exists():
        if out.stat().st_nlink > 1:
            return True
        return any(p.exists() and os.path.samefile(out, p)
                   for p in input_paths)
    return False


_JSON_STR_VOCAB = {
    "status": {"live", "blocked"},
    "live_variant": {"expanding_all", "trend_matched",
                     "vol_matched", "trend_vol_matched"},
    "verdict": {"PASS", "FAIL"},
    "label": {"A_gate_window", "B_fresh", "B_expanding"},
    "blockers": {"out_of_sample", "calibration", "friction",
                 "stability"},
    "spread_source": {
        "h1_bar_spread_points_x_hardcoded_xauusdm_point",
        "h1_bar_spread_absent_refused_at_friction_gate",
        "unbound_legacy"},
    "friction_spread_source": {
        "h1_bar_spread_points_x_hardcoded_xauusdm_point",
        "h1_bar_spread_absent_refused_at_friction_gate"},
}


_JSON_RATE_KEYS = {
    "auc_up", "auc_dn", "auc", "pooled_auc", "ece", "ece_up",
    "ece_dn", "hit_rate", "base_up", "base_dn", "refused_ratio"}
_JSON_COUNT_KEYS = {
    "n", "n_scored", "abstained", "fit_failures", "fired",
    "fired_up", "fired_dn", "refused", "n_signals", "n_refused",
    "n_holdout", "blocks_evaluated", "block_bars",
    "fresh_rows_graded", "horizon", "n_tick_median",
    "n_bar_spread"}


def _json_safe(obj, _seen=None, _depth=0, _key=None):
    """JSON-safe copy: non-finite floats become None, numpy
    scalars become plain, cycles/depth bombs become None
    instead of a RecursionError at write time."""
    if _depth == 0:
        return _downgrade_contradictions(
            _json_safe(obj, _seen, 1, _key))
    if _depth > 50:
        return None
    if type(obj) is bool:
        # live_allowed is the only bool claim; a bool under a
        # count key is dressing, not a count (scripts9a).
        return obj if _key in (None, "live_allowed") else None
    if type(obj) is int or (isinstance(obj, np.integer)
                            and type(obj).__module__ == "numpy"):
        v = int(obj)
        if abs(v) > 10 ** 15 or _key == "live_allowed":
            return None
        # 1 under live_allowed / -5 under n / 999 under
        # hit_rate read as verdicts they never were.
        if _key in _JSON_RATE_KEYS:
            return float(v) if 0 <= v <= 1 else None
        if _key in _JSON_COUNT_KEYS:
            return v if v >= 0 else None
        return v
    if type(obj) is float or (isinstance(obj, np.floating)
                              and type(obj).__module__ == "numpy"):
        v = float(obj)
        if not math.isfinite(v) or _key == "live_allowed":
            return None
        if _key in _JSON_RATE_KEYS:
            return v if 0.0 <= v <= 1.0 else None
        if _key in _JSON_COUNT_KEYS:
            # A float count (168.5 rows) was typed, not
            # counted (round9).
            return None
        return v
    if type(obj) is dict:
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        # Known report keys only (intel6c): an arbitrary
        # key string (a token) never reaches the file.
        _KEYS = {
            "fresh_start", "block_bars", "blocks_evaluated",
            "fresh_rows_graded", "variants", "live_variant",
            "live_allowed", "status", "expanding_all",
            "trend_matched", "vol_matched", "trend_vol_matched",
            "n_scored", "abstained", "fit_failures", "auc_up",
            "auc_dn", "ece_up", "ece_dn", "fired", "hit_rate",
            "base_up", "base_dn", "verdict", "blockers", "gates",
            "gate_set_version", "system", "detail", "measured",
            "out_of_sample", "calibration", "friction",
            "stability", "n_holdout", "horizon", "n", "ece",
            "n_signals", "n_refused", "refused_ratio", "chunks",
            "pooled_auc", "auc", "label", "fired_up", "fired_dn",
            "refused", "A_gate_window", "B_fresh", "B_expanding",
            "spread_source", "friction_spread_source",
            "n_tick_median", "n_bar_spread"}
        out = {k: _json_safe(v, _seen, _depth + 1, k)
               for k, v in obj.items()
               if type(k) is str and k in _KEYS}
        _seen.discard(id(obj))
        return out
    if type(obj) in (list, tuple):
        # Type-dress (round9): [True] under live_allowed /
        # ["live"] under status is not the stated scalar.
        if _key is not None and _key not in (
                "blockers", "chunks", "variants", "gates"):
            return None
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        out = [_json_safe(v, _seen, _depth + 1, _key)
               for v in obj]
        _seen.discard(id(obj))
        return out
    if type(obj) is str:
        # Closed vocabulary per key (intel7c): a secret
        # under a known key ("detail", "status", ...) is
        # not a verdict string and never reaches the file.
        if _key in _JSON_STR_VOCAB:
            return obj if obj in _JSON_STR_VOCAB[_key] else None
        # Closed vocabularies (round8): a lowercase token
        # shaped like a system/version/fresh_start string
        # is still a token — only the producer's exact
        # identity strings reach the file.
        if _key == "fresh_start":
            return obj if obj in (
                "2026-12-12", "2026-12-12 00:00:00",
                "2026-12-12 00:00:00+00:00",
                "2026-12-12T00:00:00+00:00") else None
        if _key == "system":
            return obj if obj in (
                "forecast-A_gate_window", "forecast-B_fresh",
                "forecast-B_expanding",
                "forecast-fresh-expanding_all",
                "forecast-fresh-trend_matched",
                "forecast-fresh-vol_matched",
                "forecast-fresh-trend_vol_matched") else None
        if _key == "gate_set_version":
            return obj if obj == "p5-gates-v1" else None
        return None
    return None





def _downgrade_contradictions(obj):
    """A manifest never states a live PASS its own fields
    contradict (round11): live_allowed beside status=blocked,
    blockers, a non-PASS gate, or entry metrics below the
    gate floors is downgraded in the written file."""
    if type(obj) is dict:
        for value in obj.values():
            _downgrade_contradictions(value)
        if obj.get("live_allowed") is True:
            blockers = obj.get("blockers")
            gates = obj.get("gates")
            bad = (
                ("status" in obj and obj.get("status") != "live")
                or (type(blockers) is list and bool(blockers))
                or (type(gates) is dict and bool(gates) and any(
                    type(g) is not dict
                    or g.get("verdict") != "PASS"
                    for g in gates.values())))
            if bad:
                obj["live_allowed"] = False
                if "status" in obj:
                    obj["status"] = "blocked"
        verdict = obj.get("verdict")
        if type(verdict) is dict \
                and verdict.get("live_allowed") is True:
            auc_up, auc_dn = obj.get("auc_up"), obj.get("auc_dn")
            ece_up, hit = obj.get("ece_up"), obj.get("hit_rate")
            if (type(auc_up) in (int, float) and auc_up < 0.55) \
                    or (type(auc_dn) in (int, float)
                        and auc_dn < 0.55) \
                    or (type(ece_up) in (int, float)
                        and ece_up > 0.10) \
                    or (type(hit) in (int, float)
                        and hit <= 0.50):
                verdict["live_allowed"] = False
                if "status" in verdict:
                    verdict["status"] = "blocked"
        variants = obj.get("variants")
        live_variant = obj.get("live_variant")
        if obj.get("live_allowed") is True \
                and type(variants) is dict \
                and type(live_variant) is str:
            entry = variants.get(live_variant)
            entry_verdict = entry.get("verdict") \
                if type(entry) is dict else None
            if type(entry_verdict) is not dict \
                    or entry_verdict.get("live_allowed") is not True:
                obj["live_allowed"] = False
                if "status" in obj:
                    obj["status"] = "blocked"
    elif type(obj) is list:
        for value in obj:
            _downgrade_contradictions(value)
    return obj

class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate flag in an EXPLICIT argv (forecast6c/b46b):
    ``main([...])`` returns 2, the validate/train contract,
    instead of argparse raising out of a library call.
    ``argv=None`` is the CLI path: it falls through to
    ``_OnceAction``, whose parser.error SystemExit(2) is the
    pinned CLI refusal (scripts7a)."""
    if argv is None:
        return False
    argv = list(argv)
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        if not isinstance(tok, str):
            continue
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _parse_args(parser, argv):
    """(args, exit_code): refusals raise the pinned
    SystemExit(2) without echoing the offending token
    (round9 — argparse printed an encoded/secret flag to
    stderr verbatim)."""
    # CLI path too (round10): argv=None let argparse echo
    # a secret-shaped flag to stderr verbatim.
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        # --help swallowed junk exit 0 (hostile4, mirrors
        # fresh ingest/remeasure): help is a sole door.
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(
                None if argv is None else list(argv)), None
    except SystemExit as exc:
        raise SystemExit(int(exc.code or 0)) from None


def main(argv: list[str] | None = None) -> int:
    # Exact argv snapshot (round11): a lying list subclass
    # answered the duplicate check with one argv and the
    # parser with another; bytes/str argv crashed/char-split.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    if _duplicate_flag(argv, ('--out',)):
        print('duplicate flag — refusing', file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--out", action=_OnceAction, type=Path, default=None)
    args, _code = _parse_args(ap, argv)
    if args is None:
        return _code if _code else 2
    if args.out is not None and (
            str(args.out).strip() in ("", "-", ".")
            or "-" in args.out.parts):
        print("--out must not be blank or '-'", file=sys.stderr)
        return 2
    if args.out is not None and (
            args.out.suffix.lower() in (
                ".py", ".csv", ".jsonl", ".joblib", ".pkl",
                ".pickle")
            or ".git" in args.out.parts):
        print("--out must not overwrite code/evidence",
              file=sys.stderr)
        return 2
    if _out_overwrites_input(args.out):
        print("--out must not overwrite an input CSV",
              file=sys.stderr)
        return 2
    if args.out is not None and (args.out.is_symlink()
                                  or any(a.is_symlink() for a in
                                         args.out.absolute().parents)
                                  or (args.out.exists()
                                      and not args.out.is_file())):
        print("--out is a symlink/FIFO (or under a symlinked "
              "directory) — refusing", file=sys.stderr)
        return 2
    try:
        frames = load_frames()
    except (OSError, ValueError, KeyError,
            RecursionError, MemoryError):
        print("cannot load export frames", file=sys.stderr)
        return 2
    X = build_mtf_frame(frames)  # open-stamped stack convention
    print(f"MTF frame: {len(X)} rows {X.index.min()} .. "
          f"{X.index.max()}, {len(X.columns)} features")
    h1_close = mtf_mod.close_stamped_frames(frames)["H1"]
    atr = mtf_mod._atr(h1_close)
    labels = build_labels_for_horizon(
        h1_close, atr.to_numpy(dtype=float), HORIZON)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    known = (y_up.notna() & y_dn.notna()).to_numpy()
    atr_row = atr.reindex(X.index).to_numpy(dtype=float)
    # Unknown spread is refused friction, never fabricated
    # zero friction via fillna(0) (intel6c).
    spread_col = h1_close["spread"].reindex(X.index) \
        if "spread" in h1_close \
        and not h1_close.columns.duplicated().any() \
        and h1_close["spread"].dtype.kind in "fiu" else None
    # Hardcoded XAUUSDm point, named in every measurement:
    # this script has no bound identity, so its pricing
    # basis is measurement-only and says so.
    spread_source = (
        "h1_bar_spread_points_x_hardcoded_xauusdm_point"
        if spread_col is not None else
        "h1_bar_spread_absent_refused_at_friction_gate")
    spread_row = (spread_col.to_numpy(dtype=float) * 0.001) \
        if spread_col is not None \
        else np.full(len(X), np.nan)
    print(f"friction_spread_source={spread_source}")
    times = X.index
    pos = np.arange(len(X))
    train_end_pos = int(times.searchsorted(TRAIN_END))
    train_mask = known & (pos + HORIZON < train_end_pos)
    a_mask = known & (times >= TRAIN_END) & (times < A_END)
    b_mask = known & (times >= A_END)
    print(f"train {train_mask.sum()} A {a_mask.sum()} "
          f"B {b_mask.sum()}")
    if not train_mask.sum() or not b_mask.sum():
        print("INCONCLUSIVE: zero train or zero fresh-holdout "
              "(B) rows — the fresh gate measured nothing.")
        return 3
    results = {}
    for hold_name, mask in (("A_gate_window", a_mask),
                            ("B_fresh", b_mask)):
        results[hold_name] = measure(
            X, y_up, y_dn, atr_row, spread_row,
            train_mask, mask, hold_name,
            spread_source=spread_source)
    # Expanding retrain (live procedure): train incl. A, test B.
    b_pos = int(times.searchsorted(A_END))
    exp_train = known & (pos + HORIZON < b_pos)
    results["B_expanding"] = measure(
        X, y_up, y_dn, atr_row, spread_row,
        exp_train, b_mask, "B_expanding")
    if args.out:
        if any(a.is_symlink() for a in
               args.out.absolute().parents):
            print("--out under a symlinked directory — "
                  "refusing", file=sys.stderr)
            return 2
        try:
            args.out.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            print("cannot create report directory",
                  file=sys.stderr)
            return 2
        from goldenswing.forecast._guard import atomic_write_text
        try:
            atomic_write_text(
                args.out,
                json.dumps(_json_safe(results), indent=2,
                           allow_nan=False),
                refuse_parent_symlink=True)
        except (OSError, ValueError):
            print("cannot write report", file=sys.stderr)
            return 2
        print("wrote report")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
