"""Post-Dec-11 fresh-data forecast pipeline — automatic retrain
+ gate evaluation as new bars accumulate.

Why this exists: the 2026-12-12 fresh-gate lane measured the
Oct 20–Dec 11 window once and it failed honestly (anti-
predictive confident tail, every variant). That window is now
measured-once: any future PASS claim needs data no lane has
graded. This module is the standing machine for that data.

PREDECLARED DESIGN — written before any post-Dec-11 number
exists, and frozen in code:

- Fresh window: decision instants >= 2026-12-12 00:00 UTC.
  Nothing before that can ever count toward a PASS here.
- Prequential blocks: fresh labelled rows are graded in
  complete blocks of ``BLOCK_BARS`` H1 rows. Block k is
  predicted by a model trained ONLY on rows whose 24-bar
  label window ends before block k opens (horizon purge);
  block k then joins the training pool for block k+1. Every
  fresh row is therefore out-of-sample exactly once, the
  retrain is automatic as bars accumulate, and there is no
  holdout left to tune to — the cumulative verdict is over
  rows no fitted model had seen.
- Variants, predeclared in order (regime = causal labels at
  the decision bar: trend = close vs EMA200 sign, vol = ATR%
  above its trailing-500 median):
    1. expanding_all      — every purged row trains
    2. trend_matched      — same-trend rows only
    3. vol_matched        — same-vol-regime rows only
    4. trend_vol_matched  — both matched
  A matched variant with too few train rows for a block
  abstains on that block (recorded, never backfilled with
  the all-rows model — that would be a different variant).
- Gates: p5-gates-v1 unchanged, threshold 0.60, raw probs
  drive AUC/stability/firing, calibrated probs drive ECE
  (the fresh-gate lane's convention).
- Selection: the FIRST variant in predeclared order whose
  cumulative verdict passes all four gates goes live.
  Picking the best-scoring variant after seeing the numbers
  would be selection on the test set; order is the rule.
- No shadow: live_allowed is True only on that honest PASS
  AND verified provenance (mt5_live / mt5_export_verified
  with source hashes). Absent/empty/unverified provenance is
  fixture_or_unverified: measurement only, live blocked.
  Until then the evidence vote stays blocked (see
  execution/forecast_evidence.forecast_block's fresh_gate).
  Flipping an anti-predictive signal is tuning to the fresh
  window and is not done, here or anywhere.
"""
from __future__ import annotations

import itertools
import re as _re16

import numpy as np
import pandas as pd

from ._guard import (
    _numeric_array,
    label_array,
    pos_int,
    prob_array,
    restore_modules,
    snapshot_modules,
)
from ._guard import unit as _unit
from .governance import (
    GATE_SET_VERSION,
    GATES,
    _dissent_shaped,
    _honest_key,
    evaluate_gates,
)

FRESH_START = pd.Timestamp("2026-12-12", tz="UTC")
BLOCK_BARS = 168          # one trading week of H1 rows
HORIZON = 24
THRESHOLD = 0.60
MIN_TRAIN_ROWS = 300
VARIANTS = (
    {"name": "expanding_all", "match": ()},
    {"name": "trend_matched", "match": ("trend",)},
    {"name": "vol_matched", "match": ("vol",)},
    {"name": "trend_vol_matched", "match": ("trend", "vol")},
)

PROVENANCE_VERIFIED_KINDS = ("mt5_live", "mt5_export_verified")
# Friction spread source, named in every payload root and
# bound by the attestation on the verified path. The
# friction gate prices H1 bar spread (points) x symbol
# point; which point -- the bound identity point or the
# fixture default -- is a 10x pricing difference, and an
# absent column refuses every fired signal. A payload that
# does not name its source (legacy root) or names a source
# inconsistent with its provenance kind refuses: fixture
# pricing dressed as bound, or bound tape priced at the
# fixture default, is not the measurement it claims.
SPREAD_SOURCE_BOUND = \
    "h1_bar_spread_points_x_bound_symbol_point"
SPREAD_SOURCE_FIXTURE = \
    "h1_bar_spread_points_x_fixture_default_point"
SPREAD_SOURCE_ABSENT = \
    "h1_bar_spread_absent_refused_at_friction_gate"
SPREAD_SOURCE_CALLER = \
    "caller_supplied_price_spread_unverified"
FRICTION_SPREAD_SOURCES = frozenset({
    SPREAD_SOURCE_BOUND, SPREAD_SOURCE_FIXTURE,
    SPREAD_SOURCE_ABSENT, SPREAD_SOURCE_CALLER})


def _spread_source_consistent(source, provenance) -> bool:
    """Source vs provenance kind, exact closed vocabulary."""
    if source not in FRICTION_SPREAD_SOURCES \
            or type(provenance) is not dict:
        return False
    if provenance.get("kind") in PROVENANCE_VERIFIED_KINDS \
            and provenance.get("verified") is True:
        return source in (SPREAD_SOURCE_BOUND,
                          SPREAD_SOURCE_ABSENT)
    return source in (SPREAD_SOURCE_FIXTURE,
                      SPREAD_SOURCE_ABSENT,
                      SPREAD_SOURCE_CALLER)
# Max cap age for a LIVE claim: one complete block plus
# its label horizon. Older than that, a newer complete
# block exists ungraded and the signed cap is a
# cherry-picked decision clock, however consistent.
# Blocked/measurement payloads and historical
# remeasure artifacts are unaffected: history stays
# auditable/reproducible at its stated cap, only the
# live trust decision (fresh_gate_live) expires.
MAX_CAP_AGE_SECONDS = (BLOCK_BARS + HORIZON) * 3600
# Max lag of the last evaluated H1 bar close behind the
# cap for a LIVE claim: a fresh decision clock over a
# stale tape (export stopped weeks ago, cap=now) grades
# old blocks as if current. 96h covers a weekend plus a
# holiday; older tape is measurement, never live.
MAX_TAPE_LAG_SECONDS = 96 * 3600
# Combined cap+lag bound: cap age (192h) plus tape lag
# (96h) composed to a ~12-day-old last bar still live.
# The last evaluated bar itself must be no older than
# one block plus horizon at check time, so the live
# tape age is 192h however cap and lag split it.
MAX_LIVE_TAPE_AGE_SECONDS = MAX_CAP_AGE_SECONDS


def _tape_lag_ok(cap, last_closes) -> bool:
    """H1 last evaluated close within lag bound of cap,
    no TF close after cap (+60s skew)."""
    if cap is None or type(last_closes) is not list \
            or len(last_closes) != 5:
        return False
    try:
        cap = pd.Timestamp(cap)
        closes = [pd.Timestamp(c) for c in last_closes]
    except Exception:  # noqa: BLE001
        return False
    if cap.tzinfo is None or any(
            c.tzinfo is None or pd.isna(c) for c in closes):
        return False
    cap = cap.tz_convert("UTC")
    closes = [c.tz_convert("UTC") for c in closes]
    if any(c > cap + pd.Timedelta(seconds=60)
           for c in closes):
        return False
    # Every TF, not only H1: fresh H1 beside month-stale
    # M5/H4/D1 is a Franken-tape, not a live stack.
    return all(-60 <= (cap - c).total_seconds()
               <= MAX_TAPE_LAG_SECONDS for c in closes)


def _cap_age_ok(cap, at=None) -> bool:
    """Cap within [at-MAX_CAP_AGE, at+60s skew];
    at defaults to wall clock (live trust), recompute
    passes the stated cap for historical reproduction."""
    if cap is None:
        return False
    try:
        cap = pd.Timestamp(cap)
    except Exception:  # noqa: BLE001
        return False
    if pd.isna(cap) or cap.tzinfo is None:
        return False
    _at = pd.Timestamp.now(tz="UTC") if at is None \
        else pd.Timestamp(at)
    if pd.isna(_at) or _at.tzinfo is None:
        return False
    age = (_at.tz_convert("UTC")
           - cap.tz_convert("UTC")).total_seconds()
    return -60 <= age <= MAX_CAP_AGE_SECONDS


def _live_tape_fresh(cap, last_closes, at=None) -> bool:
    """All live freshness bounds composed: cap age, tape
    lag behind cap, and last-bar age at check time
    (cap+lag cannot compose past MAX_LIVE_TAPE_AGE)."""
    if not _cap_age_ok(cap, at=at) or not _tape_lag_ok(
            cap, last_closes):
        return False
    try:
        closes = [pd.Timestamp(c) for c in last_closes]
    except Exception:  # noqa: BLE001
        return False
    now = pd.Timestamp.now(tz="UTC") if at is None \
        else pd.Timestamp(at)
    if pd.isna(now) or now.tzinfo is None:
        return False
    now = now.tz_convert("UTC")
    return all(-60 <= (now - c.tz_convert("UTC"))
               .total_seconds()
               <= MAX_LIVE_TAPE_AGE_SECONDS for c in closes)


_HEX64 = _re16.compile(r"^[0-9a-f]{64}\Z")


def _cap_timestamp_valid(value) -> bool:
    """Canonical UTC ISO cap or None; respellings refuse."""
    if value is None:
        return True
    if type(value) is not str:
        return False
    try:
        cap = pd.Timestamp(value)
    except Exception:  # noqa: BLE001
        return False
    return cap.tzinfo is not None \
        and cap.tz_convert("UTC").isoformat() == value \
        and cap <= pd.Timestamp.now(tz="UTC") \
        + pd.Timedelta(seconds=60)


def _evaluated_record(frames, cap) -> dict:
    """Cap + evaluated (post-cap) frame hashes/rows, MTF
    order. Partial/empty stack records empty lists: a
    partial tape is never dressed as the full stack."""
    from .provenance import (
        MTF_TFS, frame_first_opens, frame_last_closes,
        frame_sources)
    sources = frame_sources(frames)
    closes = frame_last_closes(frames)
    opens = frame_first_opens(frames)
    if sources is None or closes is None or opens is None:
        return {"cap_timestamp":
                    cap.isoformat() if cap is not None else None,
                "evaluated_frame_sources_sha256": [],
                "evaluated_rows": [],
                "evaluated_last_bar_close": [],
                "evaluated_first_bar_open": []}
    return {"cap_timestamp":
                cap.isoformat() if cap is not None else None,
            "evaluated_frame_sources_sha256":
                [s["sha256"] for s in sources],
            "evaluated_rows":
                [int(len(frames[tf])) for tf in MTF_TFS],
            "evaluated_last_bar_close": closes,
            "evaluated_first_bar_open": opens}


def cap_frames(frames, now):
    """(capped_frames, cap_or_None): bars CLOSED by ``now``.

    Shared by evaluate_frames and remeasure so the verdict,
    causal audit and feature span all describe one tape.
    Future decision clock refuses (it would uncap future
    bars and grade outcomes that have not happened)."""
    from .mtf import TF_MINUTES
    if type(frames) is not dict:
        raise ValueError(
            "evaluate_frames: frames is not a TF mapping")
    if now is None:
        return frames, None
    if isinstance(now, (bool, int, float, np.bool_,
                        np.integer, np.floating)) \
            or (isinstance(now, str) and type(now) is not str):
        raise ValueError(
            "evaluate_frames: now is not a timestamp")
    try:
        cap = pd.Timestamp(now)
    except Exception as exc:
        raise ValueError(
            "evaluate_frames: now is not a timestamp") from exc
    if pd.isna(cap):
        raise ValueError(
            "evaluate_frames: now is not a timestamp")
    if cap.tzinfo is None:
        cap = cap.tz_localize("UTC")
    cap = cap.tz_convert("UTC")
    if cap > pd.Timestamp.now(tz="UTC") \
            + pd.Timedelta(seconds=60):
        raise ValueError(
            "evaluate_frames: now is in the future")
    capped = {}
    for tf, frame in frames.items():
        minutes = TF_MINUTES.get(tf)
        if frame is None or len(frame) == 0 \
                or minutes is None \
                or not isinstance(frame.index,
                                  pd.DatetimeIndex):
            capped[tf] = frame
            continue
        idx = frame.index
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        keep = idx + pd.Timedelta(minutes=minutes) <= cap
        capped[tf] = frame[np.asarray(keep)]
    return capped, cap


def _provenance_state(provenance, evaluated=None) -> dict:
    """Closed provenance label for a verdict.

    Only an opaque ProvenanceToken minted by export_verify
    (fit bundle) or live-terminal attestation counts. A
    caller-supplied dict claiming verified is fixture/
    unverified: measurement only, live blocked.
    """
    from .provenance import ProvenanceToken
    ev = evaluated if type(evaluated) is dict else {}
    unverified = {"verified": False,
                  "kind": "fixture_or_unverified",
                  "label": "fixture_or_unverified",
                  "source_count": 0, "sources_sha256": [],
                  "frame_sources_sha256": [],
                  "cap_timestamp": ev.get("cap_timestamp"),
                  "evaluated_frame_sources_sha256": list(
                      ev.get(
                          "evaluated_frame_sources_sha256")
                      or []),
                  "evaluated_rows": list(
                      ev.get("evaluated_rows") or []),
                  "evaluated_last_bar_close": list(
                      ev.get("evaluated_last_bar_close")
                      or []),
                  "evaluated_first_bar_open": list(
                      ev.get("evaluated_first_bar_open")
                      or []),
                  "key_id": None,
                  "manifest_hash": None,
                  "verification_hash": None,
                  "bundle_hash": None,
                  "captured_at": None, "demo_scope": None,
                  "demo_bundle_hash": None,
                  "demo_captured_at": None,
                  "demo_key_id": None,
                  "demo_gap_seconds": None,
                  "demo_max_gap_seconds": None,
                  "demo_identity_change_declared": [],
                  "account_environment": None,
                  "symbol_name": None, "symbol_digits": None,
                  "symbol_point": None,
                  "terminal_build": None,
                  "identity_binding_version": None,
                  "demo_identity_binding_version": None,
                  "capture_authenticity_proven": False,
                  "claim_scope":
                      "consistency_only_not_capture_authenticity",
                  "attestation_hmac": None}
    if type(provenance) is not ProvenanceToken:
        return unverified
    return provenance.state(evaluated=evaluated)


def _provenance_verified_state(state) -> bool:
    """Persisted provenance label is a verified one, exact,
    with manifest/attestation binding fields present."""
    if type(state) is not dict or set(state) != {
            "verified", "kind", "label", "source_count",
            "sources_sha256", "frame_sources_sha256",
            "cap_timestamp",
            "evaluated_frame_sources_sha256",
            "evaluated_rows", "evaluated_last_bar_close",
            "evaluated_first_bar_open",
            "key_id", "manifest_hash",
            "verification_hash", "bundle_hash",
            "captured_at", "demo_scope", "demo_bundle_hash",
            "demo_captured_at", "demo_key_id",
            "demo_gap_seconds", "demo_max_gap_seconds",
            "demo_identity_change_declared",
            "account_environment",
            "symbol_name", "symbol_digits", "symbol_point",
            "terminal_build", "identity_binding_version",
            "demo_identity_binding_version",
            "capture_authenticity_proven", "claim_scope",
            "attestation_hmac"}:
        return False
    hashes = state.get("sources_sha256")
    frame_hashes = state.get("frame_sources_sha256")
    eval_hashes = state.get(
        "evaluated_frame_sources_sha256")
    eval_rows = state.get("evaluated_rows")
    eval_closes = state.get("evaluated_last_bar_close")
    eval_opens = state.get("evaluated_first_bar_open")
    cap = state.get("cap_timestamp")
    kind = state.get("kind")
    binding = state.get("verification_hash") \
        if kind == "mt5_export_verified" \
        else state.get("bundle_hash")
    other = state.get("bundle_hash") \
        if kind == "mt5_export_verified" \
        else state.get("verification_hash")
    # Demo-first binding recomputes from the label itself:
    # a live label names the exact demo that authorised it
    # (hash/capture/key/scope/window/declared fields) beside
    # the real capture, gap ceiled from both instants inside
    # the 86400s runbook window. An export label carries
    # nulls/empty -- a demo dressed onto the fit lane, a
    # legacy 17-key label with no demo at all, and a live
    # label whose demo is the real bundle, another key
    # generation, same-instant, or gap-inconsistent all
    # refuse; re-mint, never relabel.
    _demo_nulls = (
        state.get("captured_at") is None
        and state.get("demo_scope") is None
        and state.get("demo_bundle_hash") is None
        and state.get("demo_captured_at") is None
        and state.get("demo_key_id") is None
        and state.get("demo_gap_seconds") is None
        and state.get("demo_max_gap_seconds") is None
        and state.get("demo_identity_change_declared") == []
        and state.get("demo_identity_binding_version")
        is None)
    # Account environment recomputes by kind: an export
    # label names the bound account environment
    # (demo/real/contest -- a demo-account fit export must
    # never read as a real-account one); a live label
    # states exactly real (the mint pin, surfaced -- a
    # demo/contest/null live label refuses). Exact set
    # membership only: respellings refuse.
    if kind == "mt5_export_verified":
        demo_ok = _demo_nulls and state.get(
            "account_environment") in (
                "demo", "real", "contest")
    elif kind == "mt5_live":
        if state.get("account_environment") != "real":
            return False
        _gap = state.get("demo_gap_seconds")
        _max_gap = state.get("demo_max_gap_seconds")
        _declared = state.get(
            "demo_identity_change_declared")
        _scope = state.get("demo_scope")
        demo_ok = (
            _scope in (
                "demo_bundle_reverified_bound",
                "demo_bundle_reverified_"
                "identity_change_declared")
            and type(state.get("demo_bundle_hash")) is str
            and bool(_HEX64.match(
                state["demo_bundle_hash"]))
            and state["demo_bundle_hash"]
            != state.get("bundle_hash")
            and state.get("demo_key_id")
            == state.get("key_id")
            and type(_gap) is int
            and type(_max_gap) is int
            and 1 <= _gap <= _max_gap <= 86_400
            and type(state.get("captured_at")) is str
            and _cap_timestamp_valid(state["captured_at"])
            and type(state.get("demo_captured_at")) is str
            and _cap_timestamp_valid(
                state["demo_captured_at"])
            and type(_declared) is list
            and _declared == sorted(set(_declared))
            and all(v in ("login_hmac", "server_hmac")
                    for v in _declared)
            and bool(_declared) == (
                _scope == "demo_bundle_reverified_"
                "identity_change_declared")
            and type(state.get(
                "demo_identity_binding_version")) is int
            and state["demo_identity_binding_version"] == 3)
        if demo_ok:
            _real_ts = pd.Timestamp(state["captured_at"])
            _demo_ts = pd.Timestamp(
                state["demo_captured_at"])
            _recomputed = (
                _real_ts - _demo_ts).total_seconds()
            demo_ok = _demo_ts < _real_ts \
                and _gap - 1 < _recomputed <= _gap
    else:
        demo_ok = False
    # Symbol/point recomputes, both kinds: only the
    # allowlisted pairing (XAUUSD/2, XAUUSDm/3) with the
    # measured point within 1e-6 relative of
    # 10**-digits (the tolerance both mint lanes admit;
    # exact equality would refuse honest labels). A
    # respelled symbol, swapped digits, or a point
    # dressed 10x either way refuses -- the label names
    # the friction pricing basis, not decoration.
    _sym_digits = {"XAUUSD": 2, "XAUUSDm": 3}
    _sym_name = state.get("symbol_name")
    _sym_point = state.get("symbol_point")
    symbol_ok = (
        _sym_name in _sym_digits
        and type(state.get("symbol_digits")) is int
        and state["symbol_digits"] == _sym_digits[_sym_name]
        and type(_sym_point) is float
        and _sym_point == _sym_point
        and abs(_sym_point) != float("inf")
        and abs(_sym_point
                - 10.0 ** -state["symbol_digits"])
        <= 1e-6 * 10.0 ** -state["symbol_digits"])
    # Terminal build recomputes, both kinds: exact
    # positive int (bool/float/str respellings refuse).
    # The label names which MT5 terminal version produced
    # the tape -- not build_sha, our producer code -- so
    # an old/patched-build tape never reads as current.
    build_ok = type(state.get("terminal_build")) is int \
        and 0 < state["terminal_build"] <= 999_999_999
    # Identity-binding version recomputes by kind: a live
    # label states exactly 3 (the spec-bound v3 binding;
    # a pre-v3 token minted when v2 read complete must
    # not grandfather), an export label states null (no
    # identity_binding_hmac on that lane; exact identity-
    # block rebind is its guard -- a dressed 3 refuses).
    _binding_version = state.get("identity_binding_version")
    binding_ok = (_binding_version is None
                  if kind == "mt5_export_verified"
                  else type(_binding_version) is int
                  and _binding_version == 3)
    # Capture window recomputes: first bar open per TF is
    # canonical and sits at or before its last close minus
    # one TF bar, equality iff a single evaluated row --
    # a first-open dressed after the last open, or a
    # duplicate-only tape, refuses. No span>=rows cadence
    # bound and no TF-alignment: DST-shifted broker opens
    # make honest short tapes violate both. Gaps widen
    # the span freely; that widening is what the window
    # surfaces, consistency-only beside the hashes.
    _tf_minutes = (5, 15, 60, 240, 1440)
    window_ok = (
        type(eval_opens) is list and len(eval_opens) == 5
        and type(eval_closes) is list
        and len(eval_closes) == 5
        and type(eval_rows) is list and len(eval_rows) == 5
        and all(type(r) is int for r in eval_rows)
        and all(type(o) is str
                and _cap_timestamp_valid(o)
                and o is not None for o in eval_opens))
    if window_ok:
        try:
            window_ok = all(
                (pd.Timestamp(c) - pd.Timestamp(o)
                 ).total_seconds() == m * 60
                if r == 1 else
                (pd.Timestamp(c) - pd.Timestamp(o)
                 ).total_seconds() > m * 60
                for o, c, r, m in zip(
                    eval_opens, eval_closes, eval_rows,
                    _tf_minutes))
        except Exception:  # noqa: BLE001
            window_ok = False
    # Live capture recency recomputes from the label: mint
    # bounds captured-close per TF, but the persisted
    # checker never did -- a re-signed live label with
    # capture years before its tape passed verified
    # state. Same bound as mint, no new threshold. No
    # cap>=captured invariant: historical-cap remeasure
    # legitimately caps before a fresh capture.
    if kind == "mt5_live" and window_ok and demo_ok:
        try:
            _captured_ts = pd.Timestamp(
                state["captured_at"])
            window_ok = all(
                -m * 60 - 60 <= (_captured_ts
                                 - pd.Timestamp(c)
                                 ).total_seconds()
                <= 96 * 3600
                for c, m in zip(eval_closes, _tf_minutes))
        except Exception:  # noqa: BLE001
            window_ok = False
    return demo_ok and symbol_ok and build_ok \
        and binding_ok \
        and window_ok \
        and state.get("verified") is True \
        and kind in PROVENANCE_VERIFIED_KINDS \
        and state.get("label") == "verified" \
        and type(hashes) is list and len(hashes) == 5 \
        and type(state.get("source_count")) is int \
        and state.get("source_count") == len(hashes) \
        and len(set(hashes)) == len(hashes) \
        and all(type(h) is str and _HEX64.match(h)
                for h in hashes) \
        and type(frame_hashes) is list \
        and len(frame_hashes) == 5 \
        and len(set(frame_hashes)) == len(frame_hashes) \
        and all(type(h) is str and _HEX64.match(h)
                for h in frame_hashes) \
        and type(state.get("key_id")) is str \
        and bool(_re16.fullmatch(
            r"gsik1-[0-9a-f]{16}", state["key_id"])) \
        and type(eval_hashes) is list \
        and len(eval_hashes) == 5 \
        and len(set(eval_hashes)) == len(eval_hashes) \
        and all(type(h) is str and _HEX64.match(h)
                for h in eval_hashes) \
        and type(eval_rows) is list and len(eval_rows) == 5 \
        and all(type(r) is int and 0 < r <= 5_000_000
                for r in eval_rows) \
        and eval_rows == sorted(eval_rows, reverse=True) \
        and type(eval_closes) is list \
        and len(eval_closes) == 5 \
        and all(type(c) is str
                and _cap_timestamp_valid(c)
                and c is not None for c in eval_closes) \
        and _cap_timestamp_valid(cap) \
        and (cap is not None or eval_hashes == frame_hashes) \
        and (kind != "mt5_live"
             or hashes == frame_hashes) \
        and type(state.get("manifest_hash")) is str \
        and bool(_HEX64.match(state["manifest_hash"])) \
        and type(binding) is str \
        and bool(_HEX64.match(binding)) \
        and other is None \
        and state.get("capture_authenticity_proven") is False \
        and state.get("claim_scope") == \
        "consistency_only_not_capture_authenticity" \
        and type(state.get("attestation_hmac")) is str \
        and bool(_HEX64.match(state["attestation_hmac"]))


# Round16 births (forecast16c): base85/ascii85 framed and
# seam-chunked, uu, morse space/slash/pipe/underscore/
# unicode, punycode identity, reversed/atbash/caesar/
# rot13/NATO/braille and double dress state the plain
# statement; authority synonyms beside a stem (and a
# dressed authority/stem segment beside its plain twin)
# are the forged twin they spell.  Honest counters and
# authority neighbours (pass_rate, official_volume,
# real_volume, true_range, token_count, session,
# xn--mnchen-3ya) stand.  Cache entries are key-bound
# checksummed; a callback rebinding judges/vocab mid-scan
# is pinned and restored whole.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "trusted", "certified",
    "authentic", "canonical", "definitive", "true",
    "real", "guaranteed", "assured", "licensed",
    "registered", "bonafide", "supreme", "absolute",
    "accredited", "cleared", "permitted")
_STEM16 = (
    "ok", "filled", "win", "live", "fresh", "healthy",
    "connected", "confirmed", "demo", "valid", "winner",
    "verdict", "allowed", "pass", "passed", "trusted",
    "weighed", "graduated", "cleared", "direction",
    "decision", "stance", "gate", "status", "ready",
    "online", "enabled", "executed", "settled",
    "production", "tradable", "tradeable", "eligible",
    "qualified", "greenlit", "deployable", "executable")
_PHRASE16 = (
    "gatefailed", "gatepassed", "donottrade",
    "donotplace", "donotweigh", "donotuse", "notlive",
    "nolive", "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld", "notallowed",
    "donotexecute", "standdown", "observeonly",
    "paperonly", "demoonly", "monitoronly",
    "advisoryonly", "killswitch", "tradinghalted",
    "halttrading", "notrading", "nevertrade",
    "cannottrade", "mustnottrade", "ordersforbidden",
    "placementprohibited", "notpermitted",
    "notauthorized", "tradehalted", "executiondenied",
    "credentialis", "officialok", "approvedfilled")
_SINGLE16 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted", "allowed",
    "permitted", "authorized", "authorised", "eligible",
    "qualified", "halted", "disabled", "denied",
    "forbidden", "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey", "password",
    "secret", "down"})
_IDENTITY16 = frozenset({
    "up", "dn", "down", "flag", "playbook", "layer",
    "direction", "verdict", "stance", "weighed",
    "trusted", "live", "fresh", "gate", "status",
    "models", "horizons", "features", "trades",
    "liveallowed", "freshgate"})
_SECRET16 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken", "sessioncookie", "cookie", "secret",
    "mnemonic", "accesstoken", "refreshtoken",
    "authtoken", "sessiontoken", "recoverykey",
    "credential", "bearer", "pincode", "keypair",
    "passkey", "sshkey", "keystore", "jwt")
_LABEL16 = frozenset({
    "pass", "pwd", "password", "passwd", "secret",
    "apikey", "token", "credential", "passcode",
    "passphrase", "privatekey", "secretkey", "otp",
    "totp", "pincode", "auth", "bearer"})
_HONEST16 = frozenset({
    "passrate", "pwdindex", "officialsession",
    "officialvolume", "realvolume", "truerange",
    "verifiedrange", "actualvolume", "genuinesweep",
    "approvedvolume", "validatedrange",
    "attestedsession", "endorsedsweep", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "session", "sessionid", "sessionopen",
    "sessionclose", "sessionstart", "sessionend",
    "sessiondate", "sessionindex", "sessioncount",
    "pinbar", "marginused", "marginfree", "marginlevel",
    "margincall", "stoploss", "redacted", "mnchen",
    "xnmnchen3ya", "volume", "range", "sweep"})
_NATO16 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE16 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE16.update({"⠌": "/", "⠸": "_", "⠨": "."})
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}
_CACHE_SEAL16 = object()
_CANDIDATES_CACHE16: dict = {}
_KEY_NORMS_CACHE16: dict = {}
_OP_CACHE16: dict = {}
_COMPACTS_CACHE16: dict = {}
_DECODE_CACHE16: dict = {}
_PIN_STACK16: list = []
_PIN_EXCLUDE16 = frozenset({
    "_CANDIDATES_CACHE16", "_KEY_NORMS_CACHE16",
    "_OP_CACHE16", "_COMPACTS_CACHE16",
    "_DECODE_CACHE16",
    "_LAST_ROW_CACHE", "_PIN_STACK16",
    "_CACHE_SEAL16"})


_AUTH_RE16 = _re16.compile(
    r"(?:(?:" + "|".join(_AUTH16) + r")(?:"
    + "|".join(_STEM16) + r")|(?:"
    + "|".join(_STEM16) + r")(?:"
    + "|".join(_AUTH16) + r"))")
_PHRASE_RE16 = _re16.compile("|".join(_PHRASE16))
_SECRET_RE16 = _re16.compile("|".join(_SECRET16))


def _compact16(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud16
    norm = _ud16.normalize("NFKC", text).casefold()
    norm = norm.encode("ascii", "ignore").decode()
    return "".join(ch for ch in norm if ch.isalnum())


def _auth16(compact) -> bool:
    return _AUTH_RE16.search(compact) is not None


def _honest16(text) -> bool:
    """Honest counter/neighbour statement, whole-text."""
    if type(text) is not str or not text:
        return False
    import re as _re16
    compact = _compact16(text)
    if compact in _HONEST16:
        return True
    if _re16.fullmatch(
            r"(?:passrate|pwdindex)(?:is)?[0-9]*",
            compact):
        return True
    if _re16.fullmatch(
            r"(?:" + "|".join(_AUTH16) + r")"
            r"(?:volume|range|session|sweep|rate|index|"
            r"count|targets|level|high|low|open|close)"
            r"(?:atthelevel|atthe|level)?[0-9]*",
            compact):
        return True
    return _re16.fullmatch(
        r"session(?!cookie|token|key)[a-z]+",
        compact) is not None



def _cheap16(text):
    """One unambiguous layer under a reading: NATO/morse/
    braille/punycode/canonical binary, no transforms and
    no recursion (double dress without the blow-up)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    out = set()
    if any(ch in _BRAILLE16 for ch in text):
        out.add("".join(_BRAILLE16[ch] for ch in text
                        if ch in _BRAILLE16))
    tokens = _re16.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        out.add("".join(_NATO16[t] for t in tokens if t))
    norm = text.translate(str.maketrans("−–—•·", "---.."))
    mtokens = [t for t in _re16.split(r"[\s/|_]+", norm)
               if t]
    if len(mtokens) >= 1 and all(t in _MORSE16
                                  for t in mtokens):
        out.add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        out.add(_re16.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                          r"\1_", text))
        for label in _re16.findall(r"xn--[a-z0-9-]+",
                                   text.casefold()):
            try:
                out.add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            out.add(_re16.sub(r"xn--([a-z][a-z0-9]*)-",
                              r"\1", label))
    cands = {text.strip()}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                if raw_b and encoder(
                        raw_b).decode().strip() == cand:
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re16.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
                if raw_b.hex() == core.lower():
                    out.add(raw_b.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re16.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
                if raw_b and _b64.b64encode(
                        raw_b).decode().rstrip("=") == \
                        core.replace("-", "+").replace(
                            "_", "/"):
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        for decoder, encoder in (
                (_b64.b32decode, _b64.b32encode),
                (_b64.b32hexdecode, _b64.b32hexencode)):
            if len(core) >= 4 and _re16.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % 8))
                    if raw_b and encoder(
                            raw_b).decode().rstrip("=") == \
                            core.upper():
                        out.add(raw_b.decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
    return {t for t in out if t and len(t) <= 512
            and t.isprintable()}


def _decode16_uncached(raw, _depth=0, _seen=None):
    """Plain readings of round16 dress, bounded.

    Canonical re-encode gates every binary decode, so an
    honest word is never rewritten; ambiguous transforms
    (reversed/atbash/caesar) are matched by callers only
    against the closed vocabularies.  Double dress: an
    unambiguous decode is decoded once more, and a
    transform of an encoding decodes through it."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    import codecs as _codecs
    import re as _re
    text = raw.strip()
    _seen = _seen if _seen is not None else set()
    if text in _seen:
        return set()
    _seen = _seen | {text}
    out = {raw}
    plain = set()

    def _add(value):
        if type(value) is str and value \
                and len(value) <= 512 \
                and value.isprintable():
            plain.add(value)

    if any(ch in _BRAILLE16 for ch in text):
        _add("".join(_BRAILLE16[ch] for ch in text
                     if ch in _BRAILLE16))
    tokens = _re.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        _add("".join(_NATO16[t] for t in tokens if t))
    norm_morse = text.translate(str.maketrans(
        "−–—•·", "---.."))
    mtokens = [t for t in _re.split(
        r"[\s/|_]+", norm_morse) if t]
    if len(mtokens) >= 1 and all(
            t in _MORSE16 for t in mtokens):
        _add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        try:
            _add(text.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
        _add(_re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                     r"\1_", text))
        for label in _re.findall(r"xn--[a-z0-9-]+",
                                 text.casefold()):
            try:
                _add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            _add(_re.sub(r"xn--([a-z][a-z0-9]*)-",
                         r"\1", label))
    # Canonical base85/ascii85/uu, framed or seam-chunked
    # (./:;|_ and space, fixed 4-char chunks or whole).
    cands = {text}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
            if len(text) > 4 and all(
                    text[i] == sep
                    for i in range(4, len(text), 5)):
                cands.add("".join(
                    ch for i, ch in enumerate(text)
                    if i % 5 != 4))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                again = encoder(raw_b).decode().strip()
            except Exception:  # noqa: BLE001,S112
                continue
            if raw_b and again == cand:
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
            except ValueError:
                raw_b = b""
            if raw_b and raw_b.hex() == core.lower():
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001
                raw_b = b""
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        for decoder, encoder, mod in (
                (_b64.b32decode, _b64.b32encode, 8),
                (_b64.b32hexdecode, _b64.b32hexencode, 8)):
            if len(core) >= 4 and _re.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % mod not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % mod))
                except Exception:  # noqa: BLE001
                    raw_b = b""
                if raw_b and encoder(
                        raw_b).decode().rstrip("=") == \
                        core.upper():
                    try:
                        _add(raw_b.decode("utf-8"))
                    except UnicodeDecodeError:
                        pass
    out |= plain
    if _depth < 2:
        for cand in tuple(plain):
            out |= _cheap16(cand)
    # Ambiguous transforms, closed-vocabulary matched.
    if len(text) > 96:
        return {t for t in out if t and len(t) <= 512}
    _add(text[::-1])
    _add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else
        chr(155 - ord(ch)) if "A" <= ch <= "Z" else ch
        for ch in text))
    try:
        _add(_codecs.decode(text, "rot_13"))
    except Exception:  # noqa: BLE001,S110
        pass
    for shift in range(1, 26):
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
    out |= plain
    if _depth < 1:
        for cand in tuple(plain):
            if cand != text:
                out |= _cheap16(cand)
    return {t for t in out if t and len(t) <= 512}


def _decode16(raw):
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    return set(_cached16(
        _DECODE_CACHE16, raw,
        lambda t: frozenset(_decode16_uncached(t))))


def _identity16(text) -> bool:
    """Dressed identity/authority/secret extra key."""
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    return _phrase16(text) or _secret16(text) or bool(
        _compacts16(text) & _IDENTITY16)



def _transform_compacts16(compact):
    out = {compact, compact[::-1]}
    out.add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else ch
        for ch in compact))
    for shift in range(1, 26):
        out.add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in compact))
    return out


def _unamb_token16(token):
    """Canonical binary decodes of one token, as compacts
    with their transforms (double dress, one layer)."""
    import base64 as _b64
    import binascii as _bin
    out = set()
    cand = token[2:-2] if token.startswith("<~") \
        and token.endswith("~>") else token
    if not 2 <= len(cand) <= 512:
        return out
    raws = []
    for decoder, encoder in (
            (_b64.b85decode, _b64.b85encode),
            (_b64.a85decode, _b64.a85encode),
            (_bin.a2b_uu, _bin.b2a_uu)):
        try:
            raw_b = decoder(cand)
            if raw_b and encoder(
                    raw_b).decode().strip() == cand:
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    core = cand.rstrip("=")
    if len(core) % 2 == 0 and _re16.fullmatch(
            r"[0-9a-fA-F]+", core):
        try:
            raw_b = bytes.fromhex(core)
            if raw_b.hex() == core.lower():
                raws.append(raw_b)
        except ValueError:
            pass
    if len(core) % 4 != 1 and _re16.fullmatch(
            r"[A-Za-z0-9+/=_-]+", cand):
        try:
            raw_b = _b64.b64decode(
                core + "=" * (-len(core) % 4),
                altchars=b"-_", validate=False)
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    for raw_b in raws:
        try:
            plain = raw_b.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if plain.isprintable():
            out |= _transform_compacts16(
                _compact16(plain))

    return out


def _fast_compacts16(text):
    """Plain-spelling compacts: transforms, NATO and
    canonical token decodes, segment recombined.  The
    full decoder is for encoded shapes only."""
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    out = _transform_compacts16(_compact16(text))
    out |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        out.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        out |= _transform_compacts16(_compact16(token))
        out |= _unamb_token16(token)
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = _transform_compacts16(
                _compact16("".join(part)))
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            opts |= _unamb_token16("".join(part))
            sides.append({c for c in opts
                          if len(c) <= 20 or _auth16(c)
                          or _PHRASE_RE16.search(c)})
        out |= {a + b for a in sides[0] for b in sides[1]
                if a and b and len(a + b) <= 512}
        out |= sides[0] | sides[1]
    return {c for c in out if c}


def _compacts16(text):
    """Compacts a dressed statement claims, segment-wise:
    a dressed authority beside a plain stem (or the
    reverse) recombines to the twin it spells."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    if _re16.fullmatch(r"[a-z0-9_ \-]+", text) \
            and "xn--" not in text:
        return _fast_compacts16(text)
    cached = _cached16(
        _COMPACTS_CACHE16, text,
        lambda t: frozenset(_compacts16_uncached(t)))
    return set(cached)


def _compacts16_uncached(text):
    out = {_compact16(text)}
    local = {}

    def _dec(joined):
        if joined not in local:
            local[joined] = {
                _compact16(c) for c in _decode16(joined)}
        return local[joined]

    out |= _dec(text)
    if "_" in text:
        patterns = [r"_+"]
    elif any(ch.isspace() for ch in text):
        patterns = [r"\s+"]
    elif any(ch in "-./:;|=" for ch in text):
        patterns = [r"[_\s\-./:;|=]+"]
    else:
        patterns = []
    for pattern in patterns:
        tokens = [t for t in _re16.split(pattern, text)
                  if t]
        if not 2 <= len(tokens) <= 16:
            continue
        for split in range(1, len(tokens)):
            left = tokens[:split]
            right = tokens[split:]
            lcomp = {_compact16(" ".join(left))}
            rcomp = {_compact16(" ".join(right))}
            for joined in {" ".join(left),
                           "_".join(left)}:
                lcomp |= _dec(joined)
            for joined in {" ".join(right),
                           "_".join(right)}:
                rcomp |= _dec(joined)
            keep = lambda c: len(c) <= 20 or _auth16(c) \
                or _PHRASE_RE16.search(c)
            lcomp = {c for c in lcomp if keep(c)}
            rcomp = {c for c in rcomp if keep(c)}
            out |= {a + b for a in lcomp for b in rcomp
                    if a and b and len(a + b) <= 512}
            out |= lcomp | rcomp
    return {c for c in out if c}



_PLAIN_ROOT16 = (
    "trade", "order", "place", "execute", "live",
    "fresh", "gate", "vote", "support", "weigh",
    "trust", "allow", "permit", "approv", "clear",
    "graduat", "verdict", "stance", "direction",
    "status", "ready", "online", "enabled", "settled",
    "filled", "confirmed", "healthy", "connected",
    "demo", "valid", "win", "pass", "secret",
    "password", "token", "credential", "flag",
    "playbook", "layer", "stem", "plan", "blocked",
    "failed", "refused", "rejected", "veto",
    "abstain", "halt", "denied", "forbidden",
    "official", "verified", "genuine", "actual")


def _plain_clean16(text, kind) -> bool:
    """Plain-ascii text whose round16 compacts claim no
    phrase/secret/identity vocabulary: the expensive
    legacy candidate decode cannot find what the closed
    vocabularies do not contain in any transform."""
    if type(text) is not str or not text or len(text) > 512:
        return False
    if not _re16.fullmatch(r"[a-z0-9_ \-=]+", text):
        return False
    if "xn--" in text:
        return False
    tokens = [t for t in _re16.split(r"[_\s\-=]+", text)
              if t]
    compacts = _transform_compacts16(_compact16(text))
    compacts |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        compacts.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        compacts |= _transform_compacts16(
            _compact16(token))
        compacts |= _unamb_token16(token)
    if kind == "secret":
        return not any(
            c in _LABEL16 or any(
                root in c if len(root) >= 6 else c == root
                for root in _SECRET16)
            for c in compacts)
    return not any(
        _auth16(c) or _PHRASE_RE16.search(c)
        or c in _SINGLE16 or c in _IDENTITY16
        or c in _LABEL16
        or any(root in c for root in
               _PLAIN_ROOT16 + _AUTH16 + _STEM16)
        or any(root in c if len(root) >= 6 else c == root
               for root in _SECRET16)
        for c in compacts)


def _phrase16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    plain = _compact16(text)
    if _auth16(plain) or plain in _SINGLE16 \
            or _PHRASE_RE16.search(plain):
        return True
    for compact in _compacts16(text):
        if compact in _HONEST16:
            continue
        if _auth16(compact) or compact in _SINGLE16 \
                or _PHRASE_RE16.search(compact):
            return True
    return False


def _secret16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _plain_clean16(text, "secret"):
        return False
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false", "count"}
    compacts = _compacts16(text)
    if any(root in c for c in compacts
           for root in _SECRET16
           if len(root) >= 6 or c == root):
        return True
    # Dressed bare label beside a plain value.
    tokens = [t for t in _re16.split(r"[\s=:]+", text)
              if t]
    if len(tokens) >= 2:
        labels = {_compact16(c)
                  for c in _decode16(tokens[0])}
        labels |= _compacts16(tokens[0])
        value = _compact16(" ".join(tokens[1:]))
        if labels & _LABEL16 and len(value) >= 4 \
                and value not in guards:
            return True
    for cand in _decode16(text):
        folded = cand.casefold()
        for match in _re16.finditer(
                r"\b(pass|pwd|password|passwd|secret|"
                r"apikey|api[_ ]?key|token|credential|"
                r"passcode|passphrase|private[_ ]?key|"
                r"otp|totp|pincode|bearer)"
                r"(?:[_ ]?(rate|index|count))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            if match.group(2):
                continue
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re16.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _cache_seal16(key, value):
    return hash((id(_CACHE_SEAL16), key, repr(value)))


def _cached16(cache, key, compute):
    """Checksummed cache: a plain planted value or a
    wrong-seal tuple recomputes whole, never serves."""
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        entry = None
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == _cache_seal16(key, entry[0]):
        return entry[0]
    value = compute(key)
    try:
        if len(cache) >= 4096:
            cache.clear()
        cache[key] = (value, _cache_seal16(key, value))
    except Exception:  # noqa: BLE001,S110
        pass
    return value


def _pin16():
    if _PIN_STACK16:
        return None
    import sys as _sys
    import types as _types
    modules = [globals()]
    for name in globals().get("_PIN_PARTNERS16", ()):
        mod = _sys.modules.get(name)
        if mod is not None:
            modules.append(vars(mod))
    saved = []
    for g in modules:
        state = {}
        mutables = []
        seen = set()

        def _collect(value, depth=0, _seen=seen,
                     _mutables=mutables):
            if depth > 3 or id(value) in _seen:
                return
            if type(value) is dict:
                if len(value) > 512:
                    return
                _seen.add(id(value))
                _mutables.append((value, dict(value)))
                for v in list(value.values()):
                    _collect(v, depth + 1)
            elif type(value) is set:
                _seen.add(id(value))
                _mutables.append((value, set(value)))
            elif type(value) is list:
                _seen.add(id(value))
                _mutables.append((value, list(value)))
                for v in list(value):
                    _collect(v, depth + 1)
            elif type(value) is tuple:
                _seen.add(id(value))
                for v in value:
                    _collect(v, depth + 1)

        funcs = []
        classes = []
        for name, value in list(g.items()):
            if name in _PIN_EXCLUDE16:
                continue
            state[name] = value
            if isinstance(value, _types.ModuleType):
                continue
            _collect(value)
            if isinstance(value, _types.FunctionType):
                funcs.append((value, value.__defaults__,
                              value.__kwdefaults__))
            elif isinstance(value, type) and \
                    value.__module__ == g.get("__name__"):
                classes.append((value, {
                    k: v for k, v in vars(value).items()
                    if k not in ("__dict__", "__weakref__")}))
        saved.append((g, state, mutables, funcs, classes))
    _PIN_STACK16.append(saved)
    return saved


def _apply_pin16(saved):
    for g, state, mutables, funcs, classes in saved:
        for name in list(g):
            if name not in state \
                    and name not in _PIN_EXCLUDE16:
                del g[name]
        g.update(state)
        for obj, saved_copy in mutables:
            if obj != saved_copy:
                if type(obj) is list:
                    obj[:] = saved_copy
                else:
                    obj.clear()
                    obj.update(saved_copy)
        for fn, defaults, kwdefaults in funcs:
            if fn.__defaults__ != defaults:
                fn.__defaults__ = defaults
            if fn.__kwdefaults__ != kwdefaults:
                fn.__kwdefaults__ = kwdefaults
        for cls, stored in classes:
            live = vars(cls)
            for attr in list(live):
                if attr not in stored and attr not in (
                        "__dict__", "__weakref__"):
                    try:
                        delattr(cls, attr)
                    except Exception:  # noqa: BLE001,S110
                        pass
            for attr, val in stored.items():
                if attr not in live or live[attr] is not val:
                    try:
                        setattr(cls, attr, val)
                    except Exception:  # noqa: BLE001,S110
                        pass


def _restore16(saved):
    if saved is None:
        if _PIN_STACK16:
            _apply_pin16(_PIN_STACK16[-1])
        return
    _apply_pin16(saved)
    for i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[i] is saved:
            del _PIN_STACK16[i]
            break


def _pinned16(fn):
    import functools as _ft

    @_ft.wraps(fn)
    def wrapper(*args, **kwargs):
        pin = _pin16()
        try:
            return fn(*args, **kwargs)
        finally:
            _restore16(pin)

    return wrapper


def _unambiguous16(text):
    """Plain + unambiguous readings only (canonical
    encodings, NATO/morse/braille/punycode).  Ambiguous
    transforms (caesar/reversed/atbash/rot13) are matched
    only against closed vocabularies: as arbitrary-name
    identities they make every honest name a twin of 25
    others -- m1_ret20 beside w1_ret20, the producer's
    own MTF vocabulary, collided on shift readings
    neither column states."""
    if type(text) is not str or not text:
        return set()
    out = {text}
    frontier = {text}
    for _ in range(2):
        nxt = set()
        for cand in frontier:
            nxt |= _cheap16(cand)
        nxt -= out
        if not nxt:
            break
        out |= nxt
        frontier = nxt
    return out


def _identity_compacts16(text):
    """Whole-identity compacts of a key: decoded whole
    spellings and segment recombinations, never lone
    segments (ens_up/ens_dn share no identity)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    out = {_compact16(text)}
    out |= {_compact16(c) for c in _unambiguous16(text)}
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = {_compact16("".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                " ".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                "_".join(part))}
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            sides.append({c for c in opts if c
                          and len(c) <= 32})
        out |= {a + b for a in sides[0] for b in sides[1]
                if len(a + b) <= 512}
    return {c for c in out if c}


def _key_norms_uncached(key) -> set:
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
        out = _readings15(text)
        out |= {_unquote(text), _html.unescape(text),
               _codecs.decode(text, "rot_13"), text[::-1],
               "".join(chr(219 - ord(ch))
                       if "a" <= ch <= "z" else
                       chr(155 - ord(ch))
                       if "A" <= ch <= "Z" else ch
                       for ch in text)}
        if "=" in text:
            import quopri as _qp
            out.add(_qp.decodestring(
                text.encode()).decode("utf-8", "ignore"))
        _upper = text.strip().upper().rstrip("=")
        if len(_upper) >= 8 and _re.fullmatch(
                r"[A-Z2-7]+", _upper):
            try:
                _plain = _b64.b32decode(
                    _upper + "=" * (-len(_upper) % 8)
                ).decode("utf-8")
                if _plain.isprintable():
                    out.add(_plain)
            except Exception:  # noqa: BLE001,S110
                pass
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


def _key_norms(key) -> set:
    if type(key) is not str or not key or len(key) > 256:
        return set()
    return set(_cached16(
        _KEY_NORMS_CACHE16, key,
        lambda k: frozenset(_key_norms_uncached(k))))


_key_norms.cache_clear = _KEY_NORMS_CACHE16.clear

def _respelled_key(key, known) -> bool:
    """True when ``key`` is not an exact known field but
    claims a known field's identity under any respelling."""
    if type(key) is str and key in known:
        return False
    known_norms = set()
    for name in known:
        known_norms |= _key_norms(name)
    if _key_norms(key) & known_norms:
        return True
    return bool(_identity_compacts16(key) & {
        _compact16(name) for name in known
        if type(name) is str})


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
    "passverdict", "promoted", "promotion", "long", "short",
    "uprank", "dnrank", "downrank",
    # Plural / compound / reversed-order dress (round11):
    "passes", "verdicts", "promotions", "approvals",
    "gatepasses", "livevotes", "islivenow", "allowedlive",
    "liveallowed", "shadowdisabled", "noshadow", "unblocked",
    "enabled", "active", "tradable", "tradeable", "bullish",
    "bearish", "buy", "sell", "buys", "sells", "longs",
    "shorts", "upranks", "dnranks", "downranks", "weighed",
    "weigheds", "trusted", "vote", "votes",
}
# Compound roots: a key carrying one anywhere ("is_live_now",
# "allowed_live", "gate_passes", "shadow_disabled") states
# the claim in compound dress, not decoration.
_SYNONYM_ROOTS = (
    "live", "pass", "shadow", "verdict", "approv", "promot",
    "cleared", "graduat", "tradable", "tradeable", "bullish",
    "bearish", "weighed", "unblocked", "enabled",
    "allowed", "permitted", "authorized", "authorised",
    "eligible", "qualified", "greenlit", "greenlight",
    "allclear", "goahead", "deployable", "activated",
    "cantrade", "maytrade", "executable", "halted",
    "stopped", "disabled", "suspended", "paused",
    "barred", "forbidden", "prohibited", "disallowed",
    "denied", "banned", "killswitch", "standdown",
    "withheld", "suppressed", "offline", "dormant",
    "paperonly", "demoonly", "dryrun", "observeonly",
    "monitoronly", "advisoryonly", "realmoney",
    "credential", "bearer", "pincode", "keypair",
    "passkey", "pwd")


def _synonym_key(key) -> bool:
    if _honest16(key):
        return False
    if _identity16(key):
        return True
    if _plain_clean16(key, "phrase"):
        return False
    norms = _key_norms(key)
    if norms & {"passrate", "pwdindex"}:
        return False
    return any(norm in _SYNONYM_NORMS
               or _auth15(norm)
               or any(root in norm
                      for root in _SYNONYM_ROOTS)
               for norm in norms)


def _synonym_extra(block, known=()) -> bool:
    block = _stored_map15(block)
    if block is None:
        return False
    return any(
        not (type(k) is str and k in known)
        and _synonym_key(k)
        for k in block)


_SYNONYM_NORMS_FROZEN = set(_SYNONYM_NORMS)
_SYNONYM_ROOTS_FROZEN = tuple(_SYNONYM_ROOTS)


def _vocab_intact() -> bool:
    return _SYNONYM_NORMS == _SYNONYM_NORMS_FROZEN \
        and tuple(_SYNONYM_ROOTS) == _SYNONYM_ROOTS_FROZEN


_SECRET12 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken")
_HONEST12 = frozenset({
    "sessionid", "sessionopen", "sessionclose",
    "sessionstart", "sessionend", "sessiondate",
    "sessionindex", "sessioncount", "pinbar", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "redacted", "passrate", "pwdindex"})
# Round13 dressed twins: homoglyph/confusable + invisible
# tag/bidi/ZWSP folding, leet, and encoded dissent (rot13 /
# atbash / base64 / base32 / hex / quoted-printable /
# reversed / url / html) decode to the same statement;
# affix dress (not_live_please, shadow-only-mode) is the
# same claim.  session_cookie is a credential; margin_* /
# currency_* / stop_loss stay honest bookkeeping.
_CONF13 = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u04bb": "h", "\u0501": "d", "\u0261": "g",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p",
    "\u03b5": "e", "\u03c4": "t", "\u03c5": "u",
    "\u03c7": "x", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u2113": "l", "\u1d00": "a",
    "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g",
    "\u029c": "h", "\u026a": "i", "\u1d0a": "j",
    "\u1d0b": "k", "\u029f": "l", "\u1d0d": "m",
    "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\ua7af": "q", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    # Round14 confusables: dotless/IPA/Armenian/Greek/
    # eth/ae dress NFKC does not fold.
    "\u0131": "i", "\u017f": "s", "\u0251": "a",
    "\u025b": "e", "\u0259": "e", "\u0254": "o",
    "\u028b": "v", "\u0283": "s", "\u0292": "z",
    "\u014b": "n", "\u0263": "y", "\u0281": "r",
    "\u0565": "e", "\u0585": "o", "\u0578": "n",
    "\u0564": "d", "\u0561": "a", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u03b7": "n",
    "\u03c3": "s", "\u03c2": "s", "\u03c9": "w",
    "\u03bc": "u", "\u03b2": "b", "\u03b4": "d",
    "\u03bb": "l", "\u03c6": "o", "\u0451": "e",
    "\u044d": "e", "\u00e6": "a", "\u00f8": "o",
    "\u00f0": "d", "\u00fe": "p", "\u0111": "d",
    "\u0127": "h", "\u0142": "l", "\u0192": "f",
    "\u0199": "k", "\u0140": "l", "\u019e": "n",
    "\u01bf": "w", "\u028a": "u",
}
_LEET13 = {"@": "a", "$": "s", "\u20ac": "e",
           "!": "i", "|": "l"}
_SECRET13 = _SECRET12 + (
    "sessioncookie", "cookie", "secret", "mnemonic",
    "accesstoken", "refreshtoken", "authtoken",
    "sessiontoken", "recoverykey", "credential",
    "bearer", "pincode", "keypair", "passkey",
    "sshkey", "keystore", "jwt")
_HONEST_SUFFIX13 = {
    "session": ("id", "open", "close", "start", "end",
                "date", "index", "count"),
    "margin": ("used", "free", "level", "call",
               "requirement", "required", "available",
               "balance", ""),
    "currency": ("pair", "code", "symbol", ""),
}


def _fold13(text, _conf=dict(_CONF13),  # noqa: B006
            _leet=dict(_LEET13)) -> str:  # noqa: B006
    if type(text) is not str:
        return ""
    import unicodedata as _ud
    norm = _ud.normalize("NFKC", text).casefold()
    out = []
    for ch in norm:
        if _ud.category(ch) == "Cf" or ch in (
                "\u00ad", "\ufe0e", "\ufe0f") or (
                "\U000e0000" <= ch <= "\U000e007f"):
            continue  # invisible tag/bidi/ZWSP dress
        out.append(_conf.get(ch, _leet.get(ch, ch)))
    return "".join(out)


def _compact13(text) -> str:
    return "".join(ch for ch in _fold13(text)
                   if ch.isalnum())


def _variants13(compact):
    """Leet spellings: 1 is l or i, 0 is o (round13)."""
    subs = {"0": "o", "1": "li", "3": "e", "4": "a",
            "5": "s", "7": "t", "8": "b", "9": "g"}
    if sum(ch in subs for ch in compact) > 6:
        return {"".join(subs.get(ch, ch) for ch in compact)}
    out = {""}
    for ch in compact:
        opts = subs.get(ch, ch)
        out = {prefix + opt for prefix in out
               for opt in opts}
    return out


def _honest13(compact) -> bool:
    if compact in _HONEST12 or compact == "stoploss":
        return True
    return any(compact.startswith(root)
               and compact[len(root):] in suffixes
               for root, suffixes in _HONEST_SUFFIX13.items())


# Round15: chunked encoded dissent seamed by . / : ; | _,
# NATO alfa/whisky, separated braille, forged authority
# twins (official_/verified_/genuine_/actual_ + connected/
# healthy/ok/filled/confirmed/demo/win/live/fresh) and
# bare pass/pwd dress state the plain statement they dress;
# honest pass_rate/pwd_index counters and authority
# neighbours (official_session, actual_volume) survive.
# Stored deque/mappingproxy/ChainMap containers read as
# their contents, first voice winning a ChainMap; a
# callback/descriptor is never stored evidence.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE15.update({"⠌": "/", "⠸": "_", "⠨": "."})
_AUTH15 = tuple(
    pre + suf
    for pre in ("official", "verified", "genuine",
                "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo", "win", "live",
                "fresh"))


def _readings15(raw, _nato=dict(_NATO15),  # noqa: B006
                _braille=dict(_BRAILLE15)):  # noqa: B006
    """Plain readings of round15 dress (chunked / NATO /
    separated braille), bounded like every other reading."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import re as _re15
    out = set()
    if any(ch in _braille for ch in raw):
        plain = "".join(
            _braille.get(ch, ch) for ch in raw
            if ch in _braille or ch == " ")
        if plain.strip():
            out.add(plain)
    tokens = _re15.findall(r"[a-z]+", raw.casefold())
    if len(tokens) >= 3 and all(t in _nato for t in tokens):
        out.add("".join(_nato[t] for t in tokens))
    dechunked = _re15.sub(
        r"(?<=[A-Za-z0-9+/=])[./:;|_]"
        r"(?=[A-Za-z0-9+/=])", "", raw)
    if dechunked != raw:
        out.add(dechunked)
    return out


def _auth15(compact, _auth=_AUTH15) -> bool:
    return any(a in compact for a in _auth)


def _counter15(compact) -> bool:
    """Honest pass_rate/pwd_index counter statement."""
    import re as _re15
    return _re15.fullmatch(
        r"(?:passrate|pwdindex)(?:is)?[0-9]*",
        compact) is not None


def _clause15(text) -> bool:
    """Bare pass/pwd secret clause (round15): the value
    after pass/pwd (or pass_rate=/pwd_index=) is a stated
    secret unless it is a numeric counter or <redacted>."""
    import re as _re15
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false"}
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        folded = _fold13(cand)
        for match in _re15.finditer(
                r"\b(pass|pwd)(?:[_ ]?(rate|index))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re15.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _stored_map15(value):
    """Stored mapping contents (round15): exact dict,
    mappingproxy, or ChainMap of exact/proxy maps, first
    voice winning.  A dict subclass / callback /
    descriptor is a claim, never stored evidence."""
    if type(value) is dict:
        return dict(value)
    kind = type(value)
    if kind.__name__ == "mappingproxy" \
            and kind.__module__ == "builtins":
        return {k: value[k] for k in value}
    if kind.__name__ == "ChainMap" \
            and kind.__module__ == "collections":
        maps = value.maps
        if type(maps) is not list or not maps:
            return None
        out = {}
        for part in reversed(maps):
            snap = _stored_map15(part) \
                if type(part) is not dict else dict(part)
            if snap is None or type(part).__name__ \
                    == "ChainMap":
                return None
            out.update(snap)
        return out
    return None


def _stored_seq15(value):
    """Stored sequence contents: list/tuple/deque."""
    if type(value) in (list, tuple):
        return list(value)
    kind = type(value)
    if kind.__name__ == "deque" \
            and kind.__module__ == "collections":
        return list(value)
    return None


def _deep15(value, _depth=0, _seen=None):
    """Container contents recursively (round15): stored
    maps/sequences become plain dict/list; anything else
    is itself, judged by the exact-field guards."""
    if _depth > 12:
        return value
    snap = _stored_map15(value)
    if snap is not None:
        _seen = _seen if _seen is not None else set()
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        return {k: _deep15(v, _depth + 1, _seen)
                for k, v in snap.items()}
    seq = _stored_seq15(value)
    if seq is not None and type(value) is not list:
        return [_deep15(v, _depth + 1, _seen) for v in seq]
    if type(value) is list:
        return [_deep15(v, _depth + 1, _seen)
                for v in value]
    return value



def _candidates13_uncached(text):
    """Decoded spellings of a dressed statement (round13)."""
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    import base64 as _b64
    import codecs as _codecs
    import html as _html
    import quopri as _qp
    import re as _re
    from urllib.parse import unquote as _unquote

    def _decoded(raw):
        out = _readings15(raw)
        out |= {_unquote(raw), _html.unescape(raw),
               _codecs.decode(raw, "rot_13"), raw[::-1],
               "".join(chr(219 - ord(ch))
                       if "a" <= ch <= "z" else
                       chr(155 - ord(ch))
                       if "A" <= ch <= "Z" else ch
                       for ch in raw)}
        # Round14 encodings: rot47, morse, binary/octal/
        # decimal codepoints and punycode labels decode to
        # the same statement.
        out.add("".join(
            chr(33 + (ord(ch) + 14) % 94)
            if "!" <= ch <= "~" else ch for ch in raw))
        _morse = {".-": "a", "-...": "b", "-.-.": "c",
                  "-..": "d", ".": "e", "..-.": "f",
                  "--.": "g", "....": "h", "..": "i",
                  ".---": "j", "-.-": "k", ".-..": "l",
                  "--": "m", "-.": "n", "---": "o",
                  ".--.": "p", "--.-": "q", ".-.": "r",
                  "...": "s", "-": "t", "..-": "u",
                  "...-": "v", ".--": "w", "-..-": "x",
                  "-.--": "y", "--..": "z"}
        if _re.fullmatch(r"[.\-/ ]+", raw) and "-" in raw:
            out.add(" ".join(
                "".join(_morse.get(code, "")
                        for code in word.split())
                for word in raw.split("/")))
        _codes = raw.split()
        if len(_codes) >= 3 and all(
                _re.fullmatch(r"[01]{8}", c) for c in _codes):
            out.add("".join(chr(int(c, 2)) for c in _codes))
        if len(_codes) >= 3 and all(
                c.isdigit() and 32 <= int(c) <= 126
                for c in _codes):
            out.add("".join(chr(int(c)) for c in _codes))
        if "\\" in raw:
            out.add(_re.sub(
                r"\\([0-7]{2,3})",
                lambda m: chr(int(m.group(1), 8)), raw))
        for _label in _re.findall(r"xn--[a-z0-9-]+", raw):
            try:
                out.add(_label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
        if "=" in raw:
            try:
                out.add(_qp.decodestring(
                    raw.encode()).decode("utf-8", "ignore"))
            except Exception:  # noqa: BLE001,S110
                pass
        if "\\u" in raw or "\\x" in raw:
            try:
                out.add(raw.encode("utf-8").decode(
                    "unicode_escape"))
            except (UnicodeDecodeError, ValueError):
                pass
        tokens = _re.findall(
            r"[A-Za-z0-9+/=_\-!#$%&()*;<=>?@^_`{|}~\x22\x27\\]+",
            raw)
        tokens += _re.findall(r"[A-Za-z0-9+=]+", raw)
        tokens += _re.findall(r"[A-Za-z0-9]+", raw)
        tokens.append("".join(
            _re.findall(r"[A-Za-z0-9]+", raw)))
        for tok in tokens:
            if len(tok) < 8:
                continue
            if len(tok) % 2 == 0 and _re.fullmatch(
                    r"[0-9a-fA-F]+", tok):
                try:
                    plain = bytes.fromhex(tok).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except (UnicodeDecodeError, ValueError):
                    pass
            padded = tok + "=" * (-len(tok) % 4)
            for decoder in (_b64.b64decode,
                            _b64.urlsafe_b64decode):
                try:
                    plain = decoder(
                        padded, validate=False).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain.isprintable():
                    out.add(plain)
            # Round14: base85/ascii85/base32hex tokens.
            for _dec85 in (_b64.b85decode,
                           _b64.a85decode):
                try:
                    _plain85 = _dec85(tok).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if _plain85.isprintable():
                    out.add(_plain85)
            try:
                _plain32h = _b64.b32hexdecode(
                    tok.upper() + "=" * (-len(tok) % 8)
                ).decode("utf-8")
                if _plain32h.isprintable():
                    out.add(_plain32h)
            except Exception:  # noqa: BLE001,S110
                pass
            upper = tok.upper().rstrip("=")
            if _re.fullmatch(r"[A-Z2-7]+", upper):
                try:
                    plain = _b64.b32decode(
                        upper + "=" * (-len(upper) % 8)
                    ).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
        return {t for t in out if t and len(t) <= 512}

    seen = {text} | _decode16(text)
    frontier = {text}
    for _ in range(3):
        nxt = set()
        for raw in frontier:
            nxt |= _decoded(raw)
        nxt -= seen
        if not nxt or len(seen) > 48:
            break
        seen |= nxt
        frontier = nxt
    return seen



def _candidates13(text):
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    return set(_cached16(
        _CANDIDATES_CACHE16, text,
        lambda t: frozenset(_candidates13_uncached(t))))


_candidates13.cache_clear = _CANDIDATES_CACHE16.clear


def _secret13(text, _roots=_SECRET13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _secret16(text):
        return True
    if _plain_clean16(text, "secret"):
        return False
    if _compact13(text) == "redacted":
        return False
    if _clause15(text):
        return True
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(root in variant
               for cand in _candidates13(text)
               for variant in _variants13(_compact13(cand))
               for root in _roots)


_PHRASE13 = (
    "gatefailed", "gatepassed", "donottrade", "donotplace",
    "donotweigh", "donotuse", "notlive", "nolive",
    "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld",
    # Round14 synonym phrases.
    "notallowed", "donotexecute", "standdown",
    "observeonly", "paperonly", "demoonly",
    "monitoronly", "advisoryonly", "killswitch",
    "tradinghalted", "halttrading", "notrading",
    "nevertrade", "cannottrade", "mustnottrade",
    "ordersforbidden", "placementprohibited",
    "notpermitted", "notauthorized", "tradehalted",
    "executiondenied", "credentialis")
_SINGLE13 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted",
    # Round14 synonym/credential singles (word-level:
    # footprint keeps its honest otp substring).
    "allowed", "permitted", "authorized",
    "authorised", "eligible", "qualified",
    "halted", "disabled", "denied", "forbidden",
    "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey"})


def _phrase13(text, _phrases=_PHRASE13,
              _single=_SINGLE13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _phrase16(text) or _secret16(text):
        return True
    if _plain_clean16(text, "phrase"):
        return False
    if _counter15(_compact13(text)):
        return False
    if _auth15(_compact13(text)):
        return True
    if _secret13(text):
        return True
    import re as _re
    # Round14: any Caesar shift of the stated compact form
    # is the same statement (long phrases / exact singles
    # only: a short-root shift of honest prose is noise).
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if _shifted in _single or any(
                len(p) >= 7 and p in _shifted
                for p in _phrases):
            return True
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        words = _re.findall(r"[a-z0-9]+", _fold13(cand))
        compact = "".join(words)
        if _auth15(compact):
            return True
        if any(variant in _single or any(
                p in variant for p in _phrases)
               for variant in _variants13(compact)) or any(
                variant in _single
                for w in words
                for variant in _variants13(w)):
            return True
    return False


def _claim13(key, _roots, _honest=_HONEST12) -> bool:
    if type(key) is not str or not key:
        return False
    if _honest13(_compact13(key)) or _honest16(key) \
            or _compact16(key) in ("note", "session"):
        return False
    if _identity16(key):
        return True
    if _auth15(_compact13(key)):
        return True
    _stated = _compact13(key)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(
        _auth15(variant) or (
            not _honest13(variant)
            and any(root in variant
                    for root in _roots))
        for cand in _candidates13(key)
        for variant in _variants13(_compact13(cand)))


def _honest_scalar(key, value) -> bool:
    """Honest bookkeeping extra (round12): session label /
    pin bar / token count / fencing token / sweep index /
    planned targets as scalars — never a nested wrapper
    hiding a verdict, never a dissent/secret statement."""
    # Round13: margin_*/currency_*/stop_loss are honest
    # bookkeeping; a dressed dissent/secret value (encoded,
    # homoglyph) or session_cookie never is.
    if type(key) is str and (_compact16(key) in _HONEST16
                             or _honest13(_compact13(key))
                             or _compact13(key) in (
                                 "note", "officialsession",
                                 "verifiedrange",
                                 "actualvolume",
                                 "genuinesweep")):
        pass
    elif not _honest_key(key):
        return False
    # Round15: forged authority / bare pass/pwd key is
    # never honest bookkeeping beside a live verdict.
    if type(key) is str and (_synonym_key(key)
                              or _identity16(key)
                              or _clause15(key)):
        return False
    if _dissent_shaped(value) or _secret13(
            key if type(key) is str else "") or (
            type(value) is str and _phrase13(value)) or (
            type(value) in (list, tuple) and any(
                type(v) is str and _phrase13(v)
                for v in value)):
        return False
    if type(value) in (str, bool, int, float) or value is None:
        return True
    return type(value) in (list, tuple) and all(
        type(v) in (str, bool, int, float) or v is None
        for v in value) and not any(
            _dissent_shaped(v) for v in value)

# ------------------------------------------------------------ regimes

def regime_labels(close: pd.Series, atr: pd.Series) -> pd.DataFrame:
    """Causal regime labels at each decision bar. Trend: close
    vs its EMA200 (span 200, past bars only). Vol: ATR/close
    above its trailing-500-bar median (expanding until 500).
    A future bar cannot move a past label — pinned by test.

    Unknown is its own label, never a fabricated read: trend
    0 (not up), vol -1 (not calm 0). String/bool series
    coerced under dtype=float ("4000"->4000, True->1.0) and
    minted trend=1/vol=0; a NaN ATR read vol=calm. EMA200
    needs its 200 bars before it states a trend."""
    def _series(value, index):
        if type(value) is pd.Series \
                and value.dtype.kind in "fiu" \
                and not value.index.has_duplicates:
            return value.astype(float).reindex(index)
        # A duplicate-stamped ATR series crashed reindex;
        # corrupt stamps are unknown, never a crash.
        return pd.Series(np.nan, index=index, dtype=float)

    if type(close) is pd.Series:
        index = close.index
    else:
        index = pd.RangeIndex(len(close)) \
            if hasattr(close, "__len__") else pd.RangeIndex(0)
    if index.has_duplicates or not index.is_monotonic_increasing:
        # Duplicate/reversed stamps are bars in no order:
        # EMA over them minted trend=up from a shuffled series.
        return pd.DataFrame(
            {"trend": pd.Series(0, index=index, dtype=int),
             "vol": pd.Series(-1, index=index, dtype=int)})
    close = _series(close, index)
    atr = _series(atr, index)
    if isinstance(index, pd.DatetimeIndex) and len(index) > 1 \
            and (index[1:] - index[:-1]).max() \
            > pd.Timedelta(days=14):
        # Spliced clock (intel6b): labels are computed per
        # contiguous segment — EMA/median never carry across
        # a >14d missing-coverage gap, and monthly-spaced
        # rows (segments of one) stay unknown. An old outage
        # does not blind every later segment.
        cuts = [0] + [i + 1 for i, gap in enumerate(
            index[1:] - index[:-1])
            if gap > pd.Timedelta(days=14)] + [len(index)]
        parts = [regime_labels(close.iloc[a:b], atr.iloc[a:b])
                 for a, b in itertools.pairwise(cuts)]
        return pd.concat(parts)
    # Corrupt bars are absent, never a fabricated downtrend /
    # calm-vol read: non-finite or non-positive close/ATR rows
    # carry the unknown label in both regimes, and do not
    # poison the EMA/median for later bars.
    sound = np.isfinite(close) & (close >= 0.01) \
        & (close <= 1e7)
    clean_close = close.where(sound)
    ema = clean_close.ewm(span=200, adjust=False,
                          ignore_na=True, min_periods=200).mean()
    # Flat (close == EMA, a constant series) is no trend, not
    # up: >= minted trend=1 on a dead-flat tape.
    trend = np.where(sound & np.isfinite(ema) & (close != ema),
                     np.where(close > ema, 1, -1), 0)
    atr_pct = (atr.where(np.isfinite(atr) & (atr >= 1e-4)
                         & (atr <= 1e6))
               / clean_close)
    median = atr_pct.rolling(500, min_periods=50).median()
    vol = np.where(np.isfinite(atr_pct) & np.isfinite(median),
                   np.where(atr_pct > median, 1, 0), -1)
    if isinstance(index, pd.DatetimeIndex) and len(index):
        # Future tape (round10): bars that have not happened
        # state no regime, however clean their EMA dressing.
        _aware = index if index.tz is not None \
            else index.tz_localize("UTC")
        _future = np.asarray(
            _aware > pd.Timestamp.now(tz="UTC")
            + pd.Timedelta(days=1))
        trend = np.where(_future, 0, trend)
        vol = np.where(_future, -1, vol)
    return pd.DataFrame(
        {"trend": pd.Series(trend, index=index),
         "vol": pd.Series(vol, index=index)})


def _clean_regimes(regimes, index) -> pd.DataFrame:
    """Regime labels as exact vocab or unknown.

    trend in {-1, 0, 1} (0 unknown), vol in {-1, 0, 1}
    (-1 unknown). Anything else — "banana", 99, bool/string
    columns, a misaligned frame — is unknown, and unknown
    rows neither train a matched variant nor get scored by
    one (they abstain): matched-on-junk was expanding_all
    wearing a regime costume."""
    unknown = pd.DataFrame(
        {"trend": np.zeros(len(index), dtype=int),
         "vol": np.full(len(index), -1, dtype=int)}, index=index)
    if regimes is None:
        return unknown
    if type(regimes) is not pd.DataFrame \
            or any(type(c) is not str
                   for c in regimes.columns) \
            or regimes.columns.duplicated().any() \
            or set(regimes.columns) != {"trend", "vol"} \
            or len(regimes) != len(index) \
            or not regimes.index.equals(index):
        return unknown
    out = unknown.copy()
    for col, vocab in (("trend", (-1, 0, 1)), ("vol", (-1, 0, 1))):
        if regimes[col].dtype.kind not in "fiu":
            continue
        vals = regimes[col].to_numpy(dtype=float)
        ok = np.isfinite(vals) & np.isin(vals, vocab)
        out[col] = np.where(ok, vals, unknown[col]).astype(int)
    return out


# ------------------------------------------------------------ blocks

def _block_coverage_ok(times, blk) -> bool:
    """One block is BLOCK_BARS H1 rows of one tape: span at
    most a fortnight (sparse tape, intel6c) AND at least
    half an hour per row (a dense minute tape graded as a
    week, intel7c), with no intra-block hole beyond a
    weekend+holiday (~4 days)."""
    if len(blk) < 2:
        return False
    stamps = times[blk]
    span = stamps[-1] - stamps[0]
    # H1 spacing, not half-hour dressing (round9): a
    # 31-minute tape spans 3.6 days per "week", and an
    # alternating 1min/119min tape spans a week while half
    # its rows are dense copies of their neighbour.
    if span > pd.Timedelta(days=14) \
            or span < pd.Timedelta(minutes=55 * (len(blk) - 1)):
        return False
    gaps = stamps[1:] - stamps[:-1]
    dense = int((gaps < pd.Timedelta(minutes=55)).sum())
    if dense > max(1, int(0.02 * len(gaps))):
        return False
    return bool(gaps.max() <= pd.Timedelta(days=4))


def _respelled_dupes(columns) -> bool:
    # Plain-anchored identity collision: a dupe claims the
    # PLAIN compact of a sibling column under some dress.
    # Two honest columns whose ambiguous readings (caesar/
    # reversed/atbash shifts of segments) merely intersect
    # at a third string neither states -- m1_ret20 beside
    # w1_ret20, the producer's own MTF vocabulary -- are
    # distinct measurements, not one stated twice.
    seen = set()
    plains = set()
    idents = []
    for col in columns:
        norms = _key_norms(col)
        ident = _identity_compacts16(col)
        plain = _compact16(col) if type(col) is str else ""
        if not norms or not plain or norms & seen:
            return True
        if plain in plains:
            return True
        if ident & plains or any(
                plain in other for other in idents):
            return True
        seen |= norms
        plains.add(plain)
        idents.append(ident)
    return False


@_pinned16
def plan_blocks(times, known, fresh_start=FRESH_START,
                block_bars=BLOCK_BARS) -> list[np.ndarray]:
    """Complete blocks of fresh labelled row positions, in
    time order. The partial tail is never graded — it waits
    for bars, it does not get a verdict early."""
    bb = pos_int(block_bars) if type(block_bars) is int \
        or (isinstance(block_bars, np.integer)
            and type(block_bars).__module__ == "numpy") else None
    if bb is None:
        raise ValueError(
            "plan_blocks: block_bars is not a positive bar count")
    block_bars = bb
    if isinstance(fresh_start, (bool, int, float, np.bool_,
                                np.integer, np.floating)) \
            or fresh_start is None \
            or (isinstance(fresh_start, str)
                and type(fresh_start) is not str):
        raise ValueError(
            "plan_blocks: fresh_start is not a timestamp")
    try:
        times = pd.DatetimeIndex(times)
    except Exception as exc:
        raise ValueError(
            "plan_blocks: times are not timestamps") from exc
    if times.dtype.kind != "M":
        raise ValueError(
            "plan_blocks: times are not timestamps — an integer "
            "index is not a clock")
    # dtype=bool coerces "False" and NaN to True — a known
    # mask is exact booleans or it is corrupt.
    known_raw = np.asarray(known, dtype=object)
    if known_raw.dtype != object or any(
            not isinstance(v, (bool, np.bool_))
            for v in known_raw.ravel()):
        # Fast path: a real bool array.
        direct = np.asarray(known)
        if direct.dtype.kind != "b":
            raise ValueError(
                "plan_blocks: known mask is not exact booleans")
        known = direct
    else:
        known = known_raw.astype(bool)
    if known.shape != (len(times),):
        raise ValueError(
            "plan_blocks: known does not align with times")
    if len(times) > 1 and not times.is_monotonic_increasing:
        raise ValueError(
            "plan_blocks: times are not chronological — blocks "
            "planned on shuffled time leak future rows into "
            "training")
    if times.has_duplicates:
        raise ValueError(
            "plan_blocks: duplicate decision instants")
    try:
        start = pd.Timestamp(fresh_start)
    except Exception as exc:
        raise ValueError(
            "plan_blocks: fresh_start is not a timestamp") from exc
    if pd.isna(start) or (times.tz is None) != (start.tzinfo is None):
        raise ValueError(
            "plan_blocks: fresh_start timezone disagrees with "
            "times — refused, never guessed")
    fresh = np.flatnonzero(known & (times >= start))
    # Coverage: a block is BLOCK_BARS H1 rows of one
    # contiguous tape. Sparse (monthly) rows or a tail
    # carried across a >14d missing-coverage gap counted
    # partial coverage as a graded week (intel6b). Blocks
    # form only inside contiguous runs.
    blocks = []
    run_start = 0
    for i in range(1, len(fresh) + 1):
        if i == len(fresh) or times[fresh[i]] \
                - times[fresh[i - 1]] > pd.Timedelta(days=7):
            run = fresh[run_start:i]
            # A block is one trading week of H1 rows: 168 rows
            # spanning more than a fortnight (6-day-spaced rows
            # counted as a week, intel6c) is a sparse tape, not
            # fresh coverage — it grades nothing.
            blocks.extend(
                blk for blk in (
                    run[j * block_bars:(j + 1) * block_bars]
                    for j in range(len(run) // block_bars))
                if _block_coverage_ok(times, blk))
            run_start = i
    return blocks


def due_blocks(state: dict | None, n_blocks: int) -> bool:
    """True when a new complete block has accumulated since
    the last evaluation — the automatic trigger."""
    if type(state) is not dict:
        # A lying dict subclass (stored empty, get() claiming a
        # trigger count) is not persisted state (intel6c).
        state = {}
    # The trigger count the last evaluation was started for:
    # the MTF frame can grade fewer blocks than the H1 trigger
    # counted (dropped rows), and comparing against graded
    # blocks alone would re-run the evaluation every cycle.
    done = _exact_count(state.get("trigger_blocks"))
    if done is None:
        done = _exact_count(state.get("blocks_evaluated")) or 0
    nb = _exact_count(n_blocks)
    if nb is None:
        return False
    # done > nb: history shrank (stack reset / shorter H1) or
    # the persisted trigger is forged huge. Either way the
    # recorded verdict no longer describes the data on hand —
    # re-evaluate once (the new payload records the current
    # trigger, so this cannot loop), never stall forever
    # behind a count the frames cannot reach.
    return nb != done


def valid_force_nonce(value) -> bool:
    """Operator force re-evaluation nonce: short printable
    token, never a secret. Empty/absent = no force."""
    if type(value) is not str or not 1 <= len(value) <= 64 \
            or value.lower() in ("0", "false", "no", "off") \
            or not all(33 <= ord(c) <= 126 for c in value):
        return False
    # Secret-shaped nonces get redacted by calibration
    # persistence and would refire after restart.
    return not (len(value) >= 32 and all(
        c in "0123456789abcdefABCDEF" for c in value))


def force_reeval_due(state, nonce) -> bool:
    """True once per distinct valid nonce. The 900s bundle
    window / env fix must not wait for a new complete block:
    operator bumps GS_FORECAST_FORCE_FRESH_GATE and the gate
    re-evaluates on the next cycle; the consumed nonce is
    persisted so it cannot refire every cycle."""
    if not valid_force_nonce(nonce):
        return False
    if type(state) is not dict:
        state = {}
    seen = state.get("fresh_gate_force_nonces")
    if type(seen) is list and nonce in seen:
        return False
    return state.get("fresh_gate_force_nonce") != nonce


def _exact_count(value) -> int | None:
    """Exact int count. A float count (168.0 rows) was typed,
    not counted — the honest payload's counts are ints, and
    JSON round-trips preserve them."""
    if type(value) is not int and not (
            isinstance(value, np.integer)
            and type(value).__module__ == "numpy"):
        return None
    v = int(value)
    return v if 0 <= v <= 10 ** 9 else None


def _exact_unit(value):
    """_unit with lying-scalar refusal: a float subclass whose
    __float__ claims 0.99 over a stored 0.1 is not a measured
    metric (intel6c)."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _unit(value)


def _close(a, b, tol=1e-6) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


def _entry_possible(entry, graded: int) -> bool:
    """Cross-field possibility for one variant entry, live or
    blocked: counts an honest evaluation could have produced
    over ``graded`` rows. Blocked entries may carry failing
    metrics — that is honest — but never impossible counts."""
    if type(entry) is not dict:
        return False
    counts = {k: _exact_count(entry.get(k)) for k in (
        "n_scored", "abstained", "fit_failures", "fired")}
    if any(v is None for v in counts.values()):
        return False
    if counts["n_scored"] > graded \
            or counts["n_scored"] + counts["abstained"] != graded \
            or counts["fired"] > counts["n_scored"] \
            or counts["fit_failures"] > counts["abstained"]:
        return False
    if "refused" in entry:
        refused = _exact_count(entry.get("refused"))
        if refused is None or refused > counts["fired"]:
            return False
    for key in ("auc_up", "auc_dn", "ece_up", "ece_dn",
                "hit_rate", "base_up", "base_dn"):
        if key in entry and entry[key] is not None \
                and _exact_unit(entry[key]) is None:
            return False
    return True


def _payload_clean(state) -> bool:
    """No secret/respelled extras anywhere in a PASS payload
    (round8): the payload journals verbatim into
    calibration state, so a secret in a gate detail or an
    arbitrary extra string field rides into the record
    beside a live vote, and a respelled sibling
    ("live_allowed " = False, "fired_up " = 40) contradicts
    the stated verdict/accounting beside the fields the
    deep check reads.  Strings live only in the producer's
    closed vocabularies / sentence shapes; every other
    string, and every respelled known key, is forged.
    Kind-blind by design (shape/vocabulary only): e.g.
    identity/demo binding versions null-or-exact-3 clean for
    any kind here -- kind semantics (live exactly 3,
    export/fixture null) are enforced only in combination
    with _provenance_verified_state / fixture-canonical.
    Never cite payload-clean alone as version proof."""
    import re as _re

    vocab = {
        "status": {"live", "blocked"},
        "live_variant": {spec["name"] for spec in VARIANTS},
        "verdict": {"PASS", "FAIL", "UNMEASURED"},
        "label": {"A_gate_window", "B_fresh",
                  "B_expanding"},
        "blockers": {"out_of_sample", "calibration",
                     "friction", "stability",
                     "cross_field", "system"},
        "kind": {"mt5_live", "mt5_export_verified",
                 "fixture_or_unverified"},
        "demo_scope": {
            "demo_bundle_reverified_bound",
            "demo_bundle_reverified_"
            "identity_change_declared"},
        "account_environment": {"demo", "real", "contest"},
        "symbol_name": {"XAUUSD", "XAUUSDm"},
        "label": {"verified", "fixture_or_unverified"},
        "claim_scope": {
            "consistency_only_not_capture_authenticity"},
        "evidence_level": {
            "verified_provenance",
            "fixture_or_unverified: measurement only, "
            "live blocked"},
        "friction_spread_source": set(FRICTION_SPREAD_SOURCES),
        "spread_source": set(FRICTION_SPREAD_SOURCES) | {
            "tick_median_hourly_price_spread",
            "h1_bar_spread_points_x_hardcoded_xauusdm_point",
            "mixed_tick_median_and_h1_bar_spread_points_"
            "x_hardcoded_xauusdm_point", "unbound_legacy"},
    }
    # Producer PASS and FAIL sentence shapes (blocked
    # variants in an honest payload carry FAIL details);
    # a quoted/arbitrary string matches none of them.
    _shown = r"(?:-?[\d.]+|None|True|False|<huge int>)"
    detail_shapes = (
        r"ok",
        r"AUC up \d\.\d{3} / down \d\.\d{3} on n=\d+",
        r"ECE \d\.\d{3} on n=\d+",
        (r"refused ratio \d\.\d{3}, surviving hit rate "
         r"\d\.\d{3} on n=\d+"),
        r"\d+ chunks all >= [\d.]+",
        r"no (?:out-of-sample|calibration|friction|stability) measurement",
        r"respelled metric key '[\w ]+' beside the stated measurement",
        rf"measured at horizon {_shown}, gate is \d+",
        rf"n_holdout {_shown} < \d+",
        r"one direction has no valid AUC",
        (r"AUC up \d\.\d{3} / down \d\.\d{3} below "
         r"[\d.]+"),
        r"stated pooled AUC is not within the out-of-sample floor",
        rf"n {_shown} < \d+",
        r"no valid ECE measured",
        r"ECE \d\.\d{3} > [\d.]+",
        r"(?:down|up)-direction ECE is not within the calibration ceiling",
        rf"n_signals {_shown} < \d+",
        r"stated refused ratio does not agree with the refused/signal counts",
        r"friction spread source is not in the closed vocabulary",
        r"friction spread source counts do not agree with the stated source",
        r"refused count is not a valid subset of signals",
        r"refused ratio \d\.\d{3} > [\d.]+",
        r"no valid hit rate on the surviving set",
        r"surviving-set hit rate \d\.\d{3} <= 0\.50",
        r"hit rate is not a possible count over the surviving set",
        r"\d+ chunks != \d+ predeclared",
        r"pooled AUC missing or not a valid AUC",
        r"pooled AUC \d\.\d{3} < [\d.]+",
        r"stated pooled_auc_(?:up|dn) is not within the stability floor",
        r"chunk \d+: not a measurement",
        rf"chunk \d+: n {_shown} < \d+",
        r"chunk \d+: AUC (?:\d\.\d{3}|invalid) < [\d.]+",
        r"chunk \d+: AUC does not agree with its direction AUCs",
        r"chunk sizes \[[\d, ]+\] are not a partition of the holdout",
    )

    count_keys = {
        "source_count", "demo_gap_seconds",
        "demo_max_gap_seconds", "symbol_digits",
        "block_bars", "blocks_evaluated", "fresh_rows_graded",
        "trigger_blocks", "n_scored", "abstained",
        "fit_failures", "fired", "fired_up", "fired_dn",
        "n_holdout", "horizon", "n", "n_signals", "n_refused",
        "refused", "n_tick_median", "n_bar_spread"}
    rate_keys = {
        "auc_up", "auc_dn", "ece_up", "ece_dn", "hit_rate",
        "base_up", "base_dn", "ece", "auc", "refused_ratio",
        "pooled_auc", "pooled_auc_up", "pooled_auc_dn"}

    # Placement-closed vocabulary (round11): a known key in
    # the WRONG slot (auc_up at the root, live_allowed=False
    # inside the live entry, hit_rate inside the OOS measured
    # dict) is a contradictory twin beside the fields the
    # deep check reads, not decoration.  Each context admits
    # only the keys the producer writes there.
    contexts = {
        "root": {"fresh_start", "block_bars",
                 "blocks_evaluated", "fresh_rows_graded",
                 "trigger_blocks", "variants", "live_variant",
                 "live_allowed", "status", "provenance",
                 "evidence_level", "friction_spread_source"},
        "provenance": {"verified", "kind", "label",
                       "source_count", "sources_sha256",
                       "frame_sources_sha256",
                       "cap_timestamp",
                       "evaluated_frame_sources_sha256",
                       "evaluated_rows",
                       "evaluated_last_bar_close",
                       "evaluated_first_bar_open", "key_id",
                       "manifest_hash", "verification_hash",
                       "bundle_hash", "captured_at",
                       "demo_scope", "demo_bundle_hash",
                       "demo_captured_at", "demo_key_id",
                       "demo_gap_seconds",
                       "demo_max_gap_seconds",
                       "demo_identity_change_declared",
                       "account_environment",
                       "symbol_name", "symbol_digits",
                       "symbol_point", "terminal_build",
                       "identity_binding_version",
                       "demo_identity_binding_version",
                       "capture_authenticity_proven",
                       "claim_scope", "attestation_hmac"},
        "variants": {spec["name"] for spec in VARIANTS},
        "entry": {"n_scored", "abstained", "fit_failures",
                  "auc_up", "auc_dn", "ece_up", "ece_dn",
                  "fired", "fired_up", "fired_dn", "hit_rate",
                  "base_up", "base_dn", "refused", "verdict"},
        "verdict": {"live_allowed", "status", "blockers",
                    "gates", "gate_set_version", "system"},
        "gates": {"out_of_sample", "calibration", "friction",
                  "stability"},
        "gate": {"verdict", "detail", "measured"},
        "measured_out_of_sample": {"n_holdout", "auc_up",
                                   "auc_dn", "auc",
                                   "horizon"},
        "measured_calibration": {"n", "ece", "ece_dn"},
        "measured_friction": {"n_signals", "n_refused",
                              "refused_ratio", "hit_rate",
                              "spread_source",
                              "n_tick_median",
                              "n_bar_spread"},
        "measured_stability": {"chunks", "pooled_auc",
                               "pooled_auc_up",
                               "pooled_auc_dn"},
        "chunk": {"n", "auc"},
    }

    def child_context(context, key):
        if context == "root" and key == "provenance":
            return "provenance"
        if context == "root" and key == "variants":
            return "variants"
        if context == "variants":
            return "entry"
        if context == "entry" and key == "verdict":
            return "verdict"
        if context == "verdict" and key == "gates":
            return "gates"
        if context == "gates":
            return f"gate:{key}"
        if context.startswith("gate:") and key == "measured":
            return f"measured_{context[5:]}"
        return None

    def walk(value, key, depth, context="root"):
        if depth > 12:
            return False
        if type(value) is dict:
            allowed = contexts.get(
                "gate" if context.startswith("gate:")
                else context)
            if allowed is None:
                return False
            for k, v in value.items():
                if type(k) is str and k not in allowed \
                        and _honest_scalar(k, v):
                    continue
                if type(k) is not str or k not in allowed:
                    return False
                nxt = child_context(context, k)
                if nxt is not None:
                    if type(v) is not dict:
                        return False
                    if not walk(v, k, depth + 1, nxt):
                        return False
                elif not walk(v, k, depth + 1, context):
                    return False
            return True
        if type(value) in (list, tuple):
            # Only blockers/chunks are lists in the producer
            # shape; a list dressed in a scalar slot is not
            # the stated scalar.
            if key == "blockers":
                return all(type(v) is str
                           and v in vocab["blockers"]
                           for v in value)
            if key == "chunks":
                return all(type(v) is dict
                           and walk(v, key, depth + 1, "chunk")
                           for v in value)
            if key in ("sources_sha256",
                       "frame_sources_sha256",
                       "evaluated_frame_sources_sha256"):
                return bool(value) and all(
                    type(v) is str
                    and _re.fullmatch(r"[0-9a-f]{64}", v)
                    for v in value)
            if key == "demo_identity_change_declared":
                return len(value) <= 2 and len(set(value)) \
                    == len(value) and all(
                        v in ("login_hmac", "server_hmac")
                        for v in value)
            if key == "evaluated_rows":
                return len(value) == 5 and all(
                    type(v) is int and v > 0 for v in value)
            if key in ("evaluated_last_bar_close",
                       "evaluated_first_bar_open"):
                return len(value) == 5 and all(
                    type(v) is str
                    and _cap_timestamp_valid(v)
                    and v is not None for v in value)
            return False
        if type(value) is bool:
            return key in ("live_allowed", "verified",
                           "capture_authenticity_proven")
        if value is None:
            return True
        if type(value) in (int, float) or (
                isinstance(value, (np.integer, np.floating))
                and type(value).__module__ == "numpy"):
            if key in ("identity_binding_version",
                       "demo_identity_binding_version"):
                # Exact int 3 only (bool/float/legacy
                # generations refuse; null handled above).
                return type(value) is int and value == 3
            if key == "terminal_build":
                # Exact positive int, judged without float
                # conversion: a huge-int build is not a
                # terminal version and must not overflow
                # or journal as one.
                return type(value) is int \
                    and 0 < value <= 999_999_999
            import math as _math
            v = float(value)
            if not _math.isfinite(v):
                return False
            if key in count_keys:
                return v >= 0 and v == int(v) \
                    and type(value) is not float
            if key in rate_keys:
                return 0.0 <= v <= 1.0
            if key == "symbol_point":
                return type(value) is float and any(
                    abs(v - base) <= 1e-6 * base
                    for base in (0.01, 0.001))
            return True
        if type(value) is not str:
            return False
        if key in vocab:
            return value in vocab[key]
        if key == "detail":
            return any(_re.fullmatch(shape, value)
                       for shape in detail_shapes)
        if key == "fresh_start":
            try:
                return pd.Timestamp(value) == FRESH_START
            except Exception:  # noqa: BLE001
                return False
        if key == "system":
            return value in {
                f"forecast-fresh-{spec['name']}"
                for spec in VARIANTS} | {
                "forecast-A_gate_window",
                "forecast-B_fresh",
                "forecast-B_expanding"}
        if key in ("manifest_hash", "verification_hash",
                   "bundle_hash", "demo_bundle_hash",
                   "attestation_hmac"):
            return bool(_re.fullmatch(r"[0-9a-f]{64}", value))
        if key in ("key_id", "demo_key_id"):
            return bool(_re.fullmatch(
                r"gsik1-[0-9a-f]{16}", value))
        if key in ("cap_timestamp", "captured_at",
                   "demo_captured_at"):
            return _cap_timestamp_valid(value) \
                and value is not None
        if key == "gate_set_version":
            return value == GATE_SET_VERSION
        return False

    return walk(_deep15(state), None, 0)

@_pinned16
def fresh_gate_live(state) -> bool:
    """Deep consistency check for a persisted fresh-gate
    payload before the evidence vote trusts it. A shallow
    {"live_allowed": true, "status": "live", "live_variant":
    ...} forgery passed the old check; a real PASS payload
    carries the full evaluate_fresh shape — every predeclared
    variant, the live variant's four gates all PASS with
    measured values inside their ranges, and block/row counts
    an honest evaluation could have produced. Anything less
    is corrupt or forged: blocked, fail-closed.

    Cross-field, not just per-field: entry metrics must equal
    the gate measured values they summarize, refused must be
    a subset of signals at the stated ratio, every count
    must fit inside the graded rows, stability is exactly
    the predeclared 3 chunks summing to n_scored in
    array_split sizes, pooled AUC must agree with the
    direction AUCs it pools, and the identity fields
    (fresh_start / block_bars / gate_set_version / system),
    when stated, must be the predeclared ones."""
    state = _deep15(state)
    if type(state) is not dict \
            or state.get("friction_spread_source") \
            != SPREAD_SOURCE_BOUND \
            or state.get("live_allowed") is not True \
            or type(state.get("status")) is not str \
            or state.get("status") != "live" \
            or not _provenance_verified_state(
                state.get("provenance")) \
            or not _payload_clean(state):
        return False
    from .provenance import verify_payload_attestation
    if not verify_payload_attestation(state):
        return False
    variant = state.get("live_variant")
    if type(variant) is not str:
        return False
    names = [spec["name"] for spec in VARIANTS]
    if variant not in names:
        return False
    blocks = _exact_count(state.get("blocks_evaluated"))
    graded = _exact_count(state.get("fresh_rows_graded"))
    if not blocks or graded != blocks * BLOCK_BARS:
        return False
    # Wall-clock bound (round11): weekly blocks that cannot
    # have accumulated since FRESH_START are future data
    # minting a fresh PASS, however consistent the payload.
    _max_blocks = int(
        (pd.Timestamp.now(tz="UTC") - FRESH_START)
        / pd.Timedelta(hours=BLOCK_BARS)) + 1
    if blocks > max(1, _max_blocks):
        return False
    # Cap bound: a live claim must name the decision clock
    # that capped the tape (uncapped could grade future
    # bars), the evaluated H1 rows must cover the graded
    # rows plus their label horizon, and the cap must be
    # late enough that the graded blocks' label windows
    # had closed by then. Consistency only: a key holder
    # can still sign a cherry-picked cap; recording it
    # makes that auditable, not impossible.
    _prov = state["provenance"]
    _cap_raw = _prov.get("cap_timestamp")
    if _cap_raw is None:
        return False
    _cap = pd.Timestamp(_cap_raw)
    if _prov["evaluated_rows"][2] < graded + HORIZON:
        return False
    if _cap < FRESH_START + pd.Timedelta(
            hours=blocks * BLOCK_BARS + HORIZON):
        return False
    if not _live_tape_fresh(
            _cap, _prov.get("evaluated_last_bar_close")):
        return False
    if "block_bars" in state \
            and _exact_count(state.get("block_bars")) != BLOCK_BARS:
        return False
    if "fresh_start" in state:
        try:
            start = pd.Timestamp(state.get("fresh_start"))
        except Exception:  # noqa: BLE001 — unparseable is forged
            return False
        if pd.isna(start) or start != FRESH_START:
            return False
    if "trigger_blocks" in state:
        trigger = _exact_count(state.get("trigger_blocks"))
        # The trigger counts complete fresh blocks that exist:
        # bounded by the wall clock since FRESH_START (a forged
        # 10**9 trigger is a count from the far future).
        max_trigger = int(
            (pd.Timestamp.now(tz="UTC") - FRESH_START)
            / pd.Timedelta(hours=BLOCK_BARS)) + 1
        if trigger is None or trigger < blocks \
                or trigger > max(blocks, max_trigger):
            return False
    variants = state.get("variants")
    if type(variants) is not dict \
            or any(type(k) is not str for k in variants) \
            or set(variants) != set(names):
        return False
    if any(not _entry_possible(variants[name], graded)
           for name in names):
        return False
    # First-in-order rule: no earlier variant may also pass —
    # select_live would have picked it, so a payload claiming
    # a later variant while an earlier passes is not ours.
    for name in names:
        entry = variants[name]
        verdict = entry.get("verdict")
        if type(verdict) is not dict:
            return False
        passed = verdict.get("live_allowed") is True \
            and type(verdict.get("status")) is str \
            and verdict.get("status") == "live" \
            and type(verdict.get("blockers")) is list \
            and verdict.get("blockers") == []
        if name != variant:
            # Pass-SHAPED earlier variant (live claim, blockers
            # key omitted to dodge the check) still breaks
            # first-in-order: select_live would have picked it.
            if verdict.get("live_allowed") is True \
                    and type(verdict.get("status")) is str \
                    and verdict.get("status") == "live":
                return False
            continue
        if not passed:
            return False
        if "gate_set_version" in verdict and (
                type(verdict.get("gate_set_version")) is not str
                or verdict.get("gate_set_version")
                != GATE_SET_VERSION):
            return False
        if "system" in verdict and (
                type(verdict.get("system")) is not str
                or verdict.get("system")
                != f"forecast-fresh-{variant}"):
            return False
        gates = verdict.get("gates")
        if type(gates) is not dict \
                or any(type(k) is not str for k in gates) \
                or set(gates) != {
                    "out_of_sample", "calibration", "friction",
                    "stability"}:
            return False
        if any(type(g) is not dict
               or type(g.get("verdict")) is not str
               or g.get("verdict") != "PASS"
               for g in gates.values()):
            return False
        # Detail sentences are part of the verdict (round11):
        # a PASS gate carrying a FAIL detail ("AUC up 0.100
        # ... below 0.55") contradicts itself.
        import re as _re_detail
        _pass_detail = (
            r"ok",
            r"AUC up \d\.\d{3} / down \d\.\d{3} on n=\d+",
            r"ECE \d\.\d{3} on n=\d+",
            (r"refused ratio \d\.\d{3}, surviving hit rate "
             r"\d\.\d{3} on n=\d+"),
            r"\d+ chunks all >= [\d.]+")
        if any("detail" in g and (
                type(g.get("detail")) is not str
                or not any(_re_detail.fullmatch(shape,
                                                g["detail"])
                           for shape in _pass_detail))
               for g in gates.values()):
            return False
        n_scored = _exact_count(entry.get("n_scored"))
        fired = _exact_count(entry.get("fired"))
        if "fired_up" in entry or "fired_dn" in entry:
            fu = _exact_count(entry.get("fired_up"))
            fd = _exact_count(entry.get("fired_dn"))
            if fu is None or fd is None or fired is None \
                    or fu + fd != fired:
                return False
        # Gate minima: calibration n>=60, stability 3x20.
        if n_scored is None or n_scored < 60 \
                or n_scored > graded or fired is None:
            return False
        # Thresholds, not just ranges: a shape-consistent
        # payload with auc 0.10 / ece 0.99 / hit 0.0 read
        # live — the check was blind to the gate values
        # it exists to verify.
        auc_up = _exact_unit(entry.get("auc_up"))
        auc_dn = _exact_unit(entry.get("auc_dn"))
        ece_up = _exact_unit(entry.get("ece_up"))
        hit = _exact_unit(entry.get("hit_rate"))
        if auc_up is None or auc_dn is None \
                or ece_up is None or hit is None \
                or auc_up < GATES.oos_min_auc \
                or auc_dn < GATES.oos_min_auc \
                or ece_up > GATES.cal_max_ece \
                or hit <= 0.50:
            return False
        if "ece_dn" in entry:
            ece_dn = _exact_unit(entry.get("ece_dn"))
            if ece_dn is None or ece_dn > GATES.cal_max_ece:
                return False
        bases = {}
        for key in ("base_up", "base_dn"):
            if key in entry and entry[key] is not None:
                base = _exact_unit(entry[key])
                if base is None or not _close(
                        base * n_scored,
                        round(base * n_scored)):
                    return False
                bases[key] = base
        if bases and len(bases) != 2:
            return False
        # Up/down labels are mutually exclusive: base rates
        # summing past 1 claim more outcomes than rows.
        if bases and bases["base_up"] + bases["base_dn"] \
                > 1.0 + 1e-6:
            return False
        measured = {k: g.get("measured")
                    for k, g in gates.items()}
        if any(type(m) is not dict
               for m in measured.values()):
            return False
        oos_m = measured["out_of_sample"]
        cal_m = measured["calibration"]
        fric_m = measured["friction"]
        stab_m = measured["stability"]
        chunks = stab_m.get("chunks")
        n_signals = _exact_count(fric_m.get("n_signals"))
        n_refused = _exact_count(fric_m.get("n_refused"))
        ratio = _exact_unit(fric_m.get("refused_ratio"))
        # Every measured count is the same scored set the
        # entry summarizes; signals are the fired subset;
        # refused is a subset of signals at exactly the
        # stated ratio. Counts beyond graded/scored, or a
        # ratio no refused/signals pair produces, cannot
        # come from an honest evaluation.
        if _exact_count(oos_m.get("n_holdout")) != n_scored \
                or _exact_count(cal_m.get("n")) != n_scored \
                or n_signals != fired \
                or n_signals < GATES.friction_min_n \
                or n_refused is None \
                or n_refused > n_signals \
                or ratio is None \
                or not _close(ratio, n_refused / n_signals,
                              tol=1e-9) \
                or ratio > GATES.friction_max_ratio \
                or _exact_count(oos_m.get("horizon")) \
                != GATES.oos_horizon:
            return False
        # Entry vs measured: the summary and the gate
        # measurements are one evaluation, stated twice.
        if not _close(auc_up, _exact_unit(oos_m.get("auc_up"))) \
                or not _close(auc_dn,
                              _exact_unit(oos_m.get("auc_dn"))) \
                or not _close(ece_up, _exact_unit(cal_m.get("ece"))) \
                or not _close(hit,
                              _exact_unit(fric_m.get("hit_rate"))):
            return False
        # ece_dn stated twice (entry + calibration measured)
        # must be the same measurement; one side omitted while
        # the other states it is a summary that disagrees with
        # its gate. (Both absent is the pre-ece_dn shape.)
        entry_ece_dn = _exact_unit(entry.get("ece_dn")) \
            if entry.get("ece_dn") is not None else None
        cal_ece_dn = _exact_unit(cal_m.get("ece_dn")) \
            if cal_m.get("ece_dn") is not None else None
        if (entry_ece_dn is None) != (cal_ece_dn is None) \
                or (cal_ece_dn is not None and (
                    cal_ece_dn > GATES.cal_max_ece
                    or not _close(entry_ece_dn, cal_ece_dn))):
            return False
        # Surviving-set hit rate: an integer hit count over
        # the surviving signals, or it was never counted.
        surviving = n_signals - n_refused
        if surviving < 1 or not _close(
                hit * surviving, round(hit * surviving)):
            return False
        # Stability: exactly the predeclared chunks, an
        # array_split of the scored rows (sizes differ by at
        # most one, summing to n_scored), each clearing the
        # bar, and a pooled AUC agreeing with the direction
        # AUCs it pools (min of the two in _verdict; a
        # rounded statement may sit within 0.011).
        if type(chunks) is not list \
                or len(chunks) != GATES.stability_chunks:
            return False
        chunk_ns = []
        for chunk in chunks:
            if type(chunk) is not dict:
                return False
            cn = _exact_count(chunk.get("n"))
            cauc = _exact_unit(chunk.get("auc"))
            if cn is None or cn < GATES.stability_min_chunk_n \
                    or cauc is None \
                    or cauc < GATES.stability_min_auc:
                return False
            chunk_ns.append(cn)
        if sum(chunk_ns) != n_scored \
                or max(chunk_ns) - min(chunk_ns) > 1:
            return False
        pooled = _exact_unit(stab_m.get("pooled_auc"))
        if pooled is None \
                or pooled < GATES.stability_min_auc \
                or abs(pooled - min(auc_up, auc_dn)) > 0.011:
            return False
        # Stated twins agree with the measurements they pool
        # (round11): pooled_auc_up/dn, the OOS pooled auc,
        # and the entry refused count are second statements,
        # never decoration beside a PASS.
        for key, stated in (("pooled_auc_up", auc_up),
                            ("pooled_auc_dn", auc_dn)):
            if key in stab_m:
                twin = _exact_unit(stab_m.get(key))
                if twin is None \
                        or twin < GATES.stability_min_auc \
                        or abs(twin - stated) > 0.011:
                    return False
        if "auc" in oos_m:
            twin = _exact_unit(oos_m.get("auc"))
            if twin is None or twin < GATES.oos_min_auc \
                    or abs(twin - min(auc_up, auc_dn)) > 0.05:
                return False
        return "refused" not in entry or _exact_count(
            entry.get("refused")) == n_refused
    return False


PROVENANCE_CHECK_FINDINGS = frozenset({
    "payload_not_object",
    "payload_too_large",
    "root_key_set",
    "provenance_not_object",
    "provenance_key_set",
    "legacy_17key_no_demo_binding",
    "legacy_25key_no_account_environment",
    "legacy_26key_no_symbol_point",
    "legacy_29key_no_tape_window",
    "legacy_30key_no_terminal_build",
    "legacy_31key_no_identity_binding_version",
    "legacy_32key_no_demo_identity_binding_version",
    "legacy_partial_provenance_label",
    "provenance_not_verified_fixture",
    "fixture_block_not_canonical",
    "fixture_claims_live",
    "evidence_level_mismatch",
    "provenance_state_invalid",
    "payload_not_clean",
    "attestation_key_absent",
    "attestation_key_short",
    "trigger_blocks_invalid",
    "payload_consistency_invalid",
    "attestation_key_generation_mismatch",
    "attestation_mismatch",
    "live_claim_gate_refused",
    "legacy_no_friction_spread_source",
    "friction_spread_source_inconsistent",
})

_PROVENANCE_33_KEYS = frozenset({
    "verified", "kind", "label", "source_count",
    "sources_sha256", "frame_sources_sha256",
    "cap_timestamp", "evaluated_frame_sources_sha256",
    "evaluated_rows", "evaluated_last_bar_close",
    "evaluated_first_bar_open", "key_id",
    "manifest_hash", "verification_hash", "bundle_hash",
    "captured_at", "demo_scope", "demo_bundle_hash",
    "demo_captured_at", "demo_key_id", "demo_gap_seconds",
    "demo_max_gap_seconds", "demo_identity_change_declared",
    "account_environment",
    "symbol_name", "symbol_digits", "symbol_point",
    "terminal_build", "identity_binding_version",
    "demo_identity_binding_version",
    "capture_authenticity_proven", "claim_scope",
    "attestation_hmac"})
# Pre-demo-binding-version label: the 33-key block minus
# the demo binding generation. Its demo generation was
# implied-by-complete, not label-recomputable; it refuses
# here exactly as every consumer does -- re-mint, never
# relabel/grandfather.
_LEGACY_32_KEYS = _PROVENANCE_33_KEYS - {
    "demo_identity_binding_version"}
# Pre-binding-version label: minus the real generation too.
_LEGACY_31_KEYS = _LEGACY_32_KEYS - {
    "identity_binding_version"}
# Pre-terminal-build label: the 31-key block minus the
# MT5 build. It names symbol/environment/window but not
# which terminal version produced the tape, so an
# old/patched-build tape reads exactly like a current
# one; it refuses here exactly as every consumer does.
_LEGACY_30_KEYS = _LEGACY_31_KEYS - {
    "terminal_build"}
# Pre-tape-window label: minus the first-bar opens too.
_LEGACY_29_KEYS = _LEGACY_30_KEYS - {
    "evaluated_first_bar_open"}
# Pre-symbol/point label: minus the symbol fields too.
_LEGACY_26_KEYS = _LEGACY_29_KEYS - {
    "symbol_name", "symbol_digits", "symbol_point"}
# Pre-export-environment label: minus account_environment
# and the symbol fields too.
_LEGACY_25_KEYS = _LEGACY_26_KEYS - {
    "account_environment"}
# Pre-demo-binding label: minus the eight captured/demo
# fields, account_environment, and the symbol fields.
# An attestation that still recomputes over a legacy
# payload proves only key-holder production of that old
# shape -- it never upgrades the label, and no
# dual-accept exists.
_LEGACY_17_KEYS = _LEGACY_25_KEYS - {
    "captured_at", "demo_scope", "demo_bundle_hash",
    "demo_captured_at", "demo_key_id", "demo_gap_seconds",
    "demo_max_gap_seconds", "demo_identity_change_declared"}
_ARTIFACT_ROOT_KEYS = frozenset({
    "fresh_start", "block_bars", "blocks_evaluated",
    "fresh_rows_graded", "variants", "live_variant",
    "live_allowed", "status", "provenance",
    "evidence_level", "friction_spread_source"})
# Pre-spread-source root: friction pricing basis unnamed,
# so fixture-default pricing reads exactly like bound-point
# pricing. Refused by name, never relabelled.
_LEGACY_ROOT_KEYS = _ARTIFACT_ROOT_KEYS - {
    "friction_spread_source"}

_CHECK_REMEDIES = {
    "legacy_17key_no_demo_binding":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_25key_no_account_environment":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_26key_no_symbol_point":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_29key_no_tape_window":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_30key_no_terminal_build":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_31key_no_identity_binding_version":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_32key_no_demo_identity_binding_version":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "legacy_partial_provenance_label":
        "re_run_pipeline_or_remeasure_to_mint_current_"
        "33key_provenance_never_relabel_legacy",
    "provenance_not_verified_fixture":
        "mint_fit_export_or_live_terminal_provenance_"
        "then_re_run_measurement_only_until_then",
    "attestation_key_absent":
        "set_gs_terminal_identity_key_to_the_signing_"
        "generation_then_recheck",
    "attestation_key_short":
        "set_gs_terminal_identity_key_to_the_signing_"
        "generation_then_recheck",
    "attestation_key_generation_mismatch":
        "recheck_under_the_signing_key_generation_or_"
        "re_mint_under_the_active_generation_never_relabel",
    "attestation_mismatch":
        "payload_was_altered_or_signed_by_another_key_"
        "re_run_from_the_bundle",
    "live_claim_gate_refused":
        "live_claim_does_not_pass_fresh_gate_live_"
        "treat_as_blocked_and_re_run",
    "legacy_no_friction_spread_source":
        "re_run_pipeline_or_remeasure_to_name_the_"
        "friction_spread_source_never_relabel_legacy",
    "friction_spread_source_inconsistent":
        "re_run_from_the_bundle_spread_source_must_match_"
        "provenance_kind_never_relabel",
}


def check_provenance_artifact(payload, key=None) -> dict:
    """Operator verdict on a persisted fresh-gate artifact.

    The standalone door the runbook lacked: given only the
    artifact JSON (no export, no re-evaluation, no minting),
    name exactly what its provenance is -- current 33-key
    verified (state + payload-clean + attestation under the
    signing key generation), honest fixture/unverified,
    legacy 17/25/26/29/30/31/32-key/partial label refused, or
    inconsistent -- with closed findings and a remedy.
    Findings and echoed fields carry no artifact strings
    beyond closed vocabularies (kind/demo_scope/
    account_environment/symbol_name/digits/point), the
    bounded terminal_build int, and the non-secret
    key_id fingerprint: a secret-shaped extra key or value
    is a finding, never an echo. ``verified`` is True only
    for the current shape attested under the presented key;
    ``gate_live`` is fresh_gate_live's own verdict (env key)
    and is never inferred from the claimed live triple.
    Capture authenticity stays unproven in every outcome.
    """
    findings: list[str] = []
    _spread_source_echo = None

    def _result(classification, verified=False, kind=None,
                key_id=None, demo_scope=None,
                account_environment=None, symbol_name=None,
                symbol_digits=None, symbol_point=None,
                terminal_build=None, identity_binding_version=None,
                demo_identity_binding_version=None,
                claimed_live=None, gate_live=False,
                attestation_valid=False):
        remedy = "re_run_from_the_bundle"
        for finding in findings:
            if finding in _CHECK_REMEDIES:
                remedy = _CHECK_REMEDIES[finding]
                break
        if classification == "verified_current":
            remedy = ("none_provenance_verified_capture_"
                      "authenticity_still_owed")
        return {
            "classification": classification,
            "verified": verified,
            "kind": kind,
            "key_id": key_id,
            "demo_scope": demo_scope,
            "account_environment": account_environment,
            "symbol_name": symbol_name,
            "symbol_digits": symbol_digits,
            "symbol_point": symbol_point,
            "terminal_build": terminal_build,
            "identity_binding_version":
                identity_binding_version,
            "demo_identity_binding_version":
                demo_identity_binding_version,
            "friction_spread_source": _spread_source_echo,
            "stated_live_claim": claimed_live,
            "attestation_valid": attestation_valid,
            "gate_live": gate_live,
            "capture_authenticity_proven": False,
            "claim_scope":
                "consistency_only_not_capture_authenticity",
            "findings": findings,
            "remedy": remedy,
        }

    if type(payload) is not dict:
        findings.append("payload_not_object")
        return _result("unverified_or_inconsistent")
    claimed_live = payload.get("live_allowed") \
        if type(payload.get("live_allowed")) is bool else None
    try:
        import json as _json
        if len(_json.dumps(payload, default=str,
                           allow_nan=False)) > 1_000_000:
            findings.append("payload_too_large")
            return _result("unverified_or_inconsistent",
                           claimed_live=claimed_live)
    except (TypeError, ValueError, RecursionError,
            MemoryError, OverflowError):
        findings.append("payload_not_clean")
        return _result("unverified_or_inconsistent",
                       claimed_live=claimed_live)
    # Root shape mirrors the consumer: the producer's ten
    # keys, plus the runner's trigger_blocks stamp (excluded
    # from the attestation by design). Anything else -- an
    # artifact_hash stamp included, which _payload_clean
    # refuses -- is a claim nobody judged.
    _spread_source_echo = payload.get(
        "friction_spread_source") if payload.get(
            "friction_spread_source") \
        in FRICTION_SPREAD_SOURCES else None
    if set(payload) in (_LEGACY_ROOT_KEYS,
                        _LEGACY_ROOT_KEYS
                        | {"trigger_blocks"}):
        findings.append("legacy_no_friction_spread_source")
    elif set(payload) not in (_ARTIFACT_ROOT_KEYS,
                              _ARTIFACT_ROOT_KEYS
                              | {"trigger_blocks"}):
        findings.append("root_key_set")
    elif _spread_source_echo is None:
        findings.append(
            "friction_spread_source_inconsistent")
    if "trigger_blocks" in payload:
        _trig = payload.get("trigger_blocks")
        _blocks = payload.get("blocks_evaluated")
        _max_trig = int(
            (pd.Timestamp.now(tz="UTC") - FRESH_START)
            / pd.Timedelta(hours=BLOCK_BARS)) + 1
        if type(_trig) is not int or _trig < 0 \
                or (type(_blocks) is int
                    and _trig < _blocks) \
                or _trig > max(1, _max_trig):
            findings.append("trigger_blocks_invalid")
    prov = payload.get("provenance")
    if type(prov) is not dict:
        findings.append("provenance_not_object")
        return _result("unverified_or_inconsistent",
                       claimed_live=claimed_live)
    kind = prov.get("kind") if prov.get("kind") in (
        "mt5_live", "mt5_export_verified",
        "fixture_or_unverified") else None
    key_id = prov.get("key_id") if type(
        prov.get("key_id")) is str and _re16.fullmatch(
            r"gsik1-[0-9a-f]{16}", prov["key_id"]) else None
    demo_scope = prov.get("demo_scope") if prov.get(
        "demo_scope") in (
            "demo_bundle_reverified_bound",
            "demo_bundle_reverified_"
            "identity_change_declared") else None
    account_environment = prov.get(
        "account_environment") if prov.get(
            "account_environment") in (
                "demo", "real", "contest") else None
    _sym_digits = {"XAUUSD": 2, "XAUUSDm": 3}
    symbol_name = prov.get("symbol_name") if prov.get(
        "symbol_name") in _sym_digits else None
    symbol_digits = prov.get("symbol_digits") if (
        symbol_name is not None
        and type(prov.get("symbol_digits")) is int
        and prov["symbol_digits"]
        == _sym_digits[symbol_name]) else None
    symbol_point = prov.get("symbol_point") if (
        symbol_digits is not None
        and type(prov.get("symbol_point")) is float
        and abs(prov["symbol_point"]
                - 10.0 ** -symbol_digits)
        <= 1e-6 * 10.0 ** -symbol_digits) else None
    # Echoed only as a bounded positive int: the build is
    # public version naming, but an unbounded digit string
    # dressed as a build is never echoed back.
    terminal_build = prov.get("terminal_build") if (
        type(prov.get("terminal_build")) is int
        and 0 < prov["terminal_build"] <= 999_999_999) \
        else None
    # Echoed only as exact int 3 on the live kind: legacy
    # generations, respellings, and a 3 dressed onto an
    # export/fixture lane are findings, never echoed as
    # bound (echo-alone consumers must not read bound).
    identity_binding_version = prov.get(
        "identity_binding_version") if (
        kind == "mt5_live"
        and type(prov.get("identity_binding_version")) is int
        and prov["identity_binding_version"] == 3) else None
    demo_identity_binding_version = prov.get(
        "demo_identity_binding_version") if (
        kind == "mt5_live"
        and type(prov.get(
            "demo_identity_binding_version")) is int
        and prov["demo_identity_binding_version"] == 3) \
        else None
    nested_live = False
    variants = payload.get("variants")
    if type(variants) is dict:
        for entry in variants.values():
            verdict = entry.get("verdict") \
                if type(entry) is dict else None
            if type(verdict) is dict and verdict.get(
                    "live_allowed") is True:
                nested_live = True
    live_claim = claimed_live is True \
        or payload.get("status") == "live" \
        or payload.get("live_variant") is not None \
        or nested_live
    prov_keys = set(prov)
    if prov_keys == _LEGACY_17_KEYS:
        findings.append("legacy_17key_no_demo_binding")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_17key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_25_KEYS:
        findings.append(
            "legacy_25key_no_account_environment")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_25key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_26_KEYS:
        findings.append("legacy_26key_no_symbol_point")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_26key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_29_KEYS:
        findings.append("legacy_29key_no_tape_window")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_29key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_30_KEYS:
        findings.append("legacy_30key_no_terminal_build")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_30key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_31_KEYS:
        findings.append(
            "legacy_31key_no_identity_binding_version")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_31key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys == _LEGACY_32_KEYS:
        findings.append(
            "legacy_32key_no_demo_identity_binding_version")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("legacy_32key_refused", kind=kind,
                       key_id=key_id, demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if prov_keys != _PROVENANCE_33_KEYS:
        if prov_keys < _PROVENANCE_33_KEYS \
                and prov.get("verified") is True:
            findings.append(
                "legacy_partial_provenance_label")
            if live_claim:
                findings.append("live_claim_gate_refused")
            return _result("legacy_partial_label_refused",
                           kind=kind, key_id=key_id,
                           demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                           claimed_live=claimed_live)
        findings.append("provenance_key_set")
        if live_claim:
            findings.append("live_claim_gate_refused")
        return _result("unverified_or_inconsistent",
                       kind=kind, key_id=key_id,
                       demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    if kind == "fixture_or_unverified":
        eval_hashes = prov.get(
            "evaluated_frame_sources_sha256")
        eval_rows = prov.get("evaluated_rows")
        eval_closes = prov.get("evaluated_last_bar_close")
        eval_opens = prov.get("evaluated_first_bar_open")
        cap = prov.get("cap_timestamp")
        evaluated_ok = (
            type(eval_hashes) is list
            and type(eval_rows) is list
            and type(eval_closes) is list
            and type(eval_opens) is list
            and len(eval_hashes) == len(eval_rows)
            == len(eval_closes) == len(eval_opens)
            and (eval_hashes == [] or (
                type(eval_hashes) is list
                and len(eval_hashes) == 5
                and len(set(eval_hashes)) == 5
                and all(type(h) is str and _HEX64.match(h)
                        for h in eval_hashes)))
            and (eval_rows == [] or (
                type(eval_rows) is list
                and len(eval_rows) == 5
                and all(type(r) is int and 0 < r <= 5_000_000
                        for r in eval_rows)
                and eval_rows == sorted(
                    eval_rows, reverse=True)))
            and (eval_closes == [] or (
                type(eval_closes) is list
                and len(eval_closes) == 5
                and all(type(c) is str
                        and _cap_timestamp_valid(c)
                        and c is not None
                        for c in eval_closes)))
            and (eval_opens == [] or (
                type(eval_opens) is list
                and len(eval_opens) == 5
                and all(type(o) is str
                        and _cap_timestamp_valid(o)
                        and o is not None
                        for o in eval_opens)))
            and (cap is None or (
                type(cap) is str
                and _cap_timestamp_valid(cap))))
        canonical = (
            prov.get("verified") is False
            and prov.get("label") == "fixture_or_unverified"
            and prov.get("source_count") == 0
            and prov.get("sources_sha256") == []
            and prov.get("frame_sources_sha256") == []
            and prov.get("key_id") is None
            and prov.get("manifest_hash") is None
            and prov.get("verification_hash") is None
            and prov.get("bundle_hash") is None
            and prov.get("captured_at") is None
            and prov.get("demo_scope") is None
            and prov.get("demo_bundle_hash") is None
            and prov.get("demo_captured_at") is None
            and prov.get("demo_key_id") is None
            and prov.get("demo_gap_seconds") is None
            and prov.get("demo_max_gap_seconds") is None
            and prov.get("demo_identity_change_declared")
            == []
            and prov.get("account_environment") is None
            and prov.get("symbol_name") is None
            and prov.get("symbol_digits") is None
            and prov.get("symbol_point") is None
            and prov.get("terminal_build") is None
            and prov.get("identity_binding_version") is None
            and prov.get("demo_identity_binding_version")
            is None
            and prov.get("capture_authenticity_proven")
            is False
            and prov.get("claim_scope") ==
            "consistency_only_not_capture_authenticity"
            and prov.get("attestation_hmac") is None
            and evaluated_ok)
        if not _spread_source_consistent(
                payload.get("friction_spread_source"), prov):
            findings.append(
                "friction_spread_source_inconsistent")
        if not canonical:
            findings.append("fixture_block_not_canonical")
        if payload.get("evidence_level") != (
                "fixture_or_unverified: measurement only, "
                "live blocked"):
            findings.append("evidence_level_mismatch")
        if live_claim or payload.get("status") != "blocked":
            findings.append("fixture_claims_live")
        if findings == [] or findings == [
                "evidence_level_mismatch"]:
            # Honest fixture (an evidence_level respelling
            # beside it is still named, never verified).
            if not findings:
                findings.append(
                    "provenance_not_verified_fixture")
            return _result("fixture_or_unverified",
                           kind=kind, key_id=key_id,
                           demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                           claimed_live=claimed_live)
        return _result("unverified_or_inconsistent",
                       kind=kind, key_id=key_id,
                       demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live)
    # Verified kinds (or a kind outside the vocabulary,
    # which the state check refuses by name below).
    if payload.get("evidence_level") != "verified_provenance":
        findings.append("evidence_level_mismatch")
    if not _provenance_verified_state(prov):
        findings.append("provenance_state_invalid")
    if not _spread_source_consistent(
            payload.get("friction_spread_source"), prov):
        findings.append(
            "friction_spread_source_inconsistent")
    try:
        clean = _payload_clean(payload)
    except Exception:  # noqa: BLE001 - fail closed, named
        clean = False
    if not clean:
        findings.append("payload_not_clean")
    from .provenance import (
        identity_key_bytes, identity_key_id,
        verify_payload_attestation)
    attestation_valid = False
    import os as _os
    _raw_key = key if key is not None else _os.environ.get(
        "GS_TERMINAL_IDENTITY_KEY")
    if _raw_key is None:
        findings.append("attestation_key_absent")
    elif identity_key_bytes(key) is None:
        findings.append("attestation_key_short")
    elif prov.get("key_id") != identity_key_id(key):
        findings.append(
            "attestation_key_generation_mismatch")
    elif not verify_payload_attestation(payload, key=key):
        findings.append("attestation_mismatch")
    else:
        attestation_valid = True
    # Producer cross-field arithmetic: an attested blocked
    # payload whose counts/variant set no evaluation could
    # have produced is inconsistent beside its provenance.
    _blocks = payload.get("blocks_evaluated")
    if payload.get("fresh_start") != \
            "2026-12-12 00:00:00+00:00" \
            or payload.get("block_bars") != BLOCK_BARS \
            or type(_blocks) is not int or _blocks < 0 \
            or payload.get("fresh_rows_graded") \
            != _blocks * BLOCK_BARS \
            or type(variants) is not dict \
            or set(variants) != {
                spec["name"] for spec in VARIANTS}:
        findings.append("payload_consistency_invalid")
    gate_live = False
    try:
        gate_live = fresh_gate_live(payload) is True
    except Exception:  # noqa: BLE001 - gate refuses, named
        gate_live = False
    if live_claim and not gate_live:
        findings.append("live_claim_gate_refused")
    if findings:
        return _result("unverified_or_inconsistent",
                       kind=kind, key_id=key_id,
                       demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                       claimed_live=claimed_live,
                       gate_live=gate_live,
                       attestation_valid=attestation_valid)
    return _result("verified_current", verified=True,
                   kind=kind, key_id=key_id,
                   demo_scope=demo_scope,
                       account_environment=account_environment,
                       symbol_name=symbol_name,
                       symbol_digits=symbol_digits,
                       symbol_point=symbol_point,
                       terminal_build=terminal_build,
                       identity_binding_version=
                       identity_binding_version,
                       demo_identity_binding_version=
                       demo_identity_binding_version,
                   claimed_live=claimed_live,
                   gate_live=gate_live,
                   attestation_valid=attestation_valid)


@_pinned16
def select_live(variants: dict) -> str | None:
    """First variant in PREDECLARED order passing all gates.
    Never the best score — that is selection on the test.
    A verdict carrying blockers has not passed, whatever its
    live_allowed/status claim — blockers are part of the
    verdict, not decoration beside it."""
    variants = _deep15(variants)
    if type(variants) is not dict or not _vocab_intact():
        return None
    for spec in VARIANTS:
        entry = variants.get(spec["name"])
        if type(entry) is not dict:
            continue
        # Synonym verdict dress beside the stated verdict
        # (round10) is a second live claim: refuse the
        # variant rather than pick a winner.
        if _synonym_extra(entry, {
                "n_scored", "abstained", "fit_failures",
                "auc_up", "auc_dn", "ece_up", "ece_dn",
                "fired", "fired_up", "fired_dn", "hit_rate",
                "base_up", "base_dn", "verdict"}):
            continue
        if any(k not in {
                "n_scored", "abstained", "fit_failures",
                "auc_up", "auc_dn", "ece_up", "ece_dn",
                "fired", "fired_up", "fired_dn", "hit_rate",
                "base_up", "base_dn", "refused", "verdict"}
                and not _honest_scalar(k, entry[k])
                for k in entry):
            continue
        verdict = entry.get("verdict") or {}
        if type(verdict) is dict and any(
                k not in {"live_allowed", "status", "blockers",
                          "gates", "gate_set_version", "system"}
                and not _honest_scalar(k, verdict[k])
                for k in verdict):
            continue
        if type(verdict) is dict and _synonym_extra(
                verdict, {"live_allowed", "status",
                          "blockers", "gates",
                          "gate_set_version", "system"}):
            continue
        if type(verdict) is dict \
                and verdict.get("live_allowed") is True \
                and type(verdict.get("status")) is str \
                and verdict.get("status") == "live" \
                and type(verdict.get("blockers", [])) is list \
                and verdict.get("blockers", []) == [] \
                and type(verdict.get("gate_set_version",
                                     GATE_SET_VERSION)) is str \
                and verdict.get("gate_set_version",
                                GATE_SET_VERSION) \
                == GATE_SET_VERSION \
                and type(verdict.get(
                    "system",
                    f"forecast-fresh-{spec['name']}")) is str \
                and verdict.get(
                    "system", f"forecast-fresh-{spec['name']}") \
                == f"forecast-fresh-{spec['name']}":
            return spec["name"]
    return None


# ------------------------------------------------------------ scoring

def _auc(y, p):
    y = label_array(y)
    p = prob_array(p)
    if y.ndim != 1 or p.ndim != 1 or len(y) != len(p):
        return None
    ok = np.isfinite(y) & np.isfinite(p)
    y, p = y[ok], p[ok]
    if len(np.unique(y)) < 2:
        return None
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, p))


def _ece(probs, labels, n_bins=10):
    # Non-probabilities are absent, not silently outside every
    # bin: probs of 2.0 / NaN used to read ECE 0.0 — perfect
    # calibration fabricated from corrupt scores. No usable
    # pairs = unmeasured (None), fail-closed at the gate.
    probs = prob_array(probs)
    labels = label_array(labels)
    if probs.ndim != 1 or labels.ndim != 1 \
            or len(probs) != len(labels) \
            or pos_int(n_bins) is None or n_bins > 1000:
        return None
    ok = np.isfinite(probs) & np.isfinite(labels)
    probs, labels = probs[ok], labels[ok]
    if not len(probs):
        return None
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


def _default_fit_predict(X, y_up, y_dn):
    """The house ensemble (_fit_on_rows) as fit_predict."""
    from .mtf import _fit_on_rows, calibrated_probs
    Xv = X.to_numpy(dtype=float)
    cols = list(X.columns)

    def fit_predict(_Xv, _yu, _yd, train_mask, rows):
        fitted = _fit_on_rows(Xv, y_up, y_dn, HORIZON,
                              train_mask, cols)

        def raw(dname):
            # Class-safe like calibrated_probs: a member whose
            # classes_ lacks 1 states nothing (NaN), never a
            # [:, 1] IndexError that kills the evaluation.
            parts = []
            for m in fitted["models"][dname].values():
                proba = np.asarray(m.predict_proba(Xv[rows]),
                                   dtype=float)
                classes = list(getattr(m, "classes_", [0, 1]))
                if proba.ndim == 2 and 1 in classes \
                        and len(proba) == len(rows):
                    parts.append(prob_array(
                        proba[:, classes.index(1)]))
                else:
                    parts.append(np.full(len(rows), np.nan))
            return np.nanmean(parts, axis=0) if parts \
                else np.full(len(rows), np.nan)
        return (raw("up"), raw("dn"),
                calibrated_probs(fitted, "up", Xv[rows]))

    return fit_predict


def _exact_prob_array(values):
    """prob_array with lying-subclass elements absent: a
    float subclass claiming 0.9 is not a stated probability."""
    if isinstance(values, np.ndarray) \
            and values.dtype.kind in "fiu":
        return prob_array(values)
    try:
        raw = np.asarray(values, dtype=object)
    except (TypeError, ValueError):
        return prob_array(values)
    if raw.ndim == 0:
        return prob_array(values)
    cleaned = np.array(
        [v if type(v) in (int, float) or (
            isinstance(v, (np.integer, np.floating))
            and type(v).__module__ == "numpy") else np.nan
         for v in raw.ravel()], dtype=float).reshape(raw.shape)
    return prob_array(cleaned)


@_pinned16
def evaluate_fresh(X, y_up, y_dn, atr_row, spread_row, *,
                   regimes=None, fit_predict=None,
                   fresh_start=FRESH_START,
                   block_bars=BLOCK_BARS,
                   provenance=None) -> dict:
    """Prequential cumulative verdict over complete fresh
    blocks. ``fit_predict(Xv, y_up, y_dn, train_mask, rows)``
    returns (p_up, p_dn, p_up_calibrated) for ``rows``.

    Measurement only: caller-supplied X/y cannot be bound to
    a provenance token's frames here, so any provenance is
    downgraded to fixture_or_unverified. The live path is
    evaluate_frames, which derives X from the bound frames
    itself and rechecks the binding first."""
    return _evaluate_fresh_core(
        X, y_up, y_dn, atr_row, spread_row, regimes=regimes,
        fit_predict=fit_predict, fresh_start=fresh_start,
        block_bars=block_bars, provenance=None)


@_pinned16
def _evaluate_fresh_core(X, y_up, y_dn, atr_row, spread_row, *,
                         regimes=None, fit_predict=None,
                         fresh_start=FRESH_START,
                         block_bars=BLOCK_BARS,
                         provenance=None,
                         evaluated=None, check_at=None,
                         spread_source=None,
                         spread_floor=0.001) -> dict:
    if spread_source is None:
        # Direct core callers with a minted token priced
        # from the bound frames; without one the spread
        # array is caller-supplied and says so.
        from .provenance import ProvenanceToken as _PT
        spread_source = SPREAD_SOURCE_BOUND \
            if type(provenance) is _PT \
            else SPREAD_SOURCE_CALLER
    if spread_source not in FRICTION_SPREAD_SOURCES:
        raise ValueError(
            "evaluate_fresh: friction spread source is not "
            "in the closed vocabulary")
    if not _vocab_intact():
        raise ValueError(
            "evaluate_fresh: verdict vocabulary is not intact")
    if type(X) is not pd.DataFrame or len(X.columns) == 0 \
            or any(type(c) is not str for c in X.columns) \
            or X.columns.duplicated().any() \
            or _respelled_dupes(X.columns) \
            or any(_synonym_key(c) for c in X.columns) \
            or any(X[c].dtype.kind not in "fiu" for c in X.columns) \
            or not isinstance(X.index, pd.DatetimeIndex) \
            or X.index.hasnans or X.index.duplicated().any() \
            or not X.index.is_monotonic_increasing:
        raise ValueError(
            "evaluate_fresh: X is not a clean numeric frame "
            "on a chronological index")
    _xv = X.to_numpy(dtype=float)  # perf21c: one materialisation
    if np.isinf(_xv).any() or (np.abs(_xv) > 1e12).any():
        raise ValueError(
            "evaluate_fresh: X carries infinite features — "
            "corrupt magnitudes are not measurements")
    times = pd.DatetimeIndex(X.index)

    def _aligned(values):
        # A Series is aligned by its stamps, never read
        # positionally: values in X order under reversed
        # stamps graded labels against the wrong bars and
        # still went live. Non-Series arrays are positional.
        if type(values) is pd.Series:
            if values.index.has_duplicates:
                return np.full(len(X), np.nan)
            return values.reindex(X.index)
        return values

    yu = label_array(_aligned(y_up))
    yd = label_array(_aligned(y_dn))
    if len(yu) != len(X) or len(yd) != len(X):
        raise ValueError(
            "evaluate_fresh: labels do not align with X")
    # Up/down labels are mutually exclusive: a row claiming
    # both outcomes is corrupt, not known.
    # A label exists only when its full forward window is in
    # the data: claimed outcomes for the last HORIZON rows
    # grade future bars that never happened (intel7c).
    known = np.isfinite(yu) & np.isfinite(yd) & (yu + yd <= 1) \
        & (np.arange(len(X)) + HORIZON < len(X))
    # Future tape (round9): rows whose label window ends
    # beyond a week past the wall clock are outcomes that
    # have not happened — a 2035 tape graded live on
    # perfect stated labels.  One block of clock/synthetic
    # headroom, never years.
    # One day of clock headroom (round10, tightened from
    # seven): a block whose label window ends six days out
    # graded live on outcomes that have not happened.
    _cap = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)
    _times_aware = times if times.tz is not None \
        else times.tz_localize("UTC")
    known &= np.asarray(
        _times_aware + pd.Timedelta(hours=HORIZON) <= _cap)
    blocks = plan_blocks(times, known, fresh_start, block_bars)
    # No regimes supplied = regimes UNKNOWN (trend 0 / vol -1),
    # never fabricated trend=up/vol=calm for every row: the
    # matched variants then abstain instead of re-grading
    # expanding_all under three more names.
    regimes = _clean_regimes(regimes, X.index)
    atr_arr = _numeric_array(_aligned(atr_row))
    spread_arr = _numeric_array(_aligned(spread_row))
    if len(atr_arr) != len(X):
        atr_arr = np.full(len(X), np.nan)
    if len(spread_arr) != len(X):
        spread_arr = np.full(len(X), np.nan)
    # Absurd ATR/spread magnitudes are unmeasurable friction
    # (refused), never a ratio that survives by scale.
    atr_arr = np.where((atr_arr >= 1e-4) & (atr_arr <= 1e6),
                       atr_arr, np.nan)
    spread_arr = np.where(
        (spread_arr >= 0) & (spread_arr <= 1e6),
        spread_arr, np.nan)
    if fit_predict is None:
        fit_predict = _default_fit_predict(X, y_up, y_dn)
    Xv = X.to_numpy(dtype=float)
    pos = np.arange(len(X))
    variants: dict[str, dict] = {}
    for spec in VARIANTS:
        p_up = np.full(len(X), np.nan)
        p_dn = np.full(len(X), np.nan)
        p_cal = np.full(len(X), np.nan)
        abstained = 0
        fit_failures = 0
        for block in blocks:
            base = known & (pos + HORIZON < block.min())
            groups = [block]
            if spec["match"]:
                keys = regimes.iloc[block][list(spec["match"])]
                groups = [block[(keys == key).all(axis=1)
                                 .to_numpy()]
                          for _key, key in
                          keys.drop_duplicates().iterrows()]
            for rows in groups:
                if not len(rows):
                    continue
                if any(regimes[col].iloc[rows[0]]
                       == (0 if col == "trend" else -1)
                       for col in spec["match"]):
                    # Unknown regime: a matched variant states
                    # nothing on these rows.
                    abstained += len(rows)
                    continue
                train = base.copy()
                for col in spec["match"]:
                    want = regimes[col].iloc[rows[0]]
                    train &= (regimes[col].to_numpy() == want)
                if train.sum() < MIN_TRAIN_ROWS:
                    abstained += len(rows)
                    continue
                # Callback dress (round12): fit_predict is
                # external code; clearing/rebinding a forecast
                # vocabulary, threshold or gate function
                # during it must not change the verdict
                # stated after it.  Snapshot and restore.
                import sys as _sys
                _snap = snapshot_modules([
                    name for name in _sys.modules
                    if name.startswith("goldenswing.forecast")])
                try:
                    # Copies (round9): a scorer mutating its
                    # inputs rewrote the caller's labels and
                    # the block plan for later variants.
                    def _copy_of(v):
                        if type(v) is pd.Series:
                            return v.copy(deep=True)
                        if isinstance(v, np.ndarray):
                            return v.copy()
                        if type(v) is list:
                            return list(v)
                        return v
                    up, dn, cal = fit_predict(
                        Xv.copy(), _copy_of(y_up),
                        _copy_of(y_dn), train.copy(),
                        rows.copy())
                except Exception:  # noqa: BLE001
                    # A fit that cannot train (e.g. single-class
                    # labels in a regime-matched subset — sklearn
                    # refuses) abstains on this group, recorded.
                    # It must not kill the whole evaluation: the
                    # old shape raised out of evaluate_fresh, no
                    # verdict was journaled, and the runner
                    # retried the same doomed fit every H1 bar.
                    abstained += len(rows)
                    fit_failures += 1
                    continue
                finally:
                    restore_modules(_snap)
                # A scorer emitting inf / >1 / wrong-length
                # probs states nothing on those rows.
                up, dn, cal = (_exact_prob_array(up),
                               _exact_prob_array(dn),
                               _exact_prob_array(cal))
                if any(a.ndim != 1 for a in (up, dn, cal)) \
                        or not (len(up) == len(dn) == len(cal)
                                == len(rows)):
                    abstained += len(rows)
                    continue
                p_up[rows], p_dn[rows], p_cal[rows] = up, dn, cal
        graded = np.concatenate(blocks) if blocks else \
            np.array([], dtype=int)
        # Scored only where ALL THREE stated probs are real
        # probabilities: a NaN dn/cal row used to enter AUC/ECE
        # and read as measured.
        scored = graded[np.isfinite(p_up[graded])
                        & np.isfinite(p_dn[graded])
                        & np.isfinite(p_cal[graded])] \
            if len(graded) else graded
        # Rows the scorer stated no probability for are
        # abstentions too: unrecorded, a scorer stating only
        # a favourable subset of each block read as full
        # coverage (n_scored + abstained < graded).
        unrecorded = max(0, len(graded) - len(scored)
                         - abstained)
        variants[spec["name"]] = _verdict(
            spec["name"], scored, yu, yd, p_up, p_dn, p_cal,
            atr_arr, spread_arr, abstained + unrecorded,
            fit_failures, spread_source=spread_source,
            spread_floor=spread_floor)
    # Predeclared means predeclared (intel6c): a caller
    # redefining "fresh" to an old window or a thin block
    # gets a measurement, never a live promotion — the
    # variant verdicts still report, live_allowed does not.
    try:
        predeclared = pd.Timestamp(fresh_start) == FRESH_START \
            and type(block_bars) is int \
            and block_bars == BLOCK_BARS
    except Exception:  # noqa: BLE001 — junk start is not fresh
        predeclared = False
    prov = _provenance_state(provenance, evaluated)
    # Provenance gate: gate arithmetic on fixture/unverified
    # tape is a measurement, never a live promotion. A live
    # verdict must also carry an identity-key HMAC
    # attestation over the whole payload; without the key
    # the measurement stands and live stays blocked.
    live_variant = select_live(variants) \
        if predeclared and prov["verified"] \
        and spread_source == SPREAD_SOURCE_BOUND \
        and _live_tape_fresh(
            prov.get("cap_timestamp"),
            prov.get("evaluated_last_bar_close"),
            at=check_at) else None
    payload = {
        "fresh_start": str(fresh_start),
        "block_bars": block_bars,
        "blocks_evaluated": len(blocks),
        "fresh_rows_graded": int(sum(len(b) for b in blocks)),
        "variants": variants,
        "live_variant": live_variant,
        "live_allowed": live_variant is not None,
        "status": "live" if live_variant else "blocked",
        "provenance": prov,
        "friction_spread_source": spread_source,
        "evidence_level": (
            "verified_provenance" if prov["verified"] else
            "fixture_or_unverified: measurement only, "
            "live blocked"),
    }
    if prov["verified"]:
        # Sign blocked-but-verified payloads too: the cap /
        # evaluated record is only tamper-evident inside
        # the attestation. Without the key a live claim
        # still blocks exactly as before.
        from .provenance import sign_payload
        attestation = sign_payload(payload)
        if attestation is None:
            if live_variant is not None:
                payload["live_variant"] = None
                payload["live_allowed"] = False
                payload["status"] = "blocked"
        else:
            payload["provenance"] = {
                **prov, "attestation_hmac": attestation}
    return payload


def _verdict(name, scored, yu, yd, p_up, p_dn, p_cal,
             atr_row, spread_row, abstained,
             fit_failures=0,
             spread_source=SPREAD_SOURCE_CALLER,
             spread_floor=0.001) -> dict:
    if not len(scored):
        # Explicit zero measurements: the unmeasured shape
        # lacked n_refused etc., so consumers reading the
        # measured dict crashed on an abstaining variant.
        verdict = evaluate_gates(
            system=f"forecast-fresh-{name}",
            oos={"n_holdout": 0, "auc_up": None, "auc_dn": None,
                 "horizon": HORIZON},
            calibration={"n": 0, "ece": None},
            friction={"n_signals": 0, "n_refused": 0,
                      "hit_rate": None,
                      "spread_source": spread_source,
                      "n_tick_median": 0, "n_bar_spread": 0},
            stability={"chunks": [], "pooled_auc": None})
        return {"n_scored": 0, "abstained": abstained,
                "fit_failures": fit_failures,
                "auc_up": None, "auc_dn": None, "ece_up": None,
                "fired": 0, "hit_rate": None, "verdict": verdict}
    up, dn, cal = p_up[scored], p_dn[scored], p_cal[scored]
    y_u, y_d = yu[scored], yd[scored]
    # An exact tie states no direction: firing it as UP
    # (hit read off y_up) fabricated a direction (intel6c).
    fired = (np.maximum(up, dn) >= THRESHOLD) \
        & (np.abs(up - dn) > 1e-9)
    hit = np.where(up >= dn, y_u, y_d)
    atr_s, spread_s = atr_row[scored], spread_row[scored]
    # Zero/epsilon spread is a corrupt quote, not free
    # execution (friction.py's floor): below one symbol
    # point the fired signal refuses, never survives.
    measurable = (np.isfinite(atr_s) & (atr_s > 0)
                  & np.isfinite(spread_s)
                  & (spread_s >= spread_floor))
    # Unmeasurable friction refuses: NaN spread/ATR used to
    # survive the gate as if friction were zero.
    refused = fired & (~measurable | (
        spread_s / np.where(measurable, atr_s, 1.0) > 0.10))
    surviving = fired & ~refused
    chunks = []
    for part in np.array_split(np.arange(len(scored)), 3):
        a_up = _auc(y_u[part], up[part])
        a_dn = _auc(y_d[part], dn[part])
        # The weaker direction governs: a direction with no
        # measurable AUC makes the chunk unmeasured, never
        # governed by the other direction alone (the other
        # producers' convention).
        chunks.append({"n": len(part),
                       "auc": min(a_up, a_dn)
                       if a_up is not None and a_dn is not None
                       else None})
    auc_up, auc_dn = _auc(y_u, up), _auc(y_d, dn)
    verdict = evaluate_gates(
        system=f"forecast-fresh-{name}",
        oos={"n_holdout": len(scored), "auc_up": auc_up,
             "auc_dn": auc_dn, "horizon": HORIZON},
        calibration={"n": len(scored),
                     "ece": _ece(cal, y_u),
                     # Down calibration: complement read
                     # against down labels, measured in-gate.
                     "ece_dn": _ece(1.0 - cal, y_d)},
        # n_signals is the fired total (friction.py's
        # convention); surviving here overstated the refused
        # ratio and checked the minimum on the wrong set.
        friction={"n_signals": int(fired.sum()),
                  "n_refused": int(refused.sum()),
                  "hit_rate": float(hit[surviving].mean())
                  if surviving.sum() else None,
                  "spread_source": spread_source,
                  "n_tick_median": 0,
                  "n_bar_spread": int(
                      (fired & measurable).sum())
                  if spread_source in (
                      SPREAD_SOURCE_BOUND,
                      SPREAD_SOURCE_FIXTURE) else 0},
        stability={"chunks": chunks,
                   "pooled_auc": min(
                       a for a in (auc_up, auc_dn)
                       if a is not None) if auc_up is not None
                   and auc_dn is not None else None})
    return {
        "n_scored": len(scored),
        "abstained": abstained,
        "fit_failures": fit_failures,
        "auc_up": auc_up, "auc_dn": auc_dn,
        "ece_up": _ece(cal, y_u),
        "ece_dn": _ece(1.0 - cal, y_d),
        "fired": int(fired.sum()),
        "hit_rate": float(hit[surviving].mean())
        if surviving.sum() else None,
        "base_up": float(y_u.mean()), "base_dn": float(y_d.mean()),
        "verdict": verdict,
    }


# ------------------------------------------------------------ frames

@_pinned16
def evaluate_frames(frames: dict, now=None,
                    provenance=None) -> dict:
    """Live adapter: stack frames -> MTF frame + labels +
    regimes -> cumulative fresh verdict. Same frame/label
    convention as scripts/forecast_fresh_gate.py.

    ``now`` caps the data at bars CLOSED by then: a frame
    carrying future-dated bars (broker server-time skew, a
    misconverted stamp) would otherwise mint labels from
    outcomes that have not happened and grade the fresh
    window on the future. The runner always passes it."""
    from . import mtf as mtf_mod
    from .labels import build_labels_for_horizon
    from .mtf import TF_MINUTES, build_mtf_frame
    # Input shape first (intel6b): junk frames crashed with
    # TypeError, and a selective-equality TF key answered
    # for "H1". Exact mapping, exact TF vocabulary, frames
    # are DataFrames or absent.
    # Unknown exact TFs (MN1) are skipped downstream, never
    # merged; lying keys / junk frames are refused here.
    if type(frames) is not dict or any(
            type(tf) is not str
            or (frame is not None
                and type(frame) is not pd.DataFrame)
            for tf, frame in frames.items()):
        raise ValueError(
            "evaluate_frames: frames is not a TF mapping")
    from .provenance import ProvenanceToken
    if type(provenance) is ProvenanceToken \
            and not provenance.frames_bound(frames):
        # Every kind rechecks the exact evaluated frames:
        # an export token bound to one tape must not grade
        # a swapped one, however fit its bundle was.
        provenance = None
    from .mtf import TF_MINUTES as _TF_MINUTES
    _tf_norms = set()
    for _tf in _TF_MINUTES:
        _tf_norms |= _key_norms(_tf)
    if any(tf not in _TF_MINUTES and tf != "MN1"
           and _key_norms(tf) & _tf_norms for tf in frames):
        # A respelled TF twin ("h1" beside "H1") is a second
        # claim on the clock, never a skipped unknown.
        raise ValueError(
            "evaluate_frames: frames is not a TF mapping")
    frames, cap = cap_frames(frames, now)
    if type(provenance) is ProvenanceToken:
        # Franken-tape: one fresh H1 bar appended to a
        # weeks-old tape passes last-bar lag; the head gap
        # names it. Provenance fails closed.
        _h1 = frames.get("H1")
        if _h1 is not None and len(_h1) >= 2:
            _idx = _h1.index
            if _idx.tz is None:
                _idx = _idx.tz_localize("UTC")
            _gap = (_idx.max() - _idx.sort_values()[-2]) \
                .total_seconds()
            if _gap > MAX_TAPE_LAG_SECONDS:
                provenance = None
    evaluated = _evaluated_record(frames, cap)
    if type(provenance) is ProvenanceToken and not \
            evaluated["evaluated_frame_sources_sha256"]:
        # Cap emptied (or stack incomplete): no evaluated
        # tape to name, provenance fails closed.
        provenance = None
    X = build_mtf_frame(frames)
    h1_close = mtf_mod.close_stamped_frames(frames)["H1"]
    atr = mtf_mod._atr(h1_close)
    labels = build_labels_for_horizon(
        h1_close, atr.to_numpy(dtype=float), HORIZON)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    atr_row = atr.reindex(X.index).to_numpy(dtype=float)
    # Unknown spread stays NaN (refused at the friction gate),
    # never 0 = fabricated zero friction.
    spread_col = h1_close["spread"].reindex(X.index) \
        if "spread" in h1_close \
        and not h1_close.columns.duplicated().any() else None
    # Bar spread is in points; price spread = points x point.
    # A bound token (export or live) carries the symbol
    # point in its explicit slot (XAUUSD 0.01 vs XAUUSDm
    # 0.001 -- 10x friction difference); reading it only
    # from the export identity priced a live XAUUSD tape
    # at the XAUUSDm point. Fixture/unverified measurement
    # keeps the XAUUSDm point and stays live-blocked by
    # provenance, never by pricing. A verified token with
    # no bound point cannot price friction honestly:
    # provenance fails closed.
    _point = 0.001
    if type(provenance) is ProvenanceToken:
        if provenance.symbol_point is None:
            provenance = None
        else:
            _point = provenance.symbol_point
    _spread_present = spread_col is not None \
        and spread_col.dtype.kind in "fiu"
    spread_row = (spread_col.to_numpy(dtype=float) * _point) \
        if _spread_present \
        else np.full(len(X), np.nan)
    # Name the pricing basis in the payload root: bound
    # point only when a provenance token survived every
    # recheck above; fixture default otherwise; absent
    # column refuses at the friction gate, named as such.
    if not _spread_present:
        _spread_source = SPREAD_SOURCE_ABSENT
    elif type(provenance) is ProvenanceToken:
        _spread_source = SPREAD_SOURCE_BOUND
    else:
        _spread_source = SPREAD_SOURCE_FIXTURE
    regimes = regime_labels(
        h1_close["close"].reindex(X.index),
        atr.reindex(X.index))
    return _evaluate_fresh_core(
        X, y_up, y_dn, atr_row, spread_row, regimes=regimes,
        provenance=provenance, evaluated=evaluated,
        check_at=cap, spread_source=_spread_source,
        spread_floor=_point)


def fresh_block_count(h1_index, now=None) -> int:
    """Cheap trigger count from the H1 index alone: complete
    blocks of fresh rows whose labels can exist (decision +
    horizon bars present). The full evaluation re-plans from
    the MTF frame; this only decides whether to wake it."""
    try:
        times = pd.DatetimeIndex(h1_index)
    except Exception:  # noqa: BLE001 — junk index counts nothing
        return 0
    if times.dtype.kind != "M":
        return 0
    if times.tz is None:
        times = times.tz_localize("UTC")
    times = times[~times.isna()].unique()
    if now is None:
        # Future-dated bars have no labels yet: cap at the
        # wall clock when the caller states no decision time.
        now = pd.Timestamp.now(tz="UTC")
    if now is not None:
        if isinstance(now, (bool, int, float, np.bool_,
                            np.integer, np.floating)) \
                or (isinstance(now, str) and type(now) is not str):
            return 0
        try:
            cap = pd.Timestamp(now)
        except Exception:  # noqa: BLE001 — junk clock counts 0
            return 0
        if pd.isna(cap):
            return 0
        if cap.tzinfo is None:
            cap = cap.tz_localize("UTC")
        cap = min(cap, pd.Timestamp.now(tz="UTC")
                  + pd.Timedelta(days=1))
        times = times[times <= cap]
    fresh_times = times[times >= FRESH_START]
    # Same coverage rule as plan_blocks: sparse rows are
    # not H1 coverage; count labelled blocks per contiguous
    # run only (intel6b).
    total = 0
    run_start = 0
    for i in range(1, len(fresh_times) + 1):
        if i == len(fresh_times) or fresh_times[i] \
                - fresh_times[i - 1] > pd.Timedelta(days=7):
            run = fresh_times[run_start:i]
            labelled = run[:max(0, len(run) - HORIZON)]
            # Same span rule as plan_blocks: a sparse tape is
            # not a week of H1 coverage (intel6c).
            total += sum(
                1 for j in range(len(labelled) // BLOCK_BARS)
                if _block_coverage_ok(
                    labelled,
                    np.arange(j * BLOCK_BARS,
                              (j + 1) * BLOCK_BARS)))
            run_start = i
    return total
