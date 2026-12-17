"""Market-context snapshot for live judgment (audit P1).

The harvest audit's central finding: the live QM M5 judgment does
not visibly use the market context.  At 23:26 UTC the situation
engine said H1/M5 were ``conflicting``, but the contemporaneous
QM M5 judgment recorded ``bias_d1: null``, ``bias_h4: null``,
``tf_agreement: {}``, ``confluence: {}`` and confidence ``1.0``.

This module is the repair's data half — pure, no runner, no
keeper, no I/O — so the core and the tests can build it from a
situation snapshot dict alone:

- :func:`role_map_for_playbook` — the blueprint §6 role map for a
  registered playbook, derived from the registry spec exactly the
  way the slice's ``role_map_for`` derives it (the live engine's
  own registry spec is the source of truth both derive from;
  the two QM natives keep their established maps).  A test pins
  all 31 maps equal to the slice's, so a drift is a named
  failure, not a silent fork.  The live engine does NOT import
  the slice infrastructure — the derivation is reproduced here.
- :func:`build_market_context_snapshot` — the versioned,
  timestamp-aligned ``MarketContextSnapshot`` as plain data: each
  timeframe's state (bar timestamp, freshness, structure,
  volatility, momentum, regime), the explicit relationships with
  evidence, ``bias_d1``/``bias_h4``, ``tf_agreement`` (the
  per-TF bias majority, reader-shaped) and ``confluence`` (the
  directional relationships' agreement, zone-free).  Built from
  the engine's own situation keeper snapshot — never a second,
  parallel state engine.  A TF state whose bar timestamp is
  after ``as_of`` is excluded with the reason named, never
  silently used and never forward-filled.
- :func:`classify_context_use` — per-relationship used / ignored
  / irrelevant for one judgment, with the reason and the bearing.
  Computed by the measurement (judgment.py / the Go rung), which
  is the one authority on which aggregate source fed the verdict.

The snapshot's own ``tf_agreement`` / ``confluence`` are the
snapshot's measurements (what the situation's states say); the
verdict's ``tf_agreement`` / ``confluence`` are the CHOSEN ones
(the reader's when the reader ran, else the snapshot's — exactly
one source feeds the verdict, never double-counted).  The usage
record is verdict-scoped: it says what each relationship did in
THIS judgment.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from .playbook_registry import spec_for, trigger_tf_of

#: Definition version stamped on every snapshot.  A definition
#: change bumps this, so a record never silently means a new
#: thing under an old version.  v2 (gs-core v0.3 port): the
#: snapshot carries ``anchor_independent`` (the playbook's
#: registry flag — see :func:`compute_anchor`).
MARKET_CONTEXT_VERSION = 2

#: The situation engine's timeframes, in ladder order (the
#: keeper's SITUATION_TFS — live/situation.py).
SITUATION_TFS: tuple[str, ...] = ("D1", "H4", "H1", "M30", "M15",
                                   "M5")

#: Confluence votes the candidate direction when at least this
#: many directional relationships bear with it — the same floor
#: as the Paul reader's zone confluence (live/tf_reader.py
#: CONFLUENCE_MIN_PIECES = 2; pinned by test).
CONFLUENCE_MIN_PIECES = 2

#: One step above a formation clock on the nine-ladder (the
#: slice's ABOVE_TF — goldenswing/intelligence/data.py).  D1 is
#: its own context: W1 is not in the slice, so the ladder stops
#: there.
ABOVE_TF: dict[str, str] = {
    "H4": "D1", "H2": "H4", "H1": "H2", "M30": "H1",
    "M15": "M30", "M5": "M15", "M3": "M5", "M1": "M3",
}

#: Relationship kinds that carry a directional bearing (the
#: live/relationships.py kinds).  The rest (independent, nested,
#: transitioning, or an unmeasured kind) have no directional
#: bearing on a candidate.
DIRECTIONAL_KINDS: frozenset[str] = frozenset({
    "aligned", "correcting", "conflicting", "reversal_attempt",
})

#: The two QM natives' established role maps (the bundle's maps
#: — the slice's _QM_ROLE_MAPS, reproduced verbatim here so the
#: live derivation matches the slice exactly; the pin test
#: proves it).
_QM_ROLE_MAPS: dict[str, dict] = {
    "qm_m5": {
        "context_tf": "H4", "formation_tf": "M5",
        "refinement_tf": "M15", "trigger_tf": "M5",
        "entry_tf": "M5", "management_tf": "M5",
        "invalidation_tf": "M5",
        "expected_horizon": "M5 scalp, 30-120 min",
    },
    "qm_d1": {
        "context_tf": "D1", "formation_tf": "D1",
        "refinement_tf": None, "trigger_tf": "D1",
        "entry_tf": "D1", "management_tf": "D1",
        "invalidation_tf": "D1",
        "expected_horizon": "D1 swing, multi-day",
    },
}

#: The snapshot dict's key order (insertion order).  The Go rung
#: emits the same order (judgment_go/judgment.go) — strict mode
#: compares the verdicts byte-for-byte, so this order is part of
#: the contract, not a style choice.
_SNAPSHOT_KEYS: tuple[str, ...] = (
    "version", "situation_id", "created_at", "as_of",
    "max_bar_ts", "per_tf", "relationships", "bias_d1", "bias_h4",
    "tf_agreement", "confluence", "role_map", "playbook",
    "excluded_tfs", "anchor_independent",
)


def _dir(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value in (1, -1):
        return int(value)
    if isinstance(value, float) and value in (1.0, -1.0):
        return int(value)
    return 0


def _conf(value):
    """Regime confidence is a share in [0, 1]; inf/5/-3/True
    is unmeasured, never a strength."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    v = float(value)
    return v if math.isfinite(v) and 0.0 <= v <= 1.0 else None


def compute_anchor(*, bias_d1, bias_h4, regime_conf_d1=None,
                   regime_conf_h4=None, direction=None,
                   anchor_independent=False) -> dict:
    """The D1+H4 anchor (gs-core v0.3 port — relations.rs ``relate()``,
    reference/relations_research.py: the one cross-timeframe rule the
    data supports — lower-timeframe reversals traded AGAINST the
    higher-timeframe bias lost ~0.4 ATR per trade in BOTH halves).

    The Rust anchor reads CONTINUOUS biases (|bias| > 0.15, agree in
    sign).  The Python snapshot carries DISCRETE D1/H4 bias (-1/0/1),
    so the Python anchor is: side = sign agreement of the discrete
    biases (both ±1 and equal — exactly the Rust rule with |bias| = 1
    > 0.15); strength = mean D1/H4 ``regime_confidence`` when measured,
    else None (never invented).  The Rust bias gradation (0.05 / 0.1 /
    0.15 thresholds distinguishing weak from strong) collapses to one
    agreement check on discrete bias.

    ``direction`` is the candidate's direction (+1 / -1 / None):
    the ``action`` reads the anchor relative to it — with / against /
    no_anchor / independent / no_direction.  The anchor NEVER votes:
    it is a named reading on the record; the existing ``htf_bias``
    read already votes the D1+H4 agreement once (judgment.py).
    The Go rung mirrors this function exactly (same fields, same
    strings, strength rounded to 4 decimals) — strict mode compares
    the verdicts field by field.

    Returns the anchor block: ``side`` (+1 / -1 / 0), ``strength``
    (float | None), ``d1_bias`` / ``h4_bias`` (the inputs, ±1 | None),
    ``action`` and ``reason`` (the reading, in words).
    """
    d1 = _dir(bias_d1) or None
    h4 = _dir(bias_h4) or None
    direction = _dir(direction) or None
    if d1 is not None and d1 == h4:
        side = d1
    else:
        side = 0
    confs = [c for c in (_conf(regime_conf_d1),
                         _conf(regime_conf_h4)) if c is not None]
    strength = (round(sum(confs) / len(confs), 4)
                if side != 0 and confs else None)
    if anchor_independent is True:
        action = "independent"
    elif direction not in (1, -1):
        action = "no_direction"
    elif side == 0:
        action = "no_anchor"
    elif side == direction:
        action = "with"
    else:
        action = "against"

    def _bias_text(b):
        return f"{b:+d}" if b is not None else "absent"

    if side != 0:
        strength_text = (f"{strength:.2f}" if strength is not None
                         else "unmeasured")
        base = (f"D1+H4 anchor {side:+d} (strength {strength_text}): "
                f"D1 bias {d1:+d}, H4 bias {h4:+d}")
    else:
        base = (f"no D1+H4 anchor: D1 bias {_bias_text(d1)}, "
                f"H4 bias {_bias_text(h4)} — the higher timeframes "
                f"do not agree")
    if action == "with":
        tail = (f" — candidate {'LONG' if direction == 1 else 'SHORT'} "
                f"with the anchor")
    elif action == "against":
        tail = (f" — candidate {'LONG' if direction == 1 else 'SHORT'} "
                f"against the anchor")
    elif action == "independent":
        tail = (" — anchor-independent playbook: the anchor does not "
                "govern this route")
    elif action == "no_direction":
        tail = " — no candidate direction"
    else:
        tail = ""
    return {"side": side, "strength": strength,
            "d1_bias": d1, "h4_bias": h4, "action": action,
            "reason": base + tail}


def role_map_for_playbook(name: str) -> dict:
    """The blueprint §6 role map for ``name`` (a plain dict, the
    TimeframeRoleMap shape — context / formation / refinement /
    trigger / entry / management / invalidation /
    expected_horizon).  Derived from the registry spec exactly
    as the slice's ``role_map_for`` derives it; raises
    ValueError when unregistered."""
    if not isinstance(name, str):
        raise ValueError(  # noqa: TRY004 - unregistered contract
            f"unregistered playbook {name!r}")
    if name in _QM_ROLE_MAPS:
        return dict(_QM_ROLE_MAPS[name])
    spec = spec_for(name)
    if spec is None:
        raise ValueError(f"unregistered playbook {name!r}")
    formation = spec.native_tf
    trigger = trigger_tf_of(name) or formation
    return {
        "context_tf": ABOVE_TF.get(formation, formation),
        "formation_tf": formation,
        "refinement_tf": spec.refinement_tf,
        "trigger_tf": trigger,
        "entry_tf": trigger,
        "management_tf": formation,
        "invalidation_tf": formation,
        "expected_horizon": f"{trigger} {spec.management_horizon}",
    }


#: Clocks a role map may name (the nine-ladder + W1/MN1).
_ROLE_TFS = frozenset({
    "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1",
    "W1", "MN1"})


def role_tfs(role_map: dict | None) -> set[str]:
    """The timeframes a role map names (invalidation may list
    several, comma-separated — the roles docstring).  Exact
    canonical clock strings only: str()-coercing junk minted
    role TFs ("123", "['D1']", "X9") that widened the
    confluence scope (judge6c)."""
    out: set[str] = set()
    if not isinstance(role_map, dict):
        return out
    for key in ("context_tf", "formation_tf", "refinement_tf",
                "trigger_tf", "entry_tf", "management_tf",
                "invalidation_tf"):
        value = dict.get(role_map, key)
        if not isinstance(value, str):
            continue
        for tf in str.__str__(value).split(","):
            tf = tf.strip()
            if tf in _ROLE_TFS:
                out.add(tf)
    return out


def _parse_ts(value) -> datetime | None:
    """An ISO timestamp as an aware datetime, or None when the
    value is not a parseable timestamp.  Accepts ISO strings
    AND datetime / pandas Timestamp values — the live path
    passes the runner's _evaluation_now(), a Timestamp, and
    the alignment exclusion must run on it too (before this
    fix a Timestamp read as unparseable, so as_of_dt was None
    and no TF was ever excluded for being after as_of)."""
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _iso_ts(value):
    """A timestamp as its ISO string, or the value unchanged
    when it is already a string (None stays None).  The
    snapshot is a JSON-shaped wire record: every timestamp in
    it is a string, so the Python rung, the Go rung (which
    reads the JSON request) and the journal all see the same
    value.  The string form is ``isoformat()`` — the same
    conversion the Go request builder (``_jsonable``) applies
    to a Timestamp."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _bias_of(digest) -> int | None:
    if not isinstance(digest, dict):
        return None
    return _dir(dict.get(digest, "bias")) or None


def _word(value):
    if isinstance(value, str) and 0 < len(value) <= 256 \
            and not any(ord(c) < 32 for c in value):
        return str.__str__(value)
    return None


def _bounded(value, lo, hi):
    """Finite exact number inside [lo, hi], else None.  A
    stored NaN/inf/1e308 freshness or atr_ratio is a corrupt
    read downstream code would trust as measured (judge6c)."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) and lo <= out <= hi \
        else None


def _tf_digest(state) -> dict | None:
    """One timeframe's state, reduced to the snapshot's fields.
    None when there is no state (an unbuilt TF stays absent,
    never invented)."""
    if not isinstance(state, dict):
        return None
    vol = dict.get(state, "volatility") or {}
    if not isinstance(vol, dict):
        vol = {}
    mom = dict.get(state, "momentum") or {}
    if not isinstance(mom, dict):
        mom = {}
    phase = dict.get(state, "phase") or {}
    if not isinstance(phase, dict):
        phase = {}
    bias = dict.get(state, "bias")
    word = dict.get(state, "direction_word")
    bars = dict.get(state, "bars")
    return {
        "bar_timestamp": dict.get(state, "last_close"),
        "freshness_s": _bounded(
            dict.get(state, "freshness_s"), 0.0, 1e9),
        "bias": (_dir(bias) or
                 (0 if type(bias) in (int, float) and bias == 0
                  else None)),
        "direction_word": word if word in (
            "up", "down", "flat") else None,
        "structure_phase": _word(
            dict.get(state, "structure_phase")),
        "regime_label": _word(dict.get(state, "regime_label")),
        "regime_confidence": _conf(
            dict.get(state, "regime_confidence")),
        "volatility_state": _word(dict.get(vol, "atr_state")),
        "volatility_atr_ratio": _bounded(
            dict.get(vol, "atr_ratio"), 0.0, 1e4),
        "momentum_band": _word(dict.get(mom, "band")),
        "momentum_displacement": _bounded(
            dict.get(mom, "displacement"), -1e4, 1e4),
        "phase_label": _word(dict.get(phase, "label")),
        "readiness": _word(dict.get(state, "readiness")),
        "bars": bars if type(bars) is int
        and 0 <= bars <= 10 ** 9 else None,
    }


def _snapshot_tf_agreement(per_tf: dict,
                           direction) -> dict:
    """The per-TF bias majority, reader-shaped (the Paul
    reader's tf_agreement: agree/conflict/absent relative to
    the candidate direction, strict majority, note).  A tie, or
    no measured bias at all, votes nothing (majority 0)."""
    agree: list[str] = []
    conflict: list[str] = []
    absent: list[str] = []
    neutral: list[str] = []
    missing: list[str] = []
    if not isinstance(per_tf, dict):
        per_tf = {}
    direction = _dir(direction)
    votes = {1: 0, -1: 0}
    for tf in SITUATION_TFS:
        digest = dict.get(per_tf, tf)
        bias = _bias_of(digest)
        if bias is None:
            if digest is None:
                # No state at all for this TF — genuinely
                # missing, not merely flat.
                missing.append(tf)
            else:
                # State present, but no direction measured —
                # the TF is flat/neutral.  Its bars are there;
                # they just vote nothing.
                neutral.append(tf)
            absent.append(tf)
            continue
        votes[bias] += 1
        if direction:
            (agree if bias == direction else conflict).append(tf)
    majority = 0
    if votes[1] > votes[-1]:
        majority = 1
    elif votes[-1] > votes[1]:
        majority = -1
    if direction:
        note = (f"{len(agree)} TFs agree "
                f"({','.join(agree) or 'none'}), "
                f"{len(conflict)} conflict "
                f"({','.join(conflict) or 'none'}), "
                f"{len(neutral)} no direction "
                f"({','.join(neutral) or 'none'} — read, flat), "
                f"{len(missing)} missing "
                f"({','.join(missing) or 'none'} — no data)")
    else:
        note = ("no candidate direction — majority only: "
                f"{votes[1]} up, {votes[-1]} down, "
                f"{len(neutral)} no direction "
                f"({','.join(neutral) or 'none'} — read, flat), "
                f"{len(missing)} missing "
                f"({','.join(missing) or 'none'} — no data)")
    return {"agree": agree, "conflict": conflict,
            "absent": absent, "neutral": neutral,
            "missing": missing, "majority": majority, "note": note}


def _relationship_bearing(rel: dict, direction) -> int | None:
    """The direction a relationship's evidence supports (+1 /
    -1), 0 when it is contested (conflicting / reversal
    attempt — the pair is split, so it bears no clean
    direction), None when the kind has no directional bearing
    at all.  The bearing is the MARKET direction, not
    with/against the candidate: the caller compares it to the
    candidate's direction."""
    if not isinstance(rel, dict):
        return None
    kind = dict.get(rel, "kind")
    if type(kind) is not str or kind not in DIRECTIONAL_KINDS:
        return None
    # The htf must actually be the slower clock: a reversed
    # pair (M5 dressed as htf over D1) voted the fast clock
    # as the "slower trend" over the HTF anchor (judge7c).
    htf, ltf = dict.get(rel, "htf"), dict.get(rel, "ltf")
    if type(htf) is not str or type(ltf) is not str \
            or htf not in _REL_TFS or ltf not in _REL_TFS \
            or _REL_TFS.index(htf) >= _REL_TFS.index(ltf):
        return None
    ev = dict.get(rel, "evidence") or {}
    if not isinstance(ev, dict):
        return None
    bias_h = dict.get(ev, "bias_h")
    bias_l = dict.get(ev, "bias_l")
    if kind == "aligned":
        bh, bl = _dir(bias_h), _dir(bias_l)
        return bh if bh and bh == bl else None
    if kind == "correcting":
        # The slower trend stands; the faster move is a
        # counter-move inside it — the bearing is the slower
        # bias.
        return _dir(bias_h) or None
    # conflicting / reversal_attempt: the pair is split or the
    # slower bias is being tested — contested, named, not a
    # vote.
    return 0


def _snapshot_confluence(relationships: list, *,
                         role_map, direction) -> dict:
    """The directional relationships' agreement with the
    candidate direction — the snapshot's confluence (zone-free:
    the snapshot has no zone, so the pieces are the pairs
    themselves).  Votes the candidate direction when at least
    CONFLUENCE_MIN_PIECES relationships bear with it, and
    votes AGAINST it when at least that many bear against and
    fewer bear with it (symmetric confluence, measured
    2026-12-12: for-only confluence could never dissent, so
    the judgment competition heard it only as support;
    symmetric improved take expectancy both halves on the
    real export, -0.048R -> -0.013R raw-candidate population).
    Fewer either way is a note, not a vote.  Scoped to the
    playbook's role
    timeframes when a role map is given; unscoped when not."""
    tfs = role_tfs(role_map) if role_map else None
    direction = _dir(direction)
    pieces: list[str] = []
    against: list[str] = []
    contested: list[str] = []
    if not isinstance(relationships, (list, tuple)):
        relationships = []
    seen_pairs: set[frozenset] = set()
    for rel in relationships[:256]:
        if not isinstance(rel, dict):
            continue
        htf, ltf = dict.get(rel, "htf"), dict.get(rel, "ltf")
        if type(htf) is not str or type(ltf) is not str \
                or htf not in _REL_TFS or ltf not in _REL_TFS \
                or _REL_TFS.index(htf) >= _REL_TFS.index(ltf) \
                or frozenset((htf, ltf)) in seen_pairs:
            continue
        seen_pairs.add(frozenset((htf, ltf)))
        if tfs is not None and htf not in tfs and ltf not in tfs:
            continue
        bearing = _relationship_bearing(rel, direction)
        if bearing is None:
            continue
        name = f"rel:{htf}->{ltf}:{dict.get(rel, 'kind')}"
        if bearing == 0:
            contested.append(name)
        elif direction and bearing == direction:
            pieces.append(name)
        elif direction and bearing == -direction:
            against.append(name)
    score = len(pieces)
    # Majority rule (judgment lane 2026-12-12): the side with
    # more pieces votes when it clears the minimum; a tie is
    # contested, no vote.  The old order voted FOR whenever
    # score >= minimum even with more pieces against (2 for /
    # 4 against voted for) — asymmetric, contradicting the
    # symmetric contract above.
    if direction and score >= CONFLUENCE_MIN_PIECES \
            and score > len(against):
        direction_out = direction
    elif direction \
            and len(against) >= CONFLUENCE_MIN_PIECES \
            and len(against) > score:
        direction_out = -direction
    else:
        direction_out = 0
    note = (f"snapshot confluence: {score} agreeing "
            f"relationships ({', '.join(pieces) or 'none'}), "
            f"{len(against)} against "
            f"({', '.join(against) or 'none'}), "
            f"{len(contested)} contested "
            f"({', '.join(contested) or 'none'}) — votes "
            f"{direction_out} (for >= {CONFLUENCE_MIN_PIECES} "
            f"votes with, against >= {CONFLUENCE_MIN_PIECES} "
            f"votes against)")
    return {"zone": None, "pieces": pieces, "against": against,
            "contested": contested, "score": score,
            "direction": direction_out, "note": note}


#: Clocks relationships may pair (the nine-ladder;
#: live/relationships.py PAIRS include H2/M3/M1 pairs even
#: though the snapshot's per_tf carries six clocks).
_REL_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
            "M3", "M1")

#: Relationship kinds the engine emits (live/relationships.py).
_REL_KINDS = DIRECTIONAL_KINDS | frozenset({
    "independent", "nested", "transitioning"})


def _clean_relationships(raw, per_tf: dict,
                         excluded=frozenset()) -> list[dict]:
    """Relationships the snapshot may carry/vote with.

    A forged relationship list minted confluence votes:
    evidence contradicting the per-TF biases, fake clocks
    (X9->Y9), the same pair under two kinds / reversed
    (double-voting one pair), and pairs whose TFs were
    excluded as future bars (judge6c).  One unordered pair of
    distinct canonical clocks, both present in ``per_tf``,
    evidence biases matching the digests, first wins; the
    record is a sanitized copy, never aliased to the caller.
    """
    out: list[dict] = []
    if not isinstance(raw, (list, tuple)):
        return out
    seen: set[frozenset] = set()
    for rel in raw[:256]:
        if not isinstance(rel, dict):
            continue
        htf, ltf = dict.get(rel, "htf"), dict.get(rel, "ltf")
        kind = dict.get(rel, "kind")
        if type(htf) is not str or type(ltf) is not str \
                or htf not in _REL_TFS or ltf not in _REL_TFS \
                or _REL_TFS.index(htf) >= _REL_TFS.index(ltf):
            # Reversed pair: the fast clock dressed as the
            # slower trend outvoted the HTF anchor (judge7c).
            continue
        if kind is not None and (type(kind) is not str
                                 or kind not in _REL_KINDS):
            continue
        pair = frozenset((htf, ltf))
        if pair in seen:
            continue
        if htf in excluded or ltf in excluded:
            # A pair touching a future/excluded bar never
            # votes.  A pair whose TF state is simply absent
            # (partial stack) is the producer's own record
            # and still carries (judgment2 contract).
            continue
        digest_h, digest_l = dict.get(per_tf, htf), dict.get(per_tf, ltf)
        if kind in DIRECTIONAL_KINDS and (
                digest_h is None or digest_l is None):
            # A directional kind whose TF states were never
            # measured carried unchecked evidence into a
            # confluence vote (judge8c).  The producer's
            # absent pair is kind=None / insufficient_state —
            # that record still carries; a claimed alignment
            # with no states behind it does not.
            continue
        ev = dict.get(rel, "evidence")
        if not isinstance(ev, dict):
            ev = {}
        bias_h = dict.get(ev, "bias_h")
        bias_l = dict.get(ev, "bias_l")
        # Evidence must agree with the states it claims to
        # relate; a mismatch is a forged bearing.
        def _ev_bias(v):
            return _dir(v) or (0 if type(v) in (int, float)
                               and v == 0 else None)

        # A present-but-unmeasured bias (digest bias None)
        # is a measured absence: evidence claiming a bias
        # for it is forged, exactly like a contradicting
        # one (judge7c).  Only a wholly absent TF state
        # (partial stack) carries the producer's record.
        if digest_h is not None and _ev_bias(bias_h) \
                != dict.get(digest_h, "bias"):
            continue
        if digest_l is not None and _ev_bias(bias_l) \
                != dict.get(digest_l, "bias"):
            continue
        seen.add(pair)
        clean_ev = {}
        for key, value in list(dict.items(ev))[:32]:
            if not isinstance(key, str) or len(key) > 64:
                continue
            if key in ("bias_h", "bias_l"):
                clean_ev[key] = _dir(value) or (
                    0 if type(value) in (int, float)
                    and value == 0 else None)
            elif isinstance(value, bool) or value is None:
                clean_ev[key] = value
            elif isinstance(value, (int, float)):
                clean_ev[key] = _bounded(value, -1e7, 1e7)
            elif isinstance(value, str):
                clean_ev[key] = _word(value)
        out.append({
            "htf": htf, "ltf": ltf,
            "source": _word(dict.get(rel, "source")) or "engine",
            "version": dict.get(rel, "version")
            if type(dict.get(rel, "version")) is int else None,
            "kind": kind,
            "reason": _word(dict.get(rel, "reason")) or "",
            "evidence": clean_ev,
        })
    return out


def _anchor_independent_for(playbook) -> bool:
    """Whether ``playbook`` trades independently of the D1+H4
    anchor (its registry ``anchor_independent`` flag).  False for
    an unregistered playbook and for every playbook today — the
    research supports the anchor for all of them, including
    sweeps; the flag exists so the owner can declare independence
    per playbook later, and the mechanism is tested via a flagged
    test spec."""
    if not playbook:
        return False
    spec = spec_for(str(playbook))
    if spec is None:
        return False
    return bool(getattr(spec, "anchor_independent", False))


def build_market_context_snapshot(situation, *, as_of,
                                  direction=None, playbook=None,
                                  role_map=None) -> dict | None:
    """The versioned, timestamp-aligned MarketContextSnapshot
    from the engine's own situation snapshot dict (the keeper's
    ``latest()`` — ``per_tf`` + ``relationships`` + id).  None
    when there is no situation.  ``as_of`` is the judgment's
    timestamp: a TF state whose bar timestamp is after it is
    excluded (named in ``excluded_tfs``) — the snapshot uses
    only bars closed by the judgment's ``as_of``, never a later
    bar.  ``direction`` is the candidate's direction (the
    agreement/confluence read is relative to it); ``playbook``
    / ``role_map`` scope the confluence to that playbook's
    clocks."""
    if not isinstance(situation, dict):
        return None
    per_tf_in = dict.get(situation, "per_tf") or {}
    if not isinstance(per_tf_in, dict):
        per_tf_in = {}
    as_of_dt = _parse_ts(as_of)
    # One state dict object aliased under many TF keys is one
    # frame claiming to be many clocks: it voted as six
    # agreeing timeframes (judge8c).  Every TF sharing the
    # identity is excluded — which clock it really is cannot
    # be proven.  Distinct dicts with equal content are the
    # producer's own records and still count.
    _identity_tfs: dict[int, list[str]] = {}
    for _tf in _REL_TFS:
        _raw = dict.get(per_tf_in, _tf)
        if isinstance(_raw, dict):
            _identity_tfs.setdefault(id(_raw), []).append(_tf)
    _aliased_tfs = {tf for tfs in _identity_tfs.values()
                    if len(tfs) > 1 for tf in tfs}
    per_tf: dict = {}
    excluded: list[str] = []
    max_bar_dt = None
    max_bar_ts = None
    for tf in SITUATION_TFS:
        if tf in _aliased_tfs:
            excluded.append(tf)
            per_tf[tf] = None
            continue
        digest = _tf_digest(dict.get(per_tf_in, tf))
        if digest is not None and as_of_dt is None:
            # Unparseable as_of proves nothing closed by then:
            # every TF is excluded, never future bars served.
            excluded.append(tf)
            per_tf[tf] = None
            continue
        if digest is not None and as_of_dt is not None:
            bar_dt = _parse_ts(digest.get("bar_timestamp"))
            if bar_dt is None or bar_dt > as_of_dt:
                excluded.append(tf)
                per_tf[tf] = None
                continue
            if bar_dt is not None and (max_bar_dt is None
                                       or bar_dt > max_bar_dt):
                max_bar_dt = bar_dt
                max_bar_ts = digest.get("bar_timestamp")
        per_tf[tf] = digest
    # Relationship evidence is validated against the
    # situation's own nine-clock states (timestamp-gated
    # the same way), not only the snapshot's six digests:
    # H4->H2 / M5->M3 pairs are legitimate desk pairs.
    rel_digests: dict = {}
    rel_excluded: set[str] = set()
    for tf in _REL_TFS:
        if tf in _aliased_tfs:
            rel_excluded.add(tf)
            continue
        digest = _tf_digest(dict.get(per_tf_in, tf)) \
            if isinstance(per_tf_in, dict) else None
        if digest is None:
            continue
        bar_dt = _parse_ts(digest.get("bar_timestamp")) \
            if as_of_dt is not None else None
        if bar_dt is not None and bar_dt <= as_of_dt:
            rel_digests[tf] = digest
        else:
            rel_excluded.add(tf)
    relationships = _clean_relationships(
        dict.get(situation, "relationships"), rel_digests,
        excluded=rel_excluded)
    fields = {
        "version": MARKET_CONTEXT_VERSION,
        "situation_id": _word(dict.get(situation,
                                       "situation_id")),
        "created_at": _iso_ts(dict.get(situation, "created_at"))
        if isinstance(dict.get(situation, "created_at"),
                      (str, datetime)) else None,
        "as_of": _iso_ts(as_of)
        if isinstance(as_of, (str, datetime)) else None,
        "max_bar_ts": _iso_ts(max_bar_ts)
        if isinstance(max_bar_ts, (str, datetime)) else None,
        "per_tf": per_tf,
        "relationships": relationships,
        "bias_d1": _bias_of(per_tf.get("D1")),
        "bias_h4": _bias_of(per_tf.get("H4")),
        "tf_agreement": _snapshot_tf_agreement(per_tf, direction),
        "confluence": _snapshot_confluence(
            relationships, role_map=role_map, direction=direction),
        # A sanitized copy: the caller's dict aliased into the
        # snapshot could be mutated after the verdict read it.
        "role_map": ({k: _word(dict.get(role_map, k))
                      for k in ("context_tf", "formation_tf",
                                "refinement_tf", "trigger_tf",
                                "entry_tf", "management_tf",
                                "invalidation_tf",
                                "expected_horizon")
                      if k in role_map}
                     if isinstance(role_map, dict) else None),
        "playbook": _word(playbook),
        "excluded_tfs": excluded,
        "anchor_independent": _anchor_independent_for(playbook),
    }
    # The key order is the contract (see _SNAPSHOT_KEYS) — the
    # Go rung emits it identically.
    return {key: fields[key] for key in _SNAPSHOT_KEYS}


def classify_context_use(snapshot, *, role_map, direction,
                         aggregates_source: str) -> list[dict]:
    """Per-relationship used / ignored / irrelevant for ONE
    judgment, with the reason and the bearing.

    ``aggregates_source`` is "snapshot" when the snapshot fed
    at least one of the verdict's aggregates (tf_agreement /
    confluence), else "reader" (the reader's chart-based
    aggregates fed the verdict).  The classification is
    verdict-scoped: it says what each relationship did in THIS
    judgment, not what the snapshot measured.

    - relevant: either TF is a role TF for the playbook;
    - used: directional + relevant + the snapshot fed the
      aggregates (the relationship's bearing is the market
      direction it supports; 0 = contested — named, not a vote);
    - ignored: relevant but no directional bearing (independent
      / nested / transitioning / insufficient state), or the
      reader fed the aggregates, or no role map was known;
    - irrelevant: neither TF is a role TF for the playbook.
    """
    if not isinstance(snapshot, dict):
        return []
    rels = dict.get(snapshot, "relationships")
    if not isinstance(rels, (list, tuple)):
        rels = []
    direction = _dir(direction)
    tfs = role_tfs(role_map) if role_map else set()
    out: list[dict] = []
    seen_pairs: set[frozenset] = set()
    for rel in rels[:256]:
        if not isinstance(rel, dict):
            continue
        htf = dict.get(rel, "htf")
        ltf = dict.get(rel, "ltf")
        kind = dict.get(rel, "kind")
        # Unhashable/junk identity is ignored, never a crash
        # and never "used" (judge6c); one pair, one record.
        if type(htf) is not str or type(ltf) is not str \
                or htf not in _REL_TFS or ltf not in _REL_TFS \
                or _REL_TFS.index(htf) >= _REL_TFS.index(ltf) \
                or (kind is not None
                    and (type(kind) is not str
                         or kind not in _REL_KINDS)) \
                or frozenset((htf, ltf)) in seen_pairs:
            out.append({
                "htf": htf if isinstance(htf, str) else None,
                "ltf": ltf if isinstance(ltf, str) else None,
                "source": "engine", "kind": kind
                if isinstance(kind, str) else None,
                "status": "ignored", "bearing": None,
                "reason": "unreadable or duplicate relationship "
                          "— not classified as used"})
            continue
        seen_pairs.add(frozenset((htf, ltf)))
        base = {"htf": htf, "ltf": ltf,
                "source": _word(dict.get(rel, "source"))
                or "engine",
                "kind": kind}
        if aggregates_source not in ("snapshot", "reader"):
            # A junk/respelled source minted "used" records:
            # only the two named sources classify (judge6c).
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": "aggregates source unreadable "
                                  "— relationships not "
                                  "classified as used"})
            continue
        if aggregates_source == "reader":
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": ("the reader's chart-based "
                                   "agreement/confluence supplied "
                                   "the verdict's aggregates for "
                                   "this candidate; the snapshot's "
                                   "relationships are recorded but "
                                   "did not feed the verdict")})
            continue
        if not role_map:
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": ("no role map for this "
                                   "evaluation — the snapshot's "
                                   "relationships could not be "
                                   "classified for a playbook")})
            continue
        if htf not in tfs and ltf not in tfs:
            out.append({**base, "status": "irrelevant",
                        "bearing": None,
                        "reason": (f"neither {htf} nor {ltf} is a "
                                   "role timeframe for this "
                                   f"playbook (roles: "
                                   f"{sorted(tfs)})")})
            continue
        if kind is None:
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": ("insufficient state — "
                                   f"{(_word(dict.get(rel, 'reason')) or 'bias unmeasured')}")})
            continue
        if kind not in DIRECTIONAL_KINDS:
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": (f"no directional bearing "
                                   f"({kind} — "
                                   f"{(_word(dict.get(rel, 'reason')) or '') or ''})")})
            continue
        # Evidence contradicting the snapshot's own per-TF
        # biases is a forged bearing, never "used" (judge8c).
        # TFs outside the snapshot's six clocks carry no
        # digest to check against (desk pairs H2/M3/M1).
        _per_tf = dict.get(snapshot, "per_tf")
        _ev = dict.get(rel, "evidence")
        _forged = False
        if isinstance(_per_tf, dict) and isinstance(_ev, dict):
            for _tf_name, _bias_key in (
                    (htf, "bias_h"), (ltf, "bias_l")):
                if _tf_name not in SITUATION_TFS:
                    continue
                _digest = dict.get(_per_tf, _tf_name)
                if not isinstance(_digest, dict):
                    _forged = True
                    break
                _claimed = _dir(dict.get(_ev, _bias_key)) or (
                    0 if type(dict.get(_ev, _bias_key))
                    in (int, float)
                    and dict.get(_ev, _bias_key) == 0 else None)
                if _claimed != dict.get(_digest, "bias"):
                    _forged = True
                    break
        if _forged:
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": "evidence contradicts the "
                                  "snapshot's per-TF biases "
                                  "— forged bearing, not used"})
            continue
        bearing = _relationship_bearing(rel, direction)
        if bearing is None:
            out.append({**base, "status": "ignored",
                        "bearing": None,
                        "reason": (f"{kind} but the bearing could "
                                   "not be measured (bias "
                                   "unmeasured)")})
            continue
        if kind in ("conflicting", "reversal_attempt"):
            reason = (f"{kind}: {(_word(dict.get(rel, 'reason')) or '') or ''} — "
                      "contested, named in the record, not a vote "
                      "(disagreement is evidence, never a veto)")
        else:
            if direction:
                side = ("with" if bearing == direction
                        else "against")
            else:
                side = "no bearing on (no candidate direction)"
            reason = (f"{kind}: {(_word(dict.get(rel, 'reason')) or '') or ''} — "
                      f"bears {side} the candidate direction")
        out.append({**base, "status": "used", "bearing": bearing,
                    "reason": reason})
    return out
