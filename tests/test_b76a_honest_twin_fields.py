"""Battery76 slice A: honest producer fields vs the risk11b
compound twin match.

``_twin_fold_match`` refuses any stored name that starts or
ends with a known field (trade_modes / account_trade_mode
beside trade_mode).  GoldenSignal's own ``sweep_index`` ends
with the known candidate field ``index`` (and the stamped
``planned_targets`` ends with ``targets``), so every honest
candidate refused ``risk_geometry`` and nothing placed — the
order-path bulk of battery76 (27504 passed / 128 failed).
The broker account struct has the same shape:
``margin_so_mode`` / ``margin_initial`` / ``currency_digits``
compound-match mode / margin / currency.

Fix shape: exact honest producer names are pinned
(``_HONEST_TWIN_FIELDS``) and stand; the canon is unchanged,
so respelled/compound forgeries of pinned names still
refuse.  No gate weakened.
"""
import dataclasses
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.callbacks import _read_account
from goldenswing.execution.executor import AccountState
from goldenswing.execution.mt5_runner import (
    _ACCT_SYNONYM_FIELDS,
    _HONEST_TWIN_FIELDS,
    _respelled_acct_keys,
    _respelled_twin_fields,
)
from goldenswing.golden.detector import GoldenSignal

_CAND_KNOWN = ("direction", "entry_ref", "invalidation",
               "index", "score", "targets", "atr",
               "execution_eligible", "trigger_key",
               "setup_key", "live_context",
               "execution_intent")
_CAND_MUTATED_KNOWN = _CAND_KNOWN[:8]
_ACCT_KNOWN = ("trade_mode", "login", "connected",
               "balance", "equity", "currency", "server",
               "free_margin", "margin_free", "margin",
               "profit", "credit", "bonus", "trade_allowed",
               "trade_expert") + _ACCT_SYNONYM_FIELDS

_HONEST_ACCT = {
    "login": 111, "trade_mode": 0, "leverage": 2000,
    "limit_orders": 0, "margin_so_mode": 0,
    "trade_allowed": True, "trade_expert": True,
    "margin_mode": 2, "currency_digits": 2,
    "fifo_close": False, "balance": 10000.0, "credit": 0.0,
    "profit": 0.0, "equity": 10000.0, "margin": 0.0,
    "margin_free": 10000.0, "free_margin": 10000.0,
    "margin_level": 0.0, "margin_so_call": 50.0,
    "margin_so_so": 30.0, "margin_initial": 0.0,
    "margin_maintenance": 0.0, "assets": 0.0,
    "liabilities": 0.0, "commission_blocked": 0.0,
    "name": "Real Trader", "server": "Exness-MT5Trial",
    "currency": "USD", "company": "Exness",
    "connected": True, "bonus": 0.0,
}


def _honest_sig():
    sig = GoldenSignal(
        index=5, timestamp=None, direction=1, score=70.0,
        kind="continuation", factors=["bos"],
        entry_zone=(2000.0, 2010.0), entry_ref=2005.0,
        invalidation=1990.0, broker_stop=1989.0,
        targets=[2030.0], atr=10.0, sweep_index=3,
        live_context={})
    # Stamps the order path itself reads/writes on the signal.
    sig.planned_targets = [2030.0]
    sig.management = {}
    sig.grade = "A"
    sig.execution_eligible = True
    sig.execution_intent = {}
    sig.trigger_key = "bos"
    sig.setup_key = "setup-1"
    sig.desk_decision = "take"
    sig.desk_reason = ""
    sig.desk_risk_class = "normal"
    sig.ineligible_reason_code = ""
    sig._qm_touch = None
    return sig


def test_pin_covers_every_producer_field():
    # Drift guard: a new GoldenSignal/AccountState field must
    # be reviewed against the compound match and pinned here,
    # or battery76 repeats with the next honest name.
    for cls in (GoldenSignal, AccountState):
        missing = [f.name for f in dataclasses.fields(cls)
                   if f.name not in _HONEST_TWIN_FIELDS]
        assert missing == [], (cls.__name__, missing)


def test_honest_candidate_stands_at_both_scans():
    sig = _honest_sig()
    assert _respelled_twin_fields(sig, _CAND_KNOWN) == []
    assert _respelled_twin_fields(
        sig, _CAND_MUTATED_KNOWN) == []


@pytest.mark.parametrize("forged", [
    "sweep_1ndex", "x_sweep_index", "directions",
    "account_direction", "targetss", "score_value",
    "entry_ref2", "bar_index", "direction_label",
])
def test_forged_candidate_twin_still_refuses(forged):
    sig = _honest_sig()
    setattr(sig, forged, -1)
    assert forged in _respelled_twin_fields(sig, _CAND_KNOWN)
    assert forged in _respelled_twin_fields(
        sig, _CAND_MUTATED_KNOWN)


def test_honest_broker_account_stands_at_every_caller():
    for known in (_ACCT_KNOWN,
                  ("trade_mode", "login", "connected")
                  + _ACCT_SYNONYM_FIELDS,
                  ("balance", "equity"),
                  ("balance", "equity", "free_margin"),
                  ("balance", "equity", "free_margin",
                   "margin")):
        assert _respelled_acct_keys(
            dict(_HONEST_ACCT), known) == [], known
    assert _respelled_twin_fields(
        NS(**_HONEST_ACCT), _ACCT_KNOWN) == []


@pytest.mark.parametrize("forged", [
    "trade_modes", "account_trade_mode", "edom_edart",
    "margin_so_modes", "x_margin_so_mode", "balances",
    "equity_value",
])
def test_forged_account_twin_still_refuses(forged):
    acct = dict(_HONEST_ACCT, **{forged: 2})
    assert forged in _respelled_acct_keys(acct, _ACCT_KNOWN)
    assert forged in _respelled_twin_fields(
        NS(**acct), _ACCT_KNOWN)


def test_callbacks_honest_broker_account_stands():
    values, error = _read_account(NS(**_HONEST_ACCT))
    assert error is None
    assert values["trade_mode"] == 0


def test_callbacks_forged_account_twin_still_refuses():
    acct = dict(_HONEST_ACCT, trade_modes=2)
    _values, error = _read_account(NS(**acct))
    assert error is not None


# ------------------------------------------------- sibling roots
# Same honest-evidence shape, two more slice-A reds: a corrupt
# ATR renamed a breach geometry_incoherence (judgment4), and
# the census11b dissent scan ate the honest below-floor
# evidence block beside a placed order (trigger_assessment).

def test_corrupt_atr_breach_keeps_breach_name():
    from goldenswing.execution import validity as V
    base = {"direction": 1, "level": 100.0,
            "invalidation": 95.0, "price": 90.0,
            "zone": (98.0, 102.0), "target": 110.0}
    for atr in (float("inf"), 10 ** 400, 1e308):
        ev = V.gather_evidence(dict(base, atr=atr))
        assert [e.name for e in ev] == [
            "invalidation_breach"], atr
        assert ev[0].force == -4.0
    # Huge ATR with no breach still incoheres (geo11c): the
    # scale read abstains, it does not argue support.
    ev = V.gather_evidence(dict(base, price=100.0,
                                atr=10 ** 400))
    assert any(e.force == -4.0 for e in ev)


def _floor_evidence_dec(**fv_extra):
    fv = {"reason_code": "floor.component",
          "verdict": "below_floor_evidence",
          "line": "Below the asymmetry floor — weighed as "
                  "evidence, not a veto (floor.component).",
          "geometry": {"verdict": "passed",
                       "reason_code": None},
          "asymmetry_floor": {"verdict": "below_floor",
                              "total": 70.0, "floor": 65.0},
          "hard_lines": []}
    fv.update(fv_extra)
    return {"result": "accepted",
            "order_result": "placed_pending",
            "reason_code": None, "floor_verdict": fv}


def test_honest_floor_evidence_beside_fill_orders():
    from goldenswing.execution import funnel as fn
    dec = _floor_evidence_dec()
    assert fn.decision_bucket(dec) == "ordered"
    term = fn.terminal_decision(dec)
    assert term["result"] == "accepted"
    assert term["order_result"] == "placed_pending"


def test_forged_floor_refusal_beside_fill_dissents():
    from goldenswing.execution import funnel as fn
    dec = _floor_evidence_dec(
        verdict="refused", reason_code="risk.geometry")
    assert fn.decision_bucket(dec) != "ordered"
    # Dissent hidden inside an evidence-shaped block too:
    # only the block's own floor code is exempt.
    dec = _floor_evidence_dec(
        execution={"eligible": False})
    assert fn.decision_bucket(dec) != "ordered"


def test_resting_limit_code_beside_fill_orders():
    from goldenswing.execution import funnel as fn
    dec = {"result": "accepted",
           "order_result": "placed_pending",
           "reason_code": "decision.resting_limit",
           "execution": {"eligible": True,
                         "outcome": "placed_pending",
                         "reason_code":
                             "decision.resting_limit"}}
    assert fn.decision_bucket(dec) == "ordered"
    term = fn.terminal_decision(dec)
    assert term["result"] == "accepted"
    assert term["order_result"] == "placed_pending"
    assert fn.category_for_code(
        "decision.resting_limit", "accepted") \
        == fn.CATEGORY_ACCEPTED
