"""Intel9 slice B: degenerate fail-open in bundle/data/situation/
relationships/roles/timeframe.

New doors past rounds 1-8: leet/homoglyph/encoded/quoted secret
keys and bare credential shapes, reference-link markdown, off-grid
and swing-contradicted state claims, regime/structure incoherence,
evenly-thin aggregate coverage, aliased bundle frames, bundle
symbol/state/frame incoherence, forged explanation-shaped
relationship records, respelled setup identities, horizon
respellings.  Fail closed; honest multi-clock controls still pass.
"""
import copy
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
    a = {"symbol": "XAUUSD", "as_of": AS, "feed_snapshot_id": "f",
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


# 1. Secret keys respelled (leet/homoglyph/quoted/encoded) and
#    bare credential shapes never ride safe_text into a record.
def test_secret_respellings_and_bare_shapes_redacted():
    for txt in (
            f'"api_key": "{SECRET}"', f"'token': '{SECRET}'",
            f"t0ken={SECRET}", f"passw0rd={SECRET}",
            f"t\u043eken={SECRET}", f"api_k3y={SECRET}",
            f"token%3D{SECRET}", f"token&#61;{SECRET}",
            f"api  key={SECRET}", f"Authorization: {SECRET}",
            f"cookie={SECRET}", f"session={SECRET}",
            f"client_secret={SECRET}"):
        out = D.safe_text(txt, 4000)
        assert out is None or SECRET not in out, txt
    for bare in ("AKIA" + "IOSFODNN7EXAMPLE", "ghp_" + "A" * 36,
                 "sk-proj-" + "A" * 40,
                 "xoxb-" + "1" * 10 + "-" + "a" * 10,
                 "AIza" + "A" * 35, "glpat-" + "A" * 20):
        out = D.safe_text(f"note {bare} end", 4000)
        assert out is None or bare not in out, bare[:12]
    th = B.Thesis(f'"api_key": "{SECRET}"', "b", "c", "d")
    assert SECRET not in str(th.as_dict())
    # Honest text mentioning a token count is not a credential.
    assert D.safe_text("token count rose", 4000) is not None


# 2. Reference-link markdown and link definitions are markup,
#    not inert text, in any markdown consumer of the record.
def test_reference_markdown_refused():
    for txt in ("[x][1]\n\n[1]: javascript:alert(1)",
                "![i][1]\n\n[1]: https://evil.example/x.png",
                "[1]: https://evil.example",
                "click javascript:alert(1) now"):
        assert D.safe_text(txt, 4000, multiline=True) is None, txt
    assert D.safe_text("[H4] structure rising", 4000) is not None


# 3. Record keys: credential stems and leet shadows poison the
#    record; a shadow confidence is one identity.
def test_record_credential_and_leet_keys():
    for rec in ({"bearer": SECRET}, {"session_id": SECRET},
                {"cookie": SECRET}, {"client_secret": SECRET},
                {"api_secret": SECRET}, {"secret_key": SECRET},
                {"access_key": SECRET}, {"credentials": SECRET},
                {"t0ken": SECRET}, {"passw0rd": SECRET},
                {"jwt": SECRET},
                {"confidence": 0.1, "c0nfidence": 0.9},
                {"confidence": 0.1, "conf1dence": 0.9}):
        assert B._clean_record_value(rec) is None, rec
    assert B._clean_record_value({"confidence": 0.5}) == {
        "confidence": 0.5}


# 4. Off-grid claims ground nothing: a D1 stamped midday, an H4
#    stamped on the H1 grid, swings off-grid / at the last bar /
#    impossibly spaced are forged evidence, not a read.
def test_off_grid_state_claims_absent():
    assert kinds({"D1": state(
        "D1", last=pd.Timestamp("2026-05-31 12:00", tz="UTC")),
        "H4": state("H4")}) == ["stale_or_missing"]
    assert "alignment" not in kinds({"H4": state(
        "H4", last=pd.Timestamp("2026-06-01 07:00", tz="UTC")),
        "M5": state("M5")})
    assert "sequence" not in kinds({"H4": state("H4", swings=(
        {"ts": pd.Timestamp("2026-06-01 07:13", tz="UTC"),
         "price": 4100.0, "kind": "high"},)), "M5": state("M5")})
    # A pivot at the last bar has no confirming bars after it.
    assert "sequence" not in kinds({"H4": state("H4", swings=(
        {"ts": AS - pd.Timedelta(hours=4), "price": 4100.0,
         "kind": "high"},)), "M5": state("M5")})
    # Two pivot highs one bar apart cannot both be strict pivots.
    assert "sequence" not in kinds({"H4": state("H4", swings=(
        {"ts": AS - pd.Timedelta(hours=20), "price": 4200.0,
         "kind": "high"},
        {"ts": AS - pd.Timedelta(hours=16), "price": 4100.0,
         "kind": "high"})), "M5": state("M5")})
    # Genuine on-grid pair still aligns.
    assert kinds({"D1": state("D1"), "H4": state("H4")}) == [
        "alignment"]


# 5. Impossible structure/regime claims: swings contradicting
#    the claimed structure, regime/structure pairs the reader
#    cannot mint, flat-ATR regime, ATR above price.
def test_impossible_structure_regime_claims():
    falling = (
        {"ts": AS - pd.Timedelta(hours=20), "price": 4200.0,
         "kind": "high"},
        {"ts": AS - pd.Timedelta(hours=36), "price": 4300.0,
         "kind": "high"},
        {"ts": AS - pd.Timedelta(hours=20), "price": 4100.0,
         "kind": "low"},
        {"ts": AS - pd.Timedelta(hours=36), "price": 4200.0,
         "kind": "low"})
    assert "sequence" not in kinds(
        {"H4": state("H4", swings=falling), "M5": state("M5")})
    assert "alignment" not in kinds({
        "H4": state("H4", structure="range", regime="trend"),
        "M5": state("M5", structure="range", regime="range")})
    assert "sequence" not in kinds(
        {"H4": state("H4", regime="range"), "M5": state("M5")})
    assert "sequence" not in kinds(
        {"H4": state("H4", structure="unclear", regime="trend",
                     atr=0.0), "M5": state("M5")})
    assert "sequence" not in kinds(
        {"H4": state("H4", atr=9000.0), "M5": state("M5")})
    # Identical swing list filed under two clocks is one sample.
    rising = (
        {"ts": pd.Timestamp("2026-05-31", tz="UTC"),
         "price": 4200.0, "kind": "high"},
        {"ts": pd.Timestamp("2026-05-30", tz="UTC"),
         "price": 4100.0, "kind": "high"},
        {"ts": pd.Timestamp("2026-05-31", tz="UTC"),
         "price": 4150.0, "kind": "low"},
        {"ts": pd.Timestamp("2026-05-30", tz="UTC"),
         "price": 4050.0, "kind": "low"})
    assert "alignment" not in kinds({
        "D1": state("D1", swings=rising),
        "H4": state("H4", swings=rising)})


# 6. Relationship incoherence: zero-confidence alignment,
#    certain stale, mixed-instant explanations.
def test_relationship_coherence():
    with pytest.raises(ValueError):
        R.Relationship("alignment", "H4", "M5", "d", "e", 0.0, AS)
    with pytest.raises(ValueError):
        R.Relationship("stale_or_missing", "H4", "M5", "d", "e",
                       1.0, AS)
    with pytest.raises(ValueError):
        R.RelationshipExplanation([
            R.Relationship("alignment", "D1", "H4", "d", "e",
                           0.8, AS),
            R.Relationship("conflict", "H4", "M5", "d", "e", 0.8,
                           AS + pd.Timedelta(days=365))], "x")
    ok = R.RelationshipExplanation([
        R.Relationship("alignment", "D1", "H4", "d", "e", 0.8, AS),
        R.Relationship("stale_or_missing", "H4", "M5", "d", "e",
                       0.5, AS)], "x")
    assert len(ok.relationships) == 2


# 7. Aggregate coverage: evenly-thin two-thirds and a two-bar
#    internal hole mint no higher timeframe; daily-break shape
#    (3 of 4 H1, one missing) still aggregates.
def test_aggregate_thin_coverage_absent():
    day = pd.date_range("2026-05-31", periods=24, freq="1h",
                        tz="UTC")

    def agg(idx, rule="24h", mins=1440):
        f = pd.DataFrame(
            {"open": 4000.0, "high": 4002.0, "low": 3998.0,
             "close": 4001.0, "volume": 10.0}, index=idx)
        return len(D._aggregate(f, rule, mins, AS,
                                lower_minutes=60))

    assert agg(day[[i for i in range(24) if i % 3 != 2]]) == 0
    assert agg(day[[i for i in range(24)
                    if i not in (10, 11)]]) == 0
    assert agg(day[[i for i in range(24) if i != 21]]) == 1
    h4 = pd.date_range("2026-06-01", periods=4, freq="1h",
                       tz="UTC")
    assert agg(h4[[0, 1, 3]], "4h", 240) == 1
    assert agg(h4[[0, 3]], "4h", 240) == 0


# 8. Bundle alias/incoherence: one frame (object or copy) under
#    two clocks, a state for another symbol, a state that is not
#    the read of its frame, a snapshot id for another instant.
def test_bundle_alias_and_incoherence():
    f = frame()
    with pytest.raises(ValueError):
        bundle(frames={"M5": f, "H1": f})
    with pytest.raises(ValueError):
        bundle(frames={"M5": f, "H1": f.copy()})
    with pytest.raises(ValueError):
        bundle(states={"M5": state("M5", symbol="EURUSD")})
    with pytest.raises(ValueError):
        bundle(states={"M5": state(
            "M5", symbol="X\u0391UUSD")})
    with pytest.raises(ValueError):
        bundle(frames={"M5": f}, states={"M5": state(
            "M5", last=AS - pd.Timedelta(minutes=10),
            last_close=float(f["close"].iloc[-1]))})
    with pytest.raises(ValueError):
        bundle(frames={"M5": f}, states={"M5": state(
            "M5", last_close=1234.0)})
    with pytest.raises(ValueError):
        bundle(feed_snapshot_id=(
            "slice-20200101T000000Z-oanda20261012"
            "-dukascopy-m1-202610"))
    ok = bundle(
        frames={"M5": f},
        states={"M5": state(
            "M5", last_close=float(f["close"].iloc[-1]))},
        feed_snapshot_id=D.feed_snapshot_id(AS))
    assert ok.run_record()["timeframes"]["M5"]["n_bars"] == 100


# 9. Forged explanation-shaped relationships records are
#    refused, never recorded as dummy records; a future
#    relationship is lookahead in the bundle record.
def test_bundle_forged_explanation_record():
    forged = {"relationships": [{
        "kind": "alignment", "from_tf": "M5", "to_tf": "H4",
        "description": "d", "evidence": "e", "confidence": 99,
        "timestamp": AS.isoformat(), "expiry": None}],
        "plain_language": "all align"}
    with pytest.raises(ValueError):
        bundle(relationships=SimpleNamespace(
            as_dict=lambda: copy.deepcopy(forged)))
    respelled = {"Relationships": forged["relationships"],
                 "plain_language": "x"}
    with pytest.raises(ValueError):
        bundle(relationships=SimpleNamespace(
            as_dict=lambda: copy.deepcopy(respelled)))
    future = {"relationships": [{
        "kind": "alignment", "from_tf": "H4", "to_tf": "M5",
        "description": "d", "evidence": "e", "confidence": 0.8,
        "timestamp": "2027-01-01T00:00:00+00:00",
        "expiry": None}], "plain_language": "future"}
    with pytest.raises(ValueError):
        bundle(relationships=SimpleNamespace(
            as_dict=lambda: copy.deepcopy(future)))
    genuine = R.explain_relationships(
        {"H4": state("H4"), "M5": state("M5")})
    ok = bundle(relationships=genuine)
    assert ok.run_record()["relationships"]["relationships"]


# 10. Setup records: respelled playbook/setup identities and
#     epsilon-geometry aliases mint no second evaluated setup;
#     a respelled lead id cannot contradict the lead.
def test_bundle_respelled_setup_identity():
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
        bundle(setups=[rec("qm_m5", "s2"), rec("QM-M5", "s3",
                                                 4100.0)])
    with pytest.raises(ValueError):
        bundle(setups=[rec("a", "s2"), rec("b", " S2", 4100.0)])
    with pytest.raises(ValueError):
        bundle(setups=[rec("a", " S1", 4100.0)])
    with pytest.raises(ValueError):
        bundle(setups=[rec("a", "s2"),
                       rec("b", "s3", 4000.0000001)])
    ok = bundle(setups=[rec("a", "s2"), rec("b", "s3", 4100.0)])
    assert ok.run_record()["n_setups"] == 2


# 11. Horizon respellings are one identity; impossible pure
#     durations are refused.
def test_role_horizon_canonical():
    def rm(horizon):
        return roles.TimeframeRoleMap(
            "H4", "M5", None, "M5", "M5", "M5", "M5", horizon)

    assert rm("30m").expected_horizon == "30m"
    assert rm("30 min").expected_horizon == "30m"
    assert rm("0.5h").expected_horizon == "30m"
    assert rm("30-120 min").expected_horizon == "30-120 min"
    for bad in ("0m", "-5m", "1s", "999999m"):
        with pytest.raises(ValueError):
            rm(bad)


# 12. Situation: identical frame content under two clocks is
#     one sample on both, never corroboration.
def test_situation_content_alias():
    f = frame(n=100)
    per = SIT.situation_from_slice(
        {}, {"M5": f, "M15": f.copy()}, AS)["per_tf"]
    assert per["M5"]["data_quality"] != "ok"
    assert per["M15"]["data_quality"] != "ok"
    per = SIT.situation_from_slice({}, {"M5": f}, AS)["per_tf"]
    assert per["M5"]["data_quality"] == "ok"


# 13. Composed rehearsal: genuine nine clocks read ok and
#     align; a degenerate bundle/situation (aliased frames,
#     off-grid D1, forged explanation) yields named refusals,
#     never minted agreement.  Caller frame byte-identical.
def test_composed_genuine_and_degenerate():
    frames = {}
    for tf in D.NINE_TFS:
        mins = D.TF_MINUTES[tf]
        epoch = int(AS.timestamp()) // (mins * 60) * (mins * 60)
        last = pd.Timestamp(epoch, unit="s", tz="UTC") \
            - pd.Timedelta(minutes=mins)
        frames[tf] = frame(n=100, tfmin=mins, end=last)
    before = {tf: f.copy(deep=True) for tf, f in frames.items()}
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
    for tf in D.NINE_TFS:
        pd.testing.assert_frame_equal(frames[tf], before[tf])
    # Degenerate: the M5 sample filed as every clock.
    aliased = {tf: frames["M5"].copy() for tf in D.NINE_TFS}
    per = SIT.situation_from_slice({}, aliased, AS)["per_tf"]
    assert all(v["data_quality"] != "ok" for v in per.values())
    with pytest.raises(ValueError):
        bundle(frames={"M5": frames["M5"],
                       "H1": frames["M5"].copy()})
    assert kinds({"D1": state(
        "D1", last=pd.Timestamp("2026-05-31 12:00", tz="UTC")),
        "H4": state("H4")}) == ["stale_or_missing"]
