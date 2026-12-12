"""Symmetric snapshot confluence (judgment lane 2026-12-12).

For-only confluence could never dissent in the judgment
competition.  Measured on the real export (predeclared
variants, scripts/judgment_variants.py): symmetric confluence
improved take expectancy in both halves.
"""
from goldenswing.execution.market_context import (
    _snapshot_confluence,
)


def _rel(htf, ltf, bias):
    return {"htf": htf, "ltf": ltf, "kind": "aligned",
            "evidence": {"bias_h": bias, "bias_l": bias}}


def test_confluence_votes_against_when_relationships_bear_against():
    rels = [_rel("D1", "H4", -1), _rel("H4", "H1", -1)]
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == -1
    assert len(out["against"]) == 2


def test_confluence_for_still_votes_with():
    rels = [_rel("D1", "H4", 1), _rel("H4", "H1", 1),
            _rel("H1", "M15", -1)]
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == 1


def test_confluence_thin_either_way_no_vote():
    rels = [_rel("D1", "H4", -1)]
    out = _snapshot_confluence(rels, role_map=None, direction=1)
    assert out["direction"] == 0
