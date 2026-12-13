"""Perf9 audit: incremental score index == _view rebuild,
cluster incremental == in-place replace, _apply_bar junk."""
import copy
import math

from goldenswing.live.zones import (
    StructuralZone,
    ZoneStore,
    _score_index_add,
    _score_index_new,
    _score_index_window,
    score_zone,
)

INF = float("inf")
NAN = float("nan")


def _zone(**kw):
    base = {"tf": "H1", "side": "support", "level": 4300.0,
            "top": 4305.0, "bottom": 4295.0, "status": "active",
            "atr": 10.0, "swing_ts": "2026-01-01T00:00:00"}
    base.update(kw)
    return StructuralZone(**base)


def _others():
    specs = [("H4", 20.0, "active", 4300.0), ("H1", 10.0, "noise", 4303.0),
             ("M15", NAN, "active", 4306.0), ("D1", 50.0, "broken", 4309.0),
             ("H1", 0.0, "active", 4312.0), ("H1", -5.0, "active", 4290.0),
             ("W1", INF, "active", 4295.0), ("H1", 10.0, "active", NAN),
             ("H1", 10.0, "active", "junk"), ("H1", 10.0, "expired", 4301.0),
             ("MN1", 200.0, "active", 4600.0), ("H1", 10.0, "active", 4300)]
    return [_zone(tf=tf, atr=atr, status=st, level=lv,
                  swing_ts=f"2026-01-{i + 1:02d}T00:00:00")
            for i, (tf, atr, st, lv) in enumerate(specs)]


def test_score_index_window_matches_rebuild():
    others = _others()
    mirror = {z.key: z for z in others}
    state = _score_index_new(mirror)
    for level, atr in ((4300.0, 10.0), (4600.0, 5.0), (1000.0, 10.0),
                       (4300.0, 0.0), (4300.0, 500.0)):
        z1 = _zone(level=level, atr=atr, swing_ts="2027-01-01T00:00:00")
        z2 = _zone(level=level, atr=atr, swing_ts="2027-01-01T00:00:00")
        plain = score_zone(z1, others, age_d1=3.0)
        windowed = score_zone(
            z2, (), age_d1=3.0,
            _prepared=_score_index_window(state, z2))
        assert plain == windowed
        assert (z1.confluence, z1.liquidity, z1.round_number) == \
            (z2.confluence, z2.liquidity, z2.round_number)


def test_score_index_status_and_copy_swap_live():
    others = _others()
    mirror = {z.key: z for z in others}
    state = _score_index_new(mirror)
    # status transition on the indexed object is seen live
    others[0].status = "broken"
    z = _zone(swing_ts="2027-01-01T00:00:00")
    got = score_zone(z, (), age_d1=3.0,
                     _prepared=_score_index_window(state, z))
    want = score_zone(_zone(swing_ts="2027-01-01T00:00:00"),
                      others, age_d1=3.0)
    assert got == want
    # copy-on-touch pointer swap: copy's status governs
    w = copy.copy(others[1])
    w.status = "mitigated"
    state["by_key"][others[1].key][2] = w
    view = [w if o is others[1] else o for o in others]
    z = _zone(swing_ts="2027-01-01T00:00:00")
    got = score_zone(z, (), age_d1=3.0,
                     _prepared=_score_index_window(state, z))
    want = score_zone(_zone(swing_ts="2027-01-01T00:00:00"),
                      view, age_d1=3.0)
    assert got == want
    # newly inserted zone joins the index
    new = _zone(tf="D1", level=4302.0,
                swing_ts="2027-02-01T00:00:00")
    _score_index_add(state, new.key, new)
    z = _zone(swing_ts="2027-01-01T00:00:00")
    got = score_zone(z, (), age_d1=3.0,
                     _prepared=_score_index_window(state, z))
    want = score_zone(_zone(swing_ts="2027-01-01T00:00:00"),
                      view + [new], age_d1=3.0)
    assert got == want


def test_apply_bar_junk_types():
    zs = ZoneStore(":memory:")
    m15 = None
    for bar in ({"close": NAN, "high": 4310.0, "low": 4290.0,
                 "ts": "2026-01-02T00:00:00"},
                {"close": "4310", "high": 4310.0, "low": 4290.0,
                 "ts": "2026-01-02T00:00:00"},
                {"close": -1.0, "high": 4310.0, "low": 4290.0,
                 "ts": "2026-01-02T00:00:00"},
                {"close": None, "high": 4310.0, "low": 4290.0,
                 "ts": "2026-01-02T00:00:00"}):
        z = _zone()
        if bar["close"] == "4310":
            # junk-but-convertible keeps the original verdict:
            # _finite passes, then c > 0 raises (pre-existing)
            try:
                zs._apply_bar(z, bar, m15)
                raise AssertionError("expected TypeError")
            except TypeError:
                pass
            continue
        term, _note = zs._apply_bar(z, bar, m15)
        assert term is None and z.touches == 0
        assert z.displacement_atr == 0.0
    # junk zone geometry abstains
    z = _zone(level=NAN)
    term, _ = zs._apply_bar(
        z, {"close": 4300.0, "high": 4310.0, "low": 4290.0,
            "ts": "2026-01-02T00:00:00"}, m15)
    assert term is None


def test_key_cache_mutation():
    z = _zone()
    k1 = z.key
    assert z.key is k1
    z.side = "resistance"
    assert z.key == ("H1", "resistance", "2026-01-01T00:00:00")
    z.swing_ts = "2026-02-01T00:00:00"
    assert z.key[2] == "2026-02-01T00:00:00"
    assert math.isfinite(z.level)
