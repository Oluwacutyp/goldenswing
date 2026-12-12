"""QM conviction validity (owner 2026-12-12): no bar-count expiry
in the QM engine — pending/broken setups and working trades are
re-judged every bar through execution/validity.py, age weight
exactly 0.0, deaths journal their movers."""
from goldenswing.execution.validity import DEFAULT_WEIGHTS
from goldenswing.playbooks.qm_m5 import (
    M5_PARAMS,
    _Broken,
    _broken_evidence,
    _pending_evidence,
    _Pivot,
    _QMEngine,
    _Triple,
)


def _triple():
    return _Triple(direction=-1,
                   p0=_Pivot(index=10, price=100.0, side=1),
                   p1=_Pivot(index=17, price=89.0, side=-1),
                   p2=_Pivot(index=23, price=96.0, side=1))


def test_age_weight_is_exactly_zero():
    assert DEFAULT_WEIGHTS["age"] == 0.0
    tr = _triple()
    o = [95.0] * 60
    c = [95.0] * 60
    for ev in (_pending_evidence(tr, o, c, 50, 1.5),
               _broken_evidence(_Broken(triple=tr, break_index=27),
                                o, c, 50, 1.5)):
        age = [e for e in ev if e.name == "age"]
        assert len(age) == 1 and age[0].value == 0.0


def test_live_params_never_clock_expiry():
    from goldenswing.playbooks.levels_qm import M15_PARAMS as LQ
    from goldenswing.playbooks.qm_d1 import D1_PARAMS
    from goldenswing.playbooks.qm_m15 import M15_PARAMS
    for p in (M5_PARAMS, M15_PARAMS, D1_PARAMS, LQ):
        assert p.clock_expiry is False


def test_death_by_evidence_journals_movers():
    """Close beyond the head collapses conviction in one bar and
    the death journals the mover — whenever it happens, not at
    a bar count."""
    engine = _QMEngine(M5_PARAMS)
    tr = _triple()
    engine.pending.append(tr)
    n = 40
    o = [95.0] * n
    h = [95.5] * n
    low = [94.5] * n
    c = [95.0] * n
    c[30] = 101.0  # close beyond head
    h[30] = 101.5
    for t in range(24, 31):
        engine.process(o, h, low, c, t, collect=True)
    assert engine.pending == []
    assert engine.deaths_total == 1
    death = engine.deaths[0]
    assert death["stage"] == "pending"
    assert death["conviction"] < 0.35
    assert any(m["name"] == "level_integrity"
               for m in death["movers"])


def test_neutral_context_lives_indefinitely():
    """Flat neutral bars never age a setup out: conviction holds
    far past every old bar-count window."""
    engine = _QMEngine(M5_PARAMS)
    tr = _triple()
    engine.pending.append(tr)
    n = 400
    o = [94.0] * n
    h = [94.5] * n
    low = [93.5] * n
    c = [94.0] * n
    for t in range(24, n):
        engine.process(o, h, low, c, t, collect=True)
    assert engine.deaths_total == 0
    assert len(engine.pending) == 1
    assert tr.validity_bars > 300


def test_validity_state_round_trips():
    tr = _triple()
    tr.validity_log_odds = 0.42
    tr.validity_bars = 17
    back = _Triple.from_dict(tr.to_dict())
    assert back.validity_log_odds == 0.42
    assert back.validity_bars == 17
    br = _Broken(triple=tr, break_index=27, displacement=True)
    br.validity_log_odds = -0.1
    br.validity_bars = 3
    back = _Broken.from_dict(br.to_dict())
    assert back.validity_log_odds == -0.1
    assert back.validity_bars == 3
