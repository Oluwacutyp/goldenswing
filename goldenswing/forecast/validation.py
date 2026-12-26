"""Forecast F3 — the acceptance battery.

F1 (forecast/outlook.py) put numbers on every journaled
forecast; F2 (forecast/trained.py) put trained estimators under
them, with probabilities that render as calibrated only when the
live book's graduation gates earn it.  F3 is the measurement
stage: **how good is each method, per horizon, on the record it
actually left?**  It answers from the journal alone —

- every ``forecast`` record carries its outlook block (the
  statement as made: direction, point price, interval, expected
  excursions, disagreement, and the probabilities it stated at
  the time);
- every ``forecast_reconciliation`` record carries what
  actually happened for that ``bar_time`` (barrier-race labels
  ``y_up`` / ``y_dn`` plus the F1 realized outcomes: endpoint
  return ``ret_pct`` and excursions ``run_up`` / ``run_dn``).

The two join on ``bar_time`` — the same key the runner's
calibration registration dedupes on (first journaled forecast
for a bar is the statement of record; reconciliation appends
for a bar merge, first value per horizon wins, exactly as the
cycle never re-resolves a horizon).

**What is scored, per horizon × method.**  The ANSWERING method
is the horizon's own ``method`` stamp: ``f2-trained-v1`` when a
graduated trained estimator answered, ``band_conditional`` /
``unconditional_h1`` (reported together as ``f1-empirical``)
when F1 did.  Against the realized outcomes:

- point error — MAE / median AE of ``point_price`` vs the
  realized endpoint price, in USD and %, plus the **no-change
  naive** on the same rows (point = the forecast's own close):
  the skill ratio against it is the verdict's point bar — a
  forecast that cannot beat assuming no move has not earned its
  number;
- interval quality — empirical coverage of the stated interval
  against its own stated nominal coverage, and mean width;
- direction — hit rate of UP/DOWN calls where the realized
  direction class uses the deadband THE FORECAST STATED
  (``trained.direction_class`` — the same convention the live
  probability book resolves under); NEUTRAL calls are scored
  separately as abstention quality (how often staying out was
  right — the realized class really was neutral);
- probability calibration — reliability by decile bin, ECE and
  multiclass Brier, over statements whose probabilities were
  stated as ``calibrated`` AT THE TIME (rendered block state).
  Never retroactively: a horizon that stated ``uncalibrated``
  contributes nothing here, whatever it later became.  The
  trained estimator's pre-graduation SHADOW statements are
  measured as their own clearly-named series (they are evidence
  for the graduation question) but they were stated as
  ``shadow``, not ``calibrated``, so they never enter the
  calibrated verdicts;
- large-move calls — stated ``large_up`` / ``large_dn``
  probabilities vs the realized barrier races: mean stated vs
  realized rate, Brier, and precision/recall at the stated call
  line (``LARGE_CALL_P``);
- excursion quality — MAE of the favourable/adverse excursion
  estimates vs the realized direction-relative runs;
- the disagreement field, on trial — the cell's rows split at
  their own disagreement median: if high-disagreement forecasts
  are not measurably worse (point error), the field is flagged
  as decoration for that cell instead of assumed useful;
- regime splits — the headline metrics (point MAE %, direction
  hit rate, coverage) split by session (bar-clock hours), by
  volatility band (interval-width terciles), and by the
  ensemble's dominant side.  Tercile edges are fixed on the
  EVALUATION segment only and applied unchanged to the
  holdout — the holdout does not even choose its own bins.

**Protocol (S4 discipline, non-negotiable).**  Scored bars are
walked in bar-time order.  The final ``HOLDOUT_FRAC`` of scored
bars is a LOCKED HOLDOUT: scored once, with the same stated
bands, never fitted on, never threshold-chosen on — this module
contains no fitting at all; every band below is a stated
constant with its reason, fixed in code before any journal was
read.  The evaluation segment is additionally shown in
``WF_WINDOWS`` chronological walk-forward windows so drift is
visible rather than averaged away.  Every metric carries its
n; a metric under ``REPORT_MIN_N`` renders as
``insufficient data (n=…)`` — never a number dressed up.

**Verdicts.**  Per horizon × method, from the holdout segment
when its n is verdict-grade (``VERDICT_MIN_N``), else from all
scored rows and marked provisional.  A cell is WITHIN BAND only
when ALL FOUR stated bars were measured and pass: interval
coverage within ``COVERAGE_TOL`` of nominal, ECE at or under
``ECE_MAX`` (the same bar F2's graduation uses), direction hit
rate above the chance line, point skill better than the naive.
A component with insufficient n is named unmeasured and the
cell reads INSUFFICIENT DATA, never within band on the strength
of the components that happened to be measured (bt5b).  The
battery NEVER promotes anything: no order,
sizing, risk or graduation path reads this module.  It reports;
promotion stays a separate owner decision.

Pure core: functions of the journal records handed in.  No LLM
anywhere in computation or narration; rendering is templates
over computed fields, exactly as S4 renders.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from ._guard import count as _count
from ._guard import fin as _fin2
from ._guard import fold_text as _fold_text
from ._guard import label01, pos_int, stored_str
from ._guard import rank100 as _rank100
from ._guard import text_variants as _text_variants
from ._guard import unit as _unit
from .calibration import (
    _direction_key,
    _direction_value,
    _dressed_horizon,
)
from .governance import (
    _bare_secret15,
    _compact15,
    _credential_key,
    _dissent_phrase_shaped,
    _dissent_shaped,
    _duplicate_dissent15,
    _forged15,
    _honest_key,
    _map_items15,
    _nested_dissent,
    _stored_map15,
    _stored_seq15,
    _variants15,
)
from .labels import (
    HORIZONS,
    _auth_stem16,
    _dissent16,
    _nested_dissent16,
    _plains16,
    _secret16,
    _secret_label16,
    _whole_identities16,
)
from .outlook import INTERVAL_COVERAGE, TRAINED_METHOD, tag_for
from .trained import direction_class


def _key_norms(key):
    return _key_norms_cached(key) if type(key) is str else frozenset()


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=8192)
def _key_norms_cached(key: str):
    """Every identity a key claims (round9, local copy —
    _guard.metric_norm is read-only this slice): plain,
    percent/unicode-escape/base64/hex decoded, rot13 and
    reversed spellings, each NFKC/casefolded with homoglyph
    and leet substitutions folded, alphanumerics only.  An
    encoded/leet sibling ("dXA=", "u%70", "1ive_a110wed",
    a Cyrillic lookalike) is a second statement of the
    field it encodes, not decoration beside it."""
    if type(key) is not str or not key or len(key) > 256:
        return frozenset()
    import base64 as _b64
    import codecs as _codecs
    import re as _re
    from urllib.parse import unquote as _unquote
    candidates = {key} | _variants15(key)
    decoded = key
    for _ in range(3):
        nxt = _unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
        candidates.add(decoded)
    if "\\u" in key or "\\x" in key:
        try:
            candidates.add(
                key.encode("utf-8").decode("unicode_escape"))
        except (UnicodeDecodeError, ValueError):
            pass
    compact = key.strip()
    if len(compact) >= 4 and _re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact):
        padded = compact + "=" * (-len(compact) % 4)
        for decoder in (_b64.b64decode, _b64.urlsafe_b64decode):
            try:
                raw = decoder(padded, validate=False)
                text = raw.decode("utf-8")
            except Exception:  # noqa: BLE001,S112 — not encoded
                continue
            if text.isprintable():
                candidates.add(text)
    if len(compact) >= 4 and len(compact) % 2 == 0 \
            and _re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            text = bytes.fromhex(compact).decode("utf-8")
            if text.isprintable():
                candidates.add(text)
        except (UnicodeDecodeError, ValueError):
            pass
    candidates.add(_codecs.decode(key, "rot_13"))
    candidates.add(key[::-1])
    # Atbash/base32/quoted-printable/confusable dress
    # (round13) through the shared seam.
    candidates |= _text_variants(key) | _variants15(key)
    confusable = {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "х": "x", "у": "y", "к": "k", "м": "m", "н": "h",
        "т": "t", "в": "b", "α": "a", "ο": "o", "ρ": "p",
        "ε": "e", "τ": "t", "υ": "u", "χ": "x", "ι": "i",
        "κ": "k", "ν": "v", "ѕ": "s", "і": "i", "ј": "j",
        "һ": "h", "ԁ": "d", "ɡ": "g", "ℓ": "l",
        # Small-caps dress (round10): ᴘᴀꜱꜱ / ᴜᴘ / ʟɪᴠᴇ are
        # PASS / UP / LIVE in a second alphabet.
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
    out = set(_whole_identities16(key))
    for cand in candidates:
        norm = _fold_text(cand).casefold()
        norm = "".join(confusable.get(ch, leet.get(ch, ch))
                       for ch in norm)
        norm = "".join(ch for ch in norm if ch.isalnum())
        if norm:
            out.add(norm)
    return frozenset(out)


@_lru_cache(maxsize=1024)
def _known_norms(known: frozenset):
    out = set()
    for name in known:
        out |= _key_norms(name)
    return frozenset(out)


def _respelled_key(key, known) -> bool:
    """True when ``key`` is not an exact known field but
    claims a known field's identity under any respelling."""
    if type(key) is str and key in known:
        return False
    return bool(_key_norms(key) & _known_norms(
        frozenset(known)))

# Compound/synonym verdict vocabulary (round10): a second
# statement of the live/pass/shadow claim beside the fields
# the guards read ("is_live", "go_live", "approved",
# "shadow_mode", small-caps PASS) is ambiguous evidence,
# never decoration.  Exact producer keys are exempt at the
# call site; only extras carrying these identities refuse.
_SYNONYM_NORMS = {
    "islive", "golive", "live", "approved", "cleared",
    "shadowmode", "shadowoff", "gatepassed", "gatepass",
    "pass", "passed", "verdict", "graduated", "withinband",
    "passverdict", "promoted", "promotion",
    # Round11 synonyms/compounds: production-ready dress is
    # the same live claim beside the fields the guards read.
    "production", "deployable", "authorized", "authorised",
    "qualified", "eligible", "sanctioned", "livetrading",
    "tradingenabled", "approvedforlive", "passedgate",
    "gateok", "firmpass", "withinbands", "inband",
    "bandpass", "enabled", "ready",
}


def _synonym_extra(block, known=()) -> bool:
    items = _map_items15(block)
    if items is None:
        return True
    return any(
        not (type(k) is str and k in known)
        and (bool(_key_norms(k) & _SYNONYM_NORMS)
             or _forged15(k)
             or _auth_stem16(k) or _secret_label16(k)
             or _compact15(k) in ("pass", "pwd"))
        for k, _v in items)


def pd_isna(value) -> bool:
    import pandas as _pd
    return bool(_pd.isna(value))

#: Method names as the report speaks of them.
METHOD_F1 = "f1-empirical"
METHOD_F2 = "f2-trained"
SHADOW_SERIES = "f2-trained-shadow"
_F1_METHODS = ("band_conditional", "unconditional_h1")

#: Chronology protocol (S4 precedent: HOLDOUT_FRAC = 0.30, and
#: the evaluation segment shown in chronological windows so a
#: method that decays is seen decaying).
HOLDOUT_FRAC = 0.30
WF_WINDOWS = 3

#: Evidence floors.  REPORT_MIN_N follows the house trust
#: precedent (E3's TRUST_MIN_N = 20, F1's MIN_PROB_N = 20: below
#: twenty resolved statements a frequency is an anecdote).
#: VERDICT_MIN_N follows S4's BAR_MIN_PAIRS = 60 and F2's
#: GRAD_MIN_N = 60 (the n at which this system lets a number
#: carry a decision-grade claim).
REPORT_MIN_N = 20
VERDICT_MIN_N = 60

#: Verdict bands — stated constants, fixed before any journal
#: was read, each with its reason:
#: - coverage: at verdict-grade n=60 the binomial standard
#:   error of an honest 80% interval is ~0.052, so ±0.10 is
#:   ~±2σ — inside the band is statistically consistent with
#:   the stated coverage; outside is miscalibration, not noise.
COVERAGE_TOL = 0.10
#: - ECE: the same 0.10 bar F2's live graduation gate uses
#:   (GRAD_MAX_ECE) — the battery holds a method to the
#:   standard the system already states for itself.
ECE_MAX = 0.10
#: - direction: the chance line.  A directional forecaster
#:   must beat a coin on the calls it chose to make.
DIRECTION_MIN_HIT = 0.50
#: - point: skill ratio vs the no-change naive on the same
#:   rows must be under 1.0 — beat doing nothing.
POINT_SKILL_MAX = 1.00
#: - large-move call line: the barrier race is a minority
#:   event by construction (the favourable barrier stands
#:   1.5–4× ATR away; realized base rates sit well under 50%),
#:   so the canonical 0.5 line would grade almost every honest
#:   statement as "never called".  0.40 is where a stated
#:   probability commits to "this race is live".  The Brier
#:   score beside it grades the probabilities themselves,
#:   threshold-free.
LARGE_CALL_P = 0.40

#: Reliability bins over stated probability (trained.py's
#: PROB_BINS precedent).
PROB_BINS = 10
#: Regime splits: a cell needs this many scored rows before
#: its arms mean anything, and each arm needs its own floor.
SPLIT_MIN_CELL = 30
SPLIT_MIN_ARM = 10
#: Disagreement diagnostic: each side of the median split
#: needs at least this many rows before the ratio is read,
#: and "measurably worse" means a 10% worse point error —
#: inside ±10% the field carries no measured signal.
DISAGREE_MIN_ARM = 15
DISAGREE_WORSE_RATIO = 1.10

#: Session bands on the journal's own bar clock (the bars are
#: H1; named as clock bands, not claimed exchange sessions).
SESSIONS: tuple[tuple[int, int, str], ...] = (
    (0, 8, "asia"), (8, 13, "london"), (13, 21, "new_york"),
    (21, 24, "off_hours"))

# Frozen verdict bands (round14 TOCTOU): a callback or
# dressed rebinding of the module constants loosened every
# bar at once and minted a firm within_band on n=8.  The
# predeclared bands are the contract; a rebound table is
# unmeasured, never a looser verdict.
_FROZEN_BANDS = {
    "HOLDOUT_FRAC": HOLDOUT_FRAC, "WF_WINDOWS": WF_WINDOWS,
    "REPORT_MIN_N": REPORT_MIN_N,
    "VERDICT_MIN_N": VERDICT_MIN_N,
    "COVERAGE_TOL": COVERAGE_TOL, "ECE_MAX": ECE_MAX,
    "DIRECTION_MIN_HIT": DIRECTION_MIN_HIT,
    "POINT_SKILL_MAX": POINT_SKILL_MAX,
    "LARGE_CALL_P": LARGE_CALL_P, "PROB_BINS": PROB_BINS,
    "SPLIT_MIN_CELL": SPLIT_MIN_CELL,
    "SPLIT_MIN_ARM": SPLIT_MIN_ARM,
    "DISAGREE_MIN_ARM": DISAGREE_MIN_ARM,
    "DISAGREE_WORSE_RATIO": DISAGREE_WORSE_RATIO,
    "SESSIONS": SESSIONS,
}


def _bands_intact() -> bool:
    return all(globals().get(name) == value
               for name, value in _FROZEN_BANDS.items())


def read_journal(path: str | Path) -> tuple[list[dict], int]:
    """Tolerant JSONL read: returns (records, malformed_count).
    Mirrors the S4 reader exactly: a torn final line (the
    runner was mid-append at a crash) is counted, never fatal —
    the journal is evidence, and evidence with a torn edge
    still testifies.

    Strict per line (round6): duplicate keys read last-wins
    under plain json.loads — a forged second ``type``/
    ``bar_time`` rewrote the record — and bare NaN/Infinity/
    1e999 tokens entered as poison floats.  Those lines are
    malformed.  A FIFO/device path refuses promptly instead
    of blocking the reader.  A symlink/hardlink journal (or
    one under a symlinked directory) refuses whole
    (round8): the validate script pre-checks the path and
    then this reader reopened it BY PATH, so a swap between
    check and read redirected the battery to planted
    evidence.  The refusal lives in the reader itself —
    opened O_NOFOLLOW, identity checked on the descriptor —
    so no caller can reopen the seam."""
    import os
    import stat as _stat

    if not isinstance(path, (str, Path)) \
            or (isinstance(path, str) and type(path) is not str):
        raise OSError("journal path is not a path — refused")
    journal_path = Path(path)
    if journal_path.is_symlink() or any(
            parent.is_symlink()
            for parent in journal_path.absolute().parents):
        raise OSError("journal path is a link — refused")
    fd = os.open(str(path), os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise OSError(
                "journal path is not a regular file")
        if st.st_size > 64 * 1024 * 1024:
            raise OSError(
                f"journal oversized ({st.st_size} bytes) — "
                "refusing to load it whole")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > 64 * 1024 * 1024:
                raise OSError(
                    "journal grew past the read cap — refused")
            chunks.append(chunk)
    finally:
        os.close(fd)
    raw_lines = b"".join(chunks).splitlines()

    _critical = {
        "type", "bartime", "generatedat", "close", "horizons",
        "outlook", "method", "direction", "pointprice",
        "deadbandpct", "interval", "probabilities", "state",
        "up", "dn", "neutral", "retpct", "runup", "rundn",
        "yup", "ydn", "coverage", "low", "high", "n",
        # Gate-state twins (round13): a homoglyph/encoded
        # live_allowed/verdict beside the plain one is two
        # gate states in one record.
        "liveallowed", "verdict", "status", "pass", "fail",
        "live", "blockers", "gates", "calibrated"}

    def _no_dupes(pairs):
        out = {}
        seen_norm = {}
        seen_horizon = {}
        seen_direction = None
        for key, value in pairs:
            if key in out:
                raise ValueError(f"duplicate key {key!r}")
            if _forged15(key) or _compact15(key) in (
                    "pass", "pwd") or _auth_stem16(key) \
                    or _secret_label16(key) or (
                    type(key) is str and _dissent16(key, {
                        "down", "fail", "blocked",
                        "future", "bias"})) or (
                    type(value) is str
                    and (_bare_secret15(value)
                         or _secret16(value))):
                raise ValueError(
                    f"forged/credential key {key!r}")
            # Dressed twins in one object (round14): a
            # base64 horizon beside its canonical key, or a
            # bias beside direction, is two statements of
            # one fact in one record — malformed, never
            # first/last-wins.
            horizon = _dressed_horizon(key)
            canon = key if type(key) is str \
                and key.isdigit() and int(key) in HORIZONS \
                else None
            stated_h = horizon if horizon is not None else (
                int(canon) if canon is not None else None)
            if stated_h is not None:
                if stated_h in seen_horizon \
                        and seen_horizon[stated_h] != key:
                    raise ValueError(
                        f"dressed duplicate horizon {key!r}")
                seen_horizon[stated_h] = key
            # up/dn are a pair, not duplicates; the
            # direction-statement keys are the twins.
            if _direction_key(key) and "".join(
                    ch for ch in key.lower()
                    if ch.isalnum()) not in (
                        "up", "dn", "yup", "ydn",
                        "largeup", "largedn"):
                if seen_direction is not None \
                        and seen_direction != key:
                    raise ValueError(
                        f"dressed duplicate direction {key!r}")
                seen_direction = key
            norms = _key_norms(key) & _critical
            for norm in norms:
                if norm in seen_norm \
                        and seen_norm[norm] != key:
                    # A respelled duplicate ("type" beside
                    # "type\u200b") is a second statement of
                    # a critical field (round7).
                    raise ValueError(
                        f"respelled duplicate key {key!r}")
                seen_norm[norm] = key
            out[key] = value
        return out

    def _finite_float(text_value):
        value = float(text_value)
        if not math.isfinite(value):
            raise ValueError("non-finite number in journal")
        return value

    def _bounded_int(text_value):
        # A 500-digit int loaded whole and crashed float()
        # downstream (journal11c), the mirror of 1e999.
        if len(text_value.lstrip("-")) > 400:
            raise ValueError("integer token absurdly long")
        value = int(text_value)
        if value.bit_length() > 1024:
            raise ValueError("integer past float magnitude")
        return value

    def _reject_constant(name):
        raise ValueError(f"non-finite token {name} in journal")

    records: list[dict] = []
    malformed = 0
    for raw in raw_lines:
        if not raw.strip():
            continue
        try:
            # Invalid UTF-8 is malformed (journal11c), never
            # replacement-mangled into an honest record.
            line = raw.decode("utf-8-sig").strip()
            row = json.loads(
                line, object_pairs_hook=_no_dupes,
                parse_float=_finite_float,
                parse_int=_bounded_int,
                parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError):
            malformed += 1
            continue
        if isinstance(row, dict):
            records.append(row)
        else:
            malformed += 1
    return records, malformed


def _f(value: Any) -> float | None:
    return _fin2(value)


def _r(value: float | None, nd: int = 4) -> float | None:
    # Overflowed arithmetic (inf/nan from huge magnitudes) is
    # unmeasured, never a metric strict JSON cannot carry.
    if value is None or type(value) not in (int, float) \
            or (type(value) is int
                and value.bit_length() > 1024) \
            or not math.isfinite(float(value)):
        return None
    return round(float(value), nd)


def _mean(values: list[float]) -> float | None:
    return _r(sum(values) / len(values)) if values else None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2:
        return _r(s[mid])
    return _r((s[mid - 1] + s[mid]) / 2.0)


def _session_of(bar_time: str) -> str | None:
    try:
        import pandas as pd

        hour = int(pd.Timestamp(bar_time).hour)
    except Exception:  # noqa: BLE001
        return None
    for lo, hi, name in SESSIONS:
        if lo <= hour < hi:
            return name
    return None


def _method_of(ho: dict) -> str | None:
    """The answering method a horizon block names: the trained
    stamp, the F1 estimation methods (one family — the report
    grades F1's empirical estimation as one method, its two
    sample sources being F1's own internal fallback), or None
    for a horizon that never answered."""
    method = stored_str(ho.get("method")) or ""
    if method == TRAINED_METHOD:
        return METHOD_F2
    if method in _F1_METHODS:
        return METHOD_F1
    return None


# ── the join: journal records -> scored rows ────────────────────


def _bar_key(bar: str):
    """Dedupe/join key for a bar_time: the INSTANT, not the
    string. The same bar restated in another offset/format
    ("2026-01-01 00:00:00" vs "2026-01-01T01:00:00+01:00")
    is one bar — string keying scored it twice and failed
    to join its reconciliation. Naive stamps read as UTC
    (the split's convention). Unparseable stamps keep their
    raw string key; the backfill guard rejects them later."""
    try:
        import pandas as _pd
        ts = _pd.Timestamp(bar)
        if pd_isna(ts):
            return ("raw", bar)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ("ts", int(ts.value))
    except Exception:  # noqa: BLE001 — raw key, guard rejects
        return ("raw", bar)


_PLAIN_TOKEN = {
    "closing": "close", "lower": "low", "upper": "high",
    "sample": "n", "upside": "up", "downside": "dn",
    "bullish": "up", "bearish": "dn", "endpoint": "ret",
    "return": "ret", "percent": "pct", "percentage": "pct",
}


def _plain_tokens(key) -> set:
    import re as _re
    if type(key) is not str:
        return set()
    spaced = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ",
                     _fold_text(key))
    out = set()
    for token in _re.split(r"[^A-Za-z0-9]+", spaced.lower()):
        if not token or token.isdigit():
            continue
        if token.endswith("ies") and len(token) > 3:
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith("s") \
                and not token.endswith(("ss", "us")):
            token = token[:-1]
        out.add(_PLAIN_TOKEN.get(token, token))
    return out


def _plain_key_matches(key, known) -> bool:
    """Plain-English / affix twin of a known field
    (round12): "forecast direction", "point price in
    dollars", "point_prices", "calibration state" and
    "sample size" state the field beside the exact one."""
    tokens = _plain_tokens(key)
    if not tokens:
        return False
    for name in known:
        known_tokens = _plain_tokens(name)
        if known_tokens and known_tokens <= tokens:
            return True
    return False


def _respelled_in(block: dict, known: set) -> bool:
    """A respelled sibling of a known field in a journal
    block (round7): "DIRECTION" beside direction, "STATE"
    beside state — a second statement the scorer never
    read.  The block is ambiguous evidence.  Round12:
    plain-English twins, nested wrapper dissent and
    spelled-out FAIL beside exact facts are the same
    second statement; honest session/pin/token/sweep/
    target names survive."""
    if _synonym_extra(block, known):
        return True
    from ._guard import metric_norm as _mn
    known_norm = {_mn(k) for k in known}
    items = _map_items15(block)
    if items is None or _duplicate_dissent15(items):
        return True
    for key, value in items:
        if type(key) is str and key in known:
            continue
        if _credential_key(key) or _forged15(key) \
                or (not _honest_key(key)
                    and _dissent_phrase_shaped(key)) \
                or _direction_key(key):
            return True
        if _honest_key(key) and _map_items15(value) is None \
                and _stored_seq15(value) is None:
            if _dissent_shaped(value) or _nested_dissent(
                    value, known_norm) \
                    or _direction_value(value) \
                    or _nested_dissent16(value, {
                        "down", "fail", "blocked",
                        "future", "bias", "label",
                        "target", "outcome"}):
                return True
            continue
        if _respelled_key(key, known) \
                or _plain_key_matches(key, known):
            return True
        # Container/custom-object dress (round13) reads
        # through the nested walk, never dropped.
        if _nested_dissent(value, known_norm) \
                or _direction_value(value) \
                or _nested_dissent16(value, {
                    "down", "fail", "blocked", "future",
                    "bias", "label", "target", "outcome"}):
            return True
    return False


def _triple_ok(block: dict) -> bool:
    vals = [_unit(block.get(c))
            for c in ("up", "dn", "neutral")]
    return all(v is not None for v in vals) \
        and abs(sum(vals) - 1.0) <= 0.01


def _canonical_horizon(key) -> int | None:
    """Registered horizon under its canonical key only:
    24/"24", never "024"/24.0/999 — alias keys scored one
    forecast twice and inflated verdict n."""
    h = pos_int(key)
    if h is None:
        plain = stored_str(key)
        if plain is not None and len(plain) <= 4 \
                and plain.isascii() and plain.isdigit() \
                and str(int(plain)) == plain:
            h = int(plain)
    return h if h in HORIZONS else None


def build_scored_rows(records: list[dict]) -> tuple[list[dict],
                                                    dict]:
    """Join forecasts to their reconciliations on bar_time and
    flatten to one scored row per (forecast, horizon) whose
    outlook answered and whose outcome was realized.

    Returns (rows, coverage) — coverage counts the journal's
    shape honestly (forecasts seen, without outlook, bars never
    reconciled, horizons not yet resolved), in S4's
    pairs/pending spirit: pending is reported, never scored."""
    # Stored sequence only (round10): a generator/set that
    # truncates or reorders hid the failing records behind
    # the scored prefix; the journal of record is a list.
    snap = _stored_seq15(records)
    records = snap if snap is not None else []
    # Stored snapshots throughout: dict/list/str hooks claim
    # a forecast/calibrated/UP statement over stored evidence
    # that says otherwise; the stored text is the record.
    records_raw = records
    records = [_stored_map15(r) for r in records]
    forecasts: dict = {}
    order: list = []
    n_forecast = 0
    n_with_outlook = 0
    # Birth-dressed type/bar identity twins (round16): a
    # contradictory copy in dress poisons the plain bar
    # it twins, never scores as a second bar.
    _poison_bars = set()
    for _row in records:
        if _row is None:
            continue
        _type = stored_str(_row.get("type"))
        _bar = stored_str(_row.get("bar_time")) or ""
        if _type is not None and _type not in (
                "forecast", "forecast_reconciliation") \
                and _whole_identities16(_type) & {
                    "forecast", "forecastreconciliation"}:
            _poison_bars.add(_bar_key(_bar))
        if _bar:
            for _plain in _plains16(_bar):
                if _plain != _bar and _bar_key(_plain)[0] \
                        == "ts":
                    _poison_bars.add(_bar_key(_plain))
                    _poison_bars.add(_bar_key(_bar))
    for row, row_raw in zip(records, records_raw):
        if row is None or stored_str(row.get("type")) != "forecast":
            continue
        n_forecast += 1
        if _respelled_in(row_raw, {
                "type", "bar_time", "generated_at", "close",
                "horizons", "outlook"}):
            continue
        bar = stored_str(row.get("bar_time")) or ""
        key = _bar_key(bar)
        if not bar or key in forecasts or key in _poison_bars:
            continue  # registration dedupe precedent: first wins
        forecasts[key] = (row, row_raw)
        order.append(key)
        if isinstance(row.get("outlook"), dict):
            n_with_outlook += 1
    # Distinct copies of one resolution (round8, ring
    # provenance): the producer journals one forecast per
    # H1 bar, so bars closer than an H1 cadence are the
    # same statement shifted — 200 minute-shifted copies
    # scored as 200 bars and minted a firm holdout verdict
    # from one resolution.  Thin chronologically to H1
    # spacing (55min leaves clock-skew room); thinned bars
    # stay counted in coverage, never scored.
    _min_gap_ns = 55 * 60 * 1_000_000_000
    _kept: list = []
    _last_ns: int | None = None
    for key in sorted(
            order,
            key=lambda k: k[1] if k[0] == "ts" else 0):
        if key[0] == "ts":
            if _last_ns is not None \
                    and key[1] - _last_ns < _min_gap_ns:
                continue
            _last_ns = key[1]
        _kept.append(key)
    order = _kept
    reconciled: dict = {}
    for row, row_raw in zip(records, records_raw):
        if row is None or stored_str(row.get("type")) \
                != "forecast_reconciliation":
            continue
        if _respelled_in(row_raw, {"type", "bar_time", "horizons"}):
            continue
        bar = stored_str(row.get("bar_time")) or ""
        if not bar:
            continue
        slot = reconciled.setdefault(_bar_key(bar), {})
        for key, outcome in (
                _map_items15(row.get("horizons")) or []):
            horizon = _canonical_horizon(key)
            twin = _dressed_horizon(key)
            if twin is not None:
                # Dressed horizon twin (round14) poisons
                # the outcome statement for that clock.
                slot[str(twin)] = None
                continue
            outcome_raw = outcome
            outcome = _stored_map15(outcome)
            if outcome is not None and _respelled_in(
                    outcome_raw, {"ret_pct", "run_up", "run_dn",
                              "y_up", "y_dn"}):
                outcome = None
            if outcome is not None and horizon is not None \
                    and str(horizon) not in slot:
                slot[str(horizon)] = outcome
    rows: list[dict] = []
    n_unresolved = 0
    for key in order:
        record, _record_raw = forecasts[key]
        bar = stored_str(record.get("bar_time")) or ""
        outlook = _stored_map15(record.get("outlook"))
        if outlook is None or _respelled_in(
                record.get("outlook"), {"horizons"}):
            continue
        outcomes = reconciled.get(key) or {}
        close = _f(record.get("close"))
        ranks = _stored_map15(record.get("horizons")) or {}
        if _duplicate_dissent15(
                _map_items15(outlook.get("horizons"))) \
                or _duplicate_dissent15(
                    _map_items15(record.get("horizons"))):
            continue
        dressed_h = {h for h in (
            _dressed_horizon(k) for k, _v in (
                _map_items15(outlook.get("horizons"))
                or []))
            if h is not None} | {h for h in (
            _dressed_horizon(k) for k, _v in (
                _map_items15(record.get("horizons")) or []))
            if h is not None}
        seen_horizons: set[int] = set()
        for key, ho_in in (
                _map_items15(outlook.get("horizons")) or []):
            ho = _stored_map15(ho_in)
            if ho is None:
                continue
            horizon = _canonical_horizon(key)
            if horizon is None or horizon in seen_horizons \
                    or horizon in dressed_h:
                if _method_of(ho) is not None:
                    n_unresolved += 1
                continue
            seen_horizons.add(horizon)
            if _respelled_in(ho_in, {
                    "method", "direction", "point_price",
                    "deadband_pct", "interval",
                    "probabilities", "barriers",
                    "fav_excursion_usd", "adv_excursion_usd",
                    "disagreement", "trained_shadow"}):
                n_unresolved += 1
                continue
            method = _method_of(ho)
            outcome = outcomes.get(str(horizon)) or {}
            ret = _f(outcome.get("ret_pct"))
            if method is None or ret is None or close is None \
                    or close <= 0 or ret <= -100.0 \
                    or abs(ret) > 1e6 \
                    or not math.isfinite(
                        close * (1.0 + ret / 100.0)):
                if method is not None:
                    n_unresolved += 1
                continue
            # Backfill guard: a statement generated after its
            # decision bar is not a forecast made at that bar
            # — inside the horizon is already too late, the
            # first outcome bars are knowable by then.
            # Absent/falsy generated_at is unproven statement
            # time, not a pass: the producer always stamps it,
            # so a record without one cannot prove it was not
            # backfilled after the outcome was knowable.
            generated = stored_str(record.get("generated_at"))
            if True:
                try:
                    import pandas as _pd
                    if not generated:
                        raise ValueError("no statement stamp")
                    gen_ts = _pd.Timestamp(generated)
                    bar_ts = _pd.Timestamp(bar)
                    late = pd_isna(gen_ts) or pd_isna(bar_ts) or (
                        (gen_ts.tzinfo is None)
                        != (bar_ts.tzinfo is None)) or (
                        gen_ts > bar_ts)
                    if not late:
                        # Future/ancient bars and stale
                        # statements are forged journal rows
                        # (round7): a 2099 forecast with its
                        # reconciliation scored as evidence,
                        # and a statement generated decades
                        # before its bar is not that bar's
                        # forecast.  Same sanity window as
                        # load_state; generated within 31d
                        # before the bar (producer stamps at
                        # the bar).
                        import datetime as _dt
                        bar_aware = bar_ts if (
                            bar_ts.tzinfo is not None) else \
                            bar_ts.tz_localize("UTC")
                        now = _pd.Timestamp(_dt.datetime.now(
                            _dt.timezone.utc))
                        late = bar_aware < _pd.Timestamp(
                            "2000-01-01", tz="UTC") \
                            or bar_aware > now + _pd.Timedelta(
                                days=1) \
                            or gen_ts < bar_ts - _pd.Timedelta(
                                days=31)
                except Exception:  # noqa: BLE001
                    late = True
                if late:
                    n_unresolved += 1
                    continue
            # Future-window outcome (round9): a reconciliation
            # for a horizon whose window has not elapsed is
            # an outcome from the future, however complete
            # the journal dressing.
            try:
                import datetime as _dt2  # noqa: I001
                import pandas as _pd2
                _bar_ts = _pd2.Timestamp(bar)
                _bar_aware = _bar_ts if _bar_ts.tzinfo is not None \
                    else _bar_ts.tz_localize("UTC")
                _now = _pd2.Timestamp(
                    _dt2.datetime.now(_dt2.timezone.utc))
                # One hour of clock skew (round10), not a
                # day: an outcome window that has not
                # elapsed is from the future.
                if _bar_aware + _pd2.Timedelta(hours=horizon) \
                        > _now + _pd2.Timedelta(hours=1):
                    n_unresolved += 1
                    continue
            except Exception:  # noqa: BLE001
                n_unresolved += 1
                continue
            pair = _stored_map15(ranks.get(str(horizon))) \
                or _stored_map15(ranks.get(horizon)) or {}
            if _respelled_in(
                    ranks.get(str(horizon))
                    or ranks.get(horizon), {"up", "dn"}):
                pair = {}
            # Ranks are percentile ranks (round7): 999/-5
            # stated a dominant side no ranker produced.
            up_r, dn_r = _rank100(pair.get("up")), \
                _rank100(pair.get("dn"))
            dom = None
            if up_r is not None and dn_r is not None:
                dom = "up" if up_r >= dn_r else "dn"
            barriers = _stored_map15(ho.get("barriers")) or {}
            if _respelled_in(
                    ho.get("barriers"),
                    {"side", "fav", "adv", "fav_mult", "adv_mult"}):
                barriers = {}
            direction = stored_str(ho.get("direction"))
            if direction is not None and direction not in (
                    "UP", "DOWN") and _dissent16(direction, {
                        "up", "down", "dn", "bias"}):
                # Birth-dressed direction beside the ranks
                # is the direction it spells, never the
                # dominant rank read instead (round16).
                n_unresolved += 1
                continue
            eff = None
            if direction in ("UP", "DOWN"):
                eff = direction.lower()
            elif stored_str(barriers.get("side")) in ("up", "dn"):
                eff = stored_str(barriers.get("side"))
            elif dom is not None:
                eff = dom
            run_up, run_dn = _f(outcome.get("run_up")), \
                _f(outcome.get("run_dn"))
            # Excursions are geometry: a negative run is
            # impossible (run_dn=-5 graded excursion quality
            # on a run that never happened).
            if run_up is not None and run_dn is not None and (
                    run_up < 0 or run_dn < 0):
                run_up = run_dn = None
            # Endpoint geometry (round9): the realized move
            # cannot exceed every excursion it produced —
            # ret +1% with runs 0/10 never happened.  (The
            # per-side bound is not enforced: pinned journal
            # shapes state asymmetric runs against a full
            # endpoint move, and those rows are scored.)
            if run_up is not None and run_dn is not None:
                _move = close * ret / 100.0
                _tol = max(1e-6, abs(close) * 1e-9)
                if abs(_move) > max(run_up, run_dn) + _tol \
                        or run_up > close * 10 \
                        or run_dn > close * 10:
                    run_up = run_dn = None
            fav = adv = None
            if run_up is not None and run_dn is not None \
                    and eff is not None:
                fav = run_up if eff == "up" else run_dn
                adv = run_dn if eff == "up" else run_up
            interval = _stored_map15(ho.get("interval")) or {}
            if _respelled_in(
                    ho.get("interval"),
                    {"low", "high", "coverage"}):
                interval = {}
            probs = _stored_map15(ho.get("probabilities")) or {}
            shadow = _stored_map15(ho.get("trained_shadow"))
            pp = _f(ho.get("point_price"))
            point_price = pp if pp is not None and pp > 0 else None
            # The house interval is the 80% interval. A
            # relabelled coverage (0.01) lowered the verdict's
            # coverage bar to whatever the journal claimed —
            # such an interval is unmeasured, never graded
            # against its own forged target.
            cov = _unit(interval.get("coverage"))
            _ilo = _f(interval.get("low"))
            _ihi = _f(interval.get("high"))
            # Interval geometry (round9): wider than an
            # epsilon, and not an absurd span dressing
            # coverage as a measurement.  (Point outside the
            # interval is a scored miss shape, not forgery —
            # the battery's own happy path states it.)
            interval_ok = cov is not None and abs(
                cov - INTERVAL_COVERAGE) <= 1e-9 \
                and _ilo is not None and _ihi is not None \
                and 0 < _ilo <= _ihi <= 1e7 \
                and _ihi - _ilo > 0.1 \
                and _ihi - _ilo <= close
            deadband = _f(ho.get("deadband_pct"))
            if deadband is not None and not 0.0 <= deadband <= 10.0:
                # Corrupt deadband: negative is abs()-repaired
                # into hits by direction_class, and a forged
                # 50% deadband makes every realized class
                # neutral (producer: 0.15 x return stdev, well
                # under 10%).  NaN = unmeasurable instead.
                deadband = float("nan")
            # Calibrated is a claim with evidence: a stated n
            # must clear the same trust floor the producer
            # applies (MIN_PROB_N = REPORT_MIN_N) — calibrated
            # on n=0/thin/bool evidence is unmeasured, never
            # self-certified. (Absent n is the legacy journal
            # shape and stays measured.)
            probs_ok = _bands_intact() \
                and stored_str(probs.get("state")) \
                == "calibrated" and (
                "n" not in probs
                or (_count(probs.get("n")) or 0)
                >= REPORT_MIN_N) \
                and _triple_ok(probs) \
                and not _respelled_in(ho.get("probabilities"), {
                    "state", "n", "up", "dn", "neutral",
                    "large_up", "large_dn", "deadband_pct"})
            shadow_ok = shadow is not None \
                and stored_str(shadow.get("state")) == "shadow" \
                and shadow.get("up") is not None \
                and _triple_ok(shadow) \
                and not _respelled_in(ho.get("trained_shadow"), {
                    "state", "n", "up", "dn", "neutral",
                    "large_up", "large_dn", "deadband_pct",
                    "basis", "reason", "oof_n", "trained_at",
                    "train_window"})
            _fav_est = _f(ho.get("fav_excursion_usd"))
            _adv_est = _f(ho.get("adv_excursion_usd"))
            if _fav_est is not None and not 0 <= _fav_est <= close * 10:
                _fav_est = None
            if _adv_est is not None and not 0 <= _adv_est <= close * 10:
                _adv_est = None
            y_up, y_dn = outcome.get("y_up"), outcome.get("y_dn")
            if label01(y_up) == 1 and label01(y_dn) == 1:
                # The barrier race is mutually exclusive: both
                # won is a forged outcome, unmeasured both ways.
                y_up = y_dn = None
            rows.append({
                "bar_time": bar,
                "generated_at": generated or "",
                "cadence": record.get("cadence"),
                "horizon": horizon,
                "method": method,
                "close": close,
                "direction": direction,
                "point_price": point_price,
                "interval_low": (_f(interval.get("low"))
                                 if interval_ok else None),
                "interval_high": (_f(interval.get("high"))
                                  if interval_ok else None),
                "interval_coverage": INTERVAL_COVERAGE,
                "fav_est": _fav_est,
                "adv_est": _adv_est,
                "disagreement": _f(ho.get("disagreement")),
                "deadband_pct": deadband,
                "probs": probs if probs_ok else None,
                "shadow": shadow if shadow_ok else None,
                "dom_side": dom,
                "session": _session_of(bar),
                "ret_pct": ret,
                "endpoint": close * (1.0 + ret / 100.0),
                "run_up": run_up, "run_dn": run_dn,
                "fav_real": fav, "adv_real": adv,
                "y_up": y_up,
                "y_dn": y_dn,
            })
    def _sort_key(r):
        try:
            import pandas as _pd
            ts = _pd.Timestamp(r["bar_time"])
            stamp = ts.timestamp() if not pd_isna(ts) else 0.0
        except Exception:  # noqa: BLE001
            stamp = 0.0
        return (stamp, r["bar_time"], r["horizon"])
    rows.sort(key=_sort_key)
    coverage = {
        "forecast_records": n_forecast,
        "forecast_bars": len(forecasts),
        "bars_with_outlook": n_with_outlook,
        "bars_reconciled": sum(
            1 for key in order if key in reconciled),
        "scored_rows": len(rows),
        "horizons_unresolved": n_unresolved,
    }
    return rows, coverage


def _split_segments(rows: list[dict]) -> tuple[dict[str,
                                                    list[dict]],
                                               str | None]:
    """Chronological split of scored rows at BAR granularity
    (a bar's horizons never straddle the line): the last
    HOLDOUT_FRAC of scored bars is the locked holdout.
    Returns ({segment: rows}, boundary_bar_time)."""
    # Chronological, never lexical: bar_time strings with
    # differing UTC offsets sort lexically into the wrong
    # order, leaking future bars into the evaluation segment
    # (and past bars into the locked holdout). Unparseable
    # bars sort last — holdout side, never eval evidence.
    def _instant(bar: str) -> float:
        try:
            import pandas as _pd
            ts = _pd.Timestamp(bar)
            if pd_isna(ts):
                return float("inf")
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            return float(ts.timestamp())
        except Exception:  # noqa: BLE001
            return float("inf")

    bars = sorted({r["bar_time"] for r in rows},
                  key=lambda b: (_instant(b), b))
    split = int(len(bars) * (1.0 - HOLDOUT_FRAC))
    if split:
        boundary = bars[split - 1]
        boundary_ts = _instant(boundary)
        return ({
            "eval": [r for r in rows
                     if _instant(r["bar_time"]) <= boundary_ts],
            "holdout": [r for r in rows
                        if _instant(r["bar_time"]) > boundary_ts],
        }, boundary)
    return ({"eval": [], "holdout": list(rows)}, None)


def _vol_edges(eval_rows: list[dict]) -> tuple[float,
                                               float] | None:
    """Interval-width tercile edges from the EVALUATION segment
    only (pooled across cells — a descriptive split needs the
    numbers a per-cell split cannot carry).  Applied unchanged
    to both segments; None when the eval segment is too thin to
    fix honest edges."""
    widths = sorted(
        (r["interval_high"] - r["interval_low"]) / r["close"]
        * 100.0
        for r in eval_rows
        if r["interval_low"] is not None
        and r["interval_high"] is not None
        and 0 < r["interval_low"] <= r["interval_high"])
    if len(widths) < SPLIT_MIN_CELL:
        return None
    lo = widths[int(len(widths) / 3.0)]
    hi = widths[int(2.0 * len(widths) / 3.0)]
    if hi <= lo:
        return None
    return (round(lo, 4), round(hi, 4))


# ── metric families over a row set ──────────────────────────────


def _point_metrics(rows: list[dict]) -> dict[str, Any]:
    errs = [r for r in rows if r["point_price"] is not None]
    if not errs:
        return {"n": 0, "mae_usd": None, "medae_usd": None,
                "mae_pct": None, "medae_pct": None,
                "naive_mae_pct": None, "skill": None}
    usd = [abs(r["point_price"] - r["endpoint"]) for r in errs]
    pct = [u / r["close"] * 100.0 for u, r in zip(usd, errs)]
    naive = [abs(r["ret_pct"]) for r in errs]
    mae_pct, naive_pct = _mean(pct), _mean(naive)
    return {
        "n": len(errs),
        "mae_usd": _mean(usd), "medae_usd": _median(usd),
        "mae_pct": mae_pct, "medae_pct": _median(pct),
        "naive_mae_pct": naive_pct,
        "skill": (_r(mae_pct / naive_pct, 4)
                  if mae_pct is not None and naive_pct else None),
    }


def _interval_metrics(rows: list[dict]) -> dict[str, Any]:
    iv = [r for r in rows if r["interval_low"] is not None
          and r["interval_high"] is not None
          and 0 < r["interval_low"] <= r["interval_high"]]
    if not iv:
        return {"n": 0, "coverage": None, "mean_width_pct": None,
                "target": None}
    covered = sum(1 for r in iv
                  if r["interval_low"] <= r["endpoint"]
                  <= r["interval_high"])
    widths = [(r["interval_high"] - r["interval_low"])
              / r["close"] * 100.0 for r in iv]
    return {"n": len(iv),
            "coverage": _r(covered / len(iv)),
            "mean_width_pct": _mean(widths),
            "target": iv[0]["interval_coverage"]}


def _direction_metrics(rows: list[dict]) -> dict[str, Any]:
    calls = hits = 0
    neutral = neutral_right = 0
    for r in rows:
        realized = direction_class(r["ret_pct"],
                                   r["deadband_pct"])
        if r["direction"] in ("UP", "DOWN"):
            calls += 1
            want = "up" if r["direction"] == "UP" else "dn"
            hits += 1 if realized == want else 0
        elif r["direction"] == "NEUTRAL":
            neutral += 1
            neutral_right += 1 if realized == "neutral" else 0
    return {
        "calls": calls,
        "hits": hits,
        "hit_rate": (_r(hits / calls) if calls else None),
        "neutral_n": neutral,
        "neutral_right": neutral_right,
        "neutral_rate": (_r(neutral_right / neutral)
                         if neutral else None),
    }


def _prob_metrics(stated: list[tuple[dict, str | None,
                                     float | None]]) -> dict:
    """Reliability / ECE / Brier over stated probability
    triples: (probs, realized_class, deadband_unused).  Each
    statement contributes its three class probabilities; bins
    are deciles of the stated probability, pooled over classes
    for the ECE (the ProbabilityBook's own convention)."""
    cells: dict[tuple[str, int], dict[str, float]] = {}
    briers: list[float] = []
    n = 0
    for probs_in, realized, _db in stated:
        probs = _stored_map15(probs_in)
        if probs is None:
            continue
        vals = {cls: _unit(probs.get(cls))
                for cls in ("up", "dn", "neutral")}
        if realized not in ("up", "dn", "neutral") \
                or any(v is None for v in vals.values()) \
                or abs(sum(vals.values()) - 1.0) > 0.01:
            continue
        n += 1
        briers.append(sum(
            (float(vals[cls]) - (1.0 if realized == cls else 0.0))
            ** 2 for cls in vals))
        for cls, p in vals.items():
            b = min(PROB_BINS - 1, int(float(p) * PROB_BINS))
            cell = cells.setdefault((cls, b),
                                    {"n": 0, "sum": 0.0, "hits": 0})
            cell["n"] += 1
            cell["sum"] += float(p)
            cell["hits"] += 1 if realized == cls else 0
    total = sum(int(c["n"]) for c in cells.values())
    ece = None
    if total:
        ece = _r(sum(abs(c["sum"] / c["n"] - c["hits"] / c["n"])
                     * c["n"] for c in cells.values()) / total)
    bins = [{
        "class": cls, "bin": f"{b / PROB_BINS:.1f}-"
        f"{(b + 1) / PROB_BINS:.1f}", "n": int(c["n"]),
        "stated": _r(c["sum"] / c["n"]),
        "realized": _r(c["hits"] / c["n"]),
    } for (cls, b), c in sorted(cells.items()) if c["n"]]
    return {"n": n, "ece": ece, "brier": _mean(briers),
            "bins": bins}


def _rendered_probs(rows: list[dict]) -> list:
    return [(r["probs"],
             direction_class(r["ret_pct"], r["deadband_pct"]),
             r["deadband_pct"])
            for r in rows if r["probs"] is not None]


def _shadow_probs(rows: list[dict]) -> list:
    out = []
    for r in rows:
        if r["shadow"] is None:
            continue
        db = _f((r["shadow"] or {}).get("deadband_pct"))
        if db is not None and not 0.0 <= db <= 10.0:
            db = float("nan")  # corrupt, never abs()-repaired
        out.append((r["shadow"],
                    direction_class(r["ret_pct"], db), None))
    return out


def _large_metrics(rows: list[dict]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for side, pkey, ykey in (("up", "large_up", "y_up"),
                             ("dn", "large_dn", "y_dn")):
        stated = [(_unit(r["probs"].get(pkey)),
                   label01(r.get(ykey)))
                  for r in rows
                  if isinstance(r.get("probs"), dict)]
        stated = [(p, y) for p, y in stated
                  if p is not None and y is not None]
        if not stated:
            out[side] = {"n": 0, "mean_stated": None,
                         "realized_rate": None, "brier": None,
                         "calls": 0, "precision": None,
                         "recall": None}
            continue
        calls = [(p, y) for p, y in stated if p >= LARGE_CALL_P]
        tp = sum(1 for _p, y in calls if y)
        fp = len(calls) - tp
        fn = sum(1 for p, y in stated
                 if p < LARGE_CALL_P and y)
        out[side] = {
            "n": len(stated),
            "mean_stated": _mean([p for p, _y in stated]),
            "realized_rate": _r(
                sum(y for _p, y in stated) / len(stated)),
            "brier": _mean([(p - y) ** 2 for p, y in stated]),
            "calls": len(calls),
            "precision": (_r(tp / (tp + fp)) if tp + fp else None),
            "recall": (_r(tp / (tp + fn)) if tp + fn else None),
        }
    return out


def _excursion_metrics(rows: list[dict]) -> dict[str, Any]:
    both = [r for r in rows if r["fav_est"] is not None
            and r["fav_real"] is not None]
    if not both:
        return {"n": 0, "fav_mae_usd": None, "adv_mae_usd": None}
    return {
        "n": len(both),
        "fav_mae_usd": _mean(
            [abs(r["fav_est"] - r["fav_real"]) for r in both]),
        "adv_mae_usd": _mean(
            [abs(r["adv_est"] - r["adv_real"]) for r in both
             if r["adv_est"] is not None
             and r["adv_real"] is not None]),
    }


def _disagreement_metrics(rows: list[dict]) -> dict[str, Any]:
    """The disagreement field on trial: split the cell's rows
    at their own disagreement median.  The field earns its
    place only when the high-disagreement half is measurably
    WORSE on point error (ratio at or over
    DISAGREE_WORSE_RATIO); near-parity flags it as decoration;
    an inverted ratio says the field misleads."""
    sub = [r for r in rows if r["disagreement"] is not None
           and r["point_price"] is not None]
    base = {"n": len(sub), "median": None, "high": None,
            "low": None, "mae_ratio": None, "reading": None}
    if len(sub) < 2 * DISAGREE_MIN_ARM:
        return base
    med = _median([r["disagreement"] for r in sub])
    high = [r for r in sub if r["disagreement"] > med]
    low = [r for r in sub if r["disagreement"] <= med]
    if len(high) < DISAGREE_MIN_ARM or len(low) < DISAGREE_MIN_ARM:
        base["median"] = med
        return base

    def arm(rs: list[dict]) -> dict[str, Any]:
        d = _direction_metrics(rs)
        return {"n": len(rs),
                "mae_pct": _point_metrics(rs)["mae_pct"],
                "hit_rate": d["hit_rate"], "calls": d["calls"]}

    hi, lo = arm(high), arm(low)
    ratio = None
    if hi["mae_pct"] is not None and lo["mae_pct"]:
        ratio = _r(hi["mae_pct"] / lo["mae_pct"], 4)
    reading = None
    if ratio is not None:
        if ratio >= DISAGREE_WORSE_RATIO:
            reading = "earns_its_place"
        elif ratio <= 1.0 / DISAGREE_WORSE_RATIO:
            reading = "inverted"
        else:
            reading = "no_measured_value"
    return {"n": len(sub), "median": med, "high": hi, "low": lo,
            "mae_ratio": ratio, "reading": reading}


def _score_rows(rows: list[dict]) -> dict[str, Any]:
    """Every metric family over one row set (a segment of one
    horizon × method cell, or a regime arm)."""
    return {
        "n": len(rows),
        "point": _point_metrics(rows),
        "interval": _interval_metrics(rows),
        "direction": _direction_metrics(rows),
        "probabilities": _prob_metrics(_rendered_probs(rows)),
        "shadow_probabilities": _prob_metrics(
            _shadow_probs(rows)),
        "large_move": _large_metrics(rows),
        "excursions": _excursion_metrics(rows),
        "disagreement": _disagreement_metrics(rows),
    }


def _wf_windows(rows: list[dict]) -> list[dict[str, Any]]:
    """The evaluation segment in chronological walk-forward
    windows: point error per window, so drift shows."""
    if not rows:
        return []
    out = []
    for i in range(WF_WINDOWS):
        chunk = rows[i * len(rows) // WF_WINDOWS:
                     (i + 1) * len(rows) // WF_WINDOWS]
        if chunk:
            out.append({"window": i + 1, "n": len(chunk),
                        "mae_pct":
                        _point_metrics(chunk)["mae_pct"]})
    return out


def _headline(rows: list[dict]) -> dict[str, Any]:
    """The regime-split headline: the three numbers every arm
    is compared on."""
    p = _point_metrics(rows)
    d = _direction_metrics(rows)
    iv = _interval_metrics(rows)
    return {"n": len(rows), "mae_pct": p["mae_pct"],
            "dir_calls": d["calls"], "dir_hit_rate": d["hit_rate"],
            "interval_n": iv["n"], "coverage": iv["coverage"]}


def _splits(rows: list[dict],
            edges: tuple[float, float] | None) -> dict:
    """Regime splits for one cell (pooled segments — a split is
    a descriptive cut, stated as such; verdicts never read
    splits).  Arms under SPLIT_MIN_ARM are omitted, not
    dressed up."""
    if len(rows) < SPLIT_MIN_CELL:
        return {}

    def arm_map(keyfn) -> dict[str, Any]:
        arms: dict[str, list[dict]] = {}
        for r in rows:
            k = keyfn(r)
            if k is not None:
                arms.setdefault(k, []).append(r)
        return {k: _headline(v) for k, v in sorted(arms.items())
                if len(v) >= SPLIT_MIN_ARM}

    def vol_of(r: dict) -> str | None:
        if edges is None or r["interval_low"] is None \
                or r["interval_high"] is None:
            return None
        w = (r["interval_high"] - r["interval_low"]) \
            / r["close"] * 100.0
        return ("calm" if w < edges[0]
                else "mid" if w < edges[1] else "storm")

    return {
        "session": arm_map(lambda r: r["session"]),
        "volatility": arm_map(vol_of),
        "dominant_side": arm_map(
            lambda r: (f"{r['dom_side']}-dominant"
                       if r["dom_side"] else None)),
    }


# ── verdicts ────────────────────────────────────────────────────


def _verdict(scored: dict[str, dict]) -> dict[str, Any]:
    """One cell's verdict, from the holdout when the holdout is
    verdict-grade, else from all scored rows (provisional —
    stated, never hidden).  ``within_band`` requires every
    component measured AND passing; an unmeasured component
    makes the cell insufficient_data (named in ``unmeasured``),
    unless a measured component already failed it."""
    if not _bands_intact():
        return {"state": "insufficient_data",
                "segment": "pooled", "firm": False,
                "n": scored["pooled"].get("n", 0),
                "checks": {}, "fails": [],
                "unmeasured": ["coverage", "ece",
                               "direction", "point_skill"],
                "mae_usd": None, "coverage": None,
                "hit_rate": None, "ece": None}
    hold = scored["holdout"]
    pooled = scored["pooled"]
    # Firmness reads the holdout's scored ROWS, not its point
    # subset: omitting point_price on holdout failures flipped
    # a verdict-grade holdout to a pooled provisional pass.
    hold_rows = hold.get("n")
    if not isinstance(hold_rows, int) or isinstance(
            hold_rows, bool):
        hold_rows = hold["point"]["n"]
    if hold_rows >= VERDICT_MIN_N:
        seg_name, seg = "holdout", hold
        firm = True
    else:
        seg_name, seg = "pooled", pooled
        firm = False
    checks: dict[str, Any] = {}
    fails: list[str] = []
    seg_rows = seg.get("n")
    if not isinstance(seg_rows, int) or isinstance(
            seg_rows, bool):
        seg_rows = seg["point"]["n"]

    def _record(name: str, ok: bool, value, n: int,
                complete: bool) -> None:
        # A measured FAIL always fails. A measured pass on a
        # selectively-omitted subset (answered horizons carry
        # point/interval/direction whole) is unmeasured, never
        # within band on the rows that happened to state it.
        if ok and not complete:
            return
        checks[name] = {"ok": ok, "value": value, "n": n}
        if not ok:
            fails.append(name)
    iv, pr, di, po = seg["interval"], seg["probabilities"], \
        seg["direction"], seg["point"]
    if iv["n"] >= REPORT_MIN_N and iv["coverage"] is not None:
        ok = abs(iv["coverage"] - (iv["target"]
                                   or INTERVAL_COVERAGE)) \
            <= COVERAGE_TOL
        _record("coverage", ok, iv["coverage"], iv["n"],
                iv["n"] >= seg_rows)
    if pr["n"] >= REPORT_MIN_N and pr["ece"] is not None:
        # Same subset-omission rule as every other component
        # (bt6b): calibrated probabilities stated on only part
        # of the segment are a selectively-omitted subset — a
        # passing ECE there is unmeasured, never within band
        # on the rows that happened to state calibrated probs.
        # A measured ECE fail still fails.
        _record("ece", pr["ece"] <= ECE_MAX, pr["ece"], pr["n"],
                pr["n"] >= seg_rows)
    if di["calls"] >= REPORT_MIN_N and di["hit_rate"] is not None:
        ok = di["hit_rate"] > DIRECTION_MIN_HIT
        stated = di["calls"] + (di.get("neutral_n") or 0)
        _record("direction", ok, di["hit_rate"], di["calls"],
                stated >= seg_rows)
    if po["n"] >= REPORT_MIN_N and po["skill"] is not None:
        ok = po["skill"] < POINT_SKILL_MAX
        _record("point_skill", ok, po["skill"], po["n"],
                po["n"] >= seg_rows)
    unmeasured = [name for name in
                  ("coverage", "ece", "direction", "point_skill")
                  if name not in checks]
    if fails:
        state = "outside_band"
    elif po["n"] < REPORT_MIN_N or unmeasured:
        state = "insufficient_data"
    else:
        state = "within_band"
    return {"state": state, "segment": seg_name, "firm": firm,
            "n": seg_rows, "checks": checks, "fails": fails,
            "unmeasured": unmeasured,
            "mae_usd": po["mae_usd"], "coverage": iv["coverage"],
            "hit_rate": di["hit_rate"], "ece": pr["ece"]}


def _head_to_head(cells: dict[str, dict]) -> dict[str, Any]:
    """Per horizon: which method leads, where both have
    evidence.  The primary metric order is stated:
    (1) point skill vs the naive, (2) distance of coverage
    from its stated target, (3) ECE — each lower-is-better,
    evidence weight (n) breaking a full tie."""
    out: dict[str, Any] = {}
    horizons = sorted({c["horizon"] for c in cells.values()})
    for h in horizons:
        cands = {}
        for cell in cells.values():
            if cell["horizon"] != h:
                continue
            p = cell["segments"]["pooled"]
            if p["point"]["n"] >= REPORT_MIN_N:
                cands[cell["method"]] = p
        if len(cands) < 2:
            out[str(h)] = {
                "leader": (next(iter(cands)) if cands else None),
                "contested": False,
                "note": ("only method with evidence"
                         if cands else
                         "no method has verdict-grade evidence"),
            }
            continue

        def key(item: tuple[str, dict]) -> tuple:
            _m, p = item
            skill = p["point"]["skill"]
            cov = p["interval"]["coverage"]
            target = p["interval"]["target"] or INTERVAL_COVERAGE
            return (
                skill if skill is not None else math.inf,
                abs(cov - target) if cov is not None else math.inf,
                p["probabilities"]["ece"]
                if p["probabilities"]["ece"] is not None
                else math.inf,
                -p["point"]["n"])

        ranked = sorted(cands.items(), key=key)
        out[str(h)] = {"leader": ranked[0][0], "contested": True,
                       "runner_up": ranked[1][0],
                       "note": ("by point skill, then coverage "
                                "distance, then ECE, over all "
                                "scored rows")}
    return out


def _producer_note() -> str:
    return (
        "Measurement only — this battery promotes nothing "
        "and no order, sizing or risk path reads it. Since "
        "completion-04 the graduation path reads its summary "
        "for exactly one purpose: a FIRM outside_band "
        "verdict for the trained method holds that horizon's "
        "graduation in shadow until a later battery clears "
        "it (the battery can withhold, never grant). "
        "Probabilities are scored only where "
        "they were stated as calibrated at the time; the "
        "trained shadow series is measured separately and "
        "never enters a verdict. The holdout (final "
        f"{int(HOLDOUT_FRAC * 100)}% of scored bars) was "
        "scored once with the same stated bands; every "
        "band is a constant fixed in code, and volatility "
        "split edges were fixed on the evaluation segment "
        "only.")


def validate(records: list[dict], *,
             malformed: int = 0,
             journal_records: int | None = None) -> dict[str, Any]:
    """The full battery over a journal's records.

    ``journal_records`` is the honest whole-journal size when the
    caller streamed and filtered (the battery only scores forecast
    + reconciliation records — see the runner): it rides on the
    result instead of ``len(records)`` so the status surface keeps
    reporting the real journal size.  Defaults to ``len(records)``
    when the caller really did pass the whole journal.
    """
    # Stored sequence only (round10): a generator/set that
    # truncates or reorders hid the failing records behind
    # the scored prefix; the journal of record is a list.
    snap = _stored_seq15(records)
    records = snap if snap is not None else []
    rows, coverage = build_scored_rows(records)
    segments, boundary = _split_segments(rows)
    edges = _vol_edges(segments["eval"])
    cells: dict[str, dict[str, Any]] = {}
    for horizon in sorted({r["horizon"] for r in rows}):
        for method in (METHOD_F1, METHOD_F2):
            mine = [r for r in rows if r["horizon"] == horizon
                    and r["method"] == method]
            if not mine:
                continue
            seg_rows = {
                "eval": [r for r in segments["eval"]
                         if r["horizon"] == horizon
                         and r["method"] == method],
                "holdout": [r for r in segments["holdout"]
                            if r["horizon"] == horizon
                            and r["method"] == method],
                "pooled": mine,
            }
            scored = {name: _score_rows(rs)
                      for name, rs in seg_rows.items()}
            cells[f"{horizon}|{method}"] = {
                "horizon": horizon, "method": method,
                "segments": scored,
                "wf_windows": _wf_windows(seg_rows["eval"]),
                "splits": _splits(mine, edges),
                "verdict": _verdict(scored),
            }
    verdicts = [c["verdict"]["state"] for c in cells.values()]
    overall = ("report_ready"
               if any(v in ("within_band", "outside_band")
                      for v in verdicts)
               else "insufficient_data")
    return {
        "journal_records": max(
            len(records),
            _count(journal_records) or 0
            if journal_records is not None else len(records)),
        "malformed_lines": _count(malformed) or 0,
        "coverage": coverage,
        "holdout_boundary": boundary,
        "vol_edges_pct": (list(edges) if edges else None),
        "cells": cells,
        "head_to_head": _head_to_head(cells),
        "overall": overall,
        "bands": {
            "holdout_frac": _FROZEN_BANDS["HOLDOUT_FRAC"],
            "report_min_n": _FROZEN_BANDS["REPORT_MIN_N"],
            "verdict_min_n": _FROZEN_BANDS["VERDICT_MIN_N"],
            "coverage_tol": _FROZEN_BANDS["COVERAGE_TOL"],
            "ece_max": _FROZEN_BANDS["ECE_MAX"],
            "direction_min_hit":
                _FROZEN_BANDS["DIRECTION_MIN_HIT"],
            "point_skill_max":
                _FROZEN_BANDS["POINT_SKILL_MAX"],
            "large_call_p": _FROZEN_BANDS["LARGE_CALL_P"],
        },
        "note": _producer_note(),
    }


# ── the compact summary: what the live loop journals ────────────

#: Winner vocabulary for the per-horizon summary — the same
#: trichotomy the status surface and the manifest speak.
WINNER_BASELINE = "baseline"
WINNER_TRAINED = "trained"
WINNER_NONE = "insufficient_data"

_METHOD_WINNER = {METHOD_F1: WINNER_BASELINE,
                  METHOD_F2: WINNER_TRAINED}


_VERDICT_FAILS = {"coverage", "ece", "direction", "point_skill"}


def _verdict_slice(verdict) -> dict | None:
    """A verdict slice only when internally consistent: exact
    counts, firm/segment/n agreeing, fails naming real checks
    (empty exactly when within_band). A forged within_band on
    n=0 with fails riding along wins nothing."""
    verdict_in = verdict
    verdict = _stored_map15(verdict)
    if verdict is None or _respelled_in(verdict_in, {
            "state", "firm", "segment", "n", "fails",
            "unmeasured", "checks", "mae_usd", "coverage",
            "hit_rate", "ece"}):
        # Synonym verdict dress (round10) beside the slice
        # is a second claim: it crowns nobody.
        return None
    state = stored_str(verdict.get("state"))
    firm = verdict.get("firm")
    segment = stored_str(verdict.get("segment"))
    n = _count(verdict.get("n"))
    fails = _stored_seq15(verdict.get("fails"))
    if state not in ("within_band", "outside_band",
                     "insufficient_data") \
            or not isinstance(firm, bool) or n is None \
            or fails is None \
            or not all(type(f) is str and f in _VERDICT_FAILS
                       for f in fails) \
            or len(set(fails)) != len(fails):
        return None
    if firm and (segment != "holdout" or n < VERDICT_MIN_N):
        return None
    if not firm and segment != "pooled":
        return None
    unmeasured_in = verdict.get("unmeasured")
    unmeasured = _stored_seq15(unmeasured_in) \
        if unmeasured_in is not None else None
    if unmeasured_in is not None and (
            unmeasured is None
            or not all(type(u) is str and u in _VERDICT_FAILS
                       for u in unmeasured)
            or len(set(unmeasured)) != len(unmeasured)
            or set(unmeasured) & set(fails)):
        return None
    # within_band is earned by ALL components: a slice that does
    # not state its unmeasured set empty (legacy/forged shape)
    # wins nothing.  outside_band legacy slices stay readable —
    # a named fail blocks regardless of what else was unmeasured.
    if not _bands_intact():
        return None
    if state == "within_band" and (fails or n < REPORT_MIN_N
                                   or unmeasured != []):
        return None
    if state == "outside_band" and not fails:
        return None
    # Stated checks/metrics must agree with the state
    # (round14): a within_band slice whose own ece check
    # reads ok=False / ece=0.9 crowned a winner on the
    # state word alone.  Legacy slices without checks
    # stay readable; contradictory ones win nothing.
    checks = _stored_map15(verdict.get("checks"))
    if "checks" in verdict:
        if checks is None or not set(checks) <= _VERDICT_FAILS:
            return None
        for name, check_in in (
                _map_items15(verdict.get("checks")) or []):
            check = _stored_map15(check_in)
            if check is None or _respelled_in(
                    check_in, {"ok", "value", "n"}) \
                    or not isinstance(check.get("ok"), bool) \
                    or _count(check.get("n")) is None \
                    or _count(check.get("n")) > n:
                return None
            if check["ok"] and name in fails:
                return None
            if not check["ok"] and name not in fails:
                return None
        if state == "within_band" and (
                set(checks) != _VERDICT_FAILS
                or any(not _stored_map15(c)["ok"]
                       for c in checks.values())):
            return None
    ece = _unit(verdict.get("ece")) \
        if verdict.get("ece") is not None else None
    if verdict.get("ece") is not None and ece is None:
        return None
    if state == "within_band" and ece is not None \
            and ece > _FROZEN_BANDS["ECE_MAX"]:
        return None
    hit = _unit(verdict.get("hit_rate")) \
        if verdict.get("hit_rate") is not None else None
    if verdict.get("hit_rate") is not None and hit is None:
        return None
    if state == "within_band" and hit is not None \
            and hit <= _FROZEN_BANDS["DIRECTION_MIN_HIT"]:
        return None
    return {"state": state, "firm": firm, "segment": segment,
            "n": n, "fails": list(fails),
            "unmeasured": list(unmeasured or [])}


def battery_summary(result: dict[str, Any], *,
                    generated_at: Any = None,
                    trigger: str | None = None) -> dict[str, Any]:
    """The compact per-horizon verdict summary of one battery
    run (completion-04) — the shape the runner journals as a
    ``forecast_validation`` record, persists in the calibration
    state, and renders on the status surface.

    Winner rule, stated once and applied mechanically: a method
    is a candidate winner for a horizon only when its cell
    verdict is a CONSISTENT ``within_band``; exactly one
    candidate → that method wins; both → the head-to-head
    leader wins when the head-to-head was actually contested
    and names a real method (a junk/absent/uncontested leader
    crowns nobody — never a default baseline); neither
    → ``insufficient_data``. The summary is measurement: it
    promotes nothing by itself; a FIRM ``outside_band``
    verdict for the trained method is the one battery outcome
    with a consumer — it holds that horizon in shadow until a
    later battery clears it."""
    result = _stored_map15(result) or {}
    cells = _stored_map15(result.get("cells")) or {}
    h2h = _stored_map15(result.get("head_to_head")) or {}
    horizons: dict[str, Any] = {}
    cell_horizons = sorted({
        pos_int(c.get("horizon")) for c in (
            _stored_map15(v) for v in cells.values())
        if c is not None
        and pos_int(c.get("horizon")) in HORIZONS})
    for horizon in cell_horizons:
        entry: dict[str, Any] = {}
        within: list[str] = []
        dressed_cell = any(
            _dressed_horizon(
                k.split("|")[0] if type(k) is str else k)
            == horizon for k, _v in (
                _map_items15(result.get("cells")) or [])) \
            or any(
                _dressed_horizon(k) == horizon
                for k, _v in (
                    _map_items15(result.get("head_to_head"))
                    or [])) \
            or _duplicate_dissent15(
                _map_items15(result.get("cells")))
        for method, label in ((METHOD_F1, "f1"), (METHOD_F2, "f2")):
            cell = _stored_map15(cells.get(f"{horizon}|{method}"))
            if cell is None \
                    or pos_int(cell.get("horizon")) != horizon \
                    or stored_str(cell.get("method")) != method:
                entry[label] = None
                continue
            if _respelled_in(
                    cells.get(f"{horizon}|{method}"), {
                    "horizon", "method", "segments",
                    "wf_windows", "splits", "verdict"}):
                entry[label] = None
                continue
            verdict = None if dressed_cell else \
                _verdict_slice(cell.get("verdict"))
            entry[label] = verdict
            if verdict is not None \
                    and verdict["state"] == "within_band":
                within.append(method)
        head = _stored_map15(h2h.get(str(horizon))) or {}
        if _respelled_in(h2h.get(str(horizon)) or {}, {
                "leader", "contested", "runner_up", "note"}):
            head = {}
        leader = stored_str(head.get("leader"))
        leader = leader if leader in _METHOD_WINNER else None
        if len(within) == 1:
            winner = _METHOD_WINNER[within[0]]
        elif len(within) == 2 and leader in within \
                and head.get("contested") is True:
            winner = _METHOD_WINNER[leader]
        else:
            winner = WINNER_NONE
        entry.update({
            "winner": winner,
            "leader": leader,
            "contested": head.get("contested") is True
            and leader is not None,
        })
        horizons[str(horizon)] = entry
    coverage = _stored_map15(result.get("coverage")) or {}
    overall = stored_str(result.get("overall"))
    gen = stored_str(generated_at)
    if gen is not None:
        # A future/ancient summary stamp is a forged clock
        # (round7), not the battery's generation time.
        try:
            import datetime as _dt

            import pandas as _pd
            stamp = _pd.Timestamp(gen)
            aware = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            now = _pd.Timestamp(
                _dt.datetime.now(_dt.timezone.utc))
            if pd_isna(stamp) or aware < _pd.Timestamp(
                    "2000-01-01", tz="UTC") \
                    or aware > now + _pd.Timedelta(days=1):
                gen = None
        except Exception:  # noqa: BLE001 — absent stamp
            gen = None
    # Closed trigger vocabulary (round8): the summary
    # journals verbatim, so an arbitrary trigger string
    # (a token/injection) is not provenance.  The runner
    # states exactly these two retrain triggers.
    trig = stored_str(trigger)
    # The holdout boundary is a bar stamp or absent — a
    # secret in that slot journaled verbatim (round8).
    boundary = stored_str(result.get("holdout_boundary"))
    if boundary is not None:
        try:
            import datetime as _dt

            import pandas as _pd
            stamp = _pd.Timestamp(boundary)
            aware = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            now = _pd.Timestamp(
                _dt.datetime.now(_dt.timezone.utc))
            if pd_isna(stamp) or aware < _pd.Timestamp(
                    "2000-01-01", tz="UTC") \
                    or aware > now + _pd.Timedelta(days=1):
                boundary = None
        except Exception:  # noqa: BLE001 — absent stamp
            boundary = None
    # Count/overall consistency (round9): scored rows
    # cannot exceed the journal that stated them, torn
    # lines cannot exceed records, and report_ready with
    # no within/outside verdict is a dressed claim.
    _journal_n = _count(result.get("journal_records"))
    _malformed_n = _count(result.get("malformed_lines"))
    _scored_n = _count(coverage.get("scored_rows"))
    _bars_n = _count(coverage.get("forecast_bars"))
    if _scored_n is not None and _journal_n is not None \
            and _scored_n > _journal_n:
        _scored_n = None
    if _malformed_n is not None and _journal_n is not None \
            and _malformed_n > _journal_n:
        _malformed_n = None
    if _bars_n is not None and _journal_n is not None \
            and _bars_n > _journal_n:
        _bars_n = None
    _any_verdict = any(
        (entry.get(label) or {}).get("state") in (
            "within_band", "outside_band")
        for entry in horizons.values()
        for label in ("f1", "f2"))
    if overall == "report_ready" and not _any_verdict:
        overall = None
    return {
        "generated_at": gen,
        "trigger": trig if trig in (
            "f2_retrain", "ensemble_retrain") else None,
        "overall": (overall if overall in (
            "report_ready", "insufficient_data") else None),
        "journal_records": _journal_n,
        "malformed_lines": _malformed_n,
        "scored_rows": _scored_n,
        "forecast_bars": _bars_n,
        "holdout_boundary": boundary,
        "horizons": horizons,
    }


def battery_block_for(summary: dict | None,
                      horizon: int) -> dict[str, Any] | None:
    """Whether the latest battery summary holds one horizon's
    trained method in shadow: the f2 cell slice when its
    verdict is a CONSISTENT FIRM ``outside_band``
    (holdout-grade, verdict n, named fails), else None. A
    provisional (pooled, thin-n) failure never blocks, and an
    inconsistent forged block holds nothing."""
    summary_in = summary
    summary = _stored_map15(summary)
    horizon = pos_int(horizon)
    if summary is None or horizon not in HORIZONS:
        return None
    horizons = _stored_map15(summary.get("horizons"))
    if horizons is None:
        return None
    if any(_dressed_horizon(k) == horizon
           for k, _v in (
               _map_items15(summary.get("horizons")) or [])) \
            or _duplicate_dissent15(
                _map_items15(summary.get("horizons"))) \
            or _duplicate_dissent15(_map_items15(summary_in)):
        return None
    entry = _stored_map15(horizons.get(str(horizon)))
    if entry is None or _respelled_in(
            horizons.get(str(horizon)), {
                "f1", "f2", "winner", "leader",
                "contested"}) or set(entry) - {
            "f1", "f2", "winner", "leader", "contested"}:
        # Extra statement beside the summary entry
        # (round14) is dress, never decoration.
        return None
    f2 = _verdict_slice(entry.get("f2"))
    if f2 is not None and f2["state"] == "outside_band" \
            and f2["firm"] is True:
        # The stamp is cleaned like battery_summary's own
        # (round9): a secret in that slot journaled verbatim
        # through the block.
        gen = stored_str(summary.get("generated_at"))
        if gen is not None:
            try:
                import datetime as _dt

                import pandas as _pd
                stamp = _pd.Timestamp(gen)
                aware = stamp if stamp.tzinfo is not None \
                    else stamp.tz_localize("UTC")
                now = _pd.Timestamp(
                    _dt.datetime.now(_dt.timezone.utc))
                if pd_isna(stamp) or aware < _pd.Timestamp(
                        "2000-01-01", tz="UTC") \
                        or aware > now + _pd.Timedelta(days=1):
                    gen = None
            except Exception:  # noqa: BLE001
                gen = None
        return {**f2, "generated_at": gen}
    return None


# ── rendering (plain language first, S4 style) ──────────────────


def _safe_num(value: Any, lo: float, hi: float):
    if type(value) not in (int, float):
        return None
    v = float(value)
    return v if math.isfinite(v) and lo <= v <= hi else None


def _usd(value: Any) -> str:
    v = _safe_num(value, 0.0, 1e12)
    return "—" if v is None else f"${v:,.2f}"


def _pct(value: Any) -> str:
    # Truncated, never rounded up (round10): 49.96% printed
    # 50.0% crossed the chance line in print only.
    v = _safe_num(value, 0.0, 1.0)
    if v is None:
        return "—"
    return f"{math.floor(v * 1000) / 10:.1f}%"


def _num(value: Any, nd: int = 3) -> str:
    # Truncated toward zero (round10): ECE 0.1049 printed
    # 0.105 / coverage dressed past its band in print only.
    v = _safe_num(value, -1e12, 1e12)
    if v is None:
        return "—"
    scale = 10 ** nd
    return f"{math.trunc(v * scale) / scale:.{nd}f}"


def _verdict_line(cell: dict) -> str:
    v = cell["verdict"]
    tag = tag_for(cell["horizon"])
    seg = v["segment"] + ("" if v["firm"] else ", provisional")
    if v["state"] == "insufficient_data":
        unmeasured = v.get("unmeasured") or []
        tail = (f" — unmeasured: {', '.join(unmeasured)}"
                if unmeasured else "")
        return (f"- {tag} {cell['method']}: — INSUFFICIENT "
                f"DATA (n={v['n']}){tail}")
    parts = [f"point MAE {_usd(v['mae_usd'])} (n={v['n']})"]
    if v["coverage"] is not None:
        parts.append(f"coverage {_num(v['coverage'])}")
    if v["hit_rate"] is not None:
        parts.append(f"direction {_pct(v['hit_rate'])}")
    if v["ece"] is not None:
        parts.append(f"ECE {_num(v['ece'])}")
    body = " · ".join(parts)
    if v["state"] == "within_band":
        return (f"- {tag} {cell['method']}: {body} — "
                f"WITHIN BAND ({seg})")
    detail = ", ".join(
        f"{name} {_num(v['checks'][name]['value'])}"
        for name in v["fails"])
    return (f"- {tag} {cell['method']}: {body} — "
            f"OUTSIDE BAND: {detail} ({seg})")


def _cell_detail(cell: dict) -> list[str]:
    tag = tag_for(cell["horizon"])
    lines = [f"### {tag} — {cell['method']}"]
    for name in ("eval", "holdout"):
        s = cell["segments"][name]
        p, iv, d = s["point"], s["interval"], s["direction"]
        pr, sh = s["probabilities"], s["shadow_probabilities"]
        ex, dg = s["excursions"], s["disagreement"]
        lines.append(
            f"- {name}: n={s['n']} · point MAE "
            f"{_usd(p['mae_usd'])} ({_num(p['mae_pct'])}% vs "
            f"naive {_num(p['naive_mae_pct'])}%, skill "
            f"{_num(p['skill'])}) · coverage "
            f"{_num(iv['coverage'])} (n={iv['n']}, width "
            f"{_num(iv['mean_width_pct'])}%) · direction "
            f"{_pct(d['hit_rate'])} on {d['calls']} calls, "
            f"neutral right {_pct(d['neutral_rate'])} "
            f"(n={d['neutral_n']})")
        lines.append(
            f"  probabilities (stated calibrated): n={pr['n']} "
            f"· ECE {_num(pr['ece'])} · Brier "
            f"{_num(pr['brier'])} · shadow series: n={sh['n']} "
            f"· ECE {_num(sh['ece'])} · Brier {_num(sh['brier'])}")
        lm = s["large_move"]
        for side in ("up", "dn"):
            m = lm[side]
            lines.append(
                f"  large-{side}: n={m['n']} · stated "
                f"{_num(m['mean_stated'])} vs realized "
                f"{_num(m['realized_rate'])} · Brier "
                f"{_num(m['brier'])} · calls {m['calls']} at "
                f"p≥{LARGE_CALL_P} → precision "
                f"{_num(m['precision'])}, recall "
                f"{_num(m['recall'])}")
        lines.append(
            f"  excursions: fav MAE {_usd(ex['fav_mae_usd'])} "
            f"· adv MAE {_usd(ex['adv_mae_usd'])} (n={ex['n']}) "
            f"· disagreement reading: "
            f"{dg['reading'] or 'unmeasured'} "
            f"(high/low MAE ratio {_num(dg['mae_ratio'])}, "
            f"n={dg['n']})")
    wf = cell["wf_windows"]
    if wf:
        lines.append(
            "  walk-forward (eval): " + " · ".join(
                f"W{w['window']} MAE {_num(w['mae_pct'])}% "
                f"(n={w['n']})" for w in wf))
    return lines


def _split_lines(cell: dict) -> list[str]:
    if not cell["splits"]:
        return []
    tag = tag_for(cell["horizon"])
    lines = [f"### {tag} — {cell['method']} (pooled segments)"]
    for kind, arms in cell["splits"].items():
        if not arms:
            continue
        parts = []
        for name, a in arms.items():
            parts.append(
                f"{name}: MAE {_num(a['mae_pct'])}% · dir "
                f"{_pct(a['dir_hit_rate'])} "
                f"({a['dir_calls']} calls) · coverage "
                f"{_num(a['coverage'])} (n={a['n']})")
        lines.append(f"- {kind}: " + " | ".join(parts))
    return lines


def _render_shape_ok(result) -> bool:
    """A forged result dict is not a report (round9): every
    string the renderer would print must be producer
    vocabulary, every number finite and bounded, every key
    a known report key.  Anything else renders the honest
    insufficient-data report, never the forged values."""
    import re as _re
    if type(result) is not dict:
        return False
    vocab = {
        "f1-empirical", "f2-trained", "within_band",
        "outside_band", "insufficient_data", "holdout",
        "pooled", "eval", "report_ready", "asia", "london",
        "new_york", "off_hours", "calm", "mid", "storm",
        "up-dominant", "dn-dominant", "up", "dn", "neutral",
        "earns_its_place", "inverted", "no_measured_value",
        "coverage", "ece", "direction", "point_skill",
        "session", "volatility", "dominant_side",
        "only method with evidence",
        "no method has verdict-grade evidence",
        "by point skill, then coverage distance, then ECE, over all scored rows"}
    keys = {
        "journal_records", "malformed_lines", "coverage",
        "holdout_boundary", "vol_edges_pct", "cells",
        "head_to_head", "overall", "bands", "note",
        "forecast_records", "forecast_bars",
        "bars_with_outlook", "bars_reconciled",
        "scored_rows", "horizons_unresolved", "horizon",
        "method", "segments", "wf_windows", "splits",
        "verdict", "eval", "holdout", "pooled", "n",
        "point", "interval", "direction", "probabilities",
        "shadow_probabilities", "large_move", "excursions",
        "disagreement", "mae_usd", "medae_usd", "mae_pct",
        "medae_pct", "naive_mae_pct", "skill", "target",
        "mean_width_pct", "calls", "hits", "hit_rate",
        "neutral_n", "neutral_right", "neutral_rate",
        "brier", "bins", "class", "bin", "stated",
        "realized", "mean_stated", "realized_rate",
        "precision", "recall", "fav_mae_usd", "adv_mae_usd",
        "median", "high", "low", "mae_ratio", "reading",
        "dir_calls", "dir_hit_rate", "interval_n",
        "window", "state", "segment", "firm", "checks",
        "fails", "unmeasured", "ok", "value", "leader",
        "contested", "runner_up", "holdout_frac",
        "report_min_n", "verdict_min_n", "coverage_tol",
        "ece_max", "direction_min_hit", "point_skill_max",
        "large_call_p", "session", "volatility",
        "dominant_side", "asia", "london", "new_york",
        "off_hours", "calm", "mid", "storm", "up-dominant",
        "dn-dominant", "up", "dn", "neutral", "ece",
        "point_skill"}

    def walk(value, depth, key=None):
        if depth > 12:
            return False
        if type(value) is dict:
            for k, v in value.items():
                if type(k) is not str or not (
                        k in keys
                        or _re.fullmatch(
                            r"(12|24|72|168|360)"
                            r"(\|(f1-empirical|f2-trained))?", k)):
                    return False
                if not walk(v, depth + 1, k):
                    return False
            return True
        if type(value) in (list, tuple):
            return all(walk(v, depth + 1, key)
                       for v in value)
        if type(value) is str:
            # Note/date dress (round10): a secret appended
            # to the producer note or behind a date prefix
            # rendered verbatim.  The note is the producer's
            # exact sentence; a date string is a strict
            # stamp in the boundary slot only.
            if key == "note" and depth == 1:
                return value == _producer_note()
            if key == "holdout_boundary":
                return bool(_re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}"
                    r"(:\d{2}(\.\d+)?)?"
                    r"(\+00:00|Z)?)?", value))
            return value in vocab or bool(_re.fullmatch(
                r"\d\.\d-\d\.\d", value))
        if type(value) is bool or value is None:
            return True
        if type(value) in (int, float):
            return not (type(value) is int
                        and value.bit_length() > 60) \
                and math.isfinite(float(value)) \
                and abs(float(value)) <= 1e12
        return False

    return walk(result, 0)


def render_markdown(result: dict[str, Any]) -> str:
    """Plain language first (the owner's rule), tables after."""
    if not _render_shape_ok(result):
        return ("# Forecast — F3 acceptance battery\n\n"
                "There is not enough resolved forecast "
                "history yet for any horizon × method cell "
                "to carry a verdict — the journal needs more "
                "reconciled forecasts before any number here "
                "would be honest.\n")
    cov = result["coverage"]
    cells = result["cells"]
    lines = ["# Forecast — F3 acceptance battery", ""]
    if result["overall"] == "insufficient_data":
        lines.append(
            "There is not enough resolved forecast history "
            "yet for any horizon × method cell to carry a "
            "verdict — the journal needs more reconciled "
            "forecasts before any number here would be honest. "
            "What exists is counted below, unscored where it "
            "must be.")
    else:
        within = sum(1 for c in cells.values()
                     if c["verdict"]["state"] == "within_band")
        outside = sum(1 for c in cells.values()
                      if c["verdict"]["state"] == "outside_band")
        lines.append(
            f"Measured over {cov['scored_rows']} scored "
            f"forecast-horizons from {cov['bars_reconciled']} "
            f"reconciled bars: {within} cell(s) within their "
            f"stated bands, {outside} outside. Head-to-head, "
            "by point skill then coverage distance then ECE:")
        for h, hh in sorted(result["head_to_head"].items(),
                            key=lambda kv: int(kv[0])):
            tag = tag_for(int(h))
            if hh["leader"] is None:
                lines.append(f"- {tag}: no method has evidence "
                             "yet.")
            elif hh["contested"]:
                lines.append(
                    f"- {tag}: **{hh['leader']}** leads "
                    f"{hh['runner_up']}.")
            else:
                lines.append(
                    f"- {tag}: only {hh['leader']} has "
                    "evidence.")
    lines += [
        "",
        f"Journal: {result['journal_records']} records "
        f"({result['malformed_lines']} torn lines skipped) · "
        f"{cov['forecast_records']} forecast records, "
        f"{cov['bars_with_outlook']} bars with outlooks, "
        f"{cov['horizons_unresolved']} answered horizons "
        "without a realized outcome (pending or unmeasurable).",
        "",
        "## Verdicts (per horizon × method)",
        "",
    ]
    if cells:
        for key in sorted(cells, key=lambda k: (int(k.split("|")[0]),
                                                k)):
            lines.append(_verdict_line(cells[key]))
    else:
        lines.append("- no scored cells — see the counts above.")
    lines += ["", "## Detail", ""]
    for key in sorted(cells, key=lambda k: (int(k.split("|")[0]),
                                            k)):
        lines += _cell_detail(cells[key])
        lines.append("")
    split_blocks = [b for key in sorted(cells)
                    for b in [_split_lines(cells[key])] if b]
    if split_blocks:
        lines += ["## Regime splits", ""]
        for block in split_blocks:
            lines += block
            lines.append("")
    lines.append(f"*{result['note']}*")
    return "\n".join(lines)
