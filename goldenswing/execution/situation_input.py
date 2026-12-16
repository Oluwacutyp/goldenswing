"""MarketSituation as a governing input (Phase 1, item 1).

Pass 0 built the situation as a measurement and stamped only its id
onto funnel records — no decision path read it.  Phase 1 promotes it
to an input of the governing decision: the runner's judgment
evaluation reads the situation's per-timeframe states into its
market-state picture, and the funnel record names what the situation
contributed.  The situation casts NO vote on the verdict (owner
correction 2026-11-24): its direction alignment is evidence on the
record, never a penalty for a setup that fights the daily picture.

This module is the pure shape of that input — no runner, no keeper,
no I/O — so the core and the tests can build it from a snapshot dict
alone:

- ``situation_contribution(snapshot, intended_tf, direction)`` reads
  the snapshot's ``per_tf`` states (the live/situation.py schema:
  ``regime_label`` / ``structure_phase`` / ``direction_word`` /
  ``regime_confidence`` / ``volatility.atr_state`` per TF) plus the
  direction alignment of those states against the candidate's
  direction.  None when no snapshot exists (or it carries no TF
  states at all) — an absent situation is an absent input, never
  an assumed one.
- The alignment is ONE net vote for the whole situation (the sign
  of the sum of the per-TF direction votes), never one vote per TF:
  the per-TF directions are one measurement of the same market, and
  counting each TF separately would stack five confirmations of one
  read.  ``d1_opposed`` names the D1 direction opposing the
  candidate.  Both ride the record as evidence — the core reads the
  block into its market-state picture and casts no vote from it.
- ``direction_word`` is the bedrock vocabulary (live/regime.py):
  "up" / "down" / "flat".  "flat" (and anything absent or unknown)
  abstains — it is not a vote for either side.
"""
from __future__ import annotations

import math

#: Direction words the situation engine emits (live/regime.py),
#: mapped to the judgment core's +/-1 direction vocabulary.
_DIRECTION_VOTES = {"up": 1, "down": -1}

#: The situation engine's clocks (live/situation.py
#: SITUATION_TFS).  Only these may vote: a forged snapshot
#: carrying fake ("X0".."X9") or respelled ("d1", "D1 ") TFs
#: minted extra alignment votes that outvoted D1 opposition
#: (judge6c).
_SITUATION_TFS = ("D1", "H4", "H2", "H1", "M30",
                  "M15", "M5", "M3", "M1")


def _word(value):
    """A bounded clean string field, else None — NaN/huge/
    control-char claims are absent, never stored verbatim."""
    if isinstance(value, str) and 0 < len(value) <= 256 \
            and not any(ord(c) < 32 for c in value):
        return value
    return None


def _conf(value):
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) and 0.0 <= out <= 1.0 \
        else None


def _direction_vote(word) -> int | None:
    """+1 / -1 for a direction word, None when it abstains
    ("flat", absent, or anything unrecognised)."""
    if isinstance(word, str):
        return _DIRECTION_VOTES.get(word)
    return None


def situation_contribution(snapshot, *, intended_tf,
                           direction) -> dict | None:
    """The situation's contribution to one evaluation.

    ``snapshot`` is the MarketSituation snapshot dict
    (``per_tf`` + ``situation_id``); ``intended_tf`` the
    evaluation's timeframe; ``direction`` the candidate's
    direction (+1 / -1) or None when the evaluation carries no
    candidate.  Returns None when there is no snapshot (or no
    TF states in it) — the caller then attaches nothing and the
    record stays byte-identical to its pre-Phase-1 shape.
    """
    if not isinstance(snapshot, dict):
        return None
    # Stored values, never a lying dict subclass's claimed
    # ones: dict.get bypasses an overridden get (judge6c).
    per_tf = dict.get(snapshot, "per_tf") or {}
    if not isinstance(per_tf, dict) or not per_tf:
        return None
    # Exact int direction only: True/1.0/an __eq__-lying object
    # all read as +1 under ``in (1, -1)`` and cast votes.
    d = direction if type(direction) is int \
        and direction in (1, -1) else 0
    reads: dict[str, dict] = {}
    votes: dict[str, int] = {}
    for tf in _SITUATION_TFS:
        state = dict.get(per_tf, tf)
        if not isinstance(state, dict):
            continue
        vol = dict.get(state, "volatility") or {}
        if not isinstance(vol, dict):
            vol = {}
        word = dict.get(state, "direction_word")
        reads[tf] = {
            "regime_label": _word(dict.get(state, "regime_label")),
            "structure_phase": _word(
                dict.get(state, "structure_phase")),
            "direction_word": word if word in (
                "up", "down", "flat") else None,
            "regime_confidence": _conf(
                dict.get(state, "regime_confidence")),
            "volatility_state": _word(dict.get(vol, "atr_state")),
        }
        if d:
            vote = _direction_vote(word)
            if vote is not None:
                votes[tf] = 1 if vote == d else -1
    if not reads:
        return None
    total = sum(votes.values())
    net = 0 if total == 0 else (1 if total > 0 else -1)
    intended = intended_tf if isinstance(intended_tf, str) \
        and intended_tf in _SITUATION_TFS else None
    return {
        "situation_id": _word(dict.get(snapshot, "situation_id")),
        "intended_tf": intended,
        "intended": reads.get(intended) or {},
        "per_tf": reads,
        "alignment": {
            "per_tf": votes,
            "net": net,
            "d1_opposed": votes.get("D1") == -1,
        },
    }
