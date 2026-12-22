"""Battery80 slice C pins: dissent demotes a mint, never
erases a refusal; weighed contradictory evidence is not a
veto flag; the dispatch snapshot and the outbox write seam
survive their fault shapes.  Both halves pinned: the honest
record counts, the forged/dissenting twin still fails closed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox as outbox_mod
from goldenswing.alerts.model import Alert
from goldenswing.alerts.outbox import write_alert
from goldenswing.execution.funnel import summarize_evaluations

TS = (datetime.now(timezone.utc)
      - timedelta(hours=1)).isoformat()
_FILL = {"result": "accepted", "order_result": "placed_pending",
         "execution_eligible": True, "reason_code": None,
         "analytical_verdict": {"verdict": "qualified"}}
_REFUSED = {"result": "refused",
            "order_result": "refused_in_order_path",
            "execution_eligible": True,
            "reason_code": "risk.friction",
            "analytical_verdict": {"verdict": "qualified"}}


def _slot(decision, **extra):
    rec = {"type": "evaluation", "playbook": "qm_m5",
           "outcome": "candidate_emitted",
           "evaluation_clock": "m5_close", "ts": TS,
           "run_id": "run1", "decision": decision, **extra}
    return summarize_evaluations(
        [rec], ["qm_m5"])["by_playbook"]["qm_m5"]


def test_refusal_survives_agreeing_assessment_dissent():
    # The honest friction record: assessment.verdict
    # "rejected" AGREES with the terminal refusal.
    slot = _slot(dict(_REFUSED),
                 assessment={"verdict": "rejected"})
    assert slot["terminal"]["refused"] == 1
    assert slot["terminal"]["unresolved"] == 0
    assert slot["refusals_by_code"] == {"risk.friction": 1}
    # The same assessment beside a fill still demotes the
    # mint — dissent is not weakened, only aimed.
    slot = _slot(dict(_FILL),
                 assessment={"verdict": "rejected"})
    assert slot["terminal"]["ordered"] == 0
    assert slot["terminal"]["unresolved"] == 1


def test_weighed_contradictory_evidence_is_not_a_veto():
    slot = _slot(dict(_FILL), evidence={
        "supporting": ["displacement_break"],
        "contradictory": [(
            "against structural D1 bias +1 (weighed as "
            "evidence, not a veto)")]})
    assert slot["terminal"]["ordered"] == 1
    assert slot["terminal"]["unresolved"] == 0
    # Phrase dissent inside an item, a scalar true-flag,
    # and a verdict dict under the same key all still
    # dissent beside the fill.
    for contra in (["order was not filled"], True, "yes",
                   [{"verdict": "refused"}]):
        slot = _slot(dict(_FILL),
                     evidence={"contradictory": contra})
        assert slot["terminal"]["ordered"] == 0, contra
        assert slot["terminal"]["unresolved"] == 1, contra


def test_honest_vocabulary_survives_record_level():
    slot = _slot(dict(_FILL), session_id="abc123",
                 session_open=TS, pin_bar=True,
                 token_count=5, fencing_token=3,
                 sweep_index=2,
                 planned_targets=[2010.0, 2020.0])
    assert slot["terminal"]["ordered"] == 1


def test_dispatch_snapshot_survives_evil_aliases():
    class Evil(C.CommandRouter):
        armed = False

    def getter(self):
        if Evil.armed:
            raise RuntimeError("aliases boom")
        return {}

    Evil.aliases = property(getter, lambda s, v: None)
    router = Evil(owner_chat_id=111, registry={},
                  aliases={}, bot_username="OurBot")
    Evil.armed = True
    snap = C._dispatch_snapshot(router)  # never raises
    C._dispatch_restore(router, snap)    # never raises


def test_outbox_atomic_seam_resolves_at_call_time(
        tmp_path, monkeypatch):
    real = outbox_mod._atomic_write
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real(path, data)

    monkeypatch.setattr(outbox_mod, "_atomic_write", flaky)
    alert = Alert(alert_id="B80C1", instrument="XAUUSD",
                  mode="swing", direction=1,
                  kind="sweep_reversal", score=78.0,
                  is_golden=True, entry_ref=2000.0,
                  entry_zone=(1999.0, 2001.0),
                  invalidation=1990.0, targets=[2010.0],
                  factors=["CHoCH confirms"],
                  timestamp="2026-12-14 12:00", bar_index=500,
                  text="b80c")
    with pytest.raises(OSError):
        write_alert(tmp_path, alert, "telegram")
    assert calls["n"] == 2  # the patched seam actually ran
    assert list(tmp_path.iterdir()) == []  # rolled back
    monkeypatch.undo()
    assert write_alert(tmp_path, alert, "telegram")
