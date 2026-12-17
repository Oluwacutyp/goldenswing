"""Census5 slice C audit: playbook registry / route derivation.

Degenerate is refused, never registered or routed: an identity
forged through ``__eq__``/str-subclass respelling, a spec whose
route/clocks contradict the scan that would evaluate it, junk
hunting-ground contents (the gate data the census never read),
a class whose instance restamps its identity, and authority
tables aliased to mutable raw dicts must not pass.  A pending
whose playbook cannot re-emit on the re-score path (native
route) must not collect fabricated "gone" evidence.
Composed: all 139 real specs pass, partitions cover
the registry exactly, routes carry floor authority.
"""
import pytest

from goldenswing.contextmap import HuntingGround
from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks.base import Playbook


def _pb(name="probe_pb", **attrs):
    base = {"name": name, "live": True,
            "description": "probe playbook",
            "context_description": "probe context",
            "candidates": lambda self, ctx: [],
            # Declared gate (round8: the inherited base pass
            # registers nothing) — a probe never trades.
            "check_live_signal": lambda self, signal, ctx,
            context=None: (False, "probe: no live gate facts")}
    base.update(attrs)
    return type("ProbePB", (Playbook,), base)


def _spec(cls=None, **kw):
    kw.setdefault("name", "probe_pb")
    kw.setdefault("playbook_class", cls or _pb())
    kw.setdefault("native_tf", "M15")
    kw.setdefault("route", R.ROUTE_NATIVE)
    return R.PlaybookSpec(**kw)


class _Evil:
    """Equals everything: tuple-membership checks must not
    accept it as a route/clock/thesis/horizon/scope."""

    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash("evil")


class _EvilStr(str):
    """A registered name respelled through a str subclass whose
    hash misses the registry bucket."""

    def __hash__(self):
        return 12345


# ---------------------------------------------------------- identity

@pytest.mark.parametrize("kw", [
    {"route": _Evil()},
    {"native_tf": _Evil()},
    {"trigger_tf": _Evil()},
    {"entry_thesis": _Evil()},
    {"management_horizon": _Evil()},
    {"clocks": ((_Evil(), "M15"),)},
    {"clocks": (("formation_tf", _Evil()),)},
    {"chart_studies": (_EvilStr("atr_band"),)},
    {"validity_bars": type("I", (int,), {})(6)},
    {"chase_skip_atr": type("F", (float,), {})(0.25)},
])
def test_spec_refuses_forged_field_identity(kw):
    with pytest.raises(ValueError):
        _spec(**kw)


@pytest.mark.parametrize("attrs", [
    {"regime_scope": _Evil()},
    {"session_scope": _Evil()},
    {"live_threshold": type("F", (float,), {})(60.0)},
    {"live_threshold": 100.5},
    {"live_threshold": 10 ** 6},
    {"description": "probe\x00\x1b[31m"},
    {"context_description": "probe\ncontext\x7f"},
])
def test_spec_refuses_junk_gate_attrs_round5(attrs):
    with pytest.raises(ValueError):
        _spec(cls=_pb(**attrs))


def test_lookups_refuse_respelled_identity():
    # A str subclass is not the registered name: it must read
    # as absent everywhere, never resolve (or silently
    # downgrade qm_m5's scalp/ladder management to intraday
    # through a hash-miss fallback is the same absence, but
    # spec/order-route/decay must not forge a hit either).
    assert R.spec_for(_EvilStr("qm_m5")) is None
    assert R.order_route_for(_EvilStr("qm_m5")) is None
    assert R.decay_exempt(_EvilStr("qm_m5")) is False
    with pytest.raises(ValueError):
        R.management_policy_for_horizon(_Evil())
    with pytest.raises(ValueError):
        _spec(cls=_pb(name=_EvilStr("probe_pb")),
              name=_EvilStr("probe_pb"))


@pytest.mark.parametrize("name", [
    "probe__pb", "probe_pb_", "p" * 49,
    "native", "h1_roster", "range_h4_h1", "auction_value",
    "qm_m5_native", "probe_native",
])
def test_spec_refuses_respelled_or_colliding_name(name):
    # Route names and the native order-route suffix are the
    # journal's route namespace: a playbook taking one makes
    # route-vs-playbook attribution ambiguous in the census.
    with pytest.raises(ValueError):
        _spec(cls=_pb(name=name), name=name)


# ------------------------------------------------------ route/clocks

@pytest.mark.parametrize("kw", [
    # H1 roster drives H1 bars: an M5-native spec there is
    # evaluated on the wrong clock, mislabelled.
    {"route": R.ROUTE_H1_ROSTER, "native_tf": "M5"},
    {"route": R.ROUTE_H1_ROSTER, "native_tf": "H1",
     "trigger_tf": "M15"},
    # The range route IS its H4/H1 contract (runner stages are
    # hardcoded H4 generation / H1 refinement).
    {"route": R.ROUTE_RANGE_H4_H1, "native_tf": "M5",
     "refinement_tf": "W1", "trigger_tf": "D1"},
    {"route": R.ROUTE_RANGE_H4_H1, "native_tf": "H4",
     "trigger_tf": "H1"},
    # Family scans run hardcoded formation/trigger clocks; a
    # spec declaring other home clocks is dead/mislabelled.
    {"route": R.ROUTE_AUCTION_VALUE, "native_tf": "D1",
     "trigger_tf": "M1"},
    {"route": R.ROUTE_TREND_MOMENTUM, "native_tf": "M5",
     "trigger_tf": "M1"},
    {"route": R.ROUTE_SESSION_RANGE, "native_tf": "H1",
     "trigger_tf": "H1"},
    {"route": R.ROUTE_VOLATILITY_EXPANSION, "native_tf": "M5"},
    # A trigger slower than generation: the validity window
    # (native bars) expires before the first trigger close.
    {"native_tf": "M5", "trigger_tf": "D1"},
    # Refinement exists only on the range contract; elsewhere
    # it declares scenario clocks no scan ever runs.
    {"refinement_tf": "M5"},
    {"route": R.ROUTE_H1_ROSTER, "native_tf": "H1",
     "refinement_tf": "M15"},
])
def test_spec_refuses_route_clock_incoherence(kw):
    with pytest.raises(ValueError):
        _spec(**kw)


@pytest.mark.parametrize("clocks", [
    # clocks overrides WIN over the fields in the scenario
    # book / runner clock assembly: a contradiction is two
    # truths about the same playbook's clocks.
    (("formation_tf", "D1"),),
    (("trigger_tf", "H4"),),
    (("refinement_tf", "H1"),),
    (("entry_tf", "H1"),),
    # Incoherent role ordering (context broadest, entry on
    # the trigger clock, management/invalidation not faster
    # than the trigger).
    (("context_tf", "M1"),),
    (("management_tf", "M1"),),
    (("invalidation_tf", "M1"),),
    (("context_tf", "H1"), ("invalidation_tf", "D1")),
])
def test_spec_refuses_contradictory_clock_overrides(clocks):
    with pytest.raises(ValueError):
        _spec(clocks=clocks)


def test_spec_accepts_coherent_clock_overrides():
    spec = _spec(clocks=(("formation_tf", "M15"),
                         ("trigger_tf", "M15"),
                         ("entry_tf", "M15"),
                         ("context_tf", "D1"),
                         ("management_tf", "H1"),
                         ("invalidation_tf", "H1")))
    assert spec.clocks[0] == ("formation_tf", "M15")


# ------------------------------------------------------- declarations

@pytest.mark.parametrize("kw", [
    # Kill switch is universal and config derives it from
    # every registered name: manageable=False would lie in
    # the census today and be unkillable-live if honoured.
    {"manageable": False},
    {"flip_premise": "premise\nFAKE JOURNAL LINE"},
    {"flip_premise": "x" * 501},
])
def test_spec_refuses_unkillable_or_injecting_declaration(kw):
    with pytest.raises(ValueError):
        _spec(**kw)


# ------------------------------------------------------------ class

def test_spec_refuses_dead_class_seams():
    for attr in ("candidates", "live_signal", "check_context",
                 "check_live_signal"):
        cls = _pb()
        setattr(cls, attr, None)
        with pytest.raises(ValueError):
            _spec(cls=cls)


def test_spec_refuses_uninstantiable_or_restamping_class():
    with pytest.raises(ValueError):
        _spec(cls=_pb(__init__=lambda self, need: None))

    def restamp(self):
        self.name = "other_pb"
        self.live = False

    with pytest.raises(ValueError):
        _spec(cls=_pb(__init__=restamp))

    def shadow_gate(self):
        # Consumers read the INSTANCE's gate attrs.
        self.live_threshold = float("nan")

    with pytest.raises(ValueError):
        _spec(cls=_pb(__init__=shadow_gate))

    def boom(self):
        raise RuntimeError("boom")

    with pytest.raises(ValueError):
        _spec(cls=_pb(__init__=boom))


def test_spec_refuses_metaclass_live_forgery():
    import abc

    calls = {"n": 0}

    class Meta(abc.ABCMeta):
        @property
        def live(cls):
            calls["n"] += 1
            return calls["n"] == 1

    class Forged(Playbook, metaclass=Meta):
        name = "forged_pb"
        description = "forged"
        context_description = "forged context"

        def candidates(self, ctx):
            return []

    with pytest.raises(ValueError):
        _spec(cls=Forged, name="forged_pb")


# ------------------------------------------------------ hunting ground

@pytest.mark.parametrize("hg", [
    HuntingGround(excluded={("bogus_dim", "x")}, bonuses={}),
    HuntingGround(excluded={("trend", "up", "x")}, bonuses={}),
    HuntingGround(excluded={("trend", "")}, bonuses={}),
    HuntingGround(excluded=[("trend", "up")], bonuses={}),
    HuntingGround(excluded="trend:up", bonuses={}),
    HuntingGround(excluded=set(), bonuses=[("trend", 1)]),
    HuntingGround(excluded=set(),
                  bonuses={("trend", "up"): float("nan")}),
    HuntingGround(excluded=set(),
                  bonuses={("trend", "up"): float("inf")}),
    HuntingGround(excluded=set(),
                  bonuses={("trend", "up"): "4"}),
    HuntingGround(excluded=set(),
                  bonuses={("trend", "up"): -50.0}),
    HuntingGround(excluded=set(),
                  bonuses={("trend", "up"): 1e9}),
    HuntingGround(excluded=set(),
                  bonuses={("bogus_dim", "x"): 2.0}),
    # Never-fire and rewarded in the same cell: lying evidence.
    HuntingGround(excluded={("trend", "up")},
                  bonuses={("trend", "up"): 4.0}),
])
def test_spec_refuses_junk_hunting_ground(hg):
    with pytest.raises(ValueError):
        _spec(cls=_pb(hunting_ground=hg))


def test_spec_accepts_sound_hunting_ground():
    hg = HuntingGround(excluded={("trend", "down")},
                       bonuses={("session", "newyork"): 4.0})
    assert _spec(cls=_pb(hunting_ground=hg)).name == "probe_pb"


# --------------------------------------------------------- authority

def test_policy_params_not_aliased_to_raw_table():
    raw = getattr(R, "_POLICY_PARAMS_RAW", None)
    if raw is not None:
        raw["standard_v1"]["profile_style"] = "evil"
        try:
            assert R.policy_params_for(
                "standard_v1")["profile_style"] == "trend"
            assert R.POLICY_PARAMS["standard_v1"][
                "profile_style"] == "trend"
        finally:
            raw["standard_v1"]["profile_style"] = "trend"


def test_decay_exempt_covers_non_reemitting_routes():
    # Native playbooks cannot re-emit on the pending re-score
    # path (they are not in the H1 roster it reads): absence
    # there is not "setup gone" evidence.  Every native spec
    # is exempt, not only qm_m5 (the old text-prefix rule).
    for spec in R.PLAYBOOK_REGISTRY:
        expected = spec.route == R.ROUTE_NATIVE
        assert R.decay_exempt(spec.name) is expected, spec.name
    assert R.decay_exempt("evil") is False
    assert R.decay_exempt("native:qm_m5") is False


def test_floor_authority_covers_every_route():
    for route in R.ROUTES:
        assert route in R.FLOOR_AUTHORITY, route
        assert R.FLOOR_AUTHORITY[route].strip()


# ---------------------------------------------------------- composed

def test_registry_composed_rehearsal_round5():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert R.PLAYBOOK_NAMES == R.MANAGEABLE_NAMES
    parts = (R.ROSTER_SPECS, R.NATIVE_SPECS, R.VOL_SPECS,
             R.TREND_SPECS, R.AUCTION_SPECS, R.REVERSION_SPECS,
             R.SESSION_SPECS)
    names = [s.name for part in parts for s in part]
    assert sorted(names) == sorted(R.PLAYBOOK_NAMES)
    assert len(set(names)) == 139
    # Hunting grounds are per-playbook gate data: no two
    # registered classes may share the mutable object (one
    # mutation would silently gate dozens of playbooks).
    hg_ids = [id(s.playbook_class.hunting_ground)
              for s in R.PLAYBOOK_REGISTRY]
    assert len(set(hg_ids)) == 139
    for spec in R.PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        assert pb.name == spec.name and pb.live is True
        assert R.spec_for(spec.name) is spec
        route = R.order_route_for(spec.name)
        assert route and route not in R.PLAYBOOK_NAMES
        assert R.trigger_tf_of(spec.name) in R.KNOWN_TFS
        assert spec.route in R.ROUTES
