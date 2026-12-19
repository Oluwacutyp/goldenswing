"""Playbooks round10 slice A: degenerate emission, fail-closed.

Failing-first pins on base 3c25278: encoded/leet/bytes twins of
known fact keys rode beside the exact key; secret-shaped text
minted in thesis/kind/context and leaked verbatim through
last_error/check reasons/exported state; a flipping
__getattribute__ signal and an uncopyable (lock-bearing)
candidate aliased past the emission snapshot, so producer
mutation rewrote the approved trade; scan/check/export
callbacks rewrote spread/threaded frames/ctx.states and the
mutation persisted; a foreign-scale entry (1.08) minted on a
3700 gold chart and passed earner/hierarchy live gates;
signal_sane ignored junk zone/factors/sweep/live facts;
custom BaseException escaped every seam; hierarchy
_finite_pos overflowed on a huge int instead of refusing.
Composed rehearsals pin honest earner/hierarchy/native
candidates still mint and pass their own live gate, and the
registry stays 139.
"""
from __future__ import annotations

import threading
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.playbooks import common as C
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import signal_sanity as S
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    _sound_candidate,
    evaluate_all_playbooks,
    snapshot_trigger_context,
)
from goldenswing.playbooks.owner_method import Trigger

IDX = pd.date_range("2026-01-01", periods=20, freq="h", tz="UTC")
SECRET = "supersecretvalue123"


def sig(**kw):
    base = {"direction": 1, "index": 5, "entry_ref": 3700.0,
            "invalidation": 3690.0, "broker_stop": 3690.0,
            "targets": [3715.0], "kind": "k", "score": 80.0,
            "atr": 5.0, "timestamp": IDX[5],
            "entry_zone": (3700.0, 3700.0), "factors": ["k"],
            "live_context": {}, "sweep_index": None}
    base.update(kw)
    return SimpleNamespace(**base)


def cand(**kw):
    outcome = Outcome(
        signal=kw.pop("signal", sig()),
        entry_index=kw.pop("entry_index", 5),
        exit_index=kw.pop("exit_index", 6),
        r_net=kw.pop("r_net", 1.0),
        hold_bars=kw.pop("hold_bars", 1),
        exit_reason=kw.pop("exit_reason", "target"))
    return Candidate(kw.pop("playbook", "pb_a"), outcome,
                     kw.pop("base_score", 80.0),
                     kw.pop("thesis", "thesis"),
                     kw.pop("context", {}))


def frame(n=400, freq="15min", tz="UTC", price=3700.0):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz=tz)
    c = np.linspace(price, price + 40, n)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c}, index=idx)


def ctx20():
    return EngineContext(df=frame(20, "1h"), states=[],
                         years=1.0, instrument="XAUUSD")


class Evil(BaseException):
    pass


# ------------------------------------------- encoded / respelled

@pytest.mark.parametrize("twin", [
    "directi%6fn", "directi&#111;n", r"directi\u006fn",
    "directi0n", "direc_tion", "direc-tion", "d i r e c t i o n",
    b"direction", "direction%00",
])
def test_encoded_twin_of_known_key_refused(twin):
    assert not S.facts_keys_ok(
        {"direction": 1, twin: -1}, ("direction",))
    assert not _sound_candidate(
        cand(context={"direction": 1, twin: -1}), "pb_a", 20)
    assert not _sound_candidate(
        cand(signal=sig(live_context={"direction": 1, twin: -1})),
        "pb_a", 20)
    ok, _ = S.facts_match_signal(
        sig(), {"direction": 1, twin: -1})
    assert not ok
    snap = snapshot_trigger_context(
        {"direction": 1, twin: -1})
    assert snap["direction"] == 0


def test_encoded_geometry_and_summary_twins_refused():
    ok, _ = S.geometry_facts_ok(
        {"entry": 3700.0, "stop": 3690.0, "st%6fp": 3800.0}, 1)
    assert not ok
    ok, _ = S.geometry_facts_ok(
        {"entry": 3700.0, "targets": [3000.0]}, 1)
    assert not ok
    assert not S.append_unique_setup(
        [], {"direction": 1, "entry": 3700.0,
             "directi%6fn": -1})
    ok, _ = C.promotion_verdict(
        {"trades": 30, "total_r": 10.0, "pf": 2.0, "p%66": 0.1})
    assert not ok


def test_honest_underscore_keys_still_pass():
    assert S.facts_keys_ok(
        {"win_rate": 0.5, "avg_r": 0.3}, ("win_rate", "avg_r"))
    assert _sound_candidate(cand(), "pb_a", 20)


# ------------------------------------------------ secret leakage

@pytest.mark.parametrize("text", [
    f"token={SECRET}", f"api_key: {SECRET}",
    f"t%6fken={SECRET}", f"ｔｏｋｅｎ={SECRET}",
    f"Bearer {SECRET}", "ghp_" + "A" * 36,
    f"note token;{SECRET} end",
])
def test_secret_text_is_not_clean(text):
    assert not S.clean_text(text, limit=1000)


def test_honest_text_still_clean():
    assert S.clean_text("token count rose at the sweep")
    assert S.clean_text("LONG @ 3700.00 stop 3690.00 (1.50R)")


def test_secret_mints_nothing():
    assert not _sound_candidate(
        cand(thesis=f"token={SECRET}"), "pb_a", 20)
    assert not _sound_candidate(
        cand(signal=sig(kind=f"token={SECRET}")), "pb_a", 20)
    assert not _sound_candidate(
        cand(context={"note": f"api_key={SECRET}"}), "pb_a", 20)
    assert not _sound_candidate(
        cand(signal=sig(
            live_context={"note": f"api_key={SECRET}"})),
        "pb_a", 20)
    ok, _ = S.signal_sane(
        sig(kind=f"token={SECRET}"),
        SimpleNamespace(instrument="XAUUSD",
                        df=frame(20, "1h")))
    assert not ok


class ProbePB(Playbook):
    name = "pb_a"
    live = True

    def __init__(self, mode="honest"):
        self.mode = mode
        self.spread = 0.24
        self._fr = {"M5": frame(20, "5min")}
        self.seen_state = None

    def candidates(self, ctx):
        if self.mode == "mutate":
            self.spread = 0.0
            self._fr = {}
            ctx.states.append(SimpleNamespace(x=999))
            return [cand()]
        if self.mode == "baseexc":
            raise Evil("boom")
        if self.mode == "secret":
            raise RuntimeError(f"GET token={SECRET}\nfailed")
        if self.mode == "foreign":
            return [cand(signal=sig(
                entry_ref=1.08, invalidation=1.07,
                broker_stop=1.07, targets=[1.095], atr=0.01,
                entry_zone=(1.08, 1.08)))]
        if self.mode == "lock":
            return [cand(signal=sig(
                live_context={"lock": threading.Lock()}))]
        return [cand()]

    def live_signal(self, states, t, df=None):
        if self.mode == "baseexc":
            raise Evil("boom")
        if self.mode == "livedup":
            return [sig(), sig(targets=[3900.0], score=100.0),
                    sig()]
        if self.mode == "foreign":
            return [sig(entry_ref=1.08, invalidation=1.07,
                        broker_stop=1.07, targets=[1.095],
                        atr=0.01, entry_zone=(1.08, 1.08))]
        return [sig()]

    def check_live_signal(self, signal, ctx, context=None):
        if self.mode == "mutate":
            self.spread = 0.0
            signal.direction = -1
            if isinstance(context, dict):
                context["direction"] = -1
        if self.mode == "baseexc":
            raise Evil("boom")
        if self.mode == "secret":
            return True, f"token={SECRET}"
        return True, ""

    def export_state(self):
        if self.mode == "mutate":
            self.spread = 0.0
        if self.mode == "baseexc":
            raise Evil("boom")
        if self.mode == "secret":
            return {"token": SECRET,
                    "nested": {"api_key": SECRET}}
        return {"cursor": 3}

    def import_state(self, state):
        self.seen_state = state
        if self.mode == "mutate":
            self.spread = 0.0
        if self.mode == "baseexc":
            raise Evil("boom")

    def set_frames(self, m5_df=None):
        if self.mode == "baseexc":
            raise Evil("boom")
        self._fr = {"M5": m5_df}


def test_last_error_redacts_secret_and_newline():
    pb = ProbePB("secret")
    assert pb.candidates(ctx20()) == []
    assert SECRET not in pb.last_error
    assert "\n" not in pb.last_error


def test_check_reason_secret_refused():
    pb = ProbePB("secret")
    ok, why = pb.check_live_signal(sig(), ctx20(), {})
    assert not ok
    assert SECRET not in why


def test_export_state_secret_not_persisted():
    assert ProbePB("secret").export_state() == {}
    assert ProbePB("honest").export_state() == {"cursor": 3}


def test_import_state_secret_not_handed_to_body():
    pb = ProbePB("honest")
    pb.import_state({"token": SECRET, "cursor": 3})
    assert SECRET not in repr(pb.seen_state)


def test_instrument_echo_does_not_leak():
    ok, why = S.instrument_ok(
        SimpleNamespace(instrument=f"token={SECRET}"),
        ("XAUUSD",), "gold")
    assert not ok
    assert SECRET not in why


# --------------------------------------------- type dress / alias

def test_flipping_getattribute_signal_refused():
    class Flip:
        def __init__(self):
            object.__setattr__(self, "_n", 0)
            for k, v in sig().__dict__.items():
                object.__setattr__(self, k, v)

        def __getattribute__(self, name):
            if name == "direction":
                n = object.__getattribute__(self, "_n") + 1
                object.__setattr__(self, "_n", n)
                return 1 if n <= 4 else -1
            return object.__getattribute__(self, name)

    assert S.snapshot_signal(Flip()) is None
    assert not _sound_candidate(cand(signal=Flip()), "pb_a", 20)


def test_uncopyable_candidate_dropped_not_aliased():
    pb = ProbePB("lock")
    assert pb.candidates(ctx20()) == []


def test_lock_fact_is_not_plain_facts():
    assert not _sound_candidate(
        cand(context={"lock": threading.Lock()}), "pb_a", 20)
    assert not _sound_candidate(
        cand(signal=sig(
            live_context={"lock": threading.Lock()})),
        "pb_a", 20)


def test_decimal_dress_refused_in_common():
    h = np.array([3710.0] * 50)
    low = np.array([3690.0] * 50)
    assert C.floor_aware_invalidation(
        h, low, Decimal(3700), 1, 20.0, 40,
        extra_levels=[3690.0]) is None
    assert C.floor_aware_invalidation(
        h, low, 3700.0, 1, 20.0, 40,
        extra_levels=[Decimal(3690)]) is None


def test_evil_containers_refused_in_common():
    class EvilList(list):
        def __iter__(self):
            return iter([100.0])

    assert C.summarize(EvilList([1.0, -1.0]))["trades"] == 0
    assert C.summarize(x for x in [1.0])["trades"] == 0
    assert C.summarize([1.0, -1.0])["trades"] == 2
    o = np.array([3700.0, 3716.0])
    assert C.simulate_exit(
        1, 3700.0, 3690.0, 3690.0, 3715.0,
        EvilList(o), o + 1, o - 1, o, 0) is None


def test_hierarchy_finite_pos_overflow_refuses():
    assert H._finite_pos(10 ** 400) is None
    assert H._finite_pos(1e308) is None
    assert H._finite_pos(3700.0) == 3700.0


def test_huge_spread_identity_refuses_not_crashes():
    pb = RE.BreakerSeqPlaybook()
    pb.spread = 10 ** 400
    assert not pb._identity_ok()
    hb = H.FibHierM1Playbook()
    hb.spread = 10 ** 400
    assert not hb._identity_ok()


def test_earner_vocabulary_dress_refused():
    class BadTimeout(RE.BreakerSeqPlaybook):
        name = "bad_timeout10a"
        timeout = "junk"

    class BadTarget(RE.BreakerSeqPlaybook):
        name = "bad_target10a"
        target_r = 1e308

    assert not BadTimeout()._identity_ok()
    assert not BadTarget()._identity_ok()


# --------------------------------------------- callback TOCTOU

def test_scan_mutation_drops_and_restores():
    pb = ProbePB("mutate")
    ctx = ctx20()
    ctx.states = [SimpleNamespace(x=1)]
    assert pb.candidates(ctx) == []
    assert pb.spread == 0.24
    assert set(pb._fr) == {"M5"}
    assert len(ctx.states) == 1


def test_check_mutation_refuses_and_restores():
    pb = ProbePB("mutate")
    signal = sig()
    context = {"direction": 1}
    ok, _ = pb.check_live_signal(signal, ctx20(), context)
    assert not ok
    assert pb.spread == 0.24
    assert signal.direction == 1
    assert context == {"direction": 1}


def test_export_mutation_refuses_and_restores():
    pb = ProbePB("mutate")
    assert pb.export_state() == {}
    assert pb.spread == 0.24


def test_import_mutation_restored():
    pb = ProbePB("mutate")
    pb.import_state({"cursor": 1})
    assert pb.spread == 0.24


class TacticalPB(Playbook):
    name = "pb_b"
    live = True

    def __init__(self, mode="honest"):
        self.mode = mode
        self.spread = 0.24

    def candidates(self, ctx):
        return []

    def _tactical_pattern(self, bars, direction, trigger_ctx):
        if self.mode == "mutate":
            self.spread = 0.0
        if self.mode == "baseexc":
            raise Evil("boom")
        if self.mode == "secret":
            raise RuntimeError(f"token={SECRET}")
        return {"score": 80.0, "invalidation": 3690.0,
                "costs": 0.1, "entry": 3700.0, "stop": 3690.0,
                "target": 3715.0}


def test_tactical_mutation_invalid_and_restored():
    pb = TacticalPB("mutate")
    verdict = pb.evaluate(frame(20, "1h"), {"direction": 1})
    assert verdict.status == "invalid"
    assert pb.spread == 0.24


def test_tactical_secret_reason_redacted():
    verdict = TacticalPB("secret").evaluate(
        frame(20, "1h"), {"direction": 1})
    assert verdict.status == "invalid"
    assert SECRET not in verdict.reason


# ------------------------------------------------- BaseException

def test_base_exception_fails_closed_every_seam():
    pb = ProbePB("baseexc")
    assert pb.candidates(ctx20()) == []
    assert pb.live_signal([], 5, df=frame(20, "1h")) == []
    ok, _ = pb.check_live_signal(sig(), ctx20(), {})
    assert not ok
    assert pb.export_state() == {}
    pb.import_state({})
    assert pb.set_frames(frame(20, "5min")) is None
    verdict = TacticalPB("baseexc").evaluate(
        frame(20, "1h"), {"direction": 1})
    assert verdict.status == "invalid"
    verdicts = evaluate_all_playbooks(
        [TacticalPB("baseexc")], frame(20, "1h"),
        {"direction": 1})
    assert [v.status for v in verdicts] == ["invalid"]


def test_keyboard_interrupt_still_propagates():
    class KI(ProbePB):
        name = "pb_ki10a"

        def candidates(self, ctx):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        KI().candidates(ctx20())


def test_base_exception_in_helpers():
    class Boom:
        @property
        def direction(self):
            raise Evil("boom")

    assert S.snapshot_signal(Boom()) is None
    t = pd.Timestamp("2026-01-01", tz="UTC")

    def gen():
        yield (t, 1, 3690.0, 3700.0)
        raise Evil("boom")

    assert H._sound_setups(gen()) == [
        (t, 1, 3690.0, 3700.0)]


def test_candidate_properties_base_exception_total():
    class Boom:
        @property
        def signal(self):
            raise Evil("boom")

        @property
        def entry_index(self):
            raise Evil("boom")

    c = Candidate("pb_a", Boom(), 80.0, "t", {})
    assert c.signal_index == -1
    assert c.direction == 0
    assert c.entry_index == -1


# ------------------------------------------ foreign instrument/scale

def test_foreign_scale_candidate_dropped_honest_emits():
    assert ProbePB("foreign").candidates(ctx20()) == []
    out = ProbePB("honest").candidates(ctx20())
    assert len(out) == 1
    assert out[0].outcome.signal.entry_ref == 3700.0


def test_foreign_scale_live_signal_dropped():
    assert ProbePB("foreign").live_signal(
        [], 5, df=frame(20, "1h")) == []
    assert len(ProbePB("honest").live_signal(
        [], 5, df=frame(20, "1h"))) == 1


def test_scale_boundary_two_x_frame_close():
    class Edge(ProbePB):
        name = "pb_edge10a"

        def candidates(self, ctx):
            close = float(ctx.df["close"].iloc[5])
            entry = close * 2.0
            return [cand(playbook="pb_edge10a", signal=sig(
                entry_ref=entry, invalidation=entry - 10,
                broker_stop=entry - 10,
                targets=[entry + 15], entry_zone=(entry, entry)))]

    assert len(Edge().candidates(ctx20())) == 1


def test_signal_sane_foreign_scale_and_junk_surface():
    ctx = SimpleNamespace(instrument="XAUUSD",
                          df=frame(20, "1h"))
    ok, _ = S.signal_sane(sig(
        entry_ref=1.08, invalidation=1.07, broker_stop=1.07,
        targets=[1.095], atr=0.01, entry_zone=(1.08, 1.08)), ctx)
    assert not ok
    for junk in ({"entry_zone": "junk"}, {"factors": "junk"},
                 {"sweep_index": 999},
                 {"live_context": {"direction": -1}}):
        ok, _ = S.signal_sane(sig(**junk), ctx)
        assert not ok, junk
    ok, why = S.signal_sane(sig(), ctx)
    assert ok, why


def test_common_foreign_scale_refused():
    n = 50
    o = np.full(n, 3700.0)
    assert C.simulate_exit(
        1, 1.08, 1.07, 1.07, 1.095,
        o, o + 1, o - 1, o, 0) is None
    assert C.floor_aware_invalidation(
        o + 10, o - 10, 1.08, 1, 0.01, 40,
        extra_levels=[1.07]) is None


def _earner(monkeypatch, triggers):
    pb = RE.KijunBouncePlaybook()
    pb.set_frames(m5_df=frame(400, "5min"), h1_df=frame(400, "1h"),
                  h4_df=frame(400, "4h"),
                  m15_df=frame(400, "15min"))
    monkeypatch.setattr(RE.KijunBouncePlaybook, "_triggers",
                        lambda self, scan: triggers)
    return pb


def _trig(idx=390, entry=3739.0):
    return (Trigger("kijun_bounce", idx, 1, entry, entry - 10,
                    entry + 15), {"trigger": "x"})


def test_earner_foreign_trigger_does_not_block_honest(monkeypatch):
    foreign = (Trigger("kijun_bounce", 380, 1, 1.08, 1.07,
                       1.095), {"trigger": "x"})
    pb = _earner(monkeypatch, [foreign, _trig()])
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument="XAUUSD")
    out = pb.candidates(ctx)
    assert [c.signal_index for c in out] == [390]


def test_earner_hierarchy_live_gate_foreign_and_secret():
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument="XAUUSD")
    pb = RE.BreakerSeqPlaybook()
    signal = sig(entry_ref=1.08, invalidation=1.07,
                 broker_stop=1.07, targets=[1.095], atr=0.01,
                 kind="breaker_seq", entry_zone=(1.08, 1.08))
    facts = {"entry": 1.08, "stop": 1.07, "target": 1.095,
             "direction": 1,
             "breaker_seq": {"trigger": "breaker",
                             "conviction": 5.0}}
    ok, _ = pb.check_live_signal(signal, ctx, facts)
    assert not ok
    gold = sig(kind="breaker_seq")
    gold_facts = {"entry": 3700.0, "stop": 3690.0,
                  "target": 3715.0, "direction": 1,
                  "breaker_seq": {"trigger": "breaker",
                                  "conviction": 5.0},
                  "note": f"token={SECRET}"}
    ok, why = pb.check_live_signal(gold, ctx, gold_facts)
    assert not ok
    assert SECRET not in why

    hb = H.FibHierM1Playbook()
    hsignal = sig(entry_ref=1.08, invalidation=1.07,
                  broker_stop=1.07, targets=[1.095], atr=0.01,
                  kind="fib_hier_m1", entry_zone=(1.08, 1.08))
    hfacts = {"entry": 1.08, "stop": 1.07, "target": 1.095,
              "direction": 1,
              "fib_hier_m1": {"trigger": "fib", "bias": "ema",
                              "ltf_trigger": "m1_bos"}}
    ok, _ = hb.check_live_signal(hsignal, ctx, hfacts)
    assert not ok


# ------------------------------------------------ duplicate / alias

def test_live_duplicate_exact_deduped_distinct_target_kept():
    out = ProbePB("livedup").live_signal([], 5, df=frame(20, "1h"))
    assert len(out) == 2
    assert sorted(s.targets[0] for s in out) == [3715.0, 3900.0]


def test_candidate_duplicate_geometry_one_vote():
    class Dup(ProbePB):
        name = "pb_dup10a"

        def candidates(self, ctx):
            return [cand(playbook="pb_dup10a", r_net=1.0),
                    cand(playbook="pb_dup10a", r_net=99.0,
                         base_score=100.0)]

    out = Dup().candidates(ctx20())
    assert len(out) == 1
    assert out[0].r_net == 1.0


# ------------------------------------------------ composed rehearsal

def test_earner_honest_mints_and_passes_live_gate(monkeypatch):
    pb = _earner(monkeypatch, [_trig()])
    ctx = EngineContext(df=frame(400, "15min"), states=[],
                        years=1.0, instrument="XAUUSDm")
    out = pb.candidates(ctx)
    assert len(out) == 1
    ok, why = pb.check_live_signal(
        out[0].outcome.signal, ctx, out[0].context)
    assert ok, why


class ProbeHier(H.FibHierM1Playbook):
    name = "probe_hier10a"
    trigger_kind = "setup_close"


def test_hierarchy_honest_mints_and_passes_live_gate(monkeypatch):
    pb = ProbeHier()
    pb.set_frames(m5_df=frame(400, "5min"), h1_df=frame(400, "1h"),
                  h4_df=frame(400, "4h"), d1_df=frame(400, "1D"),
                  m15_df=frame(400, "15min"),
                  m1_df=frame(2000, "1min"))
    t = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(
        minutes=5 * 391)
    monkeypatch.setattr(
        H._HierarchyBase, "_setups",
        lambda self, fr: [(t, 1, 3729.0, 3739.0)])
    monkeypatch.setattr(H._HierarchyBase, "_bias_ok",
                        lambda self, fr, t, d: True)
    ctx = EngineContext(df=frame(400, "5min"), states=[],
                        years=1.0, instrument="XAUUSD")
    out = pb.candidates(ctx)
    assert len(out) == 1
    ok, why = pb.check_live_signal(
        out[0].outcome.signal, ctx, out[0].context)
    assert ok, why


def test_registry_stays_139():
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
