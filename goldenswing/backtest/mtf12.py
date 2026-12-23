"""Multi-timeframe $12 backtest for the structural engine.

Runs :func:`goldenswing.live.multitf.evaluate` per trigger bar on
rolling windows (causal, closed bars only), one position at a time.
Entry is at the NEXT bar's open (harness parity: the signal is known
at the trigger bar's close), but only if that open is still inside the
POI band — a gap out of the POI skips the trade instead of chasing it.
Risk is recomputed from the actual fill.  Exit: stop wins same-bar
ties, then target, then a 72 trigger-TF-bar time stop.  Cost is
charged in R exactly as the harness does it:
``R_net = R_gross - cost_per_oz / risk_per_oz``.

$12 HONESTY (user-explicit, do not paper over)
--------------------------------------------
``start_balance`` defaults to $12.00 (``PAPER_START_BALANCE_12``).
At the default 1% risk the risk budget is $0.12 per trade.

Every trade is reported in TWO ledgers, never mixed:

- fractional-unit R accounting — ``fractional_units`` is the size
  that would risk exactly the budget (``risk_money / stop_distance``).
  It is a MEASUREMENT device for strategy quality (R-multiples, win
  rate, drawdown).  It is NOT a claim that OANDA would fill it.
- ``oanda_1unit_feasible`` — True iff the risk of ONE ounce (the stop
  distance in dollars, since 1 unit = 1 oz) fits inside the risk
  budget.  Feasible trades are aggregated as a separate subset.
  Margin is reported separately as ``margin_50x`` (1 oz at 50:1) and
  is NOT folded into the flag: OANDA leverage varies by jurisdiction,
  so a single margin rule would be a false universal.  Note that at
  50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further,
  separate blocker on a $12 account.

Dollar P&L is ``total_R * risk_money`` — it will be tiny.  That is
expected and reported as-is, never inflated.

``amd_phase`` is always ``"unknown"``: AMD-phase classification is not
implemented, and a placeholder label is more honest than a faked one.

TIMEFRAME DATA
--------------
The backtest needs one frame per preset TF.  Coarser frames may be
DERIVED from a finer frame by aggregating closed bars
(:func:`resample_bars`) — that is honest aggregation, not invented
data.  A preset that needs a FINER frame than any supplied data is
refused with a clear error: finer bars cannot be reconstructed from
coarser ones.  E.g. with H1-only data, SWING (D1/H4/H1) runs via
resampling, while INTRADAY (needs M15) is refused.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

import pandas as pd

from .data import (
    _hardlinked,
    _plain_path,
    _respelled_dup,
    _symlink_ancestor,
    clean_bars,
)
from ..live.multitf import (PAPER_START_BALANCE_12, PRESETS,
                            TimeframeConfig, evaluate, get_preset)
from .harness import (
    _dir_ok, _fin, _frame_arrays, _int_ok, _plain_dict,
    _plain_items, _plain_str, _pos, _vocab_key)

# minutes per bar, for coarser/finer reasoning
TF_MINUTES: dict[str, float] = {
    "M1": 1.0, "M5": 5.0, "M15": 15.0, "M30": 30.0, "H1": 60.0,
    "H4": 240.0, "D1": 1440.0, "W1": 10080.0,
}
_RESAMPLE_RULE: dict[str, str] = {
    "M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
    "H1": "1h", "H4": "4h", "D1": "1D", "W1": "1W",
}

TIME_STOP_BARS = 72          # trigger-TF bars, harness parity
WINDOW = 300                 # rolling window per TF passed to evaluate

#: Epsilon-risk floor: below one cent / 1e-5 of price a stop is
#: floating dust (cost/risk booked -4.5e8 R).  Friction parity
#: with the harness: round-trip cost may not exceed the risk.
MIN_RISK_ABS = 0.01
MIN_RISK_REL = 1e-5
#: A POI band wider than a quarter of price is not a zone — the
#: gap-out-of-POI check would pass any fill.
MAX_BAND_REL = 0.25
#: R multiples beyond this are forged rows, never aggregates.
MAX_R = 1e6


def _spacing_ok(frame, tf: str) -> bool:
    """Median bar spacing matches the TF label (gaps/weekends
    allowed, finer prints are not): an H1 frame of 1-minute bars
    or a D1 frame of 15-minute bars is a mislabelled clock, and
    every causal slice/hold computed from the label lies."""
    if tf not in TF_MINUTES or not isinstance(frame, pd.DataFrame) \
            or len(frame) < 2 \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates:
        return False
    diffs = frame.index.to_series().diff().dropna()
    label = TF_MINUTES[tf]
    median_min = diffs.median().total_seconds() / 60.0
    min_min = diffs.min().total_seconds() / 60.0
    # Tight: regular 54/66-minute bars passed as H1 under the old
    # 0.9-1.1 band — a mislabelled clock whose causal slices and
    # holds all lie.  Real TF tapes (weekend gaps included) have
    # an exact median step.  Sub-label spacing (59-minute "H1"
    # bars) overlaps the labelled period: the bar is still
    # forming when the next opens, so no tolerance below the
    # label is causal (bt8b).
    return label - 1e-9 <= median_min <= 1.02 * label \
        and min_min >= label - 1e-9


def _geometry_ok(frame) -> bool:
    """Every bar geometrically possible (finite positive OHLC,
    body inside [low, high]) — an inverted bar minted fills."""
    arrs = _frame_arrays(frame)
    return arrs is not None and bool(arrs[4].all())


def _check_tf_frame(tf: str, frame) -> None:
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError(f"{tf} frame needs bars on a DatetimeIndex")
    if not _spacing_ok(frame, tf):
        raise ValueError(
            f"{tf} frame spacing does not match its timeframe label")
    if not _geometry_ok(frame):
        raise ValueError(f"{tf} frame has impossible-geometry bars")


def _check_tz(frames: dict) -> None:
    tzs = {str(f.index.tz) for f in frames.values()
           if isinstance(f, pd.DataFrame) and len(f)
           and isinstance(f.index, pd.DatetimeIndex)}
    if len(tzs) > 1:
        raise ValueError(f"frames mix timezones: {sorted(tzs)}")


# ---------------------------------------------------------------- helpers
def session_of(ts: pd.Timestamp) -> str:
    """Rough UTC session label from the bar timestamp (naive stamps
    are treated as UTC).  Boundaries are approximate, not exchange
    definitions: Asia 00-08, London 08-13, Overlap 13-17, NY 17-22,
    Asia again 22-24.  An unreadable stamp is "unknown" — it used to
    fabricate "Asia" (NaT.hour comparisons all read False)."""
    try:
        ts = pd.Timestamp(ts)
    except (ValueError, TypeError, OverflowError):
        return "unknown"
    if pd.isna(ts):
        return "unknown"
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    h = ts.hour
    if h < 8:
        return "Asia"
    if h < 13:
        return "London"
    if h < 17:
        return "Overlap"
    if h < 22:
        return "NY"
    return "Asia"


def regime_of(bias: int) -> str:
    """Trend/range from the HTF bias: biased = trending, flat = range.
    Anything that is not exactly -1/0/+1 is "unknown", never trend."""
    if _dir_ok(bias):
        return "trend"
    if isinstance(bias, int) and not isinstance(bias, bool) and bias == 0:
        return "range"
    return "unknown"


def oanda_1unit_feasible(stop_distance: float, risk_money: float) -> bool:
    """Can ONE OANDA unit (1 oz) take this trade inside the risk budget?

    1-unit risk in dollars IS the stop distance (1 oz x $/oz).  Feasible
    iff ``stop_distance <= risk_money``.  Risk-only by design (see the
    module docstring): margin is reported separately as ``margin_50x``.
    """
    stop_f, risk_f = _pos(stop_distance), _pos(risk_money)
    if stop_f is None or risk_f is None:
        return False
    return stop_f <= risk_f


def _frame_duration(frame: pd.DataFrame):
    """Median bar spacing as a Timedelta, or None when the frame has
    no readable clock (too short, non-datetime, unsorted)."""
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing:
        return None
    diffs = frame.index.to_series().diff().dropna()
    diffs = diffs[diffs > pd.Timedelta(0)]
    if not len(diffs):
        return None
    step = diffs.median()
    return step if step > pd.Timedelta(0) else None


def _closed_pos(frame: pd.DataFrame, decision_close,
                duration=None) -> int:
    """How many bars of ``frame`` had CLOSED by ``decision_close``.

    Stamp convention is explicit, never guessed from the label:
    frames built by :func:`resample_bars` / :func:`build_tf_frames`
    carry ``attrs["stamp"] == "close"`` (stamp IS the close);
    supplied native frames are open-stamped (the repo convention),
    so a bar counts only when open + duration <= decision.  The old
    slice (stamp <= trigger open) included the native HTF bar
    CONTAINING the trigger bar — future bars — while resampled
    frames read a trigger bar stale.  ``duration`` is the frame's
    median spacing (precompute with :func:`_frame_duration`)."""
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        return 0
    try:
        decision = pd.Timestamp(decision_close)
    except (ValueError, TypeError, OverflowError):
        return 0
    if pd.isna(decision):
        return 0
    if frame.attrs.get("stamp") == "close":
        cutoff = decision
    else:
        if duration is None:
            duration = _frame_duration(frame)
        if duration is None:
            return 0  # cannot prove any bar closed: absent, not guessed
        cutoff = decision - duration
    try:
        return int(frame.index.searchsorted(cutoff, side="right"))
    except TypeError:
        return 0  # tz-naive vs aware mismatch: absent, never guessed


def _clean_resample_source(df: pd.DataFrame) -> pd.DataFrame:
    """Sorted, deduplicated, sound bars only (volume invalid -> 0).

    The shared loader gate: divergent duplicate prints are
    absent (never keep-last), future/epoch stamps absent,
    string/bool prices absent — the old local copy kept the
    last divergent print and localized a naive clock by guess.
    A naive DatetimeIndex here is the resample caller's own
    frame (documented UTC convention in this module), so it
    is localized before the gate; CSV ingest goes through
    load_ohlc_csv's strict clock instead."""
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    out = df.copy()
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    return clean_bars(out)


def resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Aggregate a finer frame into coarser ``tf`` bars.

    Input bars are stamped at their OPEN; the output bars are stamped
    at their CLOSE (period end, ``attrs["stamp"] == "close"``), so a
    causal slice selects exactly the bars that had closed by the
    decision instant.  The final partial bucket (if any) carries a
    close stamp in the future and is therefore never selected early
    — no lookahead.  Corrupt bars are absent (blanked before
    aggregation, so an inf high cannot become the HTF high); an
    unsorted/duplicated clock is sorted/deduped, never position-
    guessed; resampling to a FINER tf than the input spacing is
    refused — finer bars cannot be reconstructed from coarser ones.
    """
    if tf not in _RESAMPLE_RULE:
        raise ValueError(f"cannot resample to unknown TF {tf!r}")
    if not isinstance(df, pd.DataFrame) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return df.iloc[0:0].copy() if isinstance(df, pd.DataFrame) \
            else pd.DataFrame(columns=["open", "high", "low", "close"])
    stamp = df.attrs.get("stamp")
    if stamp not in (None, "open"):
        # Re-resampling a close-stamped frame as if open-stamped
        # shifts composition a full source period (the D1 close
        # read the H4 bar that closed 4h before period end).
        # Provenance is explicit: only open-stamped bars compose.
        raise ValueError(
            f"cannot resample {stamp!r}-stamped source bars: "
            "close-stamped frames are already aggregated")
    # Step from the raw clock (sorted/deduped, corrupt bars still
    # stamped): cleaning first could widen gaps and fake a coarser
    # step.  An unsorted clock sorted here never shifts bars
    # BACKWARD in time (lookahead by construction).
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None or len(clock) < 2:
        return clock.iloc[0:0].copy()
    step_min = step.total_seconds() / 60.0
    if TF_MINUTES[tf] < step_min - 1e-9:
        raise ValueError(
            f"cannot resample {step} bars down to {tf}: finer bars "
            f"cannot be reconstructed from coarser ones")
    if TF_MINUTES[tf] % step_min > 1e-9:
        raise ValueError(
            f"cannot resample {step} bars to {tf}: source step "
            f"does not divide the target timeframe")
    if step_min < 1440.0:
        epoch_s = clock.index.asi8 // 1_000_000_000
        if (epoch_s % int(step.total_seconds()) != 0).any():
            raise ValueError(
                "resample source bars are off the timeframe grid")
    # Corrupt bar = absent before aggregation, so an inf high
    # cannot become the HTF high.
    df = _clean_resample_source(df)
    if len(df) < 2:
        return df.iloc[0:0].copy()
    shifted = df.copy()
    shifted.index = df.index + step
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    has_volume = "volume" in shifted.columns
    if has_volume:
        # Plain sum + all-NaN mask (perf5): the lambda agg took
        # pandas' slow per-bucket Python path for the identical
        # sum(min_count=1) result.
        agg["volume"] = "sum"
    resampled = shifted.resample(_RESAMPLE_RULE[tf], closed="right",
                                 label="right")
    out = resampled.agg(agg)
    if has_volume:
        out.loc[resampled["volume"].count() == 0, "volume"] = float("nan")
    out = out.dropna(subset=["open", "high", "low", "close"])
    # Partial buckets are dropped: a bucket built from a minority
    # of its bars (1-2 of 4 M15 bars dressed as an H1 bar, a Sunday
    # stub dressed as D1) is not that timeframe's bar — its
    # high/low/close describe half a period.  Three quarters is
    # honest (gold H4 buckets routinely miss the 21:00 break bar;
    # D1 buckets carry 23 of 24 hours).
    expected = TF_MINUTES[tf] / step_min
    if expected > 1:
        counts = resampled["open"].count()
        keep = counts >= math.ceil(0.75 * expected)
        out = out[keep.reindex(out.index, fill_value=False)]
    # A bucket whose surviving bars are geometrically impossible
    # (e.g. open from one bar, close outside the range) is absent.
    arrs = _frame_arrays(out)
    if arrs is not None:
        out = out[arrs[4]]
    out.attrs["stamp"] = "close"
    return out


def _check_preset_order(preset) -> None:
    """Bias >= zone > trigger, veto coarser than trigger: the
    same TF wearing every leg fakes multi-timeframe agreement
    from one tape (scalp_m1's M5 bias = M5 zone is the one
    honest equality)."""
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    if any(tf not in TF_MINUTES for tf in needed) \
            or any(tf is not None and tf not in TF_MINUTES
                   for tf in veto_tfs):
        raise ValueError("preset names an unknown timeframe")
    bias, zone, trigger = (TF_MINUTES[tf] for tf in needed)
    if not bias >= zone > trigger or any(
            tf is not None and TF_MINUTES[tf] <= trigger
            for tf in veto_tfs):
        raise ValueError(
            "preset timeframes must order bias >= zone > trigger "
            "(veto coarser than trigger)")


def build_tf_frames(frames: dict[str, pd.DataFrame],
                    preset: TimeframeConfig) -> dict[str, pd.DataFrame]:
    """Ensure a frame exists for every TF the preset needs.

    Coarser frames are resampled from the finest available frame;
    a preset needing a FINER frame than supplied raises ValueError.
    Veto TFs (``preset.veto_tf`` / ``preset.veto_tf2``) are
    best-effort: if no finer frame exists to resample from, the veto
    TF is left missing and the run labels the veto OFF (never an
    error, never a false ON).  Junk frames/presets, mislabelled
    spacing, impossible geometry and mixed timezones are named
    refusals — they used to crash with AttributeError or slice
    future bars as HTF context."""
    if not isinstance(frames, dict) or not frames:
        raise ValueError(  # noqa: TRY004 - named refusal
            "frames must be a dict of TF frames")
    _check_preset_order(preset)
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    have = {}
    seen_ids: set[int] = set()
    for tf, frame in dict(frames).items():
        if id(frame) in seen_ids:
            raise ValueError(
                "same frame object aliased under two timeframes")
        seen_ids.add(id(frame))
        if tf not in TF_MINUTES:
            raise ValueError(f"unknown timeframe frame {tf!r}")
        _check_tf_frame(tf, frame)
        marked = frame.copy()
        # Provenance, not caller assertion: a SUPPLIED frame is
        # native/open-stamped.  Honouring a caller-set
        # attrs["stamp"]="close" on open bars put the future HTF
        # bar containing the trigger into the stack (lookahead).
        # Only frames resampled HERE carry close stamps.
        marked.attrs["stamp"] = "open"
        have[tf] = marked
    _check_tz(have)
    for tf in needed:
        if tf in have:
            continue
        finer = [t for t in have if TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            raise ValueError(
                f"preset needs {tf} bars (or finer) but only "
                f"{sorted(have)} available — finer bars cannot be "
                f"reconstructed from coarser ones")
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
        if not len(have[tf]):
            raise ValueError(f"resampling {src} to {tf} left no bars")
    for tf in veto_tfs:
        if not tf or tf in have:
            continue
        finer = [t for t in have if TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            continue  # veto unavailable -> labelled OFF, not an error
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
    return have


# ------------------------------------------------------------------ core
# ------------------------------------------------------- metrics helpers
_SECRET_RE = re.compile(
    r"sk-[A-Za-z0-9]|ghp_[A-Za-z0-9]|github_pat_|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-|-----BEGIN|bearer\s|api[_-]?key"
    r"|access[_-]?token|secret|password|credential"
    # Plain-English / wrapper vocabulary is the same leak
    # (bt12b): "token is X", "[credential] X".
    r"|\b(?:api[ _-]?key|access[ _-]?token|secret(?: key)?|token"
    r"|credential|password)\s+(?:is|:|=)\s*\S+"
    r"|\[(?:credential|secret|token|api[ _-]?key)\]\s*\S+",
    re.IGNORECASE)
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{40,}")


def _secret_shaped(text) -> bool:
    """A label that carries credential-shaped material must never
    render into a report (bt9b): engine/gate/reject/hierarchy
    labels are vocabulary, not a place to park a token.  Encoded
    spellings are the same token (bt10b): fullwidth, zero-width
    split, percent-encoded and base64 labels normalize/decode
    before the check, or the encoding is the leak."""
    plain = _plain_str(text)
    if plain is None:
        return True
    import base64
    import codecs
    import html
    import unicodedata
    import urllib.parse
    norm = unicodedata.normalize("NFKC", plain)
    norm = "".join(c for c in norm
                   if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    # Encoded spellings are the same token (bt11b/bt12b): html
    # entities, literal unicode escapes, repeated percent
    # encoding and quoted-printable decode REPEATEDLY (double/
    # triple/quadruple layers) before the check, or the
    # encoding depth is the leak.
    for _ in range(6):
        decoded = html.unescape(urllib.parse.unquote(norm))
        decoded = re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if "\\u" in decoded or "\\x" in decoded:
            try:
                decoded = codecs.decode(decoded, "unicode_escape")
            except Exception:  # noqa: BLE001, S110 - undecodable
                pass
        if decoded == norm:
            break
        norm = decoded
    if _SECRET_RE.search(norm) or _LONG_TOKEN_RE.search(norm):
        return True
    squashed = re.sub(r"[\s.]+", "", norm)
    if _SECRET_RE.search(squashed) \
            or _SECRET_RE.search(norm[::-1]) \
            or _SECRET_RE.search(codecs.encode(norm, "rot_13")):
        return True
    for tok in re.findall(r"[A-Za-z0-9+/=_-]{16,}", squashed):
        try:
            decoded = base64.b64decode(
                tok + "=" * (-len(tok) % 4), validate=False)
            text_dec = decoded.decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001, S112 - undecodable label
            continue
        if _SECRET_RE.search(text_dec):
            return True
    return False


#: |R| at or below this is floating dust, not a win/loss: epsilon
#: wins dressed a book as 100% / PF-inf on 2e-15R total (bt10b).
_EPS_R = 1e-9
# Ten million summary trades: a flood bound, not a balance.
_MAX_SUMMARY_TRADES = 10 ** 7


def _trade_identity(t: dict, value: float):
    """(dedupe key, order, conflict signature) or None.

    A trade carrying any index must carry coherent causal
    geometry — 0 <= signal < entry <= exit within a bounded
    hold — or it is unmeasured: entry on/before the signal bar
    is lookahead, a negative index wraps, an exit before entry
    or a billion bars out is a future sample (bt10b).  Bare rows
    (no index at all) key on value alone: a nonce/note field
    dressed one bare trade as many samples.  The conflict
    signature lets callers drop a duplicated identity whose
    copies disagree instead of cherry-picking by list order."""
    # Slice facts are part of the conflict signature (bt11b):
    # copies disagreeing on direction/session/reason/feasible
    # were resolved first-copy-wins into different slices.
    facts = tuple(
        (k, _plain_str(t.get(k)) if isinstance(t.get(k), str)
         else _fin(t.get(k)) if not isinstance(t.get(k), bool)
         else t.get(k))
        for k in ("direction", "session", "killzone", "regime",
                  "amd_phase", "exit_reason",
                  "oanda_1unit_feasible") if k in t)
    present = [k for k in ("signal_index", "entry_index",
                           "exit_index") if k in t]
    if not present:
        return (("bare", value), None, (value, None, facts))
    sig_i = _index_key(t.get("signal_index"))
    ent_i = _index_key(t.get("entry_index"))
    exit_i = _index_key(t.get("exit_index")) \
        if "exit_index" in t else None
    if sig_i is None or ent_i is None or not 0 <= sig_i < ent_i \
            or ("exit_index" in t and (
                exit_i is None or exit_i < ent_i
                or exit_i - sig_i > 1_000_000)):
        return None
    order = exit_i if exit_i is not None else ent_i
    return (("id", sig_i, ent_i), order, (value, exit_i, facts))


def _index_key(value) -> int | None:
    """Trade identity index under type dress: 0, 0.0, "0" and
    False are one signal bar for dedupe (bt9b) — the dressed
    copy counted as a second trade before."""
    iv = _int_ok(value)
    if iv is not None:
        return iv
    if isinstance(value, bool):
        return int(value)
    fv = _fin(value)
    if fv is not None and fv == int(fv) and abs(fv) <= 1e15:
        return int(fv)
    plain = _plain_str(value)
    if plain is not None and re.fullmatch(r"[+-]?[0-9]+",
                                         plain.strip()):
        return int(plain.strip())
    return None


def _plain_trade(t) -> dict | None:
    """Stored trade fields, read underlying once; a respelled
    duplicate key beside the honest one (``r_net`` + homoglyph)
    is one ambiguous trade, never a second sample (bt9b)."""
    plain = _plain_dict(t)
    if plain is None:
        return None
    if len({_vocab_key(k) for k in plain}) != len(plain):
        return None
    return plain



# Keys are _vocab_key-normalized spellings (leet/separator
# folding included), computed, never hand-folded.
_REASON_ALIASES = {
    _vocab_key(k): v for k, v in {
        "target": "target", "take profit": "target",
        "tp": "target", "target hit": "target",
        "stop": "stop", "stop loss": "stop", "sl": "stop",
        "stopped out": "stop",
        "stop_out_blowup": "stop_out_blowup",
        "timeout": "timeout", "timed out": "timeout",
        "trail": "trail", "trailing stop": "trail",
        "partial": "partial",
        "structure_break": "structure_break",
    }.items()}
_FACT_KEYS = {_vocab_key(k) for k in (
    "direction", "session", "killzone", "regime", "amd_phase",
    "exit_reason", "currency", "ccy", "instrument", "symbol",
    "ticker", "timestamp", "datetime", "date")}


def _declared(t: dict, *names):
    """Value declared under any respelling/plain-English key
    ("exit reason" is exit_reason), or None when absent."""
    wanted = {_vocab_key(n) for n in names}
    for k, v in t.items():
        if _vocab_key(k) in wanted:
            return v
    return None


def _declared_all(t: dict, *names) -> list:
    """EVERY value declared under an alias family (data13b):
    currency="USD" beside ccy="EUR" was judged on the first
    declaration only, so the twin alias was the leak."""
    wanted = {_vocab_key(n) for n in names}
    return [v for k, v in t.items() if _vocab_key(k) in wanted]


def _declared_ids(t: dict):
    """Declared trade identities (trade_id/id/ticket/order_id),
    normalized across alias and type dress (7 == "7"), or None
    when a declared id is unreadable.  One id under two signal
    identities is one trade listed twice (data13b)."""
    ids = set()
    for v in _declared_all(t, "trade_id", "id", "ticket",
                           "order_id"):
        iv = _int_ok(v)
        plain = _plain_str(v)
        if iv is not None:
            ids.add(str(iv))
        elif plain is not None and plain.strip():
            ids.add(plain.strip())
        else:
            return None
    return ids


def _id_dedupe(state: dict, ids, key, sig, conflicted: set) -> bool:
    """Register declared ids; True when the row is a second
    listing of an id already seen.  Copies that disagree on
    outcome facts conflict BOTH listings, never first-wins."""
    skip = False
    for i in ids or ():
        if i in state:
            prev_key, prev_sig = state[i]
            if prev_sig != sig:
                conflicted.add(key)
                conflicted.add(prev_key)
            skip = True
        else:
            state[i] = (key, sig)
    return skip


def _normalized_reason(t: dict):
    """Canonical exit reason, "" when absent, None when the
    declared vocabulary is unknown (unmeasured, bt12b)."""
    raw = _declared(t, "exit_reason")
    if raw is None:
        return ""
    plain = _plain_str(raw)
    if plain is None:
        return None
    return _REASON_ALIASES.get(_vocab_key(plain))


def _trade_row_ok(t: dict, value: float, *, dollar: bool = False) -> bool:
    """Declared row facts a summary may pool (bt12b): known
    exit vocabulary with sign geometry (plain-English "stop
    loss" at +5R is the same impossible outcome as "stop"),
    no nested second vocabulary of slice facts, no foreign
    currency/instrument pooling into the USD gold book, and
    no future-dated trades dressed as history.  Every alias
    declaration is judged, never the first only (data13b):
    a still-open trade, a result/win label contradicting the
    sign, forged direction/session vocabulary, and declared
    price geometry that never printed the booked R/PnL are
    unmeasured, not outcomes."""
    reason = _normalized_reason(t)
    if reason is None:
        return False
    if reason in ("stop", "stop_out_blowup") and value > (
            _EPS_R if dollar else 0.5):
        return False
    if not dollar and reason in ("target", "partial") \
            and value < -1.0:
        return False
    for v in t.values():
        if isinstance(v, dict):
            nested = _plain_dict(v)
            if nested is None or any(
                    _vocab_key(k) in _FACT_KEYS for k in nested):
                return False
    if _declared_ids(t) is None:
        return False
    # Still-open dress: an open/pending trade booked as a
    # closed outcome mints its floating PnL as realized.
    for v in _declared_all(t, "status", "state", "trade_status"):
        plain = _plain_str(v)
        if plain is None or _vocab_key(plain) not in {
                _vocab_key(c) for c in (
                    "closed", "complete", "completed", "exited",
                    "settled", "done")}:
            return False
    for v in _declared_all(t, "closed", "is_closed"):
        if v is not True:
            return False
    for v in _declared_all(t, "is_open"):
        if v is not False:
            return False
    # Result/win labels must agree with the booked sign.
    for v in _declared_all(t, "result", "outcome"):
        plain = _plain_str(v)
        word = _vocab_key(plain) if plain is not None else None
        if word in {_vocab_key(c) for c in (
                "win", "won", "winning", "profit", "tp")}:
            if value <= _EPS_R:
                return False
        elif word in {_vocab_key(c) for c in (
                "loss", "lost", "losing", "lose", "sl")}:
            if value >= -_EPS_R:
                return False
        elif word not in {_vocab_key(c) for c in (
                "breakeven", "break even", "flat", "scratch")} \
                or abs(value) > 0.5:
            return False
    for v in _declared_all(t, "win", "is_win", "won"):
        if not isinstance(v, bool) or v is not (value > _EPS_R):
            return False
    # Direction/session/killzone/regime vocabulary: a forged
    # label pooled into totals no slice can partition.
    for v in _declared_all(t, "direction"):
        if _int_ok(v) not in (1, -1):
            return False
    direction = _int_ok(_declared(t, "direction"))
    for names, vocab in (
            (("session",), ("asia", "london", "overlap", "ny",
                            "newyork", "off", "unknown")),
            (("killzone",), ("asia", "london kz", "ny kz",
                             "off kz", "london_kz", "ny_kz",
                             "unknown")),
            (("regime",), ("trend", "range", "unknown"))):
        for v in _declared_all(t, *names):
            if v is None and names == ("killzone",):
                continue       # hierarchy rows: no killzone
            plain = _plain_str(v)
            if plain is None or _vocab_key(plain) not in {
                    _vocab_key(c) for c in vocab}:
                return False
    for currency in _declared_all(t, "currency", "ccy"):
        plain = _plain_str(currency)
        if plain is None or _vocab_key(plain) not in {
                _vocab_key(c) for c in
                ("usd", "$", "dollar", "dollars")}:
            return False
    for instrument in _declared_all(
            t, "instrument", "symbol", "ticker"):
        plain = _plain_str(instrument)
        if plain is None or _vocab_key(plain) not in {
                _vocab_key(c) for c in
                ("xauusd", "gc=f", "gc", "gold", "xau")}:
            return False
    # Every declared stamp is history and causal: signal <=
    # entry <= exit, none future (an honest timestamp beside
    # a 2099 exit_time was the twin-alias leak).
    stamps = {}
    for label, names in (
            ("signal", ("signal_time", "signal_timestamp")),
            ("entry", ("entry_time", "entry_timestamp")),
            ("exit", ("exit_time", "exit_timestamp")),
            ("stamp", ("timestamp", "datetime", "date"))):
        for stamp in _declared_all(t, *names):
            plain = _plain_str(stamp)
            if plain is None:
                return False
            try:
                ts = pd.Timestamp(plain)
            except (ValueError, TypeError, OverflowError):
                return False
            if pd.isna(ts):
                return False
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            if ts > pd.Timestamp.now(tz="UTC") \
                    + pd.Timedelta(days=1):
                return False
            stamps.setdefault(label, []).append(ts)
    ordered = [stamps[k] for k in ("signal", "entry", "exit")
               if k in stamps]
    for i in range(len(ordered) - 1):
        if max(ordered[i]) > min(ordered[i + 1]):
            return False
    # Declared risk/lot/fill dress: R on zero/negative/epsilon
    # risk, PnL on a zero lot, a fill fraction above one are
    # not measurements.
    for v in _declared_all(t, "risk", "stop_dist",
                           "stop_distance"):
        f = _fin(v)
        if f is None or f < MIN_RISK_ABS:
            return False
    for v in _declared_all(t, "risk_money"):
        f = _fin(v)
        if f is None or f <= 0:
            return False
    for v in _declared_all(t, "lot", "lot_oz", "volume",
                           "lots"):
        f = _fin(v)
        if f is None or f <= 0:
            return False
    for v in _declared_all(t, "fill_fraction",
                           "filled_fraction", "partial_fraction"):
        f = _fin(v)
        if f is None or not 0 < f <= 1:
            return False
    # Hold must be one of the repo's two conventions
    # (signal->exit or entry->exit), never a forged 999.
    sig_i = _index_key(t.get("signal_index"))
    ent_i = _index_key(t.get("entry_index"))
    exit_i = _index_key(t.get("exit_index"))
    for v in _declared_all(t, "hold_bars"):
        hold = _int_ok(v)
        if hold is None or hold < 0 or (
                sig_i is not None and ent_i is not None
                and exit_i is not None
                and hold not in (exit_i - sig_i,
                                 exit_i - ent_i)):
            return False
    # Twin-ledger sign: R and dollar PnL on one row agree.
    for v in _declared_all(t, "pnl_net" if not dollar
                           else "r_net"):
        f = _fin(v)
        if f is None or (f > _EPS_R) != (value > _EPS_R) \
                or (f < -_EPS_R) != (value < -_EPS_R):
            return False
    # Net never exceeds gross: costs are not income.
    if not dollar:
        for v in _declared_all(t, "r_gross"):
            f = _fin(v)
            if f is None or value > f + 1e-9:
                return False
    # Declared price geometry must be able to print the value:
    # stop/target on the trade's own sides, and the exit move
    # (in R via the stop distance, in dollars via the lot)
    # at least the booked net, since costs only shave.
    entry = _pos(_declared(t, "entry", "entry_price"))
    exit_price = _pos(_declared(t, "exit_price"))
    stop = _pos(_declared(t, "stop", "stop_loss", "stop_price"))
    target = _pos(_declared(t, "target", "target_price",
                            "take_profit"))
    for raw in (_declared(t, "entry", "entry_price"),
                _declared(t, "exit_price"),
                _declared(t, "stop", "stop_loss", "stop_price"),
                _declared(t, "target", "target_price",
                          "take_profit")):
        if raw is not None and _pos(raw) is None:
            return False
    if direction in (1, -1) and entry is not None:
        if stop is not None and (stop - entry) * direction >= 0:
            return False
        if target is not None \
                and (target - entry) * direction <= 0:
            return False
        if exit_price is not None:
            move = direction * (exit_price - entry)
            if dollar:
                lot = _fin(_declared(t, "lot_oz", "lot"))
                gross = move * lot if lot is not None else None
                # Negative-balance protection caps a blowup
                # loss above the raw move: that cap is honest.
                if reason != "stop_out_blowup" and (
                        gross is not None
                        and value > gross + 1e-9 * max(
                            1.0, abs(gross))) or (
                        gross is None and value > _EPS_R
                        and move <= 0):
                    return False
            elif stop is not None:
                gross_r = move / abs(entry - stop)
                if value > gross_r + 1e-9:
                    return False
            elif value > _EPS_R and move <= 0:
                return False
    return True


def _summarize(trades: list[dict], risk_money: float) -> dict:
    """Aggregate over measurable trades only: a non-finite r_net is
    unmeasured and excluded (it used to poison every total), and a
    degenerate risk budget reports dollar_pnl 0, never sign-flipped.

    Drawdown follows trade chronology (exit, then entry/signal),
    never list order — clustering the wins first in the list used
    to double the reported drawdown of the same book (bt9b).
    Dedupe registers only measurable rows, so a junk first copy
    cannot poison the honest copy of the same trade."""
    items = _plain_items(trades)
    if items is None:
        try:
            items = list(trades) if trades is not None else []
        except TypeError:
            items = []
    if len(items) > _MAX_SUMMARY_TRADES:
        items = []            # flood: unmeasured, never truncated
    rows = []
    seen_ids: set[int] = set()
    by_key: dict = {}
    by_trade_id: dict = {}
    conflicted: set = set()
    for seq, raw in enumerate(items):
        if not isinstance(raw, dict) or id(raw) in seen_ids:
            continue           # same trade object listed twice
        seen_ids.add(id(raw))
        t = _plain_trade(raw)
        if t is None:
            continue
        r = _fin(t.get("r_net"))
        if r is None or abs(r) > MAX_R:
            continue           # unmeasured: never registers dedupe
        ident = _trade_identity(t, r)
        if ident is None:
            continue           # incoherent geometry: unmeasured
        key, order, sig = ident
        if not _trade_row_ok(t, r):
            # Foreign/future/nested/impossible-reason facts
            # (bt12b): the row never counts, but its identity
            # signature still conflicts a dissenting twin —
            # dropping it silently cherry-picked the other copy.
            if key in by_key and by_key[key] != sig:
                conflicted.add(key)
            by_key.setdefault(key, sig)
            _id_dedupe(by_trade_id, _declared_ids(t), key,
                       (sig[0], sig[2]), conflicted)
            continue
        if key in by_key:
            if by_key[key] != sig:
                conflicted.add(key)   # copies disagree: neither counts
            _id_dedupe(by_trade_id, _declared_ids(t), key,
                       (sig[0], sig[2]), conflicted)
            continue
        by_key[key] = sig
        if _id_dedupe(by_trade_id, _declared_ids(t), key,
                      (sig[0], sig[2]), conflicted):
            continue       # one declared id, listed twice
        rows.append((key, (order is None, order or 0, seq), r))
    rows = [(order, r) for key, order, r in rows
            if key not in conflicted]
    rows.sort(key=lambda row: row[0])
    rs = [r for _order, r in rows]
    if not rs:
        return {"total_trades": 0, "wins": 0, "zero_r": 0,
                "win_rate": 0.0, "total_R": 0.0, "avg_R": 0.0,
                "max_drawdown_R": 0.0, "profit_factor": 0.0,
                "dollar_pnl": 0.0}
    wins = [r for r in rs if r > _EPS_R]
    losses = [r for r in rs if r < -_EPS_R]
    if losses:
        pf = math.fsum(wins) / abs(math.fsum(losses))
    elif wins:
        pf = float("inf")      # no negative trade: honest infinity
    else:
        pf = 0.0
    # max drawdown on the cumulative-R curve (peak-to-trough, in R)
    peak, max_dd, cum = 0.0, 0.0, 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    risk_f = _fin(risk_money)
    total = math.fsum(rs)
    dollar = total * risk_f if risk_f is not None \
        and 0 <= risk_f <= 1e12 else 0.0
    if not math.isfinite(dollar):
        dollar = 0.0
    return {"total_trades": len(rs), "wins": len(wins),
            "zero_r": sum(1 for r in rs if abs(r) <= _EPS_R),
            "win_rate": 100.0 * len(wins) / len(rs),
            "total_R": float(total), "avg_R": float(total / len(rs)),
            "max_drawdown_R": float(max_dd), "profit_factor": float(pf),
            "dollar_pnl": float(dollar)}

def run_mtf12_backtest(df_by_tf: dict[str, pd.DataFrame],
                       preset: TimeframeConfig, *,
                       start_balance: float = PAPER_START_BALANCE_12,
                       cost_per_oz: float = 0.45,
                       risk_pct: float = 0.01,
                       slippage_per_oz: float = 0.0,
                       enable_veto: bool = True) -> dict:
    """Run the multi-TF engine over the trigger frame.

    ``df_by_tf`` must contain a frame for every TF the preset needs
    (use :func:`build_tf_frames` first).  Frames need a DatetimeIndex
    (UTC) — timestamp alignment is what keeps the HTF slices causal.
    Risk is a FIXED fraction of the starting balance per trade (no
    compounding): with a $12 balance the compounding difference is
    negligible and fixed risk keeps R accounting clean.
    ``enable_veto=False`` skips the hard veto (before/after runs).
    The result carries ``veto_blocked`` (signals killed by the hard
    veto) and ``veto_enabled``.
    """
    if not isinstance(enable_veto, bool):
        raise ValueError("enable_veto must be a bool")  # noqa: TRY004
    if not isinstance(df_by_tf, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "frames must be a dict of TF frames")
    df_by_tf = dict(df_by_tf)   # plain snapshot of the mapping
    _check_preset_order(preset)
    needed = [getattr(preset, a, None)
              for a in ("bias_tf", "zone_tf", "trigger_tf")]
    veto_tfs = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    if len({id(f) for f in df_by_tf.values()}) != len(df_by_tf):
        raise ValueError(
            "same frame object aliased under two timeframes")
    unknown = [tf for tf in df_by_tf if tf not in TF_MINUTES]
    if unknown:
        # A respelled TF key riding beside the real frames is a
        # second tape the report never names — refuse, never
        # silently drop it.
        raise ValueError(f"unknown timeframe frame {unknown[0]!r}")
    from .harness import _int_ok as _iok
    if _iok(getattr(preset, "swing_n", None)) is None \
            or preset.swing_n < 1:
        raise ValueError("preset swing_n must be a positive integer")
    missing = [tf for tf in needed if tf not in df_by_tf]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call "
                         f"build_tf_frames first")
    # Spacing/geometry/tz are validated against the TF labels:
    # mislabelled or mixed-tz frames sliced future bars as HTF
    # context, and an inverted signal bar still traded.
    for tf in dict.fromkeys(needed):
        _check_tf_frame(tf, df_by_tf[tf])
    trigger = df_by_tf[preset.trigger_tf].sort_index()
    zone = df_by_tf[preset.zone_tf].sort_index()
    bias_df = df_by_tf[preset.bias_tf].sort_index()
    # veto frames, sorted once (not per bar); a supplied veto
    # frame is validated like any other, a missing one labels
    # the veto OFF below — never a false ON.
    veto_dfs: dict[str, pd.DataFrame] = {}
    for vtf in veto_tfs:
        if vtf and vtf in df_by_tf:
            _check_tf_frame(vtf, df_by_tf[vtf])
            veto_dfs[vtf] = df_by_tf[vtf].sort_index()
    _check_tz({preset.trigger_tf: trigger, preset.zone_tf: zone,
               preset.bias_tf: bias_df, **veto_dfs})
    # A veto frame too short to judge (check_hard_veto needs
    # 2*swing_n+5 bars and ATR14) is no veto frame: labelling it
    # ON claimed protection that could never fire.
    veto_min = max(15, 2 * preset.swing_n + 5)
    veto_available = bool(veto_tfs) and all(
        tf is None or (tf in veto_dfs
                       and len(veto_dfs[tf]) >= veto_min)
        for tf in veto_tfs) and any(
        tf is not None for tf in veto_tfs)
    veto_on = enable_veto and veto_available

    n = len(trigger)
    if n < 32:
        # Warmup is 30 bars and entry needs bar i+1: a shorter
        # trigger evaluates nothing and must not report a book.
        raise ValueError("trigger frame too short to evaluate")

    bal, rp = _pos(start_balance), _pos(risk_pct)
    cost_f, slip_f = _fin(cost_per_oz), _fin(slippage_per_oz)
    if bal is None or rp is None or rp > 1 or cost_f is None \
            or cost_f < 0 or slip_f is None or slip_f < 0:
        raise ValueError(
            "start_balance/risk_pct must be positive (risk_pct <= 1) "
            "and costs finite non-negative")
    risk_money = bal * rp
    arrs = _frame_arrays(trigger)
    if arrs is None:
        raise ValueError("trigger frame lacks usable OHLC columns")
    opens, highs, lows, closes, valid = arrs
    times = trigger.index
    # Durations are the TF labels, never the median spacing: a
    # median below the label admitted the still-forming HTF bar,
    # and a median above it (gap-inflated) read closed bars stale.
    # The label IS the bar period the causal slice proves.
    trig_dur = pd.Timedelta(minutes=TF_MINUTES[preset.trigger_tf])
    zone_dur = pd.Timedelta(minutes=TF_MINUTES[preset.zone_tf])
    bias_dur = pd.Timedelta(minutes=TF_MINUTES[preset.bias_tf])
    veto_durs = {vtf: pd.Timedelta(minutes=TF_MINUTES[vtf])
                 for vtf in veto_dfs}

    trades: list[dict] = []
    skipped_gap = 0
    skipped_bad_stop = 0
    veto_blocked = 0
    evaluated = 0
    i = 30  # need a trigger window for ATR / avg-body / swings
    while i <= n - 2:  # need bar i+1 for the next-open entry
        t = times[i]
        decision = t + trig_dur  # signal known at trigger bar close
        zpos = _closed_pos(zone, decision, zone_dur)
        bpos = _closed_pos(bias_df, decision, bias_dur)
        # Copies, not views: a mutation through the evaluated
        # window must not rewrite snapshot bars later bars read.
        trig_win = trigger.iloc[max(0, i - WINDOW + 1):i + 1].copy()
        zone_win = zone.iloc[max(0, zpos - WINDOW):zpos].copy()
        bias_win = bias_df.iloc[max(0, bpos - WINDOW):bpos].copy()
        eval_frames = {preset.bias_tf: bias_win, preset.zone_tf: zone_win,
                       preset.trigger_tf: trig_win}
        for vtf, vdf in veto_dfs.items():
            vpos = _closed_pos(vdf, decision, veto_durs.get(vtf))
            eval_frames[vtf] = vdf.iloc[
                max(0, vpos - WINDOW):vpos].copy()
        res = evaluate(eval_frames, preset, enable_veto=veto_on)
        evaluated += 1
        if not isinstance(res, dict) \
                or not isinstance(res.get("signal"), bool):
            skipped_bad_stop += 1
            i += 1
            continue
        if not res["signal"]:
            if res.get("reason") == "hard_veto":
                veto_blocked += 1
            i += 1
            continue
        # enter at the NEXT bar's open, only if still inside the POI band
        fill = _pos(opens[i + 1]) if valid[i + 1] else None
        band = res.get("zone") if isinstance(
            res.get("zone"), dict) else {}
        band_lo, band_hi = _pos(band.get("bottom")), _pos(band.get("top"))
        band_level = _pos(band.get("level"))
        if fill is None or band_lo is None or band_hi is None \
                or band_level is None or band_lo > band_hi \
                or not band_lo <= band_level <= band_hi \
                or band_hi - band_lo > MAX_BAND_REL * fill \
                or not (band_lo <= fill <= band_hi):
            skipped_gap += 1
            i += 1
            continue
        stop = _pos(res.get("stop"))
        d = res.get("direction")
        if stop is None or not _dir_ok(d):
            skipped_bad_stop += 1
            i += 1
            continue
        d = int(d)
        risk = (fill - stop) * d
        if not math.isfinite(risk) \
                or risk < max(MIN_RISK_ABS, fill * MIN_RISK_REL,
                              cost_f + slip_f) \
                or risk > fill:
            # Epsilon stop / friction eats the risk: unmeasured.
            skipped_bad_stop += 1
            i += 1
            continue
        # target: evaluate()'s pool target, with the 2R floor
        # re-measured from the actual fill (harness rule).  A pool
        # BEHIND the fill means price already ran to target: the
        # setup is spent, never re-armed with a fresh 2R target.
        pool = _pos(res.get("target"))
        if pool is None or (pool - fill) * d <= 0 \
                or (pool - fill) * d > fill:
            skipped_bad_stop += 1
            i += 1
            continue
        if (pool - fill) * d >= 2.0 * risk:
            target = pool
        else:
            target = fill + d * 2.0 * risk

        # exit scan from the entry bar; stop wins same-bar ties.
        last = min(i + TIME_STOP_BARS, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        corrupt_walk = False
        for k in range(i + 1, last + 1):
            if not valid[k]:
                corrupt_walk = True  # outcome unmeasured, never booked
                break
            if d == 1:
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if highs[k] >= target:
                    exit_price = target if opens[k] < target else opens[k]
                    exit_idx, reason = k, "target"
                    break
            else:
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if lows[k] <= target:
                    exit_price = target if opens[k] > target else opens[k]
                    exit_idx, reason = k, "target"
                    break
        if corrupt_walk or not valid[last] and reason == "timeout":
            skipped_bad_stop += 1
            i += 1
            continue
        if reason == "timeout" and last < i + TIME_STOP_BARS:
            skipped_bad_stop += 1  # truncated horizon: unmeasured
            i += 1
            continue
        r_gross = d * (exit_price - fill) / risk
        r_net = r_gross - (cost_f + slip_f) / risk
        if not math.isfinite(r_net):
            skipped_bad_stop += 1
            i += 1
            continue
        trades.append({
            "signal_index": int(i), "entry_index": int(i + 1),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": d, "entry": fill, "stop": stop,
            "target": float(target), "exit_price": float(exit_price),
            "r_gross": float(r_gross), "r_net": float(r_net),
            "fractional_units": float(risk_money / risk),
            "oanda_1unit_feasible": bool(
                oanda_1unit_feasible(risk, risk_money)),
            "margin_50x": float(fill / 50.0),
            "session": session_of(times[i]),
            "regime": regime_of(res.get("bias")),
            "htf_state": int(res["bias"]) if _dir_ok(res.get("bias"))
            or res.get("bias") == 0 else 0,
            "amd_phase": "unknown",
            "hold_bars": int(exit_idx - i),
            "zone_level": float(band_level),
            "trigger": res.get("trigger")
            if isinstance(res.get("trigger"), str) else None,
        })
        # resume at the exit bar: the next signal enters at exit+1,
        # so positions can never overlap.
        i = exit_idx

    if evaluated == 0:
        raise ValueError("no trigger bars evaluated")
    feasible = [t for t in trades if t["oanda_1unit_feasible"]]
    by_session = {}
    for key in ("Asia", "London", "Overlap", "NY"):
        by_session[key] = _summarize(
            [t for t in trades if t["session"] == key], risk_money)
    by_regime = {key: _summarize(
        [t for t in trades if t["regime"] == key], risk_money)
        for key in ("trend", "range")}
    by_direction = {
        "long": _summarize([t for t in trades if t["direction"] == 1],
                           risk_money),
        "short": _summarize([t for t in trades if t["direction"] == -1],
                            risk_money),
    }
    by_half = {
        "first": _summarize(
            [t for t in trades if t["signal_index"] < n // 2],
            risk_money),
        "second": _summarize(
            [t for t in trades if t["signal_index"] >= n // 2],
            risk_money),
    }
    return {
        "preset": {"bias_tf": preset.bias_tf, "zone_tf": preset.zone_tf,
                   "trigger_tf": preset.trigger_tf,
                   "swing_n": preset.swing_n},
        "start_balance": bal,
        "risk_pct": rp,
        "risk_money": risk_money,
        "cost_per_oz": cost_f,
        "slippage_per_oz": slip_f,
        "n_trigger_bars": n,
        "evaluated_bars": evaluated,
        "skipped_gap_out_of_poi": skipped_gap,
        "skipped_bad_stop": skipped_bad_stop,
        "veto_blocked": veto_blocked,
        "veto_enabled": veto_on,
        "veto_available": veto_available,
        "trades": trades,
        "summary": _summarize(trades, risk_money),
        "feasible_1unit": _summarize(feasible, risk_money),
        "by_session": by_session,
        "by_regime": by_regime,
        "by_direction": by_direction,
        "by_half": by_half,
    }


# ------------------------------------------------------------------ report
_SUMMARY_KEYS = {"total_trades", "wins", "win_rate", "total_R",
                 "avg_R", "max_drawdown_R", "profit_factor",
                 "dollar_pnl"}


def _check_summary(s, risk_money=None) -> dict:
    """A summary slice that can be printed honestly, returned as
    a plain dict read once from stored values: exact keys (an
    extra secret-shaped key is forged), typed counts, finite R
    (PF inf is the one honest infinity, and only with zero-R
    accounting for the non-wins), win_rate granular in trades,
    avg = total/trades, and PF/drawdown geometry the counts and
    total can actually produce (bt9b).  NaN/inf slices, a
    drawdown beyond the gross loss, and PF a hair above 1 on a
    huge total (gross wins beyond wins x MAX_R) used to print
    as results."""
    plain = _plain_dict(s)
    if plain is None or not (
            set(plain) == _SUMMARY_KEYS
            or set(plain) == _SUMMARY_KEYS | {"zero_r"}):
        raise ValueError("report summary is not a summary")
    n = _int_ok(plain["total_trades"])
    wins_raw = _int_ok(plain["wins"])
    if wins_raw is None:
        raise ValueError("report summary wins forged")
    vals = {k: _fin(plain[k]) for k in
            ("win_rate", "total_R", "avg_R", "max_drawdown_R",
             "dollar_pnl")}
    pf_raw = plain["profit_factor"]
    pf = float("inf") if isinstance(pf_raw, float) \
        and math.isinf(float.__float__(pf_raw)) \
        and float.__float__(pf_raw) > 0 else _fin(pf_raw)
    zero_r = _int_ok(plain["zero_r"]) if "zero_r" in plain else None
    if n is None or not 0 <= n <= _MAX_SUMMARY_TRADES \
            or any(v is None for v in vals.values()) \
            or pf is None or pf < 0 \
            or ("zero_r" in plain and zero_r is None):
        raise ValueError("report summary numbers forged")
    win_rate, total = vals["win_rate"], vals["total_R"]
    avg, dd, dollar = vals["avg_R"], vals["max_drawdown_R"], \
        vals["dollar_pnl"]
    tol = 1e-6 * max(1.0, abs(total), dd)
    if not 0.0 <= win_rate <= 100.0 or dd < 0 \
            or abs(total) > n * MAX_R or abs(avg) > MAX_R \
            or dd > n * MAX_R:
        raise ValueError("report summary numbers inconsistent")
    if n == 0:
        if wins_raw != 0 or zero_r not in (None, 0) \
                or any(v != 0.0 for v in vals.values()) or pf != 0.0:
            raise ValueError("report summary zero trades, nonzero R")
        return {**plain, "total_trades": 0, "wins": 0, **vals,
                "profit_factor": 0.0}
    wins_f = win_rate * n / 100.0
    wins = round(wins_f)
    if abs(wins_f - wins) > 1e-6 \
            or wins_raw != wins \
            or abs(avg - total / n) > 1e-9 * max(1.0, abs(total)):
        raise ValueError("report summary wins/avg forged")
    if zero_r is not None and not 0 <= zero_r <= n - wins:
        raise ValueError("report summary zero_r forged")
    neg_cap = n - wins - (zero_r or 0)
    if risk_money is not None:
        risk_f = _fin(risk_money)
        if risk_f is None or risk_f < 0 or abs(
                dollar - total * risk_f) > 1e-6 * max(
                    1.0, abs(dollar)):
            raise ValueError(
                "report summary dollar_pnl is not total_R x risk_money")
    if (total > 0 and dollar < 0) or (total < 0 and dollar > 0) \
            or (total == 0 and dollar != 0):
        raise ValueError("report summary dollar sign forged")
    # Drawdown geometry: peak starts at 0, so DD >= -total when
    # total is negative; no negative trade means no drawdown;
    # no wins means the curve only falls, DD == -total exactly.
    if dd < max(0.0, -total) - tol:
        raise ValueError("report summary drawdown forged")
    if wins == n:
        if not math.isinf(pf) or total <= n * _EPS_R or dd > tol:
            raise ValueError("report summary all-win geometry forged")
    elif wins == 0:
        if pf != 0.0 or total > tol or abs(dd + total) > tol or (
                total < 0 and total >= -n * _EPS_R):
            raise ValueError("report summary no-win geometry forged")
    elif math.isinf(pf):
        # Wins beside zero-R trades only: without zero_r
        # accounting the non-wins could be hidden losses.
        # Each win > epsilon (bt11b): an epsilon total is
        # zero-R dressing, not a winning slice.
        if total <= wins * _EPS_R or dd > tol \
                or zero_r != n - wins:
            raise ValueError("report summary pf inf with losses")
    else:
        if pf == 0.0 or (pf < 1.0 and total >= 0) \
                or (pf > 1.0 and total <= 0) \
                or (pf == 1.0 and total != 0):
            raise ValueError("report summary pf/total inconsistent")
        if pf == 1.0:
            gross_loss = None
            if dd > min(wins, neg_cap) * MAX_R + tol:
                raise ValueError("report summary drawdown forged")
        else:
            gross_loss = abs(total) / abs(pf - 1.0)
            gross_win = pf * gross_loss
            # DD >= largest single loss >= gross_loss/negatives:
            # a DD below that is geometry no sequence produces
            # (bt10b: PF2/+5R/5 losses beside DD 0 printed).
            if gross_win > wins * MAX_R + tol \
                    or gross_win <= wins * _EPS_R \
                    or gross_loss <= _EPS_R \
                    or gross_loss > neg_cap * MAX_R + tol \
                    or dd > gross_loss + tol \
                    or (neg_cap > 0
                        and dd < gross_loss / neg_cap - tol):
                raise ValueError(
                    "report summary pf/drawdown geometry forged")
    out = {**plain, "total_trades": n, "wins": wins, **vals,
           "profit_factor": pf}
    if zero_r is not None:
        out["zero_r"] = zero_r
    return out


def _check_partition(summary: dict, slices, label: str) -> None:
    """Slices that partition the book must partition ALL of it:
    trade counts, wins, total_R and dollars — counts alone let
    long+short total -10R beside a +5R book (bt9b)."""
    tol = 1e-6 * max(1.0, abs(summary["total_R"]))
    if sum(s["total_trades"] for s in slices) \
            != summary["total_trades"] \
            or sum(s["wins"] for s in slices) != summary["wins"] \
            or abs(sum(s["total_R"] for s in slices)
                   - summary["total_R"]) > tol \
            or abs(sum(s["dollar_pnl"] for s in slices)
                   - summary["dollar_pnl"]) > 1e-6 * max(
                       1.0, abs(summary["dollar_pnl"])):
        raise ValueError(f"report {label} does not partition ALL")


def _check_subset(summary: dict, sub: dict, label: str) -> None:
    """A subset slice (feasible/QM/regime remainder): counts and
    wins inside the book, and the remainder's total_R within
    what its trades could carry at MAX_R each (bt9b)."""
    rest = summary["total_trades"] - sub["total_trades"]
    if rest < 0 or sub["wins"] > summary["wins"] \
            or summary["wins"] - sub["wins"] > rest \
            or abs(summary["total_R"] - sub["total_R"]) \
            > rest * MAX_R + 1e-6 * max(1.0, abs(summary["total_R"])):
        raise ValueError(f"report {label} is not a subset of ALL")
    # Gross bounds (bt11b): a subset cannot carry more than
    # the book's gross win, nor less than its gross loss —
    # MAX_R remainder capacity alone let a +100R feasible
    # slice sit inside a +2R/PF2 book (gross win 4R).
    pf = summary.get("profit_factor")
    total = summary["total_R"]
    if pf == float("inf"):
        gross_win, gross_loss = total, 0.0
    elif pf == 0.0:
        gross_win, gross_loss = 0.0, -total
    elif pf is not None and pf != 1.0:
        gross_loss = abs(total) / abs(pf - 1.0)
        gross_win = pf * gross_loss
    else:
        return              # PF 1: gross magnitude free
    tol = 1e-6 * max(1.0, gross_win, gross_loss)
    if sub["total_R"] > gross_win + tol \
            or sub["total_R"] < -gross_loss - tol:
        raise ValueError(f"report {label} is not a subset of ALL")


def _boundary_fmt(v: float, digits: int, sign: bool = False) -> str:
    """Fixed-point text that never dresses a hair below a
    boundary as the boundary itself (1.4999999R printing
    +1.50, data13b): when rounding lands on a trailing-zero
    value the truth has not reached, extra digits carry it."""
    spec = f"{'+' if sign else ''}.{digits}f"
    text = format(v, spec)
    while float(text) != v and text.endswith("0") and digits < 7:
        digits += 1
        text = format(v, f"{'+' if sign else ''}.{digits}f")
    return text


def _row(label: str, s: dict) -> str:
    s = _check_summary(s)
    pf = "inf" if math.isinf(s["profit_factor"]) else \
        _boundary_fmt(s["profit_factor"], 2)
    return (f"| {label} | {s['total_trades']} | "
            f"{_boundary_fmt(s['win_rate'], 1)} | "
            f"{_boundary_fmt(s['total_R'], 2, True)} | "
            f"{_boundary_fmt(s['avg_R'], 3, True)} | "
            f"{_boundary_fmt(s['max_drawdown_R'], 2)} | {pf} | "
            f"${_boundary_fmt(s['dollar_pnl'], 2, True)} |")


def format_report(result: dict) -> str:
    if not isinstance(result, dict) \
            or not isinstance(result.get("preset"), dict) \
            or any(result["preset"].get(k) not in TF_MINUTES
                   for k in ("bias_tf", "zone_tf", "trigger_tf")) \
            or any(_fin(result.get(k)) is None for k in
                   ("start_balance", "risk_pct", "risk_money",
                    "cost_per_oz", "slippage_per_oz")) \
            or any(not isinstance(result.get(k), int)
                   or isinstance(result.get(k), bool)
                   or result[k] < 0 for k in
                   ("n_trigger_bars", "evaluated_bars",
                    "skipped_gap_out_of_poi", "skipped_bad_stop",
                    "veto_blocked")) \
            or not isinstance(result.get("veto_enabled"), bool) \
            or not isinstance(result.get("veto_available"), bool):
        raise ValueError("mtf12 report needs a measured result")
    from .harness import _int_ok
    if _int_ok(result["preset"].get("swing_n")) is None \
            or result["preset"]["swing_n"] < 1 \
            or result["evaluated_bars"] == 0 \
            or result["evaluated_bars"] > result["n_trigger_bars"] \
            or result["start_balance"] <= 0 \
            or not 0 < result["risk_pct"] <= 1 \
            or result["cost_per_oz"] < 0 \
            or result["slippage_per_oz"] < 0 \
            or abs(result["risk_money"] - result["start_balance"]
                   * result["risk_pct"]) > 1e-9 * max(
                       1.0, result["risk_money"]) \
            or (result["veto_enabled"]
                and not result["veto_available"]):
        # evaluated==0, absent veto read as ON, and a risk_money
        # that is not balance x pct are forged results.
        raise ValueError("mtf12 report needs a measured result")
    result = dict(result)
    for key in ("summary", "feasible_1unit"):
        result[key] = _check_summary(result.get(key),
                                     result["risk_money"])
    for group, keys in (("by_direction", ("long", "short")),
                        ("by_half", ("first", "second")),
                        ("by_session", ("Asia", "London", "Overlap",
                                        "NY")),
                        ("by_regime", ("trend", "range"))):
        sub = _plain_dict(result.get(group))
        if sub is None or set(sub) != set(keys):
            raise ValueError(f"mtf12 report missing {group}")
        result[group] = {k: _check_summary(sub[k],
                                           result["risk_money"])
                         for k in keys}
    summary = result["summary"]
    if summary["total_trades"] > result["evaluated_bars"]:
        raise ValueError("mtf12 report slices do not sum to the book")
    _check_subset(summary, result["feasible_1unit"], "feasible")
    for group in ("by_direction", "by_half", "by_session"):
        _check_partition(summary, result[group].values(), group)
    regime = list(result["by_regime"].values())
    if sum(s["total_trades"] for s in regime) \
            == summary["total_trades"]:
        _check_partition(summary, regime, "by_regime")
    else:
        # Unknown-regime remainder: the named slices together
        # are a subset, never richer than the book.
        merged = {"total_trades": sum(
                      s["total_trades"] for s in regime),
                  "wins": sum(s["wins"] for s in regime),
                  "total_R": sum(s["total_R"] for s in regime)}
        _check_subset(summary, merged, "by_regime")
    p = result["preset"]
    lines = [
        "# GoldenSwing — Multi-TF $12 Backtest",
        "",
        f"**Preset:** {p['bias_tf']} bias / {p['zone_tf']} zones / "
        f"{p['trigger_tf']} trigger (swing_n={p['swing_n']}). "
        f"Trigger bars: {result['n_trigger_bars']:,}, evaluated: "
        f"{result['evaluated_bars']:,}, skipped (gap out of POI): "
        f"{result['skipped_gap_out_of_poi']}, skipped (bad stop): "
        f"{result['skipped_bad_stop']}, hard-veto blocked: "
        f"{result['veto_blocked']} "
        f"(veto {'ON' if result['veto_enabled'] else 'OFF'}).",
        "",
        f"**Balance:** ${result['start_balance']:.2f} | "
        f"**Risk:** {result['risk_pct']:.1%} = "
        f"${result['risk_money']:.2f}/trade (fixed, no compounding) | "
        f"**Cost:** ${result['cost_per_oz']:.2f}/oz + "
        f"${result['slippage_per_oz']:.2f} slippage.",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("ALL (fractional-unit R)", result["summary"]),
        _row("OANDA 1-unit feasible", result["feasible_1unit"]),
        "",
        "## By direction (shorts are NOT hidden)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Long", result["by_direction"]["long"]),
        _row("Short", result["by_direction"]["short"]),
        "",
        "## Both halves (a one-half edge is a regime artifact)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("First half", result["by_half"]["first"]),
        _row("Second half", result["by_half"]["second"]),
        "",
        "## By session (UTC)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London", "Overlap", "NY"):
        lines.append(_row(key, result["by_session"][key]))
    lines += [
        "",
        "## By regime (HTF bias)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Trend", result["by_regime"]["trend"]),
        _row("Range", result["by_regime"]["range"]),
        "",
        "## Honesty notes",
        "",
        "- Fractional-unit R measures STRATEGY quality.  It is not a "
        "claim that OANDA would fill those sizes.",
        "- The OANDA 1-unit feasible subset counts only trades whose "
        "1-oz risk fits the $0.12 budget.  Margin is NOT in that flag: "
        "at 50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further, "
        "separate blocker on a $12 account.",
        "- `amd_phase` is `unknown` throughout: AMD classification is "
        "not implemented, not faked.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------- CLI
def load_ohlc_csv(path: str | Path) -> pd.DataFrame:
    """Load an OANDA-style CSV (``ts,open,high,low,close,volume``) with
    a UTC DatetimeIndex."""
    path = _plain_path(path)
    if path.is_symlink() or _symlink_ancestor(path) \
            or not path.is_file() or _hardlinked(path):
        raise ValueError(f"{path}: not a regular file")
    import csv as _csv

    with path.open(newline="", encoding="utf-8-sig",
                   errors="replace") as fh:
        header = next(_csv.reader(fh), [])
    lowered = [str(c).lower() for c in header]
    if len(set(lowered)) != len(lowered) or _respelled_dup(header):
        raise ValueError(f"{path}: duplicate columns {header}")
    df = pd.read_csv(path)
    if "ts" not in df.columns:
        raise ValueError(f"{path}: no ts column")
    if any(c not in df.columns
           for c in ("open", "high", "low", "close")):
        raise ValueError(f"{path}: frame lacks usable OHLC columns")
    # Strict loader gate: epoch-int/numeric ts is absent (never
    # a fabricated 1970/2026 bar), divergent duplicate prints
    # absent, future bars absent, clock sorted UTC.
    return clean_bars(df.set_index("ts"))


def infer_tf(df: pd.DataFrame) -> str:
    """TF name from the median bar interval."""
    if not isinstance(df, pd.DataFrame) or len(df) < 2 \
            or not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("cannot infer TF: no bar clock")
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None:
        raise ValueError("cannot infer TF: no positive bar interval")
    minutes = step.total_seconds() / 60.0
    best = min(TF_MINUTES, key=lambda t: abs(TF_MINUTES[t] - minutes))
    if abs(TF_MINUTES[best] - minutes) > 0.01 * TF_MINUTES[best]:
        raise ValueError(
            f"cannot infer TF: median bar is {minutes:.1f} minutes")
    return best


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing multi-TF $12 backtest",
        allow_abbrev=False)
    ap.add_argument("--csv", required=True,
                    help="base OHLC CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--preset", default="swing",
                    choices=sorted(PRESETS),
                    help="preset (default: swing)")
    ap.add_argument("--balance", type=float,
                    default=PAPER_START_BALANCE_12)
    ap.add_argument("--risk-pct", type=float, default=0.01)
    ap.add_argument("--cost-per-oz", type=float, default=0.45)
    ap.add_argument("--slippage-per-oz", type=float, default=0.0)
    ap.add_argument("--no-veto", action="store_true",
                    help="disable the hard veto (before/after comparison)")
    for tf in ("d1", "h4", "m15", "m5", "m1"):
        ap.add_argument(f"--{tf}", default=None,
                        help=f"optional extra {tf.upper()} CSV")
    args = ap.parse_args(argv)

    preset = get_preset(args.preset)
    base = load_ohlc_csv(args.csv)
    frames = {infer_tf(base): base}
    for tf, path in (("D1", args.d1), ("H4", args.h4), ("M15", args.m15),
                     ("M5", args.m5), ("M1", args.m1)):
        if path:
            frames[tf] = load_ohlc_csv(path)
    try:
        frames = build_tf_frames(frames, preset)
        result = run_mtf12_backtest(
            frames, preset, start_balance=args.balance,
            cost_per_oz=args.cost_per_oz, risk_pct=args.risk_pct,
            slippage_per_oz=args.slippage_per_oz,
            enable_veto=not args.no_veto)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    print(format_report(result))
    print(f"Frames used: "
          + ", ".join(f"{tf}={len(frames[tf]):,}"
                      for tf in (preset.bias_tf, preset.zone_tf,
                                 preset.trigger_tf)))


if __name__ == "__main__":
    main()
