"""Intel8 slice B: degenerate fail-open in bundle/data/situation/
relationships/roles/timeframe.

New doors past rounds 1-7: aliased samples minting agreement
(factor-2 frame alias, identical object under two clocks, duplicate
setup geometry), unclosed-bar states claimed fresh, forged/
conflicting relationship claims, respelled record keys, secret /
markdown injection in rendered/recorded text, mutation/exception
fail-open, impossible aggregates/swings.  Fail closed.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import data as D
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import roles
from goldenswing.intelligence import setup as S
from goldenswing.intelligence import simulate as SIM
from goldenswing.intelligence import situation as SIT
from goldenswing.intelligence import timeframe as T

AS = pd.Timestamp("2026-06-01 12:00", tz="UTC")
RM = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5",
                            "M5", "30m")
SECRET = "SECRETVALUE123456"


def frame(n=80, tfmin=5, end=None, freq=None):
    end = end or AS - pd.Timedelta(minutes=tfmin)
    idx = pd.date_range(end=end, periods=n,
                        freq=freq or f"{tfmin}min", tz="UTC")
    c = 4000.0 + np.arange(n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2,
         "close": c + 0.5, "volume": 10.0}, index=idx)


def state(tf="H4", last=None, **kw):
    if last is None:
        # On-grid last bar (intel9b pin: the old default filed
        # a D1 stamped midday, off its own clock's grid).
        dur = D.TF_MINUTES[tf]
        epoch = int(AS.timestamp()) // (dur * 60) * (dur * 60)
        last = pd.Timestamp(epoch, unit="s", tz="UTC") \
            - pd.Timedelta(minutes=dur)
    d = {"symbol": "XAUUSD", "timeframe": tf, "as_of": AS,
         "last_close_ts": last, "last_close": 4000.0,
         "structure": "uptrend", "regime": "trend", "atr": 5.0,
         "n_bars": 100, "data_quality": "ok"}
    d.update(kw)
    return T.TimeframeState(**d)


def mksetup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5",
         "playbook_version": "v1", "direction": 1, "entry": 4000.0,
         "stop": 3990.0, "targets": [4020.0], "role_map": RM,
         "formed_ts": AS - pd.Timedelta(minutes=30)}
    d.update(kw)
    return S.Setup(**d)


def bundle(**kw):
    a = {"symbol": "XAUUSD",  # intel9b: state symbol coherence
          "as_of": AS, "feed_snapshot_id": "f",
         "charts": {}, "thesis": B.Thesis("a", "b", "c", "d"),
         "role_map": RM, "strategy_version": "v",
         "setup": mksetup(),
         "relationships": SimpleNamespace(as_dict=lambda: {"x": 1}),
         "states": {}, "frames": {},
         "outcome": SIM.SimulatedOutcome(
             False, None, None, "expired", None, None, None),
         "setups": []}
    a.update(kw)
    return B.Bundle(**a)


def kinds(states):
    return [r.kind for r in
            R.explain_relationships(states).relationships]


# 1. Factor-2 alias: hourly bars filed as M30 (etc.) are not bars
#    of that clock — one sample must not mint two timeframes.
#    Junk frames are never a clean clock.
def test_grid_alias_factor2_and_junk():
    for freq, tf in (("1h", "M30"), ("2h", "H1"), ("4h", "H2"),
                     ("30min", "M15")):
        f = frame(n=60, freq=freq,
                  end=AS - pd.Timedelta(minutes=D.TF_MINUTES[tf]))
        assert D.grid_defects(f, tf) > 0, (freq, tf)
        st = T.get_timeframe_snapshot("XAUUSD", tf, AS, {tf: f})
        assert st.data_quality != "ok"
    hourly = frame(n=60, tfmin=60)
    per = SIT.situation_from_slice(
        {}, {"H1": hourly, "M30": hourly.copy()}, AS)["per_tf"]
    # Identical content under two clocks is one sample on
    # both (intel9b pin: the copy formerly minted H1 ok).
    assert per["H1"]["data_quality"] != "ok"
    assert per["M30"]["data_quality"] != "ok"
    for junk in (None, "junk", 123, [], {"a": 1}):
        assert D.grid_defects(junk, "M5") > 0


# 2. Deep/huge containers: recursion and copy floods are absent,
#    never a crash or an unbounded copy.
def test_plain_containers_deep_and_huge_absent():
    deep = ()
    for _ in range(2000):
        deep = (deep,)
    assert D.plain_dict({deep: 1}) is None
    assert D.plain_list(list(range(100_001))) is None
    assert D.plain_dict({i: i for i in range(100_001)}) is None
    assert D.plain_list([1, 2]) == [1, 2]


# 3. Impossible aggregates: half coverage, concentrated in two
#    clusters with a long internal hole, mints no D1/H4.
def test_aggregate_concentrated_half_coverage_absent():
    idx = pd.to_datetime(
        [f"2026-05-31 {h:02d}:00" for h in
         list(range(6)) + list(range(12, 18))], utc=True)
    f = pd.DataFrame({"open": 4000.0, "high": 4002.0,
                      "low": 3998.0, "close": 4001.0,
                      "volume": 10.0}, index=idx)
    assert len(D._aggregate(f, "24h", 1440, AS,
                            lower_minutes=60)) == 0
    idx = pd.to_datetime(["2026-06-01 00:00", "2026-06-01 02:00"],
                         utc=True)
    f = pd.DataFrame({"open": 4000.0, "high": 4002.0,
                      "low": 3998.0, "close": 4001.0,
                      "volume": 10.0}, index=idx)
    assert len(D._aggregate(f, "4h", 240, AS,
                            lower_minutes=60)) == 0
    full = frame(n=24, tfmin=60,
                 end=pd.Timestamp("2026-05-31 23:00", tz="UTC"))
    assert len(D._aggregate(full, "24h", 1440, AS,
                            lower_minutes=60)) == 1


# 4. Unclosed bar claimed fresh; unsound raw dropped-bar read.
def test_unclosed_window_is_stale_and_dropped_poison():
    assert D.is_stale(AS - pd.Timedelta(minutes=5), "D1", AS)
    assert D.is_stale(AS - pd.Timedelta(hours=2), "H4", AS)
    assert not D.is_stale(AS - pd.Timedelta(hours=4), "H4", AS)
    raw = frame()
    raw.iloc[-1] = [1.0, 0.0, 9999.0, 5000.0, 10.0]
    # raw itself is a sound-shaped frame; a wholly unsound raw
    # (naive clock) must poison, not report zero dropped.
    naive = frame()
    naive.index = naive.index.tz_localize(None)
    _dropped, recent = D.dropped_closed(
        naive, frame(), "M5", AS)
    assert recent > 0


# 5. Forged states ground nothing: unclosed D1, impossible
#    swings/levels, identical object under two clocks, and a
#    flipping property raising a non-ValueError.
def test_forged_states_claim_nothing():
    for last in (AS - pd.Timedelta(minutes=5),
                 AS - pd.Timedelta(hours=2)):
        assert kinds({"D1": state("D1", last=last),
                      "H4": state("H4")}) == ["stale_or_missing"]
    bad_swings = state("H4", swings=(
        {"ts": AS - pd.Timedelta(hours=4), "price": 3900.0,
         "kind": "high"},
        {"ts": AS - pd.Timedelta(hours=4), "price": 4100.0,
         "kind": "low"}))
    assert "alignment" not in kinds(
        {"H4": bad_swings, "M5": state("M5")})
    bad_levels = state("H4", levels=(
        {"ts": AS - pd.Timedelta(hours=4), "price": 4100.0,
         "kind": "support"},
        {"ts": AS - pd.Timedelta(hours=4), "price": 3900.0,
         "kind": "resistance"}))
    assert "alignment" not in kinds(
        {"H4": bad_levels, "M5": state("M5")})
    same = state("H4")
    assert "alignment" not in kinds({"H4": same, "M5": same})

    class EvilState(T.TimeframeState):
        @property
        def structure(self):
            raise RuntimeError("boom")

        @structure.setter
        def structure(self, value):
            self._s = value

    evil = state("H4")
    object.__setattr__(evil, "__class__", EvilState)
    assert kinds({"H4": evil, "M5": state("M5")}) == [
        "stale_or_missing"]
    # Genuine coherent pair still aligns.
    assert kinds({"D1": state("D1"), "H4": state("H4")}) == [
        "alignment"]


# 6. Conflicting claims for one pair; secret/markdown text.
def test_relationship_conflicts_and_text_injection():
    r1 = R.Relationship("alignment", "H4", "M5", "d", "e", 0.8,
                        AS)
    r2 = R.Relationship("conflict", "H4", "M5", "d", "e", 0.8, AS)
    with pytest.raises(ValueError):
        R.RelationshipExplanation([r1, r2], "x")
    with pytest.raises(ValueError):
        R.Relationship(
            "alignment", "H4", "M5",
            "[x](javascript:alert(1))", "e", 0.8, AS)
    r = R.Relationship("alignment", "H4", "M5", "d",
                       f"api_key={SECRET}", 0.8, AS)
    assert SECRET not in str(r.as_dict())
    expl = R.RelationshipExplanation(
        [r1], f"token={SECRET}")
    assert SECRET not in str(expl.as_dict())
    with pytest.raises(ValueError):
        B.Thesis("![i](https://evil.example/?k=1)", "b", "c", "d")
    th = B.Thesis(f"password={SECRET}", "b", "c", "d")
    assert SECRET not in str(th.as_dict())
    with pytest.raises(ValueError):
        roles.TimeframeRoleMap(
            "H4", "M5", None, "M5", "M5", "M5", "M5",
            "[x](https://evil.example)")
    rm = roles.TimeframeRoleMap(
        "H4", "M5", None, "M5", "M5", "M5", "M5,H4", " 30  m ")
    # Respelled invalidation order / horizon spacing is one map.
    assert rm.invalidation_tf == "H4,M5"
    assert rm.expected_horizon == "30m"  # intel9b canonical


# 7. Situation: identical frame object under two clocks is one
#    sample; a reader exception is a gap, never an ok read.
def test_situation_alias_identity_and_exception_gap(monkeypatch):
    f = frame(n=60, tfmin=60)
    per = SIT.situation_from_slice(
        {}, {"H1": f, "H2": f}, AS)["per_tf"]
    assert per["H1"]["data_quality"] != "ok"
    assert per["H2"]["data_quality"] != "ok"

    from goldenswing.live import regime

    def boom(_frame):
        raise RuntimeError("classify boom")

    monkeypatch.setattr(regime, "classify_regime", boom)
    per = SIT.situation_from_slice(
        {}, {"M5": frame(n=60)}, AS)["per_tf"]
    assert per["M5"]["data_quality"] != "ok"
    assert per["M5"]["structure_phase"] is None


# 8. Bundle frames/states coherence: future or corrupt bars and
#    stale-claimed-ok states are refused, never recorded.
def test_bundle_frame_and_state_coherence():
    with pytest.raises(ValueError):
        bundle(frames={"M5": frame(
            end=AS + pd.Timedelta(days=1))})
    corrupt = frame()
    corrupt.iloc[-1] = [1.0, 0.0, 9999.0, 5000.0, 10.0]
    with pytest.raises(ValueError):
        bundle(frames={"M5": corrupt})
    with pytest.raises(ValueError):
        bundle(states={"M5": state(
            "M5", last=pd.Timestamp("2020-01-01", tz="UTC"))})
    with pytest.raises(ValueError):
        bundle(states={"D1": state(
            "D1", last=AS - pd.Timedelta(minutes=5))})
    # State is the read of its frame (intel9b pin: last_close
    # formerly disagreed with the frame's last close).
    ok_frame = frame()
    ok = bundle(frames={"M5": ok_frame},
                states={"M5": state(
                    "M5",
                    last_close=float(ok_frame["close"].iloc[-1]))})
    rec = ok.run_record()
    assert rec["timeframes"]["M5"]["data_quality"] == "ok"
    assert rec["timeframes"]["M5"]["n_bars"] == 100


# 9. Aliased setup records minting evaluated count; a record
#    contradicting the lead setup under its own id.
def test_bundle_aliased_and_contradictory_setups():
    def rec(name, sid, entry=4000.0):
        return {"playbook": name, "setup_id": sid, "direction": 1,
                "entry": entry, "stop": entry - 10.0,
                "targets": [entry + 20.0],
                "formed_ts": (AS - pd.Timedelta(minutes=30)
                              ).isoformat(),
                "role_map": RM.as_dict(),
                "outcome": SIM.SimulatedOutcome(
                    False, None, None, "expired", None, None,
                    None).as_dict(),
                "page": f"setup_{name}.html"}

    with pytest.raises(ValueError):
        bundle(setups=[rec("a", "s2"), rec("b", "s3")])
    with pytest.raises(ValueError):
        bundle(setups=[rec("qm_m5", "s1", entry=4100.0)])
    ok = bundle(setups=[rec("a", "s2"),
                        rec("b", "s3", entry=4100.0)])
    assert ok.run_record()["n_setups"] == 2


# 10. Record injection: respelled duplicate keys, secret keys /
#     values, markdown; flipping/evil relationships objects.
def test_bundle_record_injection_and_flip():
    assert B._clean_record_value(
        {"confidence": 0.1, " confidence": 0.9}) is None
    assert B._clean_record_value(
        {"confidence": 0.1, "Confidence": 0.9}) is None
    assert B._clean_record_value(
        {"api_key": SECRET}) is None
    cleaned = B._clean_record_value(
        {"plain_language": f"token={SECRET}"})
    assert SECRET not in str(cleaned)
    assert B._clean_record_value(
        {"plain_language": "[x](javascript:alert(1))"}) is None

    class EvilRel:
        def as_dict(self):
            return {"x": 1}

        def __deepcopy__(self, memo):
            raise RuntimeError("deepcopy boom")

    bun = bundle(relationships=EvilRel())
    assert bun.run_record()["relationships"] == {"x": 1}

    class FlipRel:
        def __init__(self):
            self.n = 0

        def as_dict(self):
            self.n += 1
            return {"x": self.n}

    bun = bundle(relationships=FlipRel())
    assert bun.run_record()["relationships"] == {"x": 1}
    assert bun.run_record()["relationships"] == {"x": 1}

    class BoomRel:
        def as_dict(self):
            raise RuntimeError("boom")

    with pytest.raises(ValueError):
        bundle(relationships=BoomRel())

    bun = bundle(strategy_version=f"token={SECRET}",
                 feed_snapshot_id=f"password={SECRET}")
    assert SECRET not in str(bun.run_record())


# 11. Rendered index: secrets in reason/plain-language/symbol
#     never reach the page.
def test_render_index_secret_redacted(tmp_path):
    bun = bundle()
    bun.symbol = f"api_key={SECRET}"
    bun.relationships = SimpleNamespace(
        plain_language=f"token={SECRET}")
    path = B._render_index(
        tmp_path / "out", bun,
        {"p": SimpleNamespace(
            status="error", reason=f"boom password={SECRET}")},
        [])
    with open(path, encoding="utf-8") as fh:
        html = fh.read()
    assert SECRET not in html


# 12. Duplicate requested analyses; forged dropped-bar index.
def test_evaluate_duplicates_and_forged_dropped():
    with pytest.raises(ValueError):
        T.evaluate_timeframe("XAUUSD", "M5", AS,
                             ["structure", "structure"],
                             {"M5": frame()})
    f = frame()
    unsorted = pd.DatetimeIndex(
        [AS, AS - pd.Timedelta(hours=1)], tz="UTC")
    assert T._atr(f, dropped=unsorted) == 0.0
    assert T._swings(f, dropped=unsorted) == []
    naive = pd.DatetimeIndex([AS - pd.Timedelta(hours=1)])
    assert T._atr(f, dropped=naive.tz_localize(None)) == 0.0


# 13. Composed rehearsal: genuine nine-clock frames read ok,
#     align, and situate; the same sample aliased across clocks
#     does not.
def test_composed_genuine_nine_clocks():
    frames = {}
    for tf in D.NINE_TFS:
        mins = D.TF_MINUTES[tf]
        epoch = int(AS.timestamp()) // (mins * 60) * (mins * 60)
        last = pd.Timestamp(epoch, unit="s", tz="UTC") \
            - pd.Timedelta(minutes=mins)
        frames[tf] = frame(n=100, tfmin=mins, end=last)
    states = {tf: T.get_timeframe_snapshot("XAUUSD", tf, AS,
                                           frames)
              for tf in D.NINE_TFS}
    assert all(st.data_quality == "ok" for st in states.values())
    rel = R.explain_relationships(states)
    assert rel.relationships
    assert all(r.kind != "stale_or_missing"
               for r in rel.relationships)
    per = SIT.situation_from_slice(states, frames, AS)["per_tf"]
    assert all(v["data_quality"] == "ok" for v in per.values())
