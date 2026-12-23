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
    duplicate_json_keys,
    fin,
    fin_pos,
    format_text_ok,
    geometry_fact_twins_ok,
    normalize_key,
    secret_fact_key,
    secret_free_facts,
    secret_shaped,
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
#: Word separators are respelling, not identity (round11):
#: "api key abc", "access token abc", "auth-token-abc" and a
#: bare "token=abc" label are the same credential as the
#: underscored assignment, and provider/JWT shapes carry no
#: label at all.
_SECRET_RE = re.compile(
    r"(api[\s_-]?key|access[\s_-]?token|auth[\s_-]?token|"
    r"refresh[\s_-]?token|session[\s_-]?token|"
    r"api[\s_-]?token|private[\s_-]?key|client[\s_-]?secret|"
    r"secret[\s_-]?key|signing[\s_-]?key)"
    r"[\s:=_-]+\S+"
    r"|\b(token|secret|password|passwd|passphrase|credential|"
    r"credentials|authorization)\s*[:=]\s*\S+"
    r"|\b(password|passwd|passphrase|credential|credentials)"
    r"\s+\S{4,}"
    r"|\bbearer[\s\-_:]+[A-Za-z0-9._-]{6,}"
    r"|\bsk-[A-Za-z0-9_-]{8,}"
    r"|\b(?:hf_|gh[pousr]_|github_pat_|glpat-|whsec_)"
    r"[A-Za-z0-9_-]{8,}"
    r"|\bxox[bpas]-[A-Za-z0-9-]{8,}"
    r"|\bAIza[A-Za-z0-9_-]{10,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"|\bAKIA[A-Z0-9]{16}\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE)
# Compared against normalize_key output, which folds
# separators/leet away (round10): the folded forms are the
# identities that can actually arrive — underscored-only
# entries never matched (battery59).
_SECRET_KEYS = {
    "apikey", "accesstoken", "authtoken", "token", "tokenid",
    "refreshtoken", "sessiontoken", "apitoken", "bearertoken",
    "password", "passwd", "passphrase", "privatekey",
    "clientsecret", "authorization", "credential",
    "credentials", "credentialid", "secret", "secretkey",
    "secretid", "signingkey", "accesskey", "authkey",
}


def kind_ok(value) -> bool:
    """Exact setup-kind identifier (see _KIND_RE)."""
    return type(value) is str and bool(_KIND_RE.match(value))


def secret_text(value) -> bool:
    """True when text carries a credential-shaped label.
    The shared scanner is the strength floor (round12):
    seed/recovery/cvv/iban synonyms and encoded dress
    refuse here exactly as at emission."""
    if type(value) is not str:
        return False
    # A redaction placeholder is absence, not a credential
    # (round13, mirroring signal_sanity).
    from .signal_sanity import _REDACTED_RE
    value = _REDACTED_RE.sub("x", value)
    return bool(_SECRET_RE.search(value)) \
        or secret_shaped(value)


def facts_secret_free(value, _budget=None, _depth=0) -> bool:
    """Bounded recursive scan: no secret-labelled key and no
    credential-shaped string anywhere in setup facts.  An
    unbounded/aliased payload is not setup facts either.
    Round11: the shared scanner is the strength floor (bytes
    dress, cookie/session synonyms) and depth is bounded so
    a deeply nested payload refuses instead of recursing."""
    if _depth > 12:
        return False
    if _budget is None:
        _budget = [5000]
    _budget[0] -= 1
    if _budget[0] < 0:
        return False
    if type(value) is str:
        return not secret_text(value) \
            and format_text_ok(value) \
            and not duplicate_json_keys(value) \
            and secret_free_facts(value)
    if type(value) in (bytes, bytearray):
        # A bytes fact is text wearing a container: decode and
        # judge it, never wave it past the label scan.
        try:
            decoded = bytes(value).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return False
        return not secret_text(decoded) \
            and secret_free_facts(value)
    if isinstance(value, dict):
        if len(value) > 512:
            return False
        try:
            items = list(value.items())
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil facts
            return False
        seen_norm = set()
        for k, v in items:
            norm = normalize_key(k) if type(k) is str else None
            # Respelled twin keys (round11): "Entry" beside
            # "entry" is a second, contradictory fact the exact
            # readers ignore — the fact set refuses whole,
            # whichever key the producer meant.
            if norm is not None:
                if norm in seen_norm:
                    return False
                seen_norm.add(norm)
            if norm in _SECRET_KEYS or secret_fact_key(k) \
                    or secret_text(k) \
                    or not facts_secret_free(
                        k, _budget, _depth + 1) \
                    or not facts_secret_free(
                        v, _budget, _depth + 1):
                return False
        return True
    if isinstance(value, (list, tuple, set, frozenset)):
        return len(value) <= 512 and all(
            facts_secret_free(v, _budget, _depth + 1)
            for v in value)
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
    if score is None or not 0.0 <= score <= 100.0 \
            or 0 < score <= 1e-9:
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
    if isinstance(snap["live_context"], dict) and not \
            geometry_fact_twins_ok(
                snap["live_context"],
                direction=direction_of(snap["direction"]),
                entry=fin_pos(snap["entry_ref"]),
                invalidation=fin_pos(snap["invalidation"]),
                targets=snap["targets"]
                if type(snap["targets"])
                in (list, tuple) else None,
                score=score,
                index=bar_index(snap["index"])):
        return False, "signal facts carry twin geometry"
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
    # A claimed ATR orders of magnitude beyond the signal
    # bar's own range makes every ATR band vacuous (round11:
    # atr=3000 on a 4-point bar passed entry/risk/target).
    # Honest ATR is a Wilder mean of recent ranges: it can
    # exceed one quiet bar, never by 100x its range + entry
    # scale fraction.
    if all(cols.count(c) == 1 for c in ("open", "high", "low")):
        bar_range = bar[1] - bar[2]
        if atr > max(100.0 * max(bar_range, 0.0), entry * 0.05):
            return False, "signal ATR forged vs signal bar"
    if abs(entry - close) > MAX_ENTRY_ATR * atr:
        return False, "signal entry far from signal bar"
    stamp = snap["timestamp"]
    # Unstamped stays readable (fvg_midline producer contract);
    # a present stamp must name a bar inside the frame.
    if stamp is not None and not stamp_in_frame(stamp, df):
        return False, "signal timestamp outside frame"
    return True, ""


def frame_spacing_ok(frame, minutes) -> bool:
    """The frame's own clock IS the labelled clock (round11):
    median bar spacing exactly ``minutes`` on a strictly
    increasing datetime index or ``time`` column.  A mislabelled
    frame (M15 bars threaded as H1 formation, an hourly frame
    as D1 pools) reads a different market than its label
    claims — lookahead or stale evidence wearing the clock.
    Weekend/holiday gaps do not move the median."""
    if type(frame) is not pd.DataFrame or len(frame) < 2 \
            or type(minutes) is not int or minutes <= 0:
        return False
    try:
        if isinstance(frame.index, pd.DatetimeIndex):
            stamps = frame.index
            if list(frame.columns).count("time") == 1:
                # Twin clocks must agree: a time column naming
                # different bars than the index is a second,
                # contradictory clock.
                col = pd.DatetimeIndex(pd.to_datetime(
                    frame["time"], utc=True, errors="raise"))
                idx = stamps.tz_convert("UTC") \
                    if stamps.tz is not None else stamps
                if len(col) != len(idx) or not bool(
                        (col.asi8 == idx.asi8).all()):
                    return False
        elif list(frame.columns).count("time") == 1:
            stamps = pd.DatetimeIndex(
                pd.to_datetime(frame["time"], utc=True,
                               errors="raise"))
        else:
            return False
        if stamps.hasnans or stamps.has_duplicates \
                or not stamps.is_monotonic_increasing:
            return False
        diffs = stamps[1:] - stamps[:-1]
        # Lower median of a gapped honest clock is the bar
        # spacing; a weekend gap in a short frame cannot move it.
        ordered = sorted(diffs)
        median = ordered[(len(ordered) - 1) // 2]
        if median != pd.Timedelta(minutes=minutes):
            return False
        # Clock phase (round13): spacing-correct M15 bars
        # at :07 / H1 at :30 are not the labelled clock —
        # session/day/formation reads assume grid opens.
        # Phase binds in the frame's own tz for sub-hourly/
        # hourly clocks (whole-hour and half-hour tz offsets
        # keep local grid opens on grid); H4/D1 phase is
        # server-tz dependent and stays spacing-only.
        if minutes <= 60:
            return bool(
                (stamps.minute % minutes == 0).all()
                and (stamps.second == 0).all()
                and (stamps.microsecond == 0).all())
        return True
    except Exception:  # noqa: BLE001 - unreadable clock absent
        return False
