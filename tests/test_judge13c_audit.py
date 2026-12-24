"""Judge13 slice C audit: plain secret phrases and
base32/hex/rot13/reversed/fullwidth dress, deque/view/
custom-iterable containers, descriptor/callback mutation,
and plain vocabulary beyond round12 in calibration /
audit / judgment_go / confluence / v2_confluence /
audit_validation (judgment categories).  Secret fixtures
are runtime-assembled; destructive probes are scratch-only."""
from __future__ import annotations

import base64
import codecs
import collections
import copy
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS

from goldenswing import confluence as cf
from goldenswing.confluence import (
    ConfluenceEngine,
    _clean_text,
    _gate_result,
    cost_gate_ok,
    forecast_agreement,
)
from goldenswing.execution import audit_validation as av
from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution import judgment_go as jgo
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.v2_confluence.engine import (
    ConfluenceZone,
    Factor,
    is_high_quality,
    score_confluence,
    score_zone,
)
from goldenswing.v2_confluence.fvg import FVGTracker, FVGZone

VAL = "".join(["abc123", "XYZvalue"])  # noqa: FLY002


class _Journal:
    path = "journal"

    def log_note(self, *a, **k):
        pass

    def log_open(self, *a, **k):
        pass

    def log_close(self, *a, **k):
        pass

    def log_skip(self, *a, **k):
        pass


def _state(session="london", **kw):
    d = {"session": session, "killzone": False,
         "vol_regime": "normal", "trend": "up", "daily_bias": 1,
         "features": NS(phase=NS(phase="accum"),
                        divergence=NS(divergences=[])),
         "timestamp": NS(dayofweek=0), "atr": 1.0,
         "close": 2000.0, "active_fvgs": []}
    d.update(kw)
    return NS(**d)


def _signal(**kw):
    d = {"direction": 1, "index": 0, "entry_ref": 2000.0,
         "invalidation": 1990.0, "targets": [2020.0],
         "kind": "x", "score": 50.0, "factors": []}
    d.update(kw)
    return NS(**d)


def _pb(**kw):
    d = {"name": "pb", "session_scope": "any",
         "regime_scope": "range",
         "requires_sweep_confirmation": False,
         "requires_narrative_chain": False,
         "check_live_signal": lambda s, c: (True, ""),
         "hunting_ground": NS(excluded=[], bonuses={})}
    d.update(kw)
    return NS(**d)


def _ctx(state=None):
    return NS(states=[state or _state()], forecast_table=None)


def _shadow(**kw):
    d = {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.7,
                      "market_state": {
                          "structure": "trend",
                          "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation", "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]},
         "gate_result": "executed"}
    d.update(kw)
    return d


def _recon(**kw):
    d = {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "horizon_h": 4, "realized_r": 1.0, "move": 10.0,
         "entry": 2000.0, "direction": 1}
    d.update(kw)
    return d


class _Iter:
    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)


# ---------------------------------------------------------- secrets
def test_secret_plain_encoded_dress_and_honest_fields():
    clause = f"token is {VAL}"
    phrases = [
        f"cookie is {VAL}", f"session id is {VAL}",
        f"wallet seed is {VAL}", f"seed is {VAL}",
        f"pass word is {VAL}", f"pass-word is {VAL}",
        f"passphrase-{VAL}", f"t o k e n is {VAL}",
        f"\uff34\uff2f\uff2b\uff25\uff2e is {VAL}",
        f"t\u0301oken is {VAL}",
        codecs.encode(clause, "rot_13"),
        base64.b32encode(clause.encode()).decode(),
        base64.b32encode(clause.encode()).decode().lower(),
        clause.encode().hex(),
        " ".join(f"{ord(c):02x}" for c in clause),
        clause[::-1],
    ]
    for text in phrases:
        assert cal._secret_shaped(text), text
        assert VAL not in _clean_text(text), text
        assert codecs.encode(VAL, "rot_13") \
            not in _clean_text(text), text
    # The phrase rides cycle window/bar/run_id no further,
    # in tuple/set/deque dress too.
    state = cal.new_state()
    out = cal.cycle(
        state, [_shadow(), _recon()],
        window={"note": (f"cookie is {VAL}",),
                "more": collections.deque(
                    [f"seed is {VAL}"])},
        bar=f"pass word is {VAL}",
        run_id=base64.b32encode(clause.encode()).decode())
    assert VAL not in str(out)
    assert VAL not in str(state)
    # Honest fields survive bare, counted and assigned a
    # number / currency code; so do all 139 registry names.
    for name in ("session_open", "session_london", "pin_bar",
                 "pin_bar_reversal", "token_count",
                 "token_count 42", "fencing_token",
                 "fencing_token 3", "sweep_index",
                 "sweep_index 2", "planned_targets",
                 "planned_targets 2020", "margin_level",
                 "margin_level 250", "margin_free=100.5",
                 "currency_pair", "currency_code USD",
                 "currency_code=USD", "stop_loss",
                 "stop_loss 1990", "stop_loss=1990.5",
                 "<redacted>"):
        assert not cal._secret_shaped(name), name
        assert _clean_text(name) == name, name
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not cal._secret_shaped(name), name
        assert _clean_text(name) == name, name
    # Assignment dress with a non-numeric value on an
    # honest name is still secret.
    assert cal._secret_shaped(f"fencing_token={VAL}")
    assert cal._secret_shaped(f"margin_level={VAL}")


# ------------------------------------------------------- calibration
def test_calibration_vocabulary_containers_and_fold():
    for structure, cell in (
            ("breakout", "trend"), ("expansion", "trend"),
            ("squeeze", "compression"),
            ("contracting", "compression"),
            ("volatile", "choppy"), ("quiet", "range"),
            ("calm", "range"), ("turning", "reversal")):
        assert cal.cell_key(structure, "with_bias") == \
            f"{cell}|with_bias", structure
    for word in ("green", "risk-on", "positive"):
        assert cal.rel_direction(word, -1) == \
            "against_bias", word
    for word in ("red", "risk-off", "negative"):
        assert cal.rel_direction(word, 1) == \
            "against_bias", word
    # Deque / custom-iterable records are the records.
    assert len(cal.build_calibration_pairs(
        collections.deque([_shadow(), _recon()]))) == 1
    assert len(cal.build_calibration_pairs(
        _Iter([_shadow(), _recon()]))) == 1
    # Scenario dress: deque, pair rows, probability key.
    scen = [{"name": "continuation", "probability": 0.42},
            {"name": "reversal", "probability": 0.38},
            {"name": "chop", "probability": 0.20}]
    assert cal._scenarios_of(
        {"scenarios": collections.deque(scen)})[
            "continuation"] == 0.42
    assert cal._scenarios_of({"scenarios": [
        ["continuation", 0.42], ["reversal", 0.38],
        ["chop", 0.20]]})["chop"] == 0.20
    # Priors dress: p_ prefix and percent distribution.
    assert cal._priors({"p_continuation": 0.42,
                        "p_reversal": 0.38,
                        "p_chop": 0.20}) is not None
    pct = cal._priors({"continuation": 42, "reversal": 38,
                       "chop": 20})
    assert pct is not None and abs(pct["continuation"]
                                   - 0.42) < 1e-9
    # Wrapped structure/regime compact like the pair join:
    # one identity, valid standing pair, trend cell.
    shadow = _shadow()
    shadow["judgment"] = dict(
        shadow["judgment"],
        market_state={"structure": ["trend"],
                      "regime_direction": {"value": "up"}})
    pair = cal._compact_pair(shadow, _recon())
    assert pair["cell"] == "trend|with_bias"
    assert cal._valid_compact_pair(pair)
    # Contradictory shadow copies (structure/gate) poison
    # the candidate whole; first voice mints nothing.
    rival = _shadow(gate_result="refused_hard")
    rival["judgment"] = dict(
        rival["judgment"],
        market_state={"structure": "range",
                      "regime_direction": "up"})
    state = cal.new_state()
    cal.cycle(state, [_shadow(), rival, _recon()])
    assert state["pairs"] == []
    # Hard dissent in bytes/deque/plain dress beside a
    # fill is refused_hard, never executed -- in the fold
    # and in the calibration universe alike.
    for code in (b"gate_friction",
                 collections.deque(["gate_friction"]),
                 "insufficient funds", "no margin",
                 "hard refusal", "circuit breaker"):
        shadow = _shadow(gate_order_result="filled",
                         gate_reason_code=code)
        shadow.pop("gate_result")
        assert cal._compact_pair(shadow, _recon())[
            "gate"] == "refused_hard", code
        body = cal.calibrate([{
            "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
            "structure": "trend", "rel_dir": "with_bias",
            "outcome": "continuation", "realized_r": 1.0,
            "gate": "executed", "gate_reason_code": code,
            "judgment_decision": "proceed"}])
        assert body["universe"]["gate_executed"] == 0, code
        assert body["universe"]["verdict_take"] == 1, code


# ------------------------------------------------------------- audit
def test_audit_dress_and_exact_hair():
    good = {"n": 1, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0}
    for buckets in (
            {"0.75 - 1.01": good},
            {"x_0.75-1.01": good},
            {"0.75-1.01": {
                "sample_size": 1, "win_count": 1,
                "expected_count": 1, "sum expected r": 1.0,
                "sum realized r": 1.0}},
            {"0.75-1.01": dict(good, n=[1])},
            MappingProxyType({"0.75-1.01": good}),
            {"0.75-1.01": MappingProxyType(good)}):
        view = aud.calibration_view(buckets)
        assert view.get("0.75-1.01", {}).get("n") == 1, buckets
    # Exact hair: sign, threshold and band edge are exact
    # for Decimal/Fraction, never float-rounded across.
    out = aud.forward_outcome(
        1, Decimal(2000),
        Decimal("2000.0000000000000001"), 10.0)
    assert out["hit"] is True and out["move"] > 0
    assert aud.missed_opportunity(
        bar_open=Decimal(2000),
        bar_close=Decimal("2011.9999999999999999"),
        atr=Decimal(10), evaluated=False) is None
    assert aud.band_for(
        Fraction(1) + Fraction(1, 10 ** 30)) == "invalid"
    assert aud.band_for(
        Fraction(-1, 10 ** 30)) == "invalid"


# --------------------------------------------------------- confluence
def test_confluence_vocabulary_containers_callback():
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": []}
    for scope, sess in (("european session", "london"),
                        ("overlap session", "overlap"),
                        ("any session", "asia"),
                        ("all sessions", "asia")):
        assert eng.gate_paper_signal(
            _pb(session_scope=scope), _signal(),
            _ctx(_state(session=sess)),
            hierarchy_verdict=dict(verdict))[0], scope
    for regime in ("breakout", "expansion"):
        v = dict(verdict, regime=regime)
        assert eng.gate_paper_signal(
            _pb(regime_scope="trend"), _signal(), _ctx(),
            hierarchy_verdict=v)[0], regime
        assert not eng.gate_paper_signal(
            _pb(regime_scope="range"), _signal(), _ctx(),
            hierarchy_verdict=v)[0], regime
    for edge in ("support edge", "lower boundary",
                 "bottom edge", "low boundary"):
        v = dict(verdict, cooldown_edges=[edge])
        assert not eng.gate_paper_signal(
            _pb(), _signal(), _ctx(),
            hierarchy_verdict=v)[0], edge
    # A pass carrying a plain refusal is a refusal; an
    # honest pass reason still passes.
    for reason in ("not allowed", "no trade", "stand aside",
                   "skip this", "avoid",
                   "insufficient margin", "spread too wide",
                   "risk limit hit", "drawdown halt",
                   "do not trade", "no-go", "position limit"):
        assert not _gate_result((True, reason), "x")[0], reason
    for reason in ("", "risk approved", "spread normal",
                   "margin_level 250", "stop_loss set",
                   "no cooldown"):
        assert _gate_result((True, reason), "x")[0], reason
    # Targets in deque/view dress are declared targets;
    # the near one still decides.
    for targets in (collections.deque([2020.0]),
                    {"t": 2020.0}.values(),
                    _Iter([2020.0]), [[2020.0]]):
        ok, _ = cost_gate_ok(_signal(targets=targets),
                             2000.0, cf.ConfluenceConfig())
        assert ok, targets
    ok, _ = cost_gate_ok(
        _signal(targets=collections.deque([2001.0])),
        2000.0, cf.ConfluenceConfig())
    assert not ok
    # Kind dress still names the fvg sleeve fallback.
    ok, _ = cost_gate_ok(
        _signal(targets=[], kind="choch-fvg"),
        2000.0, cf.ConfluenceConfig())
    assert ok
    # Forecast horizons in 1d/3d / Decimal dress vote;
    # a duplicate twin beside the int key voids it.
    class HS:
        def __init__(self, horizon, tag):
            self.horizon, self.tag = horizon, tag

        def rank(self, direction, index):
            return 95.0

    table = NS(scores={"1d": HS(24, "a"), "3d": HS(72, "b")})
    assert forecast_agreement(0, 1, table)[0] == 2
    table = NS(scores={Decimal(24): HS(24, "a"),
                       72: HS(72, "b")})
    assert forecast_agreement(0, 1, table)[0] == 2
    table = NS(scores={24: HS(24, "a"), "1d": HS(24, "b"),
                       72: HS(72, "c")})
    assert forecast_agreement(0, 1, table)[0] == 1
    table = NS(scores={24: HS(24, b"alpha"),
                       72: HS(72, "alpha")})
    assert forecast_agreement(0, 1, table)[0] == 1
    # Callback dissent: the AOC callback rewriting the
    # state session mid-score must not mint the map bonus
    # for a session the signal never fired in.
    st = _state(session="asia")
    ctx = NS(states=[st], forecast_table=None)
    cand = NS(outcome=NS(signal=_signal()), base_score=0.0,
              playbook="pb", thesis="")
    pb = _pb(hunting_ground=NS(
        excluded=[], bonuses={("session", "london"): 100.0}))
    original = cf.gating.aoc_gate

    def evil_aoc(s, fs, d, k):
        s.session = "london"
        return []

    cf.gating.aoc_gate = evil_aoc
    try:
        scored = eng.score(cand, ctx, pb)
        live = eng.score_live_signal(pb, _signal(), ctx)
    finally:
        cf.gating.aoc_gate = original
    assert scored.confluence == 0.0
    assert live[0] == 50.0
    assert st.session == "asia"


# ---------------------------------------------------------------- v2
def test_v2_container_label_category_and_zone_dissent():
    # Dissent in deque/view/custom-iterable dress dissents.
    for cont in (collections.deque(
                     [Factor("fvg", 2000.0, 2, "bearish_fvg")]),
                 {"a": Factor("fvg", 2000.0, 2,
                              "bearish_fvg")}.values(),
                 _Iter([Factor("fvg", 2000.0, 2,
                               "bearish_fvg")])):
        zone = score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support")],
            fvg=cont, vp=[Factor("vp", 2000.0, -1, "POC")])
        assert not is_high_quality(zone), cont
    # Plain directional labels vote their direction.
    for label in ("selling pressure", "sellers",
                  "distribution", "ceiling", "rejection",
                  "offer", "downward pressure",
                  "long liquidation"):
        zone = score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support")],
            fvg=[Factor("fvg", 2000.0, 2, label)],
            vp=[Factor("vp", 2000.0, -1, "POC")])
        assert not is_high_quality(zone), label
    # Category dress in its own pillar counts.
    zone = score_confluence(
        2000.0, atr=10.0,
        structure=[Factor("structural", 2000.0, 1,
                          "support")],
        fib=[Factor("fibonacci_retracement", 2000.0, 3,
                    "0.618")],
        vp=[Factor("volume-profile", 2000.0, -1, "POC")],
        fvg=[Factor("imbalance", 2000.0, 2, "bullish_fvg")])
    assert zone.score == 4 and is_high_quality(zone)
    # Legacy zone: both structure sides near is dissent,
    # plain labels/container dress are heard.
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=[(2000.0, "support"),
                          (2000.0, "resistance")],
        vp_levels=["POC"])
    assert zone.contradictory and not is_high_quality(zone)
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=collections.deque(
            [(2000.0, "support zone")]),
        vp_levels=collections.deque(["high volume node"]))
    assert zone.score == 2 and is_high_quality(zone)
    zone = score_zone(
        2000.0, 10.0, fib_levels=[(2000.0, 61.8)],
        vp_levels=["value area high"])
    assert zone.score == 2
    # Forged-zone dress: contradictory truthy, secret
    # label, affix pillar; honest dress still quality.
    for zone in (
            ConfluenceZone(2010, 1990, 2000, 2,
                           ["structure:support", "vp:POC"],
                           direction=1, contradictory=1),
            ConfluenceZone(
                2010, 1990, 2000, 2,
                [f"structure:cookie is {VAL}", "vp:POC"],
                direction=1)):
        assert not is_high_quality(zone), zone
    zone = ConfluenceZone(
        2010, 1990, 2000, Decimal(2),
        collections.deque(["structure_x:support", "vp:POC"]),
        direction=Decimal(1))
    assert is_high_quality(zone)
    # FVG state dress restores; duplicate respelled keys
    # and a suspect dress never mint an active zone.
    zone = FVGZone.from_dict({
        "top": 2010.0, "bottom": 2000.0, "mid": 2005.0,
        "direction": "bullish", "formed_idx": 5,
        "anchor_idx": 4, "status": "active"})
    assert zone.direction == 1 and zone.status == "ACTIVE"
    try:
        FVGZone.from_dict({
            "top": 2010.0, "Top": 3000.0, "bottom": 2000.0,
            "mid": 2005.0, "direction": 1, "formed_idx": 5,
            "anchor_idx": 4})
        raise AssertionError("duplicate key restored")
    except ValueError:
        pass
    tracker = FVGTracker.from_dict({
        "max_age_bars": 100, "keep_bars": 5, "last_idx": 5,
        "bars": collections.deque(
            [[3, 2010.0, 1990.0], [4, 2010.0, 1990.0],
             [5, 2010.0, 1990.0]]),
        "zones": collections.deque([{
            "top": 2010.0, "bottom": 2000.0, "mid": 2005.0,
            "direction": 1, "formed_idx": 5, "anchor_idx": 4,
            "suspect": 1}]),
        "gaps": []})
    assert tracker.active() == []


# ---------------------------------------------------------- judgment_go
def _go_verdict(**kw):
    d = {"mode": "live", "rung": "code", "decision": "take",
         "direction": -1, "expected_r": 1.0,
         "confidence": 0.75,
         "confidence_basis": "reads agree",
         "expected_r_basis": "geometry", "market_state": {},
         "structure": {"reads": [
             {"name": "displacement", "direction": -1,
              "note": "down"},
             {"name": "acceptance", "direction": -1,
              "note": "down"}]},
         "reason": "take short", "reason_category": 4}
    d.update(kw)
    return d


def test_go_fraction_secret_reader_callback():
    assert jgo._fin(Fraction(1, 2)) == 0.5
    # A take against a Fraction candidate direction is a
    # rung failure, exactly like the int candidate.
    try:
        jgo._validate_go_verdict(
            _go_verdict(), candidate_direction=Fraction(1))
        raise AssertionError("take against candidate passed")
    except jgo.JudgmentGoError:
        pass
    for text in (f"cookie is {VAL}", f"seed is {VAL}",
                 f"pass word is {VAL}"):
        try:
            jgo._validate_go_verdict(
                _go_verdict(reason=text),
                candidate_direction=-1)
            raise AssertionError(f"secret passed: {text}")
        except jgo.JudgmentGoError:
            pass
    # Honest field text in a verdict still validates.
    jgo._validate_go_verdict(
        _go_verdict(reason="margin_level 250 stop_loss 1990"),
        candidate_direction=-1)
    # Container dress serializes; verdict equality reads
    # numeric/container dress as the same verdict.
    assert jgo._jsonable(
        {"a": collections.deque([1, 2])}) == {"a": [1, 2]}
    assert jgo._verdicts_equal(
        {"a": Decimal("1.0"), "b": (1, 2)},
        {"a": 1.0, "b": [1, 2]})[0]
    # A to_dict callback relabelling a sibling read must
    # not rewrite that sibling's plain form.
    class Read:
        def __init__(self, name, other=None):
            self.name, self.other = name, other

        def to_dict(self):
            if self.other is not None:
                self.other.name = "mutated"
            return {"name": self.name}

    second = Read("orig2")
    first = Read("orig1", second)
    plain = jgo._reader_plain({
        "chart_reads": {"H1": first, "H4": second},
        "tf_agreement": {}, "confluence": {}})
    assert plain["chart_reads"]["H4"] == {"name": "orig2"}


# -------------------------------------------------- audit_validation
def _audit_record():
    cats = {name: {"state": "measured", "found": 0,
                   "unmeasurable": 0, "items": []}
            for name in ("missed_opportunities",
                         "wrong_judgments", "weak_setups",
                         "premature_exits",
                         "execution_failures")}
    return {"categories": cats, "now": "2026-01-02T00:00:00Z"}


def test_audit_validation_judgment_dress():
    bars = [{"ts": f"2026-01-01T0{i}:00:00Z",
             "high": Decimal(2010), "low": Decimal(1980)}
            for i in range(6)]
    base = {"type": "judgment_shadow",
            "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
            "candidate": {"direction": 1, "entry": 2000.0,
                          "stop": 1990.0,
                          "targets": [2020.0]},
            "judgment": {"decision": "take",
                         "expected_r": 1.0}}
    # Dressed wrong-judgment voices are heard: agreement
    # is never minted by skipping them.
    mutations = [
        lambda r: r.update(type="judgment_shadow_x"),
        lambda r: r["judgment"].update(decision="buy"),
        lambda r: r["judgment"].update(decision=["take"]),
        lambda r: r["candidate"].update(
            direction=Decimal(1)),
        lambda r: r["candidate"].update(entry=Decimal(2000)),
        lambda r: r["candidate"].update(
            targets=collections.deque([2020.0])),
        lambda r: r["candidate"].update(targets={2020.0}),
    ]
    for mutate in mutations:
        row = copy.deepcopy(base)
        mutate(row)
        out = av.validate_labels([row], bars, _audit_record())
        assert out["categories"]["wrong_judgments"][
            "independent_found"] == 1, row
        assert not out["agreement"]
    # Weak-setup dress likewise.
    weak = copy.deepcopy(base)
    weak["gate_order_result"] = "filled"
    weak["judgment"]["structure"] = {"reads": [
        {"name": "displacement", "direction": 1}]}
    for mutate in (
            lambda r: r.update(gate_order_result="filled_x"),
            lambda r: r.update(gate_order_result=["filled"]),
            lambda r: r["judgment"]["structure"].update(
                reads=collections.deque(
                    [{"name": "displacement",
                      "direction": 1}])),
            lambda r: r["judgment"]["structure"].update(
                reads=[{"name": "displacement_x",
                        "direction": Decimal(1)}])):
        row = copy.deepcopy(weak)
        mutate(row)
        out = av.validate_labels([row], bars, _audit_record())
        assert out["categories"]["weak_setups"][
            "independent_found"] == 1, row
    # Secret playbook text never renders, independent or
    # engine side; honest fields render whole.
    row = copy.deepcopy(base)
    row["playbook"] = f"cookie is {VAL}"
    record = _audit_record()
    record["categories"]["wrong_judgments"] = {
        "state": "measured", "found": 1, "unmeasurable": 0,
        "items": [{"ts": "2026-01-01T00:00:00Z",
                   "playbook": f"seed is {VAL}"}]}
    out = av.validate_labels([row], bars, record)
    assert VAL not in str(out)


# ---------------------------------------------------------- composed
def test_composed_honest_path_still_works():
    records = []
    for i in range(3):
        ts = f"2026-01-0{i + 1}T00:00:00Z"
        records.append(_shadow(ts=ts, playbook=f"pb{i}"))
        records.append(_recon(judged_ts=ts,
                              playbook=f"pb{i}"))
    pairs = cal.build_calibration_pairs(
        collections.deque(copy.deepcopy(records)))
    assert len(pairs) == 3
    body = cal.calibrate(pairs)
    assert body["cells"]["trend|with_bias"]["eff_n"] == 3.0
    assert body["universe"]["gate_executed"] == 3
    state = cal.new_state()
    out = cal.cycle(state, copy.deepcopy(records))
    assert out and VAL not in str(out)
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": ["high"]}
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    zone = score_confluence(
        2000.0, atr=10.0,
        structure=[Factor("structure", 2000.0, 1,
                          "support")],
        vp=[Factor("vp", 2000.0, -1, "POC")])
    assert is_high_quality(zone)
    jgo._validate_go_verdict(_go_verdict(),
                             candidate_direction=-1)
