"""Exec round5 PROBE slice A — order dispatch/executor/manager.

Each test asserts the SAFE behaviour; on base 75932c7 every test
FAILS, confirming the defect.  Run:
  env -u PYTHONNOUSERSITE OMP_NUM_THREADS=1 \
    PYTHONPATH=<tree>:<tree>/scripts:<tree>/tests \
    ~/workspace/visiondoc-verify/venv/bin/python -u probe_a.py
Exit 1 while any defect is present, 0 when all are fixed.
Scratch state only (store files under ./scratch-a)."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution import candidate_lifecycle as cl
from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    signal_fingerprint,
)
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    validate_order_request,
)
from goldenswing.execution.friction_gate import FrictionAssessment
from goldenswing.execution.geometry_floor import GeometryAssessment
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.setup_lifecycle import (
    SetupLifecycleStore,
    TrackedSetup,
    sanitize_context,
)

SCRATCH = Path(tempfile.mkdtemp(prefix="gs5a-", dir=os.path.expanduser("~/workspace")))
SCRATCH.mkdir(parents=True, exist_ok=True)
NOW = 1767225600.0  # 2026-01-01T00:00:00Z


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
             "stop_loss": 3690.0, "entry_ref": 3700.0,
             "take_profit": 3720.0, "targets": [3720.0]}
    d.update(kw)
    return OrderRequest(**d)


def _store(name):
    p = SCRATCH / name
    p.unlink(missing_ok=True)
    return SetupLifecycleStore(p)


def _setup(**kw):
    d = {"setup_id": "s1", "parent_setup_id": "p1", "playbook": "pb",
             "route": "r", "direction": 1}
    d.update(kw)
    return TrackedSetup(**d)


# ---------------------------------------------------------- entry_gates
def test_future_clock_check_poisons_gate():
    """One check at a far-future epoch (future tick / miscalibrated
    server offset feeding _evaluation_now) advances _max_seen
    forever: daily cap, cooldown and fingerprint dedup are all
    refunded for every subsequent real-time entry."""
    g = EntryGate(EntryGateConfig(max_daily_trades=1,
                                  loss_cooldown_sec=300.0))
    assert g.check_new_entry(NOW, "fp1", trigger_key="t1")[0]
    g.record_open(NOW, "fp1", trigger_key="t1")
    g.record_close(NOW + 20, False, setup_key="s", trigger_key="t1")
    assert not g.check_new_entry(NOW + 30, "fp1", trigger_key="t1")[0]
    g.check_new_entry(NOW + 10 * 365 * 86400, "fpX", trigger_key="tx")
    ok, reason = g.check_new_entry(NOW + 30, "fp1", trigger_key="t1")
    assert not ok, f"future check refunded cap/cooldown/dedup: {reason}"


def test_record_open_close_bad_clock_silently_dropped():
    """record_open/record_close with a NaN clock return silently:
    the placed order is never counted/deduped and the loss never
    cools down, so the same trigger re-fires immediately."""
    g = EntryGate(EntryGateConfig(max_daily_trades=1,
                                  loss_cooldown_sec=300.0))
    g.record_open(float("nan"), "fp1", trigger_key="t1")
    ok, _ = g.check_new_entry(NOW, "fp1", trigger_key="t1")
    assert not ok, "NaN-clock record_open left no dedup/cap record"
    g2 = EntryGate(EntryGateConfig(loss_cooldown_sec=300.0))
    g2.record_close(float("nan"), False, setup_key="s",
                    trigger_key="t1")
    ok, _ = g2.check_new_entry(NOW, "fp2", trigger_key="t2")
    assert not ok, "NaN-clock record_close left no cooldown"


def test_fingerprint_cent_alias():
    """Distinct sub-cent levels (gold quotes 3dp) round to one
    fingerprint: 3700.001/3690.004 == 3700.004/3690.001."""
    a = signal_fingerprint("pb", 1, 3700.001, 3690.004)
    b = signal_fingerprint("pb", 1, 3700.004, 3690.001)
    assert a != b, f"distinct levels share fingerprint {a}"


# -------------------------------------------------------------- manager
def test_corrupt_bar_poisons_trail():
    """One bar with high=1e9 mints best_r=1e6 and a trail stop at
    10,003,690; the next ordinary bar 'closes' at that fabricated
    level.  No bar-price envelope / trail-vs-bar sanity."""
    st = ExitStepper()
    pos = st.open(ticket=8, request=req(), fill_price=3700.0,
                  entry_bar=0)
    st.step(pos, {"open": 3700, "high": 1e9, "low": 3699,
                  "close": 3700}, 1)
    ev = st.step(pos, {"open": 3700, "high": 3701, "low": 3699,
                       "close": 3700}, 2)
    assert not ev or ev[0].level is None or ev[0].level < 10000, \
        f"corrupt bar fabricated trail close: {ev}"


def test_manager_open_envelope():
    """open() books a live tracked position for ticket=-5,
    volume=1e6, fill=1e12, entry_bar='junk' — no ticket/volume/
    price envelope mirroring validate_order_request."""
    st = ExitStepper()
    pos = st.open(ticket=-5, request=req(volume=1e6),
                  fill_price=3700.0, entry_bar="junk")
    assert pos.closed or pos.volume == 0, \
        f"neg ticket/huge volume booked live: {pos}"
    pos2 = st.open(ticket=7, request=req(), fill_price=1e12,
                   entry_bar=0)
    assert pos2.closed or pos2.volume == 0, \
        f"fill 1e12 booked live: risk={pos2.risk_price}"


def test_manager_step_wrong_side_stop():
    """stop0 mutated/restored wrong-side (long stop 3800 > entry
    3700): step emits a 'stop' close at 3800, a fabricated profit
    level, instead of refusing incoherent state."""
    st = ExitStepper()
    pos = st.open(ticket=9, request=req(), fill_price=3700.0,
                  entry_bar=0)
    pos.stop0 = 3800.0
    ev = st.step(pos, {"open": 3750, "high": 3760, "low": 3740,
                       "close": 3750}, 1)
    assert not ev, f"wrong-side stop emitted close: {ev}"


def test_manager_step_volume_above_orig():
    """volume mutated to 100 with orig_volume 0.01: stop close
    dispatches 100 lots (10000x the position)."""
    st = ExitStepper()
    pos = st.open(ticket=10, request=req(), fill_price=3700.0,
                  entry_bar=0)
    pos.volume = 100.0
    ev = st.step(pos, {"open": 3700, "high": 3701, "low": 3680,
                       "close": 3685}, 1)
    assert not ev or ev[0].volume <= pos.orig_volume, \
        f"oversize close dispatched: {ev}"


def test_manager_closed_junk_string_unmanaged():
    """closed='false' (truthy string) makes step return [] even
    through the stop — position silently unmanaged."""
    st = ExitStepper()
    pos = st.open(ticket=11, request=req(), fill_price=3700.0,
                  entry_bar=0)
    pos.closed = "false"
    ev = st.step(pos, {"open": 3700, "high": 3701, "low": 3680,
                       "close": 3685}, 1)
    assert ev, "closed='false' left position unmanaged through stop"


def test_manager_apply_duplicate_and_close_flag():
    """apply() has no idempotency: the same partial event applied
    twice drains the tracked volume to 0; apply(close) zeroes
    volume but never sets closed."""
    st = ExitStepper()
    pos = st.open(ticket=12, request=req(volume=0.10),
                  fill_price=3700.0, entry_bar=0)
    e = ExitEvent("partial", "partial", 0.05, 3720.0)
    st.apply(pos, e)
    st.apply(pos, e)
    assert pos.volume == 0.05, \
        f"duplicate partial apply drained volume to {pos.volume}"
    st.apply(pos, ExitEvent("close", "stop", 0.05, 3690.0))
    assert pos.closed, "apply(close) did not mark position closed"


def test_manager_partial_frac_one_never_closes():
    """partial_frac=1.0 banks the whole position as a 'partial';
    after apply, volume=0 but closed stays False and step
    returns [] forever (horizon included)."""
    st = ExitStepper(ExitConfig(partial_frac=1.0))
    pos = st.open(ticket=13, request=req(), fill_price=3700.0,
                  entry_bar=0)
    ev = st.step(pos, {"open": 3700, "high": 3725, "low": 3699,
                       "close": 3720}, 1)
    for e in ev:
        st.apply(pos, e)
    later = st.step(pos, {"open": 3720, "high": 3725, "low": 3719,
                          "close": 3720}, 1000)
    assert pos.closed or later, \
        "full-size partial left position neither closed nor steppable"


# ------------------------------------------------------------- executor
def test_validate_symbol_punctuation_only():
    """symbol='.' / '-' passes the shared guard (paper books it;
    only the broker symbol_select refuses downstream)."""
    for sym in (".", "-", "._-"):
        assert validate_order_request(req(symbol=sym)) is not None, \
            f"symbol {sym!r} passed validate_order_request"


def test_alert_id_comment_identity_alias():
    """alert_ids 'a-b' and 'a_b' both pass validate and sanitize
    to the identical broker comment GS_a_b — reconcile reads both
    positions back as alert 'a_b' (identity alias / duplicate
    adoption).  Strict broker shape is alnum+underscore <=24."""
    from goldenswing.execution.mt5 import _alert_id_of, safe_order_comment
    assert validate_order_request(req(alert_id="a-b")) is None
    ca = safe_order_comment("GS:a-b")
    cb = safe_order_comment("GS:a_b")
    assert ca != cb or _alert_id_of(ca) == "a-b", \
        f"alert identity aliases in broker comment: {ca} == {cb}"


def test_order_result_forged_ok():
    """OrderResult(ok='false', ticket=-1, price=NaN, volume=inf)
    reads truthy-success at every `if not res.ok` consumer — no
    post-init normalization like the gate assessments have."""
    r = OrderResult("false", ticket=-1, price=float("nan"),
                    volume=float("inf"))
    assert r.ok is False, f"forged OrderResult ok={r.ok!r} truthy"
    r2 = OrderResult(1, ticket=-1)
    assert r2.ok is False, "OrderResult ok=1 read as success"


# ------------------------------------------------- friction / geometry
def test_friction_forged_epsilon_pass():
    """Forged FrictionAssessment(spread=0.001, stop=0.01,
    ratio=0.10) passes post-init, though assess_entry_friction
    refuses that scale on gold as epsilon geometry (floor 0.037)."""
    a = FrictionAssessment(refused=False, spread_price=0.001,
                           stop_distance=0.01, ratio=0.1)
    assert a.refused is True, "epsilon forged friction pass accepted"


def test_geometry_forged_epsilon_pass():
    """Forged GeometryAssessment at atr=inv=tgt=1e-4 passes
    post-init, though assess_geometry refuses epsilon ATR."""
    a = GeometryAssessment(refused=False, inv_distance=0.0001,
                           tgt_distance=0.0001,
                           range_distance=0.0002, atr=0.0001,
                           inv_x=1.0, tgt_x=1.0, range_x=2.0)
    assert a.refused is True, "epsilon forged geometry pass accepted"


# ---------------------------------------------------- candidate lifecycle
def test_provenance_eligible_without_provenance():
    """provenance_block stamps execution_eligible=True with empty
    instance_key and all five timestamps None — provenance that
    cannot be established is supposed to stamp ineligible."""
    blk = cl.provenance_block(
        key="", formation_ts=None, touch_ts=None, created_ts=None,
        evaluated_bar_ts=None, evaluation_ts=None,
        source="live_close", touch_age_bars=0,
        validity_window_bars=1, eligible=True,
        eligibility_code=None)
    assert blk["execution_eligible"] is False, \
        f"eligible stamp with no key/timestamps: {blk}"


def test_provenance_hostile_timestamp_raises():
    """A timestamp object whose __str__ raises propagates out of
    provenance_block into the order path instead of stamping
    ineligible / unreadable."""
    class Bad:
        def __str__(self):
            raise RuntimeError("boom")
    blk = cl.provenance_block(
        key="k", formation_ts=Bad(), touch_ts=None, created_ts=None,
        evaluated_bar_ts=None, evaluation_ts=None,
        source="live_close", touch_age_bars=0,
        validity_window_bars=1, eligible=True,
        eligibility_code=None)
    assert blk["execution_eligible"] is False


def test_instance_key_identity_shapes():
    """Same instant as int 123 vs float 123.0 mints two instance
    keys (duplicate routing on rescan); junk ts 'not-a-time',
    direction=1.0 and epsilon level 1e-300 are accepted."""
    a = cl.instance_key("pb", pattern_ts=123, direction=1,
                        level=3700.0)
    b = cl.instance_key("pb", pattern_ts=123.0, direction=1,
                        level=3700.0)
    assert a == b, f"same instant, two keys: {a} vs {b}"
    # string ts is an opaque caller identity (pinned "t" shape)
    for kw in ({"pattern_ts": 123, "direction": 1.0, "level": 3700.0},
               {"pattern_ts": 123, "direction": 1, "level": 1e-300}):
        try:
            cl.instance_key("pb", **kw)
        except (TypeError, ValueError):
            continue
        raise AssertionError(f"junk instance_key accepted: {kw}")


# ------------------------------------------------------ setup lifecycle
def test_setup_wrong_side_geometry_persists():
    """TrackedSetup long entry 3700 / invalidation 3800 / targets
    [3600]*100 / score 1e308 / ticket 0 constructs, registers and
    stays active — corrupt geometry persisted for later routing."""
    try:
        s = _setup(entry_ref=3700.0, invalidation=3800.0,
                   targets=[3600.0] * 100, atr=10.0, score=1e308,
                   ticket=0)
    except (TypeError, ValueError):
        return
    store = _store("probe_wrongside.json")
    store.register(s, ts="t")
    assert not store.active(), \
        "wrong-side setup persisted as active"


def test_setup_register_mid_stage_resurrects():
    """register() of an order_submitted setup (ticket 555) resets
    it to candidate_detected retaining the ticket — a submitted
    setup re-enters detection/routing (duplicate dispatch)."""
    store = _store("probe_midstage.json")
    s = _setup(stage="order_submitted", ticket=555)
    accepted = store.register(s, ts="t")
    assert not accepted or store.get("s1").stage != \
        "candidate_detected", \
        "submitted setup resurrected to detected with ticket kept"


def test_setup_duplicate_ticket_and_filled_without_ticket():
    """Two active setups share ticket 555 (by_ticket returns the
    first, silently); a setup transitions to filled with no
    ticket/alert ever recorded."""
    store = _store("probe_dupticket.json")
    store.register(_setup(setup_id="a", ticket=555), ts="t")
    store.register(_setup(setup_id="b", ticket=555), ts="t")
    tickets = [s.ticket for s in store.active()]
    assert tickets.count(555) <= 1, \
        f"duplicate broker ticket across active setups: {tickets}"
    store2 = _store("probe_filled.json")
    store2.register(_setup(), ts="t")
    for stage in ("setup_armed", "trigger_fired",
                  "execution_evaluated", "filled"):
        store2.transition("s1", stage, ts="t")
    s = store2.get("s1")
    assert s.stage != "filled" or s.ticket is not None, \
        "setup filled with no ticket recorded"


def test_setup_store_unhashable_raises():
    """transition/get with unhashable id/stage raise TypeError
    into the caller instead of the documented None refusal."""
    store = _store("probe_unhashable.json")
    store.register(_setup(), ts="t")
    assert store.transition(["s1"], "setup_armed", ts="t") is None
    assert store.transition("s1", ["setup_armed"], ts="t") is None
    assert store.get(["s1"]) is None


def test_sanitize_context_dag_exponential():
    """A shared-reference DAG (depth 17, each level [x, x]) is
    expanded leaf-by-leaf: 131072 leaves, seconds of CPU, no
    total-size budget — live_context sanitization DoS at
    registration.  Cycles are caught; DAG sharing is not."""
    x = [1, 1]
    for _ in range(17):
        x = [x, x]
    t0 = time.time()
    _clean, dropped = sanitize_context({"a": x})
    elapsed = time.time() - t0
    assert dropped > 0 or elapsed < 0.5, \
        f"DAG expanded unbounded: dropped={dropped} {elapsed:.2f}s"


def test_sanitize_context_hostile_key_raises():
    """A dict key whose __str__ raises propagates out of
    sanitize_context instead of being dropped+counted."""
    class BadKey:
        def __str__(self):
            raise RuntimeError("boom")

        def __hash__(self):
            return 1
    _clean, dropped = sanitize_context({BadKey(): 1})
    assert dropped == 1


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    defects = 0
    for name, fn in tests:
        try:
            fn()
        except AssertionError as exc:
            defects += 1
            print(f"DEFECT {name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - probe runner
            defects += 1
            print(f"DEFECT {name}: raised {type(exc).__name__}: {exc}")
        else:
            print(f"OK     {name}")
    print(f"{defects}/{len(tests)} defects confirmed on base")
    sys.exit(1 if defects else 0)
