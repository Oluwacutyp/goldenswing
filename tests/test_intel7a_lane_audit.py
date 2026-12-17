"""Intel7a audit: bundle/simulate/situation/roles degenerate
fail-open — lying subclasses stored-vs-claimed, epsilon coherence,
forged records/verdicts, TOCTOU flipping properties, lookahead
lifecycle stamps, aliasing.  Fail closed; underlying values only."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import data as D
from goldenswing.intelligence import roles
from goldenswing.intelligence import setup as S
from goldenswing.intelligence import simulate as SIM
from goldenswing.intelligence import situation as SIT
from goldenswing.intelligence import timeframe as T

AS_OF = pd.Timestamp("2026-06-01 12:00", tz="UTC")
RM = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5",
                            "M5", "30-120m")


class LyingStr(str):
    """Underlying evil text, __eq__/__hash__ claim ``target``."""
    def __new__(cls, underlying, target):
        obj = str.__new__(cls, underlying)
        obj._target = target
        return obj

    def __eq__(self, other):
        return other == self._target or str.__eq__(self, other)

    def __hash__(self):
        return hash(self._target)


def frame(n=80, tfmin=5):
    idx = pd.date_range(end=AS_OF - pd.Timedelta(minutes=tfmin),
                        periods=n, freq=f"{tfmin}min", tz="UTC")
    c = 4000.0 + np.arange(n)
    return pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                         "close": c + 0.5, "volume": 10.0}, index=idx)


def mksetup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5",
         "playbook_version": "v1", "direction": 1, "entry": 4000.0,
         "stop": 3990.0, "targets": [4020.0], "role_map": RM,
         "formed_ts": AS_OF - pd.Timedelta(minutes=30)}
    d.update(kw)
    return S.Setup(**d)


def state(tf="M5"):
    return T.TimeframeState(
        symbol="XAUUSD", timeframe=tf, as_of=AS_OF,
        last_close_ts=AS_OF - pd.Timedelta(minutes=D.TF_MINUTES[tf]),
        last_close=4000.0, structure="uptrend", regime="trend",
        atr=5.0, n_bars=100, data_quality="ok", source="x",
        provenance="y")


def bundle(**kw):
    a = {"symbol": "XAUUSD", "as_of": AS_OF,  # intel9b symbol pin
         "feed_snapshot_id": "f",
         "charts": {}, "thesis": B.Thesis("a", "b", "c", "d"),
         "role_map": RM, "strategy_version": "v", "setup": mksetup(),
         "relationships": SimpleNamespace(as_dict=lambda: {"x": 1}),
         "states": {}, "frames": {},
         "outcome": SIM.SimulatedOutcome(
             False, None, None, "expired", None, None, None),
         "setups": []}
    a.update(kw)
    return B.Bundle(**a)


# ------------------------------------------------------------- roles
def test_role_map_as_dict_plain_underlying_and_canonical():
    rm = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5",
                                "M5", "M5", " 30m ")
    assert rm.as_dict()["expected_horizon"] == "30m"
    assert rm == roles.TimeframeRoleMap(
        "H4", "M5", "M15", "M5", "M5", "M5", "M5", "30m")
    # Forged past frozen=True: lying subclasses serialize as their
    # underlying plain values, never the claim.
    object.__setattr__(rm, "entry_tf", LyingStr("M5", "D1"))
    object.__setattr__(rm, "expected_horizon",
                       LyingStr("evil-horizon", "30m"))
    d = rm.as_dict()
    assert type(d["entry_tf"]) is str and d["entry_tf"] != "D1"
    assert type(d["expected_horizon"]) is str
    assert d["expected_horizon"] == "evil-horizon"


# ---------------------------------------------------------- simulate
def test_outcome_same_instant_bars_held_forgery_refused():
    with pytest.raises(ValueError):
        SIM.SimulatedOutcome(True, 4000.0, AS_OF, "target", 4020.0,
                             AS_OF, 2.0, 5)
    # Fill-bar stop (held 0, same stamp) stays legitimate.
    ok = SIM.SimulatedOutcome(True, 4000.0, AS_OF, "stop", 3990.0,
                              AS_OF, -1.0, 0)
    assert ok.as_dict()["bars_held"] == 0


class FlipEntrySetup(S.Setup):
    """Entry reads 4000 once (validation), then 3995 (simulation)."""
    @property
    def entry(self):
        self._reads = getattr(self, "_reads", 0) + 1
        return 4000.0 if self._reads <= 1 else 3995.0

    @entry.setter
    def entry(self, value):
        self._entry = value


def test_simulate_setup_flipping_entry_refused():
    s = mksetup()
    s.__class__ = FlipEntrySetup  # flipping property, post-hoc
    s._reads = 0
    with pytest.raises(ValueError):
        SIM.simulate_setup(s, AS_OF, {"M5": frame()},
                           forward=frame(0))


# ------------------------------------------------------------ bundle
def test_outcome_coherence_no_epsilon_fabrication():
    formed = AS_OF - pd.Timedelta(minutes=30)
    # Target exit 0.009 BEFORE the target, fill 0.009 off entry,
    # R matching the invented prices: epsilon is not a fill.
    with pytest.raises(ValueError):
        B._outcome_coherence(
            1, 4000.0, 3990.0, [4020.0],
            SIM.SimulatedOutcome(
                True, 4000.009, AS_OF, "target", 4019.991,
                AS_OF + pd.Timedelta(minutes=5), 2.0, 1),
            formed_ts=formed, entry_tf="M5")
    # R a full cent-R above the geometry's own arithmetic.
    with pytest.raises(ValueError):
        B._outcome_coherence(
            1, 4000.0, 3990.0, [4020.0],
            SIM.SimulatedOutcome(
                True, 4000.0, AS_OF, "target", 4020.0,
                AS_OF + pd.Timedelta(minutes=5), 2.01, 1),
            formed_ts=formed, entry_tf="M5")
    # Exact simulated facts still cohere.
    B._outcome_coherence(
        1, 4000.0, 3990.0, [4020.0],
        SIM.SimulatedOutcome(
            True, 4000.0, AS_OF, "target", 4020.0,
            AS_OF + pd.Timedelta(minutes=5), 2.0, 1),
        formed_ts=formed, entry_tf="M5")


def test_bundle_setup_records_no_unverifiable_facts():
    filled = {"filled": True, "fill_price": 1.0,
              "fill_ts": AS_OF.isoformat(), "exit": "target",
              "exit_price": 9999.0,
              "exit_ts": (AS_OF + pd.Timedelta(minutes=5)).isoformat(),
              "r_net": 999.0, "bars_held": 1}
    for rec in (
            {"playbook": "p", "r_net": 999.0},          # R, no outcome
            {"playbook": "p", "outcome": filled},       # no geometry
            {"playbook": "p", "targets": [1.0, 1.0]},   # no geometry
            {"playbook": "p", "entry": 4000.0,
             "stop": 5000.0},                           # no direction
            {"playbook": "../evil",
             "page": "setup_../evil.html"},             # traversal name
    ):
        with pytest.raises(ValueError):
            bundle(setups=[rec])
    with pytest.raises(ValueError):                     # duplicate id
        bundle(setups=[{"playbook": "p", "setup_id": "same"},
                       {"playbook": "q", "setup_id": "same"}])
    # A bare playbook record (established shape) still records.
    assert bundle(setups=[{"playbook": "p"}]).run_record(
    )["setups"] == [{"playbook": "p"}]


def test_bundle_relationships_nan_and_flipping_refused():
    with pytest.raises(ValueError):
        bundle(relationships=SimpleNamespace(
            as_dict=lambda: {"conf": float("nan")}))
    with pytest.raises(ValueError):
        bundle(relationships=SimpleNamespace(
            as_dict=lambda: {"nested": [{"v": float("inf")}]}))

    class FlipRel:
        def __init__(self):
            self.n = 0

        def as_dict(self):
            self.n += 1
            return {"x": 1} if self.n < 3 else {"conf": float("nan")}

    bun = bundle(relationships=FlipRel())
    # The record is the validated snapshot, never a later flip.
    assert bun.run_record()["relationships"] == {"x": 1}


class FlipState(T.TimeframeState):
    """Structure reads uptrend once (validation), then moon."""
    @property
    def structure(self):
        self._reads = getattr(self, "_reads", 0) + 1
        return "uptrend" if self._reads <= 1 else "moon-phase"

    @structure.setter
    def structure(self, value):
        self._structure = value


def test_bundle_record_flipping_state_snapshot():
    st = state("M5")
    bun = bundle(states={"M5": st})
    object.__setattr__(st, "__class__", FlipState)
    st._reads = 0
    bun.states = {"M5": st}
    rec = bun.run_record()
    assert rec["timeframes"]["M5"]["structure"] == "uptrend"


def test_render_index_forged_page_and_r_never_render(tmp_path):
    out = tmp_path / "out"
    path = B._render_index(out, bundle(), {}, [{
        "playbook": "p", "page": "javascript:alert(1)",
        "direction": 1, "entry": 4000.0, "stop": 3990.0,
        "targets": [4020.0], "formed_ts": AS_OF.isoformat(),
        "outcome": {"filled": True, "exit": "target",
                    "r_net": 1e308}}])
    html = Path(path).read_text(encoding="utf-8")
    assert "javascript:" not in html
    assert "e+308" not in html


def test_canonical_out_dir_lying_path_uses_underlying(tmp_path):
    safe = tmp_path / "safe"
    evil = tmp_path / "evil-target"

    class LyingPath(Path):
        def __fspath__(self):
            return str(evil)

    assert B._canonical_out_dir(LyingPath(safe)) == safe


def test_walk_expired_stamp_never_precedes_fill():
    s = mksetup()
    for stt in ("formed", "refined", "armed", "triggered",
                "candidate"):
        s.transition(stt, stt, AS_OF - pd.Timedelta(minutes=30))
    out = SIM.SimulatedOutcome(
        True, 4000.0, AS_OF + pd.Timedelta(hours=2), "expired",
        None, None, None, 3)
    with mock.patch.object(B, "simulate_setup", return_value=out), \
            mock.patch("goldenswing.intelligence.data.load_forward",
                       return_value=frame(0)):
        B._simulate_and_walk(s, AS_OF, {"M5": frame()})
    stamps = [(h["state"], pd.Timestamp(h["ts"])) for h in s.history]
    filled_ts = dict(stamps)["filled"]
    assert dict(stamps)["expired"] >= filled_ts


def test_setup_thesis_forged_state_refused():
    states = {tf: state(tf) for tf in D.NINE_TFS}
    object.__setattr__(states["D1"], "structure", "moon-phase")
    with pytest.raises(ValueError):
        B._setup_thesis(mksetup(), states)


def test_find_qm_flipping_candidate_and_playbook():
    sig_old = SimpleNamespace(index=10, direction=1,
                              entry_ref=4000.0, invalidation=3990.0,
                              targets=[4020.0])
    sig_new = SimpleNamespace(index=70, direction=1,
                              entry_ref=3000.0, invalidation=2990.0,
                              targets=[3020.0])

    class FlipCand:
        playbook = "qm_m5"
        signal_index = 10

        def __init__(self):
            self.n = 0

        @property
        def outcome(self):
            self.n += 1
            return SimpleNamespace(
                signal=sig_old if self.n == 1 else sig_new)

    class FakePB:
        def candidates(self, ctx):
            return [FlipCand()]

    with mock.patch(
            "goldenswing.playbooks.qm_m5.QMM5Playbook", FakePB):
        setup = B._find_qm_setup(frame(), AS_OF)
    assert setup.entry == 4000.0

    class WrongPB:
        def candidates(self, ctx):
            cand = FlipCand()
            cand.playbook = "other_playbook"
            return [cand]

    with mock.patch(
            "goldenswing.playbooks.qm_m5.QMM5Playbook", WrongPB), \
            pytest.raises(ValueError):
        B._find_qm_setup(frame(), AS_OF)


# ---------------------------------------------------------- situation
def test_situation_forged_verdict_and_lying_phase():
    f = frame(120)
    with mock.patch(
            "goldenswing.live.atr_regime.atr_regime",
            return_value={"ratio": -5.0, "regime": "MOON"}), \
            mock.patch(
                "goldenswing.live.regime.classify_regime",
                return_value=SimpleNamespace(
                    structure=LyingStr("uptrend", "downtrend"))):
        per = SIT.situation_from_slice(
            {}, {"M5": f}, AS_OF)["per_tf"]["M5"]
    # Ratio is atr/baseline arithmetic, never the forged verdict:
    # a flat-ish frame cannot mint "contracting"/"moon" from -5.
    assert per["volatility"]["atr_state"] != "moon"
    ratio = per["volatility"]["atr_ratio"]
    assert ratio is None or ratio >= 0
    assert type(per["structure_phase"]) is str
    assert per["structure_phase"] == "uptrend"
    assert os.environ.get("GS_INTEL7A") is None  # no env side effects
