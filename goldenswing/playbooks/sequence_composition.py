"""Sequenced composition state machine (2026-12-12, owner correction).

Owner: expecting bias + level + confirmation + structure on ONE bar
is nonsense — a bar closes above the OB level, THEN price retests
it, THEN a doji prints, THEN a morning star.  Events unfold in
sequence over bars, each in its own time.  The previous lane's
AND-at-same-bar design was the flaw; its sequence amendment
(breaker-seq +0.205R n=29) proved the point.  This module builds
composition properly as a trader-shaped sequenced state machine.
Unregistered.

PRE-DECLARED RULES (fixed before measuring; variants labelled):

STAGES, in order, each with its own window and expiry:
  1 BIAS     HTF direction (H4+H1 SMA align, owner_method) == dir,
             established at or before arrival and not flipped
             against by entry.  (all-align incl. M15 = labelled
             variant `bias_all_align` — M15 alignment fights the
             pullback that creates the entry, per previous lane.)
  2 ARRIVAL  price at an H4 key level (previous lane definition,
             unchanged) within W_ARRIVE bars before the trigger.
             Trader logic: the level visit is what arms the setup;
             a trigger hours after price left the level is a
             different trade.  Base W_ARRIVE=16 M15 bars (4h).
  3 TRIGGER  one named event at bar t: ob_retest, reaction, cisd,
             two_touch, breaker, break_retest (previous lane
             definitions, unchanged) + sweep_reclaim (mining lane
             detect(), bias gate OFF here — bias is stage 1, not
             baked into the trigger; unified stop beyond sweep
             extreme +0.1ATR instead of his 2ATR, labelled).
  4/5 STRUCTURE + CONFIRMATION, after the trigger, in the order
             the market gives them:
             structure = M5 BOS in dir (first BOS after t; an
             opposite BOS first kills the sequence);
             confirmation = candle pattern ENDING at that bar
             (engulfing / pin / inside-break per owner_method,
             plus doji-rejection and morning/evening star — the
             owner's own example shapes).
             Both must complete within W_POST bars after t.
             Base W_POST=8 M15 bars (2h: a setup that needs longer
             to confirm has gone stale / price has left).
             Order variants labelled: `either` (headline: entry
             when the second of the two completes), `struct_first`,
             `confirm_first` (entry only if that order occurred).
  ENTRY      close of the bar where the final stage completes.
             Stop = trigger's stop (beyond the zone — the level
             that invalidates the idea does not move because
             confirmation took bars).  Target 1.5R from actual
             entry, timeout 96, stop-first, spread charged —
             unified exits, same as previous lane.
  EXPIRY     a stage not completing in its window, an opposite
             BOS first, HTF bias flipping against, or a close
             beyond the stop before entry: sequence dies, no
             trade, counted by stage in the replay funnel.

ABLATIONS (labelled, one stage dropped): no_bias, no_arrival,
no_confirm (entry at structure), no_struct (entry at
confirmation), trigger_only (= solo, entry at trigger close).
WINDOW VARIANTS (labelled, all reported, headline = base):
tight (arrive 8 / post 4), base (16 / 8), wide (32 / 16).
Context-alone baseline, sequenced the same way: bias + arrival,
then structure+confirmation either order, 1.0ATR stop, 1.5R.

MARKET-MAKER FOLD-IN (previous lane's named gaps):
  bias organ = DRAW-ON-LIQUIDITY from pool geometry, replacing
  SMA bias: after a pool sweep, the draw is the nearest unswept
  opposing pool; bias agrees only if that opposing pool sits
  within 6 ATR and no unswept pool behind price (same side as
  swept) is nearer — price is being pulled across, not back.
  location = GRADED signed distance from the H4 dealing-range
  midline in ATR units, replacing binary premium/discount: long
  tolerates up to +0.5ATR into premium, short down to -0.5ATR
  into discount (a neutral middle that still trades, depth of
  discount/premium is a grade not a coin flip); binary midline
  (tolerance 0) = labelled ablation.
  Stages sequence as before (pool -> sweep/reclaim -> displacement
  -> retest) with structure+confirmation either-order within
  W_POST of the retest touch; entry variants labelled: retest
  (headline) vs displacement (previous lane: retest gave back
  the edge — retest-as-add is the trader shape, measured).
"""
from __future__ import annotations

import math
from types import MappingProxyType

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import sound_ohlc_frame
from goldenswing.playbooks.common import _float_array
from goldenswing.playbooks.market_maker import Context, Pool, stats
from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.signal_sanity import clean_text
from goldenswing.playbooks.sweep_reclaim import detect as sr_detect
from goldenswing.playbooks.sweep_reversal import secret_text_r12

WINDOWS = MappingProxyType(
    {"tight": (8, 4), "base": (16, 8), "wide": (32, 16)})

_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    # Exact types only (round8): lying subclasses minted
    # direction 2 / fabricated prices past this gate.
    if type(value) not in _EXACT_NUMBERS:
        return 0
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return 0
    return int(out) if out in (1.0, -1.0) else 0


def _finite_pos(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None

# Plain-English secret vocabulary (round12): login code /
# one-time code / card + account number / authvalue and
# kin, plurals/compounds/reversed, plus encoded dress.
# The shared secret gate (signal_sanity, another slice)
# does not know these synonyms yet, so text this module
# journals is checked locally until the root learns them.
# Honest facts (sweep_index, session_*, pin_bar, pinned,
# keyboard, author) normalize to none of these compounds.
_SECRET_SYNONYMS = frozenset({
    "logincode", "onetimecode", "recoverycode",
    "securitycode", "verificationpin", "cardnumber",
    "accountnumber", "routingnumber", "socialsecurity",
    "socialsecuritynumber", "dateofbirth", "passportnumber",
    "driverslicense", "keyvalue", "authvalue", "authdata",
    "keydata", "pwdvalue", "otpvalue", "jwtvalue",
    "hmacvalue", "hmacdata", "pinvalue", "seedvalue",
    "seeddata", "securityanswer", "recoverywords",
    "backupphrase", "keychain", "keyring", "truststore",
    "dotenv", "keyfile", "keypair", "csrf", "xsrf",
    "cvv", "cvc", "iban", "ssn", "cred", "creds",
    "nekot", "terces", "drowssap", "sklive",
})


def _secret_synonym_text(value, _depth=0) -> bool:
    if type(value) is not str or _depth > 3:
        return False
    # Round13: confusable/zero-width/bidi dress and the
    # round12 phrase vocabulary are credentials here too.
    if secret_text_r12(value):
        return True
    norm = "".join(ch for ch in value.lower() if ch.isalnum())
    if any(word in norm for word in _SECRET_SYNONYMS):
        return True
    if norm == "login" or value.strip().lower().startswith(
            ("login:", "login =")):
        return True
    if _depth == 3 or len(value) > 4096:
        return False
    import base64
    import codecs
    blobs = [value[::-1], codecs.encode(value, "rot13")]
    compact = "".join(value.split())
    for decoder in (base64.b64decode, base64.b32decode):
        try:
            blobs.append(decoder(
                compact + "=" * (-len(compact) % 8)).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not encoding
            pass
    return any(_secret_synonym_text(b, _depth + 1)
               for b in blobs if b != value)


def _snapshot_trigger(tr, n: int, closes=None):
    """Plain Trigger snapshot or None: exact side, in-frame
    index (negative used to wrap bias/arrival reads to the
    frame tail), finite prices, stop/target on their own
    sides.  Fields are read ONCE (round8): a flipping
    trigger object answered sound at validation and minted
    the opposite trade in the state machine."""
    try:
        kind = getattr(tr, "kind", None)
        index = getattr(tr, "index", None)
        d = _exact_dir(getattr(tr, "direction", None))
        entry = _finite_pos(getattr(tr, "entry", None))
        stop = _finite_pos(getattr(tr, "stop", None))
        target = _finite_pos(getattr(tr, "target", None))
        zone = getattr(tr, "zone", (0.0, 0.0))
    except Exception:  # noqa: BLE001 - junk trigger absent
        return None
    # Kind is journalled attribution: newline/huge/
    # whitespace kinds inject fake journal lines (round9).
    if not clean_text(kind) or _secret_synonym_text(kind) \
            or d == 0 \
            or entry is None or stop is None or target is None \
            or type(index) not in _EXACT_INTS \
            or not 0 <= int(index) < n \
            or not entry * 1e-5 <= (entry - stop) * d <= entry \
            or not entry * 1e-5 <= (target - entry) * d <= entry:
        return None
    if closes is not None:
        # Entry is the trigger bar's trade, not a price
        # 25% away wearing its stop/target (round9; the
        # strict band's 5%-of-price entry bound).
        bar_close = _finite_pos(closes[int(index)])
        if bar_close is None \
                or abs(entry - bar_close) > 0.05 * bar_close:
            return None
    if type(zone) in (list, tuple) and len(zone) == 2 \
            and _finite_pos(zone[0]) is not None \
            and _finite_pos(zone[1]) is not None \
            and float(zone[0]) <= float(zone[1]) \
            and float(zone[1]) - float(zone[0]) <= entry \
            and entry * 0.5 <= float(zone[0]) \
            and float(zone[1]) <= entry * 2:
        plain_zone = (float(zone[0]), float(zone[1]))
    else:
        # Inverted/far zone is absent, never a validity
        # window the sequence respects (round9).
        plain_zone = (0.0, 0.0)
    return Trigger(kind, int(index), d, entry, stop, target,
                   plain_zone)


def _sound_trigger(tr, n: int) -> bool:
    return _snapshot_trigger(tr, n) is not None


def _dedupe_triggers(triggers, n: int, closes=None):
    """Sound triggers, exact duplicates collapsed: the same
    trigger fed twice is one vote, not two entries."""
    out, seen = [], set()
    # Exact roster only (round13): a generator is exhausted
    # by its first reader, a dict/str/set roster is not a
    # trigger list — absent, never one-shot votes.
    presented = list(triggers) \
        if type(triggers) in (list, tuple) else []
    for raw in presented[:100_000]:
        tr = _snapshot_trigger(raw, n, closes)
        if tr is None:
            continue
        # Kind is a label, not identity: the same geometry
        # respelled is one vote (play6b).  Jitter within a
        # tick is the same setup respelled (round12), not a
        # second independent entry.
        if any(oi == tr.index and od == tr.direction
               and abs(oe - tr.entry) <= 0.05
               and abs(os_ - tr.stop) <= 0.05
               for oi, od, oe, os_ in seen):
            continue
        seen.add((tr.index, tr.direction, tr.entry, tr.stop))
        out.append(tr)
    return out


def _snapshot_ctx(m15, ctx):
    """Plain Context snapshot or None (round8): every field
    read once and copied, so a flipping ctx object cannot
    validate as one bias and sequence as another.  Exact
    state, exact clock: bool bias, string keylevels,
    longer-than-frame arrays, forged BOS buckets, a
    wrong-TF frame and a string/epoch clock all minted
    sequence entries before."""
    try:
        n = len(m15)
        if not sound_ohlc_frame(m15) or n < 3:
            return None
        if isinstance(m15.index, pd.DatetimeIndex):
            times = m15.index
        elif "time" in m15.columns:
            # A present-but-string/epoch clock is junk; a
            # clockless frame's bars are M15 by the caller's
            # construction (pinned organ contract).
            if list(m15.columns).count("time") != 1 or not \
                    pd.api.types.is_datetime64_any_dtype(
                        m15["time"]):
                return None
            times = pd.DatetimeIndex(m15["time"])
        else:
            times = None
        if times is not None:
            if times.hasnans or times.has_duplicates \
                    or not times.is_monotonic_increasing:
                return None
            diffs = np.diff(times.asi8) / 60e9
            if not (0.98 * 15 <= np.median(diffs) <= 1.02 * 15
                    and diffs.min() >= 7.5):
                return None
        bias_raw = getattr(ctx, "bias", None)
        bias_htf_raw = getattr(ctx, "bias_htf", None)
        keylevel_raw = getattr(ctx, "keylevel", None)
        bos_raw = getattr(ctx, "bos_by_bar", None)
        mid_raw = getattr(ctx, "dealing_mid", None)
        arrays = {}
        for name, raw in (("bias", bias_raw),
                          ("bias_htf", bias_htf_raw)):
            if isinstance(raw, np.ma.MaskedArray):
                return None
            a = np.asarray(raw)
            if a.shape != (n,) or a.dtype == bool \
                    or not np.issubdtype(a.dtype, np.integer) \
                    or not set(np.unique(a).tolist()) <= {-1, 0, 1}:
                return None
            arrays[name] = np.array(a, dtype=int, copy=True)
        if isinstance(keylevel_raw, np.ma.MaskedArray):
            return None
        kl = np.asarray(keylevel_raw)
        if kl.shape != (n,) or kl.dtype != bool:
            return None
        if type(bos_raw) is not dict or len(bos_raw) > n:
            return None
        bos = {}
        for k, vals in bos_raw.items():
            if type(k) not in _EXACT_INTS \
                    or not 0 <= int(k) < n \
                    or type(vals) not in (list, tuple) \
                    or len(vals) > 64:
                return None
            clean = []
            for v in vals:
                d = _exact_dir(v)
                if d == 0 or type(v) not in _EXACT_INTS:
                    return None
                clean.append(d)
            bos[int(k)] = clean
        if mid_raw is None:
            mid = None
        else:
            mid = _float_array(mid_raw)
            if mid is None or mid.shape != (n,) \
                    or np.isinf(mid).any() \
                    or (np.isfinite(mid) & (mid <= 0)).any():
                return None
            mid = np.array(mid, dtype=float, copy=True)
        return Context(
            bias=arrays["bias"],
            keylevel=np.array(kl, dtype=bool, copy=True),
            struct={}, bos_by_bar=bos, dealing_mid=mid,
            bias_htf=arrays["bias_htf"])
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil ctx absent
        return None


def _ctx_ok(m15, ctx) -> bool:
    return _snapshot_ctx(m15, ctx) is not None


def _bos_scan(bos_by_bar, k, d):
    """(struct_seen, killed) for one bucket, in event order:
    opposite first kills; opposite AFTER a direction BOS in
    the same bucket also kills (structure flipped before the
    entry close).  Junk directions are ignored, not votes."""
    struct = False
    for bd in bos_by_bar.get(k, []) or []:
        bd = _exact_dir(bd)
        if bd == d:
            struct = True
        elif bd == -d:
            return struct, True
    return struct, False




def confirm_event(df: pd.DataFrame, k: int, d: int) -> str | None:
    """Confirmation pattern whose final bar is k, in direction d."""
    if not sound_ohlc_frame(df):
        return None
    return _confirm_arrays(df["open"].to_numpy(float),
                           df["high"].to_numpy(float),
                           df["low"].to_numpy(float),
                           df["close"].to_numpy(float), k, d)


def _confirm_arrays(o, h, lo, c, k: int, d: int) -> str | None:
    o, h, lo, c = (_float_array(o), _float_array(h),
                   _float_array(lo), _float_array(c))
    if o is None or h is None or lo is None or c is None \
            or not len(o) == len(h) == len(lo) == len(c):
        return None
    d = _exact_dir(d)
    if d == 0 or type(k) not in _EXACT_INTS \
            or int(k) < 2 or int(k) >= len(c) \
            or not np.isfinite(
                [o[k], h[k], lo[k], c[k], o[k - 1], h[k - 1],
                 lo[k - 1], c[k - 1], o[k - 2], h[k - 2],
                 lo[k - 2], c[k - 2]]).all() \
            or h[k] < lo[k] or h[k - 1] < lo[k - 1] \
            or h[k - 2] < lo[k - 2] \
            or min(o[k], h[k], lo[k], c[k]) <= 0:
        return None
    body = abs(c[k] - o[k]); rng = max(h[k] - lo[k], 1e-12)
    if d > 0:
        if c[k] > o[k] and c[k - 1] < o[k - 1] and \
                c[k] >= o[k - 1] and o[k] <= c[k - 1]:
            return "engulfing"
        if (min(o[k], c[k]) - lo[k]) >= 2 * max(body, 1e-12) and \
                (c[k] - lo[k]) / rng >= 0.5 and c[k] > o[k]:
            return "pin"
        if h[k - 1] <= h[k - 2] and lo[k - 1] >= lo[k - 2] and \
                c[k] > h[k - 1]:
            return "inside_break"
        if body <= 0.1 * rng and \
                (min(o[k], c[k]) - lo[k]) >= 0.4 * rng and \
                (c[k] - lo[k]) / rng >= 0.6:
            return "doji"
        if c[k - 2] < o[k - 2] and \
                abs(c[k - 1] - o[k - 1]) <= 0.3 * abs(c[k - 2] - o[k - 2]) \
                and c[k] > o[k] and \
                c[k] > (o[k - 2] + c[k - 2]) / 2:
            return "morning_star"
    else:
        if c[k] < o[k] and c[k - 1] > o[k - 1] and \
                c[k] <= o[k - 1] and o[k] >= c[k - 1]:
            return "engulfing"
        if (h[k] - max(o[k], c[k])) >= 2 * max(body, 1e-12) and \
                (h[k] - c[k]) / rng >= 0.5 and c[k] < o[k]:
            return "pin"
        if h[k - 1] <= h[k - 2] and lo[k - 1] >= lo[k - 2] and \
                c[k] < lo[k - 1]:
            return "inside_break"
        if body <= 0.1 * rng and \
                (h[k] - max(o[k], c[k])) >= 0.4 * rng and \
                (h[k] - c[k]) / rng >= 0.6:
            return "doji"
        if c[k - 2] > o[k - 2] and \
                abs(c[k - 1] - o[k - 1]) <= 0.3 * abs(c[k - 2] - o[k - 2]) \
                and c[k] < o[k] and \
                c[k] < (o[k - 2] + c[k - 2]) / 2:
            return "evening_star"
    return None


def sweep_reclaim_triggers(m15, h1) -> list[Trigger]:
    """Sweep-reclaim events as unified-exit triggers (bias gate off:
    bias is stage 1 of the sequence, not baked into the trigger)."""
    out = []
    if not sound_ohlc_frame(m15):
        return out
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    for s in sr_detect(m15, h1, bias=False):
        d = _exact_dir(getattr(s, "direction", None))
        index = getattr(s, "index", None)
        entry = _finite_pos(getattr(s, "entry", None))
        extreme = _finite_pos(getattr(s, "extreme", None))
        if d == 0 or type(index) not in _EXACT_INTS \
                or not 0 <= int(index) < len(c) \
                or entry is None or extreme is None \
                or not np.isfinite(atr[int(index)]) \
                or atr[int(index)] <= 0:
            continue
        index = int(index)
        stop = extreme - d * 0.1 * atr[index]
        risk = (entry - stop) * d
        if _finite_pos(stop) is None or risk < 0.2 * atr[index]:
            continue
        out.append(Trigger("sweep_reclaim", index, d,
                           entry, float(stop),
                           float(entry + d * 1.5 * risk)))
    return _dedupe_triggers(out, len(c), c)


def _ohlc(m15):
    return (m15["open"].to_numpy(float), m15["high"].to_numpy(float),
            m15["low"].to_numpy(float), m15["close"].to_numpy(float))


def _post_stages(m15, ctx: Context, t: int, d: int, w_post: int,
                 _arr=None):
    """First structure / confirmation bars after trigger bar t.
    Returns (struct_bar, confirm_bar, killed_by_opposite_bos)."""
    o, h, lo, c = _arr if _arr is not None else _ohlc(m15)
    struct_bar = confirm_bar = None
    for k in range(t + 1, min(len(m15), t + w_post + 1)):
        # Opposite BOS kills even after structure completed:
        # structure flipped before entry (play6b).
        seen, killed = _bos_scan(ctx.bos_by_bar, k, d)
        if killed:
            return None, confirm_bar, True
        if struct_bar is None and seen:
            struct_bar = k
        if confirm_bar is None and _confirm_arrays(o, h, lo, c, k, d):
            confirm_bar = k
        if struct_bar is not None and confirm_bar is not None:
            break
    return struct_bar, confirm_bar, False


def sequence_triggers(m15, ctx: Context, triggers, *,
                      window: str = "base", ablate: str = "",
                      order: str = "either"):
    """Run triggers through the sequenced state machine.

    Returns (entry_triggers, funnel) where funnel counts expiries
    by stage.  ablate in {"", no_bias, no_arrival, no_confirm,
    no_struct, trigger_only, bias_all_align}."""
    funnel = {"trigger": 0, "expired_bias": 0, "expired_arrival": 0,
              "expired_opposite_bos": 0, "expired_post": 0,
              "expired_invalidated": 0, "expired_duplicate": 0,
              "entered": 0}
    ctx = _snapshot_ctx(m15, ctx)
    if type(window) is not str or window not in WINDOWS \
            or type(order) is not str or order not in (
                "either", "struct_first", "confirm_first") \
            or type(ablate) is not str or ablate not in (
                "", "no_bias", "no_arrival", "no_confirm",
                "no_struct", "trigger_only", "bias_all_align") \
            or ctx is None:
        return [], funnel
    w_arrive, w_post = WINDOWS[window]
    arr = _ohlc(m15)
    c = arr[3]
    atr = atr_series(arr[1], arr[2], c)
    bias_arr = ctx.bias if ablate == "bias_all_align" else ctx.bias_htf
    out: list[Trigger] = []
    triggers = _dedupe_triggers(triggers, len(m15), c)
    for tr in triggers:
        t, d = tr.index, tr.direction
        funnel["trigger"] += 1
        if ablate == "trigger_only":
            out.append(tr); funnel["entered"] += 1; continue
        if ablate != "no_bias" and bias_arr[t] != d:
            funnel["expired_bias"] += 1; continue
        if ablate != "no_arrival" and not \
                ctx.keylevel[max(0, t - w_arrive):t + 1].any():
            funnel["expired_arrival"] += 1; continue
        struct_bar, confirm_bar, killed = _post_stages(
            m15, ctx, t, d, w_post, _arr=arr)
        if killed and ablate != "no_struct":
            funnel["expired_opposite_bos"] += 1; continue
        if ablate == "no_confirm":
            entry_bar = struct_bar
        elif ablate == "no_struct":
            entry_bar = confirm_bar
        elif struct_bar is None or confirm_bar is None or order == "struct_first" and struct_bar > confirm_bar or order == "confirm_first" and confirm_bar > struct_bar:
            entry_bar = None
        else:
            entry_bar = max(struct_bar, confirm_bar)
        if entry_bar is None:
            funnel["expired_post"] += 1; continue
        # invalidation / bias flip while waiting for stages:
        # an intrabar stop cross or a target touch before the
        # entry close kills/consumes it (play7b) — closes alone
        # entered after both.
        _h, _lo = arr[1], arr[2]
        _x = _lo[t + 1:entry_bar + 1] if d > 0 \
            else _h[t + 1:entry_bar + 1]
        _y = _h[t + 1:entry_bar + 1] if d > 0 \
            else _lo[t + 1:entry_bar + 1]
        if ((c[t:entry_bar + 1] - tr.stop) * d <= 0).any() or \
                (len(_x) and ((_x - tr.stop) * d <= 0).any()) or \
                (len(_y) and ((_y - tr.target) * d >= 0).any()) or \
                (ablate != "no_bias"
                 and (bias_arr[t:entry_bar + 1] == -d).any()):
            funnel["expired_invalidated"] += 1; continue
        entry = float(c[entry_bar])
        risk = (entry - tr.stop) * d
        if _finite_pos(entry) is None \
                or not np.isfinite(atr[entry_bar]) \
                or atr[entry_bar] <= 0 \
                or risk < 0.2 * atr[entry_bar]:
            funnel["expired_invalidated"] += 1; continue
        if any(o.index == entry_bar and o.direction == d
               for o in out):
            # One opportunity, one vote — counted as what
            # it is, not vanished from the funnel (round9).
            funnel["expired_duplicate"] += 1; continue
        out.append(Trigger(tr.kind + "_seq", entry_bar, d, entry,
                           float(tr.stop),
                           float(entry + d * 1.5 * risk)))
        funnel["entered"] += 1
    return out, funnel


def context_alone_sequenced(m15, ctx: Context, window: str = "base"):
    """Bias + arrival, then structure+confirmation either order.
    No named trigger — the baseline a trigger must beat."""
    ctx = _snapshot_ctx(m15, ctx)
    if type(window) is not str or window not in WINDOWS \
            or ctx is None:
        return []
    w_arrive, w_post = WINDOWS[window]
    arr = _ohlc(m15)
    c = arr[3]
    atr = atr_series(arr[1], arr[2], c)
    out, seen = [], set()
    for t in range(300, len(m15) - 100):
        d = _exact_dir(ctx.bias_htf[t])
        if d == 0 or not ctx.keylevel[max(0, t - w_arrive):t + 1].any():
            continue
        struct_bar, confirm_bar, killed = _post_stages(
            m15, ctx, t, d, w_post, _arr=arr)
        if killed or struct_bar is None or confirm_bar is None:
            continue
        e = max(struct_bar, confirm_bar)
        if (ctx.bias_htf[t:e + 1] == -d).any():
            continue  # bias flipped against while forming
        if (e, d) in seen or not np.isfinite(atr[e]) or atr[e] <= 0:
            continue
        if _finite_pos(c[e]) is None:
            continue
        seen.add((e, d))
        out.append(Trigger("context_seq", e, d, float(c[e]),
                           float(c[e] - d * atr[e]),
                           float(c[e] + d * 1.5 * atr[e])))
    return out


# ---------------- market-maker fold-in ----------------

def dealing_range(m15, ctx: Context):
    """Graded location needs range bounds, not just midpoint:
    recover [lo, hi] as mid +/- half-width from ctx is impossible,
    so recompute from keylevel-era swings is overkill — instead
    location uses distance-to-mid in ATR units (graded, signed)."""
    if not sound_ohlc_frame(m15):
        n = len(m15) if hasattr(m15, "__len__") else 0
        return np.full(n, np.nan)
    c = m15["close"].to_numpy(float)
    atr = atr_series(m15["high"].to_numpy(float),
                     m15["low"].to_numpy(float), c)
    mid = getattr(ctx, "dealing_mid", None)
    try:
        mid = np.asarray(mid, dtype=float)
    except (TypeError, ValueError):
        return np.full(len(c), np.nan)
    if mid.shape != c.shape or np.isinf(mid).any():
        return np.full(len(c), np.nan)
    mid = np.array(mid, dtype=float, copy=True)
    # ATR warmup bars are 0.0: location there is absent
    # (NaN, which the consumer's isfinite gate skips), not
    # +/-inf premium/discount (startup-sim console warning).
    return np.divide(c - mid, atr,
                     out=np.full(len(c), np.nan),
                     where=np.isfinite(atr) & (atr > 0))



def _post_validity(m15, ctx, t, d, stop, target, _arr=None, _atr=None):
    """Structure+confirmation either order, open while setup valid:
    dies on close beyond stop, opposite BOS, opposing displacement,
    or move consumed (target reached).  No bar count."""
    o, h, lo, c = _arr if _arr is not None else _ohlc(m15)
    atr = _atr if _atr is not None else atr_series(h, lo, c)
    # python-float lists: identical comparisons, no numpy scalar
    # construction per bar (perf8)
    ol, hl, lol, cl, al = (o.tolist(), h.tolist(), lo.tolist(),
                           c.tolist(), atr.tolist())
    bos = ctx.bos_by_bar
    struct_bar = confirm_bar = None
    for k in range(t + 1, len(m15)):
        if (cl[k] - stop) * d <= 0:
            return None, None, True
        if hl[k] >= target if d > 0 else lol[k] <= target:
            return None, None, True
        if (cl[k] - ol[k]) * d <= -0.75 * al[k]:
            return None, None, True
        seen, killed = _bos_scan(bos, k, d)
        if killed:
            return None, confirm_bar, True
        if struct_bar is None and seen:
            struct_bar = k
        if confirm_bar is None and _confirm_arrays(o, h, lo, c, k, d):
            confirm_bar = k
        if struct_bar is not None and confirm_bar is not None:
            return struct_bar, confirm_bar, False
    return struct_bar, confirm_bar, True


def _first_event(mask, start, stop):
    """First True index in mask[start:stop], else None (perf8:
    vectorized first-event scans replace per-bar pool loops;
    NaN comparisons are False in both shapes)."""
    if start >= stop:
        return None
    seg = mask[start:stop]
    if not len(seg):
        return None
    j = int(np.argmax(seg))
    return start + j if seg[j] else None


def mm2_triggers(m15, ctx: Context, pools: list[Pool], *,
                 ablate: str = "", entry_mode: str = "retest"):
    """MM sequence with draw-on-liquidity bias + graded location.

    ablate in {"", no_dol (HTF SMA bias instead), no_location,
    binary_location, no_inducement, no_confirm_struct}.
    entry_mode in {retest, displacement}."""
    try:
        presented_pools = list(pools) if pools is not None else []
    except Exception:  # noqa: BLE001 - evil pool roster absent
        presented_pools = []
    funnel0 = {"pool": len(presented_pools), "swept": 0,
               "expired_bias": 0, "expired_location": 0,
               "expired_inducement": 0,
               "expired_displacement": 0, "expired_retest": 0,
               "entered": 0}
    ctx = _snapshot_ctx(m15, ctx)
    if type(ablate) is not str or ablate not in (
            "", "no_dol", "no_location", "binary_location",
            "no_inducement", "no_confirm_struct") \
            or type(entry_mode) is not str \
            or entry_mode not in ("retest", "displacement") \
            or ctx is None:
        return [], funnel0
    pools = []
    for pl in presented_pools[:100_000]:
        # Snapshot once (round8): a flipping pool answered
        # one level at validation, another in the scan.
        side = _exact_dir(getattr(pl, "side", None))
        level = _finite_pos(getattr(pl, "level", None))
        avail = getattr(pl, "avail", None)
        kind = getattr(pl, "kind", "")
        if side == 0 or level is None \
                or type(avail) not in _EXACT_INTS \
                or not 0 <= int(avail) < len(m15):
            continue
        pools.append(Pool(level=level, side=side,
                          avail=int(avail),
                          kind=kind if clean_text(kind)
                          else ""))
    # exact duplicate pools are one pool, not two votes
    _seen_pools, _uniq = set(), []
    for pl in pools:
        _k = (pl.side, float(pl.level), pl.avail)
        if _k not in _seen_pools:
            _seen_pools.add(_k)
            _uniq.append(pl)
    pools = _uniq
    o, h, lo, c = _ohlc(m15)
    arr = (o, h, lo, c)
    atr = atr_series(h, lo, c)
    loc = dealing_range(m15, ctx)  # + premium, - discount (ATR units)
    N = len(c)
    from goldenswing.playbooks.owner_method import swings
    sw = swings(h, lo)
    out: list[Trigger] = []
    # Funnel "pool" counts pools PRESENTED (as funnel0 does on
    # the early return), not pools surviving the junk/dup
    # filter below it in the scan: reporting the filtered
    # count hid how many pools arrived (battery36: 4 junk
    # pools read as pool=0).  Junk still never reaches a scan.
    funnel = {"pool": funnel0["pool"], "swept": 0,
              "expired_bias": 0,
              "expired_location": 0, "expired_inducement": 0,
              "expired_displacement": 0, "expired_retest": 0,
              "entered": 0}
    body = (c - o)
    # pool arrays for dol_ok (perf8); junk-typed pools fall back
    # to the original list scan verbatim
    try:
        p_level = np.array([p.level for p in pools], dtype=float)
        p_side = np.array([p.side for p in pools], dtype=float)
        p_avail = np.array([p.avail for p in pools], dtype=float)
    except (TypeError, ValueError):
        p_level = None
    # swing arrays for inducement (perf8)
    if sw:
        sw_i = np.array([s[0] for s in sw], dtype=float)
        sw_p = np.array([s[1] for s in sw], dtype=float)
        sw_k = np.array([s[2] for s in sw], dtype=float)
    else:
        sw_i = sw_p = sw_k = None

    def dol_ok(bar, d, price):
        # nearest unswept opposing pool within 6 ATR, and no nearer
        # unswept pool behind price on the swept side.  Distances
        # stay a python list in pool order: min() NaN semantics
        # are order-dependent and must not change.
        if p_level is not None:
            diff = p_level - price
            opp = np.abs(diff[(p_side == d) & (p_avail <= bar)
                              & (diff * d > 0)]).tolist()
            behind = np.abs(diff[(p_side == -d) & (p_avail <= bar)
                                 & (diff * d < 0)]).tolist()
        else:
            opp = [abs(p.level - price) for p in pools
                   if p.side == d and p.avail <= bar
                   and (p.level - price) * d > 0]
            behind = [abs(p.level - price) for p in pools
                      if p.side == -d and p.avail <= bar
                      and (p.level - price) * d < 0]
        if not opp or min(opp) > 6 * atr[bar]:
            return False
        return not behind or min(opp) <= min(behind)

    for pool in pools:
        d = -pool.side
        start = max(pool.avail, 300)
        # First bar that does not continue the scan: continue iff
        # pen < 0.02ATR and close not beyond 0.8ATR (perf8).
        pen = (h - pool.level) if pool.side > 0 else (pool.level - lo)
        cont = (pen < 0.02 * atr) & \
            ~((c - pool.level) * pool.side > 0.8 * atr)
        i = _first_event(~cont, start, N - 2)
        if i is None:
            continue
        if pen[i] < 0.02 * atr[i] or pen[i] > 0.8 * atr[i]:
            continue
        rec = next((k for k in range(i, min(N, i + 4))
                    if (c[k] - pool.level) * d > 0), None)
        if rec is None:
            continue
        funnel["swept"] += 1
        ext = h[i:rec + 1].max() if pool.side > 0 \
            else lo[i:rec + 1].min()
        if ablate == "no_dol":
            if ctx.bias_htf[rec] != d:
                funnel["expired_bias"] += 1; continue
        elif not dol_ok(rec, d, c[rec]):
            funnel["expired_bias"] += 1; continue
        if ablate != "no_location" and not np.isfinite(loc[rec]):
            # Unknown location is not a pass: a NaN dealing
            # mid used to skip the location gate entirely.
            funnel["expired_location"] += 1; continue
        if ablate != "no_location":
            # graded: long tolerates up to +0.5ATR into premium,
            # short down to -0.5ATR into discount; binary = 0
            lim = 0.0 if ablate == "binary_location" else 0.5
            if loc[rec] * d > lim:
                funnel["expired_location"] += 1; continue
        if ablate != "no_inducement":
            ind = False
            if sw_i is not None:
                cand = (sw_k == pool.side) & (sw_i >= i - 50) \
                    & (sw_i <= i - 3) \
                    & ((pool.level - sw_p) * pool.side
                       > 0.1 * atr[i])
                idx = np.where(cand)[0]
                if len(idx):
                    # any(h[si+2:i] > p): suffix fmax (NaN-ignoring,
                    # like any() over False NaN comparisons)
                    if pool.side > 0:
                        seg = h[max(0, i - 48):i]
                        suf = np.maximum.accumulate(
                            np.where(np.isnan(seg), -np.inf, seg)[::-1])[::-1] \
                            if len(seg) else seg
                        base = max(0, i - 48)
                        ind = bool((suf[(sw_i[idx] + 2).astype(int)
                                        - base] > sw_p[idx]).any())
                    else:
                        seg = lo[max(0, i - 48):i]
                        suf = np.minimum.accumulate(
                            np.where(np.isnan(seg), np.inf, seg)[::-1])[::-1] \
                            if len(seg) else seg
                        base = max(0, i - 48)
                        ind = bool((suf[(sw_i[idx] + 2).astype(int)
                                        - base] < sw_p[idx]).any())
            if not ind:
                funnel["expired_inducement"] += 1; continue
        stop = ext + pool.side * 0.1 * atr[rec]

        def emit(bar, entry, d=d, stop=stop):
            risk = (entry - stop) * d
            if _finite_pos(entry) is None \
                    or _finite_pos(stop) is None \
                    or not np.isfinite(atr[bar]) or atr[bar] <= 0 \
                    or risk < 0.2 * atr[bar]:
                return False
            out.append(Trigger("mm2", bar, d, float(entry),
                               float(stop),
                               float(entry + d * 1.5 * risk)))
            funnel["entered"] += 1
            return True

        dead = ((c - stop) * d <= 0) | (body * d <= -0.75 * atr)
        dispcond = body * d >= 0.5 * atr
        k = _first_event(dead | dispcond, rec, N - 2)
        disp = k if k is not None and not dead[k] else None
        if disp is None:
            funnel["expired_displacement"] += 1; continue
        if entry_mode == "displacement":
            if ablate != "no_confirm_struct":
                sb, cb, killed = _post_validity(
                    m15, ctx, disp, d, stop,
                    c[disp] + d * 1.5 * abs(c[disp] - stop),
                    _arr=arr, _atr=atr)
                if killed or sb is None or cb is None:
                    funnel["expired_retest"] += 1; continue
                emit(max(sb, cb), c[max(sb, cb)])
            else:
                emit(disp, c[disp])
            continue
        zlo, zhi = float(lo[disp]), float(h[disp])
        target = c[disp] + d * 1.5 * abs(c[disp] - stop)
        invalid = (c < zlo) if d > 0 else \
            (c > zhi) if d < 0 else np.zeros(N, dtype=bool)
        consumed = (h >= target) if d > 0 else (lo <= target)
        back = (c > zlo) if d > 0 else (c < zhi)
        enter = (lo <= zhi) & (h >= zlo) & back & (body * d > 0)
        k = _first_event(invalid | consumed | enter, disp + 1, N - 2)
        entered = False
        if k is not None and not invalid[k] and not consumed[k]:
            if ablate == "no_confirm_struct":
                entered = emit(k, c[k])
            else:
                sb, cb, killed = _post_validity(
                    m15, ctx, k, d, stop,
                    c[k] + d * 1.5 * abs(c[k] - stop),
                    _arr=arr, _atr=atr)
                if not killed and sb is not None \
                        and cb is not None:
                    e = max(sb, cb)
                    if ((c[k:e + 1] - stop) * d > 0).all():
                        entered = emit(e, c[e])
        if not entered:
            funnel["expired_retest"] += 1
    # Respelled duplicate pools emit one entry, not two votes.
    deduped = _dedupe_triggers(out, len(c), c)
    funnel["entered"] = len(deduped)
    return deduped, funnel


__all__ = [
    "WINDOWS",
    "confirm_event",
    "context_alone_sequenced",
    "mm2_triggers",
    "sequence_triggers",
    "stats",
    "sweep_reclaim_triggers",
    "validity_sequence_triggers",
]


# ---------------- validity-based sequence (headline) ----------------
# Owner correction 2026-12-12 06:36 MST: NO bar-count expiry.
# "You use conviction — is the signal still valid, is the setup
# still valid — that's how you know what expires and what stays.
# A pending limit setup could take three days before price
# arrives and still be valid."  Stages stay open while setup
# conditions hold and die when the setup dies.  Time is recorded
# as evidence (bars waited), never as the kill rule.  The
# bar-window functions above are SUPERSEDED, kept labelled for
# comparison only.
#
# VALIDITY CONDITIONS (pre-declared):
#  BIAS     HTF bias may be unestablished (0) at trigger — stage
#           stays open; dies only if HTF flips AGAINST (-d).
#           Entry requires bias == d at completion.
#  ARRIVAL  last H4 key-level visit at/before trigger; arrival
#           holds while price has not run away from that visit
#           (>1.0 M15-ATR close excursion in trade direction =
#           move left without us) nor invalidated through it
#           (>1.0 ATR against).  No visit ever = stage never
#           armed, recorded expired_arrival.
#  POST     structure + confirmation (either order; order
#           variants labelled) stay open until both complete OR
#           the setup dies: close beyond stop (zone invalidated),
#           HTF bias flips against, opposite M5 BOS (opposing
#           structure), opposing displacement (body >=0.75ATR
#           against), or the move is consumed (price reaches
#           1.5R from trigger entry before we are in — chasing).
#  Ablations labelled as before; no_bias also drops the flip kill.

def _arrival_valid(m15, ctx, t, d, atr, _c=None, _visits=None):
    d = _exact_dir(d)
    if d == 0 or type(t) not in _EXACT_INTS \
            or int(t) < 0 or int(t) >= len(m15) \
            or not np.isfinite(atr[int(t)]) or atr[int(t)] <= 0:
        return False
    t = int(t)
    c = _c if _c is not None else m15["close"].to_numpy(float)
    if _visits is None:
        visits = np.where(ctx.keylevel[:t + 1])[0]
        if len(visits) == 0:
            return False
        v = int(visits[-1])
    else:
        j = int(np.searchsorted(_visits, t, side="right")) - 1
        if j < 0:
            return False
        v = int(_visits[j])
    excursion = (c[v:t + 1] - c[v]) * d
    return bool(excursion.max() <= 1.0 * atr[t]
                and excursion.min() >= -1.0 * atr[t])


def validity_sequence_triggers(m15, ctx: Context, triggers, *,
                               ablate: str = "",
                               order: str = "either"):
    ctx = _snapshot_ctx(m15, ctx)
    if type(order) is not str or order not in (
            "either", "struct_first", "confirm_first") \
            or type(ablate) is not str or ablate not in (
                "", "no_bias", "no_arrival", "no_confirm",
                "no_struct", "trigger_only", "bias_all_align") \
            or ctx is None:
        return [], {"trigger": 0, "expired_bias": 0,
                    "expired_arrival": 0,
                    "expired_opposite_bos": 0,
                    "expired_invalidated": 0,
                    "expired_consumed": 0,
                    "expired_opposing_disp": 0,
                    "expired_duplicate": 0, "entered": 0,
                    "wait_median": None, "wait_p90": None,
                    "wait_max": None}
    triggers = _dedupe_triggers(
        triggers, len(m15), m15["close"].to_numpy(float))
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    atr = atr_series(h, lo, c)
    visits = np.where(ctx.keylevel)[0]
    bias_arr = ctx.bias if ablate == "bias_all_align" else ctx.bias_htf
    out: list[Trigger] = []
    funnel = {"trigger": 0, "expired_bias": 0, "expired_arrival": 0,
              "expired_opposite_bos": 0, "expired_invalidated": 0,
              "expired_consumed": 0, "expired_opposing_disp": 0,
              "expired_duplicate": 0,
              "entered": 0, "wait_bars": []}
    for tr in triggers:
        t, d = tr.index, tr.direction
        funnel["trigger"] += 1
        if ablate == "trigger_only":
            out.append(tr); funnel["entered"] += 1; continue
        if ablate != "no_bias" and bias_arr[t] == -d:
            funnel["expired_bias"] += 1; continue
        if ablate != "no_arrival" and not _arrival_valid(
                m15, ctx, t, d, atr, _c=c, _visits=visits):
            funnel["expired_arrival"] += 1; continue
        struct_bar = confirm_bar = None
        entry_bar = None
        dead = None
        for k in range(t + 1, len(m15)):
            if (c[k] - tr.stop) * d <= 0 or \
                    (lo[k] <= tr.stop if d > 0
                     else h[k] >= tr.stop):
                dead = "expired_invalidated"; break
            if (h[k] >= tr.target if d > 0 else lo[k] <= tr.target):
                dead = "expired_consumed"; break
            if ablate != "no_bias" and bias_arr[k] == -d:
                dead = "expired_bias"; break
            if (c[k] - o[k]) * d <= -0.75 * atr[k]:
                dead = "expired_opposing_disp"; break
            if ablate != "no_struct":
                seen, killed = _bos_scan(ctx.bos_by_bar, k, d)
                if killed:
                    dead = "expired_opposite_bos"; break
                if struct_bar is None and seen:
                    struct_bar = k
            if confirm_bar is None and ablate != "no_confirm" \
                    and _confirm_arrays(o, h, lo, c, k, d):
                confirm_bar = k
            done_s = struct_bar is not None or ablate == "no_struct"
            done_c = confirm_bar is not None or ablate == "no_confirm"
            if done_s and done_c:
                if order == "struct_first" and struct_bar is not None \
                        and confirm_bar is not None \
                        and struct_bar > confirm_bar:
                    dead = "expired_invalidated"; break
                if order == "confirm_first" and struct_bar is not None \
                        and confirm_bar is not None \
                        and confirm_bar > struct_bar:
                    dead = "expired_invalidated"; break
                if ablate == "no_bias" or bias_arr[k] == d:
                    entry_bar = k; break
                # stages complete but bias unestablished: stay open
                # while validity holds (conviction, not clock)
        if entry_bar is None:
            funnel[dead or "expired_invalidated"] += 1; continue
        entry = float(c[entry_bar])
        risk = (entry - tr.stop) * d
        if _finite_pos(entry) is None \
                or not np.isfinite(atr[entry_bar]) \
                or atr[entry_bar] <= 0 \
                or risk < 0.2 * atr[entry_bar]:
            funnel["expired_invalidated"] += 1; continue
        if any(o.index == entry_bar and o.direction == d
               for o in out):
            funnel["expired_duplicate"] += 1; continue
        out.append(Trigger(tr.kind + "_vseq", entry_bar, d, entry,
                           float(tr.stop),
                           float(entry + d * 1.5 * risk)))
        funnel["entered"] += 1
        funnel["wait_bars"].append(entry_bar - t)
    w = funnel.pop("wait_bars")
    funnel["wait_median"] = float(np.median(w)) if w else None
    funnel["wait_p90"] = float(np.percentile(w, 90)) if w else None
    funnel["wait_max"] = int(max(w)) if w else None
    return out, funnel


# ---------------- conviction sequence (headline) ----------------
# Owner correction 2 (2026-12-12 06:38 MST): validity is not a
# fixed condition list either — "there could be different reasons
# for things to stay valid, are you telling me you know every
# single reason?"  Stage validity = CONTINUOUS RE-JUDGMENT of the
# forming setup against full current context, conviction moving
# with evidence; stages advance/die on conviction.  Named
# conditions are WEIGHTED EVIDENCE INPUTS only, never an
# exhaustive checklist: no single input (except price closing
# beyond the invalidation stop, which is the setup's definition
# of dead, and the move already paying 1.5R without us) kills or
# advances alone.  Every advance/kill journals its evidence.
# The validity-checklist version above is SUPERSEDED-2, the
# bar-window version SUPERSEDED-1; both kept labelled.
#
# EVIDENCE WEIGHTS (pre-declared judgement weights, not fitted;
# threshold variants 2/3/4 all reported, headline 3):
#  opening conviction at trigger: HTF bias aligned +2.0 /
#    unestablished 0 / against -2.0; arrival at key level
#    (validity-arrival above) +1.0 else -0.5.
#  per bar while stages form: M5 BOS in dir +2.0 (structure
#    stage), opposite BOS -2.5; confirmation pattern +1.5
#    (confirmation stage); displacement body>=0.5ATR in dir
#    +1.0, opposing displacement >=0.75ATR -2.0; HTF bias
#    flipping against -3.0 (once), establishing for +2.0 (once);
#    zone respect (wick into trigger zone, close back out in
#    dir) +1.0; buffer to stop <0.2ATR -1.0 (once per approach);
#    progress >=1R toward target before entry -1.5 (chasing).
#  ADVANCE: structure + confirmation both seen AND conviction
#    >= threshold.  KILL: conviction <= -2.0, close beyond stop,
#    or target consumed.  Otherwise the setup stays open and is
#    re-judged next bar — however long that takes.

def conviction_sequence_triggers(m15, ctx: Context, triggers, *,
                                 ablate: str = "",
                                 threshold: float = 3.0):
    ctx = _snapshot_ctx(m15, ctx)
    if type(ablate) is not str or ablate not in (
            "", "no_bias", "no_arrival", "no_confirm",
            "no_struct", "trigger_only", "bias_all_align") \
            or type(threshold) not in _EXACT_NUMBERS \
            or not math.isfinite(float(threshold)) \
            or not 0.0 < float(threshold) <= 20.0 \
            or ctx is None:
        return [], {"trigger": 0, "killed_conviction": 0,
                    "killed_invalidated": 0,
                    "killed_consumed": 0, "killed_duplicate": 0,
                    "entered": 0,
                    "wait_median": None, "wait_p90": None,
                    "wait_max": None}, []
    threshold = float(threshold)
    triggers = _dedupe_triggers(
        triggers, len(m15), m15["close"].to_numpy(float))
    c = m15["close"].to_numpy(float); o = m15["open"].to_numpy(float)
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    atr = atr_series(h, lo, c)
    visits = np.where(ctx.keylevel)[0]
    bias_arr = ctx.bias if ablate == "bias_all_align" else ctx.bias_htf
    out: list[Trigger] = []
    journal: list[dict] = []
    funnel = {"trigger": 0, "killed_conviction": 0,
              "killed_invalidated": 0, "killed_consumed": 0,
              "killed_duplicate": 0,
              "entered": 0, "wait_bars": []}
    for tr in triggers:
        t, d = tr.index, tr.direction
        funnel["trigger"] += 1
        if ablate == "trigger_only":
            out.append(tr); funnel["entered"] += 1; continue
        ev: list[tuple[int, str, float]] = []
        conv = 0.0
        if ablate != "no_bias":
            w = 2.0 if bias_arr[t] == d else \
                -2.0 if bias_arr[t] == -d else 0.0
            conv += w; ev.append((t, f"bias_open={int(bias_arr[t])}", w))
        if ablate != "no_arrival":
            w = 1.0 if _arrival_valid(m15, ctx, t, d, atr, _c=c, _visits=visits) else -0.5
            conv += w; ev.append((t, "arrival", w))
        struct_seen = ablate == "no_struct"
        confirm_seen = ablate == "no_confirm"
        bias_state = int(bias_arr[t])
        buffer_warned = progress_warned = False
        disp_for_counted = disp_against_counted = False
        opp_bos_counted = False
        zone_counted = False
        flip_counted = establish_counted = False
        entry_bar = None
        dead = None
        risk0 = abs(tr.entry - tr.stop)
        for k in range(t + 1, len(m15)):
            if (c[k] - tr.stop) * d <= 0 or \
                    (lo[k] <= tr.stop if d > 0
                     else h[k] >= tr.stop):
                dead = "killed_invalidated"; break
            if h[k] >= tr.target if d > 0 else lo[k] <= tr.target:
                dead = "killed_consumed"; break
            if ablate != "no_bias" and int(bias_arr[k]) != bias_state:
                if bias_arr[k] == -d and not flip_counted:
                    flip_counted = True
                    conv -= 3.0; ev.append((k, "bias_flip_against", -3.0))
                elif bias_arr[k] == d and bias_state != d \
                        and not establish_counted:
                    establish_counted = True
                    conv += 2.0; ev.append((k, "bias_established", 2.0))
                bias_state = int(bias_arr[k])
            for bd in dict.fromkeys(
                    _exact_dir(x)
                    for x in ctx.bos_by_bar.get(k, []) or []):
                if bd == d and not struct_seen:
                    struct_seen = True
                    conv += 2.0; ev.append((k, "structure_bos", 2.0))
                elif bd == -d and not opp_bos_counted:
                    # Repeated opposite BOS is one structural
                    # fact, not a per-bar conviction farm.
                    opp_bos_counted = True
                    conv -= 2.5; ev.append((k, "opposite_bos", -2.5))
            if not confirm_seen:
                pat = _confirm_arrays(o, h, lo, c, k, d)
                if pat:
                    confirm_seen = True
                    conv += 1.5; ev.append((k, f"confirm:{pat}", 1.5))
            body = (c[k] - o[k]) * d
            # Repeated identical evidence is one fact, not a
            # per-bar conviction farm (play7b).
            if atr[k] > 0 and body >= 0.5 * atr[k] and body > 0 \
                    and not disp_for_counted:
                disp_for_counted = True
                conv += 1.0; ev.append((k, "displacement_for", 1.0))
            elif atr[k] > 0 and body <= -0.75 * atr[k] and body < 0 \
                    and not disp_against_counted:
                disp_against_counted = True
                conv -= 2.0; ev.append((k, "displacement_against", -2.0))
            zlo, zhi = (tr.stop, tr.entry) if d > 0 else \
                (tr.entry, tr.stop)
            if lo[k] <= zhi and h[k] >= zlo and \
                    (c[k] - tr.entry) * d > 0 and body > 0 \
                    and not zone_counted:
                zone_counted = True
                conv += 1.0; ev.append((k, "zone_respect", 1.0))
            if not buffer_warned and \
                    abs(c[k] - tr.stop) < 0.2 * atr[k]:
                buffer_warned = True
                conv -= 1.0; ev.append((k, "buffer_thin", -1.0))
            if not progress_warned and risk0 > 0 and \
                    (c[k] - tr.entry) * d >= 1.0 * risk0:
                progress_warned = True
                conv -= 1.5; ev.append((k, "chasing_1r_gone", -1.5))
            if struct_seen and confirm_seen and conv >= threshold:
                entry_bar = k; break
            if conv <= -2.0:
                dead = "killed_conviction"; break
        # Journal AFTER final disposition: a deduped or
        # entry-invalidated trigger journalled "entered"
        # attributed its evidence to a trade that never
        # emitted (round9).
        if entry_bar is None:
            outcome = dead or "killed_conviction"
            funnel[outcome] += 1
        else:
            entry = float(c[entry_bar])
            risk = (entry - tr.stop) * d
            if _finite_pos(entry) is None \
                    or not np.isfinite(atr[entry_bar]) \
                    or atr[entry_bar] <= 0 \
                    or risk < 0.2 * atr[entry_bar]:
                outcome = "killed_invalidated"
                funnel[outcome] += 1
            elif any(o.index == entry_bar and o.direction == d
                     for o in out):
                outcome = "duplicate"
                funnel["killed_duplicate"] += 1
            else:
                outcome = "entered"
                out.append(Trigger(
                    tr.kind + "_cseq", entry_bar, d, entry,
                    float(tr.stop),
                    float(entry + d * 1.5 * risk)))
                funnel["entered"] += 1
                funnel["wait_bars"].append(entry_bar - t)
        journal.append({"kind": tr.kind, "trigger_bar": t, "dir": d,
                        "outcome": outcome,
                        "entry_bar": entry_bar,
                        "conviction": round(conv, 2),
                        "evidence": ev})
    w = funnel.pop("wait_bars")
    funnel["wait_median"] = float(np.median(w)) if w else None
    funnel["wait_p90"] = float(np.percentile(w, 90)) if w else None
    funnel["wait_max"] = int(max(w)) if w else None
    return out, funnel, journal
