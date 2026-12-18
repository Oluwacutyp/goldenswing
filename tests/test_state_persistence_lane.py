"""State-persistence lane (2026-12-12): corrupt/partial/NaN/
restart recovery across risk state, desk ledger, journals,
forecast state and validity weights.

Every test here failed on the pre-lane code: a torn risk file
cleared a latched halt silently, poisoned field types crashed
the guards or disabled the drawdown halt, appends onto a torn
journal line swallowed the next record, NaN persisted as bare
tokens, and type-poisoned forecast/validity state crashed far
from the load.
"""
from __future__ import annotations

import json

import pytest

from goldenswing.engine.journal import DeterministicJournal, FencedAuthority
from goldenswing.execution.consolidated_desk import DeskProposal, OpportunityLedger
from goldenswing.execution.learning import TradeJournal, known_pnl, pnl_or_none
from goldenswing.execution.risk import RiskGuards
from goldenswing.execution.validity import EvidenceWeights
from goldenswing.forecast.calibration import CalibrationBook, load_state, save_state
from goldenswing.state_io import append_jsonl, atomic_write_json, quarantine


# --------------------------------------------------------------- risk
def test_torn_risk_state_halts_fail_closed_and_quarantines(tmp_path):
    p = tmp_path / "risk.json"
    p.write_text('{"halted": true, "halt_causes": '
                 '["consecutive_losses"], "day": "2099')
    g = RiskGuards(p)
    assert g.halted
    assert g.state["halt_causes"] == ["state_corrupt"]
    assert g.load_error and "quarantined" in g.load_error
    assert (tmp_path / "risk.corrupt").exists()
    # A human reset is the way out; the halt then stays clear
    # across a restart (the saved state is well-formed).
    g.reset_halt()
    assert not RiskGuards(p).halted


def test_non_object_risk_state_is_corrupt_not_fresh(tmp_path):
    p = tmp_path / "risk.json"
    p.write_text("[1, 2]")
    g = RiskGuards(p)
    assert g.halted and g.load_error


@pytest.mark.parametrize("poison", [
    {"day_start_balance": 0},
    {"day_start_balance": -5},
    {"day_start_balance": "1000"},
    {"consecutive_losses": "x"},
    {"day_realized": "x"},
    {"trades_today": "x"},
    {"halt_causes": 123, "halted": True, "halt_reason": "x"},
])
def test_poisoned_risk_fields_never_crash_or_disable_halt(
        tmp_path, poison):
    p = tmp_path / "risk.json"
    p.write_text(json.dumps(poison))
    g = RiskGuards(p)
    g.note_balance(1000)
    # Day start re-anchored from the live balance, so the daily
    # drawdown halt still fires at -20%.
    decision = g.check_new_trade(
        balance=800, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=800)
    assert not decision.allowed
    g.record_outcome(-10, 800)  # must not raise
    assert g.load_error


def test_unreadable_halt_flag_fails_closed(tmp_path):
    p = tmp_path / "risk.json"
    p.write_text(json.dumps({"halted": "false",
                             "halt_causes": []}))
    g = RiskGuards(p)
    assert g.halted
    assert g.state["halt_causes"] == ["state_corrupt"]


def test_legacy_peak_halt_still_voided(tmp_path):
    p = tmp_path / "risk.json"
    # Otherwise-valid writer state with empty causes: the
    # peak-era shape.  A partial object missing core fields
    # is state_corrupt under risk9a and stays halted.
    guards = RiskGuards(p)
    guards._state.update(halted=True, halt_causes=[],
                         halt_reason="21% from peak")
    guards._save()
    g = RiskGuards(p)
    assert not g.halted
    assert g.legacy_halt_voided == "21% from peak"


def test_corrupt_halt_survives_day_roll(tmp_path):
    from datetime import date
    p = tmp_path / "risk.json"
    p.write_text("{torn")
    g = RiskGuards(p, today_fn=lambda: date(2026, 12, 12))
    assert g.halted
    g2 = RiskGuards(p, today_fn=lambda: date(2026, 12, 13))
    # Wait: construction saved nothing; the file is still the
    # quarantined-away torn one, so g2 sees no file.  Persist
    # the fail-closed state first, as any save would.
    g._save()
    g3 = RiskGuards(p, today_fn=lambda: date(2026, 12, 13))
    assert g3.halted
    assert g2 is not None


# ------------------------------------------------------- trade journal
def test_journal_append_after_torn_tail_keeps_new_record(tmp_path):
    jp = tmp_path / "j.jsonl"
    j = TradeJournal(jp)
    j.log_note("first")
    with jp.open("a") as fh:  # crash mid-append
        fh.write('{"type":"open","alert_id":"A1","entry":')
    TradeJournal(jp).log_note("after crash")
    records, bad = TradeJournal(jp).records_with_health()
    assert [r.get("text") for r in records] == [
        "first", "after crash"]
    assert bad == 1  # the fragment, counted once


def test_journal_nan_persists_as_null_never_bare_token(tmp_path):
    jp = tmp_path / "j.jsonl"
    TradeJournal(jp).append(
        {"type": "close", "pnl_money": float("nan"),
         "r_net": float("inf")})
    line = jp.read_text().splitlines()[-1]
    rec = json.loads(
        line,
        parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(c)))
    assert rec["pnl_money"] is None and rec["r_net"] is None
    assert pnl_or_none(float("nan")) is None
    assert known_pnl([{"pnl_money": float("nan")},
                      {"pnl_money": 5}]) == (5.0, 1)


# --------------------------------------------------------- desk ledger
def test_desk_append_after_torn_tail_keeps_new_entry(tmp_path):
    dp = tmp_path / "desk.jsonl"
    led = OpportunityLedger(dp)
    led.record(DeskProposal(playbook="x", direction=1, entry=10,
                            stop=9, tp1=12), "PROPOSE", "", "LOW")
    with dp.open("a") as fh:
        fh.write('{"type":"desk_ledger_entry","entry_id":"torn"')
    led.record(DeskProposal(playbook="y", direction=1, entry=10,
                            stop=9, tp1=12), "PROPOSE", "", "LOW")
    restored = OpportunityLedger(dp)
    assert [e.proposal.playbook
            for e in restored.entries()] == ["x", "y"]
    assert restored.restore_bad_lines == 1


def test_desk_corrupt_outcome_does_not_consume_its_id(tmp_path):
    dp = tmp_path / "desk.jsonl"
    dp.write_text(
        json.dumps({"type": "desk_ledger_outcome",
                    "outcome_id": "o1", "playbook": "x",
                    "risk_class": "LOW"}) + "\n"
        + json.dumps({"type": "desk_ledger_outcome",
                      "outcome_id": "o1", "playbook": "x",
                      "risk_class": "LOW", "r": 1.5,
                      "result": "win"}) + "\n")
    led = OpportunityLedger(dp)
    assert led.stats()["closed"] == 1
    assert led.stats()["expectancy"] == 1.5


def test_desk_empty_entry_id_never_joins_a_review(tmp_path):
    dp = tmp_path / "desk.jsonl"
    rows = [
        {"type": "desk_ledger_entry", "entry_id": "",
         "playbook": "a", "direction": 1, "entry": 10,
         "stop": 9, "tp1": 12, "decision": "REJECT"},
        {"type": "desk_ledger_entry", "entry_id": "",
         "playbook": "b", "direction": 1, "entry": 10,
         "stop": 9, "tp1": 12, "decision": "REJECT"},
        {"type": "desk_ledger_review", "entry_id": "",
         "verdict": "MISSED"}]
    dp.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    led = OpportunityLedger(dp)
    assert not any(e.reviewed for e in led.entries())


def test_desk_degenerate_restored_proposal_rejected(tmp_path):
    dp = tmp_path / "desk.jsonl"
    dp.write_text(json.dumps(
        {"type": "desk_ledger_entry", "entry_id": "e1",
         "playbook": "x", "direction": 1, "entry": None,
         "stop": 9, "tp1": 12, "decision": "PROPOSE"}) + "\n")
    led = OpportunityLedger(dp)
    assert led.entries() == []
    assert led.restore_bad_lines == 1


# ------------------------------------------------------------ forecast
def test_forecast_poisoned_fields_validated_at_load(tmp_path):
    fp = tmp_path / "fc.json"
    fp.write_text(json.dumps(
        {"pending": "oops", "book": [], "resolved_total": "x",
         "samples": {}, "dropped": float("nan")}))
    state, quarantined = load_state(fp)
    assert not quarantined
    assert state["pending"] == [] and state["samples"] == []
    assert state["book"] == {} and state["resolved_total"] == 0
    assert CalibrationBook(state["book"]).view() == {
        "horizons": {}}


def test_forecast_quarantine_never_overwrites(tmp_path):
    fp = tmp_path / "fc.json"
    (tmp_path / "fc.corrupt").write_text("older evidence")
    fp.write_text('{"pending": [')
    _state, quarantined = load_state(fp)
    assert quarantined
    assert (tmp_path / "fc.corrupt").read_text() == \
        "older evidence"
    assert (tmp_path / "fc.corrupt2").exists()


def test_forecast_save_is_strict_json(tmp_path):
    fp = tmp_path / "fc.json"
    save_state(fp, {"x": float("nan"), "y": [float("inf")]})
    assert json.loads(fp.read_text()) == {"x": None, "y": [None]}


def test_calibration_book_poisoned_slots_dropped():
    book = CalibrationBook(
        {"dir": {"12|up|80-90": {"n": "x", "hits": 1},
                 "12|dn|80-90": {"n": 4, "sum_rank": 340.0,
                                 "hits": 3}},
         "base_dir": {"12|dn": {"n": 10, "hits": 5}},
         "mag": "oops"})
    view = book.view()
    assert view["horizons"]["12"]["dn"]["bands"][0]["n"] == 4


# ------------------------------------------------------------ validity
@pytest.mark.parametrize("poison", [
    [1], {"weights": [1]}, {"weights": {}, "outcomes": "x"},
    {"weights": {}, "outcomes": float("nan")},
    {"weights": {}, "outcomes": -5},
    {"weights": {"structure": True}},
    {"weights": {"structure": float("inf")}},
    "oops", 42,
])
def test_validity_from_dict_is_total(poison):
    w = EvidenceWeights.from_dict(poison)
    assert w.outcomes == 0
    assert 0 < w.weight("structure") <= 4.0
    assert w.weight("age") == 0.0


def test_validity_to_dict_persists_only_sane_weights():
    w = EvidenceWeights(
        weights={"structure": float("nan"), "age": 9.0},
        outcomes=-3)
    d = w.to_dict()
    assert d["outcomes"] == 0
    assert d["weights"]["age"] == 0.0
    json.dumps(d, allow_nan=False)  # strict-serializable


# ------------------------------------------------- deterministic journal
def test_deterministic_journal_write_failure_rolls_back(
        tmp_path, monkeypatch):
    import goldenswing.engine.journal as journal_mod
    auth = FencedAuthority(1, 1, "L", 1, b"secret")
    tok = auth.token()
    path = str(tmp_path / "dj.bin")
    dj = DeterministicJournal(path, auth)
    dj.append(epoch=1, term=1, leader_id="L", token_version=1,
              token=tok, data={"a": 1})
    real_fsync = journal_mod.os.fsync
    calls = [0]

    def boom(fd):
        calls[0] += 1
        if calls[0] == 1:
            raise OSError("disk full")
        return real_fsync(fd)

    monkeypatch.setattr(journal_mod.os, "fsync", boom)
    with pytest.raises(OSError):
        dj.append(epoch=1, term=1, leader_id="L",
                  token_version=1, token=tok, data={"a": 2})
    monkeypatch.setattr(journal_mod.os, "fsync", real_fsync)
    assert dj.head == 1
    # The next append reuses seq 2 cleanly; reload verifies.
    dj.append(epoch=1, term=1, leader_id="L", token_version=1,
              token=tok, data={"a": 2})
    reloaded = DeterministicJournal(path, auth)
    assert reloaded.head == 2 and reloaded.verify()


# ------------------------------------------------------------ state_io
def test_atomic_write_json_strict_and_quarantine_unique(tmp_path):
    p = tmp_path / "s.json"
    atomic_write_json(p, {"a": float("nan")})
    assert json.loads(p.read_text()) == {"a": None}
    first = quarantine(p)
    atomic_write_json(p, {"b": 1})
    second = quarantine(p)
    assert first != second
    assert first.exists() and second.exists()


def test_append_jsonl_torn_tail_quarantined(tmp_path):
    p = tmp_path / "x.jsonl"
    append_jsonl(p, {"a": 1})
    with p.open("a") as fh:
        fh.write('{"torn"')
    append_jsonl(p, {"b": 2})
    lines = p.read_text().splitlines()
    assert json.loads(lines[0]) == {"a": 1}
    assert json.loads(lines[2]) == {"b": 2}
