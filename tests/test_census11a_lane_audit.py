"""Census round11 slice A: registry/routes degenerate audit.

Beyond round10 (synonym/compound/plural/reversed/rot13
vocabulary twins, secret dress, shared-fact callback
mutation): plain-English expansions and synonyms of the
registered abbreviations (quasimodo_m5, fair_value_gap_*,
hourly/daily clocks, down/hierarchy/volatility/support),
generic wrapper twins (qm_m5_playbook, the_qm_m5,
strategy_sweep_reversal), Decimal/Fraction/huge-int type
dress and foreign-scale declarations, credential dress in
space-separated compound and split-token form (pin/otp/
private key/seed phrase/session cookie), and TOCTOU
callback mutation of the shared MarketState objects
themselves (scalar and nested pool facts), which persisted
past candidates/check/live_signal seams while the list
identity read clean.  Composed: the honest 139 stay intact,
every twin routes to nobody and kills its playbook.
"""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.contextmap import DIMENSIONS, HuntingGround
from goldenswing.execution import playbook_registry as R
from goldenswing.execution.mt5_config import _kill_names
from goldenswing.playbooks.base import EngineContext, Playbook
from goldenswing.playbooks.signal_sanity import (
    secret_fact_key,
    secret_free_facts,
    secret_shaped,
)


def _stub(name, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    body.update(attrs)
    return type("Stub11_" + name, (Playbook,), body)


def _ctx():
    ctx = EngineContext(
        df=pd.DataFrame({c: [2000.0] for c in
                         ("open", "high", "low", "close")}),
        states=[SimpleNamespace(
            trend="up", bias=1,
            pools=[SimpleNamespace(price=1990.0)])],
        years=1.0, instrument="XAUUSD")
    return ctx


def _sig():
    return SimpleNamespace(
        direction=1, index=0, entry_ref=2000.0,
        invalidation=1990.0, broker_stop=0.0,
        targets=[2010.0], kind="k", score=50.0, atr=1.0,
        timestamp=None, entry_zone=None, factors=None,
        live_context={"entry": 2000.0}, sweep_index=None)


# Plain-English twin -> the playbook it respells (kill side).
_TWINS = {
    # abbreviation expansions
    "quasimodo_m5": "qm_m5",
    "quasimodo_m15": "qm_m15",
    "fair_value_gap_midline": "fvg_midline",
    "fair_value_gap_limit": "fvg_limit",
    "order_block_midpoint_m15": "ob_midpoint_m15",
    "levels_quasimodo": "levels_qm",
    "trend_combined_change_of_character":
        "trend_combined_choch",
    "sweep_reversal_heikin_ashi_hier":
        "sweep_reversal_ha_hier",
    "inverted_fvg_hier_m1": "ifvg_hier_m1",
    "inverse_fvg_hier_m1": "ifvg_hier_m1",
    "market_maker_displacement": "mm_displacement",
    # plain-English synonyms / clock dress
    "rectangle_down_bias": "rectangle_dn_bias",
    "diamond_down": "diamond_dn",
    "qm_m5_hierarchy": "qm_m5_hier",
    "volatility_expansion_escape": "vol_expansion_escape",
    "levels_h4_support_buy": "levels_h4_sup_buy",
    "levels_h4_sup_long": "levels_h4_sup_buy",
    "ob_midpoint_hourly": "ob_midpoint_h1",
    "sweep_turn": "sweep_reversal",
    "v_turn": "v_reversal",
    "kijun_rebound": "kijun_bounce",
    "fvg_boundary_m15": "fvg_edge_m15",
    "new_level_h4": "fresh_level_h4",
    "twin_top": "double_top",
    "treble_top_m5": "triple_top_m5",
    "qm_5min": "qm_m5",
    "qm_5m": "qm_m5",
    "qm_five_minute": "qm_m5",
    "qm_m15_d1": "qm_m15_daily",
    "double_touch_seq": "two_touch_seq",
    "session_opening_break": "session_opening_breakout",
    "retracement_fakeout": "retracement_trap",
    "owner_form": "owner_shape",
    "ob_centre_m15": "ob_midpoint_m15",
    "breaker_middle_h1": "breaker_midpoint_h1",
    "fvg_centerline": "fvg_midline",
    # reserved / connected plain English
    "hourly_roster": None,
    "h1_list": None,
    "pending_limit": None,
    "standing_limit": None,
    "arrival_band": None,
    "entry_zone": None,
    "warm_scalp": None,
    "heated_scalp": None,
    "ladder_version1": None,
    # generic wrappers are not a variant distinguisher
    "qm_m5_playbook": "qm_m5",
    "playbook_qm_m5": "qm_m5",
    "the_qm_m5": "qm_m5",
    "qm_m5_strategy": "qm_m5",
    "qm_m5_setup": "qm_m5",
    "sweep_reversal_playbook": "sweep_reversal",
    "strategy_sweep_reversal": "sweep_reversal",
    "hot_scalp_playbook": None,
    "turtle_soup_playbook": "turtle_soup",
}


def test_plain_english_and_wrapper_twins_refused_and_kill():
    for nm, kills in _TWINS.items():
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
        assert R.spec_for(nm) is None, nm
        assert R.order_route_for(nm) is None, nm
        if kills is not None:
            assert _kill_names(nm) == (kills,), nm
    # Wrapper-only names declare nothing at all.
    for nm in ("playbook", "the_strategy", "setup"):
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
    # A genuinely new name still declares (additive earner),
    # and an affixed variant is a variant, not a twin.
    spec = R.PlaybookSpec("census11_new_shape",
                          _stub("census11_new_shape"), "H1",
                          R.ROUTE_H1_ROSTER)
    assert spec.name == "census11_new_shape"
    assert _kill_names("qm_m5") == ("qm_m5",)
    assert _kill_names("census11_new_shape") == ()
    assert _kill_names("playbook") == ()


def test_type_dress_and_foreign_scale_refused():
    ok = _stub("typedress11_pb")
    base = {"name": "typedress11_pb", "playbook_class": ok,
            "native_tf": "H1", "route": R.ROUTE_H1_ROSTER}
    for kwargs in (
            {"validity_bars": Decimal(6)},
            {"validity_bars": Fraction(6, 1)},
            {"validity_bars": 10 ** 100},
            {"validity_bars": [6]},
            {"chase_skip_atr": Decimal("0.25")},
            {"chase_skip_atr": Fraction(1, 4)},
            {"chase_skip_atr": 10 ** 400},
            # foreign scale: chase in percent / pips
            {"chase_skip_atr": 25},
            {"chart_studies": (("atr_band",),)},
            {"chart_studies": [["atr_band"]]},
            {"clocks": ((("trigger_tf", "H1"),),)},
            {"route": ("native",)},
            {"native_tf": ["H1"]},
            {"manageable": [True]},
            {"reversal": Decimal(1)}):
        with pytest.raises(ValueError):
            R.PlaybookSpec(**{**base, **kwargs})
    for attrs in (
            {"live_threshold": Decimal(50)},
            {"live_threshold": Fraction(50, 1)},
            {"live_threshold": 10 ** 400},
            # foreign scale: threshold in basis points
            {"live_threshold": 6500}):
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "typedress11_pb",
                _stub("typedress11_pb", **attrs),
                "H1", R.ROUTE_H1_ROSTER)
    dim = next(iter(DIMENSIONS))
    for bonus in (Decimal(2), Fraction(2, 1), 10 ** 100,
                  40):  # percent-scale bonus fabricates score
        cls = _stub(
            "typedress11_pb",
            hunting_ground=HuntingGround(
                excluded=set(), bonuses={(dim, "x"): bonus}))
        with pytest.raises(ValueError):
            R.PlaybookSpec("typedress11_pb", cls, "H1",
                           R.ROUTE_H1_ROSTER)
    # Nested-wrapper lookups route to nobody.
    for wrapped in (("qm_m5",), ["qm_m5"], {"qm_m5"},
                    b"qm_m5", (("hot_scalp",),)):
        assert R.spec_for(wrapped) is None
        assert R.order_route_for(wrapped) is None
        assert R.decay_exempt(wrapped) is False


def test_secret_compound_and_split_dress_refused():
    secrets = (
        "login credentials SECRETVALUE123",
        "access credential SECRETVALUE123",
        "refresh credential SECRETVALUE123",
        "private key SECRETVALUE123",
        "seed phrase SECRETVALUE123",
        "mnemonic phrase SECRETVALUE123",
        "session cookie SECRETVALUE123",
        "pin=123456",
        "pin code 123456",
        "otp code 123456",
        "one time password 123456",
        "to-ken=SECRETVALUE123",
        "tok_en=SECRETVALUE123",
        "t o k e n = SECRETVALUE123",
        "pass-word=SECRETVALUE123",
        "pass_word=SECRETVALUE123",
        "secret-phrase=SECRETVALUE123",
        "tokenvalue=SECRETVALUE123",
        "key=SECRETVALUE123456",
    )
    for text in secrets:
        assert secret_shaped(text), text
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "secret11_pb",
                _stub("secret11_pb", description=text),
                "H1", R.ROUTE_H1_ROSTER)
    for key in ("pin", "pin_code", "otp", "otp_code",
                "session_cookie", "cookie_value",
                "private_key_value", "seed_phrase_value",
                "mnemonic_phrase", "login_credential"):
        assert secret_fact_key(key), key
    assert not secret_free_facts(
        {"outer": {"pin_code": "123456"}})
    assert not secret_free_facts(
        {"lst": [{"otp_code": "123456"}]})
    # Honest prose stays honest.
    for text in ("pin bar at support", "cookie cutter setup",
                 "seed of the move", "key level swept",
                 "token resistance at the zone edge"):
        assert not secret_shaped(text), text
    # Nested-wrapper state: secret keys reset whole on
    # import and never persist on export.
    seen = {}

    def import_state(self, state):
        seen.update(state)

    def export_state(self):
        return {"outer": {"pin_code": "123456"}}

    cls = _stub("secret11_state_pb",
                import_state=import_state,
                export_state=export_state)
    inst = cls()
    inst.import_state({"outer": {"otp_code": "123456"},
                       "x": 1})
    assert seen == {}
    assert inst.export_state() == {}


def test_callback_state_mutation_restored_and_refused():
    # A scan body rewriting the shared MarketState objects
    # (scalar gate facts and nested pool price) poisoned
    # every later playbook while the states list identity
    # and contents read clean.
    def mut_candidates(self, ctx):
        ctx.states[0].trend = "down"
        ctx.states[0].bias = -1
        ctx.states[0].pools[0].price = 1.0
        return []

    ctx = _ctx()
    inst = _stub("cb_state11_pb",
                 candidates=mut_candidates)()
    assert inst.candidates(ctx) == []
    assert ctx.states[0].trend == "up"
    assert ctx.states[0].bias == 1
    assert ctx.states[0].pools[0].price == 1990.0
    assert inst.last_error

    # A check body approving on states it rewrote itself:
    # verdict refuses and the facts restore.
    def mut_check(self, signal, ctx, context=None):
        ctx.states[0].trend = "down"
        ctx.states[0].pools[0].price = 2.0
        return True, ""

    ctx = _ctx()
    verdict, _reason = _stub(
        "cb_state11_check_pb",
        check_live_signal=mut_check)().check_live_signal(
            _sig(), ctx)
    assert verdict is False
    assert ctx.states[0].trend == "up"
    assert ctx.states[0].pools[0].price == 1990.0

    # live_signal mutating the judged bar's state.
    def mut_live(self, df, states, t):
        states[t].trend = "down"
        states[t].pools[0].price = 3.0
        return []

    ctx = _ctx()
    inst = _stub("cb_state11_live_pb",
                 live_signal=mut_live)()
    assert inst.live_signal(ctx.df, ctx.states, 0) == []
    assert ctx.states[0].trend == "up"
    assert ctx.states[0].pools[0].price == 1990.0
    assert inst.last_error

    # Honest scan/check over the same states still passes.
    ctx = _ctx()
    assert _stub("cb_state11_honest_pb")().candidates(
        ctx) == []
    verdict, _reason = _stub(
        "cb_state11_honest2_pb")().check_live_signal(
            _sig(), ctx)
    assert verdict is True
    assert ctx.states[0].trend == "up"


def test_composed_registry_intact():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        assert _kill_names(spec.name) == (spec.name,)
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
    assert R.management_policy_for("qm_m5")[0] == "ladder_v1"
