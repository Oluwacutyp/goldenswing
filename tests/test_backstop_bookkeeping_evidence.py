"""Survey finding 4.3 — the two order-path backstops.

AUDIT 2026-12-08 (external, f5cd0df2) OVERRIDES survey 4.3
on the stamped case: a candidate stamped execution-ineligible
at creation is a HARD refusal at the shared order boundary —
the order is refused, recorded via _record_blocked, journaled
with the real code, and never submitted.  Historical research
must never accidentally become live execution.

- (a) A candidate stamped execution-ineligible at creation
  (warmup / catch-up / replay provenance, expired validity
  window, unestablishable age) is refused at the shared order
  boundary: 0 orders, the refusal counted, the stamp journaled.
- (b) A child setup whose parent thesis closed, and a thesis
  gate that itself raises, still PLACE — the orphan state /
  the gate failure is journaled as evidence (survey 4.3 stands
  for the thesis lifecycle, which is evidence, not a refusal).

The journal shows 0 ``thesis_cut`` and 0 ``ineligible``
occurrences in the 10-day window, so these are proven with
constructed fixtures, not live counts.

Slice S1 note: the standing fixture target 3910.33 nets
~1.49R under the shared R floor's exact planner math, so
every fixture here is re-based to 3909.0 (~1.56R net) — the
minimum move that lets the PLACING tests place, so they keep
proving the backstop evidence, not the floor.  The verdict's
trigger target (3910.33) is untouched: it is evidence, not
the order's target.  (For the stamped tests the target is
moot — the refusal happens before the floor — but the shared
fixture keeps one shape.)
"""
from __future__ import annotations

from types import SimpleNamespace

from test_judgment_thesis_revision import (
    EP_SPIKE_CLOSE,
    _child_sig,
    _child_verdict,
    _create_thesis_via_cycle,
    _set_tick,
    _thesis_runner,
)

_EVIDENCE_PHRASES = (
    "execution-ineligible stamp",
    "orphan state is evidence only",
    "thesis gate unavailable",
)


def _journal_text(tmp_path) -> str:
    path = tmp_path / "mt5_journal.jsonl"
    return path.read_text() if path.exists() else ""


def _stamped_sig(**kw) -> SimpleNamespace:
    base = {"direction": -1, "index": 29, "score": 80.0,
            "entry_ref": 3930.786, "invalidation": 3944.42,
            "targets": [3909.0], "atr": 14.0, "factors": [],
            "kind": "fvg_limit", "execution_eligible": False,
            "ineligible_reason_code": "path.warmup_ineligible"}
    base.update(kw)
    return SimpleNamespace(**base)


def test_warmup_stamp_is_hard_refusal_at_boundary(tmp_path):
    """(a) AUDIT 2026-12-08: warmup provenance is a HARD refusal
    at the shared order boundary — the order is refused, counted
    via _record_blocked, journaled with the real code, and never
    submitted.  The stamp is still journaled; nothing places."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), _stamped_sig(), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == []
    assert len(runner.executor.positions()) == 0
    assert not any(k.startswith("ineligible::") for k in stats)
    assert runner._blocked_total == 1
    assert runner._blocked_leg_counts == {"other": 1}
    text = _journal_text(tmp_path)
    assert "order refused fvg_limit: execution-ineligible stamp " \
        "(path.warmup_ineligible)" in text
    assert "warmup / ineligible candidate never submitted" in text


def test_unestablishable_age_stamp_is_hard_refusal_at_boundary(
        tmp_path):
    """(a) AUDIT 2026-12-08: unestablishable age (gate.data) is
    a HARD refusal at the shared order boundary — the trade is
    refused because the bookkeeping cannot prove when the signal
    was born, and the refusal is counted and journaled, never
    submitted."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"),
        _stamped_sig(ineligible_reason_code="gate.data"), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == []
    assert len(runner.executor.positions()) == 0
    assert not any(k.startswith("ineligible::") for k in stats)
    assert runner._blocked_total == 1
    assert runner._blocked_leg_counts == {"other": 1}
    text = _journal_text(tmp_path)
    assert "order refused fvg_limit: execution-ineligible stamp " \
        "(gate.data)" in text
    assert "warmup / ineligible candidate never submitted" in text


def test_orphaned_child_places_with_evidence(tmp_path):
    """(b) parent thesis invalidated mid-flight: the child
    places, the orphan state is journaled as evidence."""
    runner = _thesis_runner(tmp_path)
    _create_thesis_via_cycle(runner)
    _set_tick(runner, EP_SPIKE_CLOSE)
    runner._judgment_thesis_cycle(
        candidate={"direction": -1, "entry": 3945.5,
                   "stop": 3960.0, "targets": [3930.0],
                   "playbook": "order_block"},
        decision={"result": "qualified"},
        playbook="order_block", ts="2026-11-03 14:00:00+00:00")
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), _child_sig(targets=[3909.0]), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == ["market"]
    assert len(runner.executor.positions()) == 1
    assert not any(k.startswith("thesis_cut") for k in stats)
    text = _journal_text(tmp_path)
    assert "order proceeding fvg_limit despite parent thesis " \
        "thesis-1 being invalidated" in text
    assert "evidence only (survey 4.3)" in text


def test_gate_raising_is_evidence_not_refusal(tmp_path):
    """(b) the thesis keeper raising: a bug or a gap in the
    keeper must not kill the trade — journaled, proceeded."""
    runner = _thesis_runner(tmp_path)
    _create_thesis_via_cycle(runner)

    class _RaisingKeeper:
        def gate_check(self, **kw):
            raise RuntimeError("keeper exploded")

    runner._thesis_keeper = _RaisingKeeper()
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), _child_sig(targets=[3909.0]), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == ["market"]
    assert len(runner.executor.positions()) == 1
    assert not any(k.startswith("thesis_cut") for k in stats)
    text = _journal_text(tmp_path)
    assert "thesis gate unavailable " \
        "(RuntimeError: keeper exploded)" in text
    assert "the desk's own path decides (survey 4.3)" in text


def test_live_thesis_child_places_without_evidence_note(
        tmp_path):
    """Control: a child of a LIVE thesis places and no
    backstop evidence note appears — the boundary only notes
    what it actually saw."""
    runner = _thesis_runner(tmp_path)
    _create_thesis_via_cycle(runner)
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), _child_sig(targets=[3909.0]), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == ["market"]
    assert len(runner.executor.positions()) == 1
    text = _journal_text(tmp_path)
    assert not any(p in text for p in _EVIDENCE_PHRASES)


def test_clean_order_places_without_evidence_note(tmp_path):
    """Control: an unstamped, never-parented order places and
    no backstop evidence note appears."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, 3930.786)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), _child_sig(targets=[3909.0]), stats,
        verdict=_child_verdict(), entry_bar=29)
    assert runner.executor.sent_kinds == ["market"]
    assert len(runner.executor.positions()) == 1
    text = _journal_text(tmp_path)
    assert not any(p in text for p in _EVIDENCE_PHRASES)
