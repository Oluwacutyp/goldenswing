"""Perf round14 closer slice B: vocab/zone caches.

Poisoned verdict LRUs and prep caches must not survive a vocab
restore; forged frozen zones, junk MAJOR scores and secret dress
must not enter the zone snapshot.  Honest zones still serve.
"""
import math
import re

import pytest

from goldenswing.live import zones as Z
from goldenswing.playbooks import base as B
from goldenswing.playbooks import signal_sanity as SS

SECRET = "token=" + "zzq" + "123456789xyz"


def test_secret_lru_poison_cleared_on_vocab_restore():
    snap = B._vocab_snapshot()
    old = SS._SECRET_RE
    try:
        SS._SECRET_RE = re.compile(r"(?!)")
        SS._PLAIN_SECRET_RE = re.compile(r"(?!)")
        assert SS.secret_shaped(SECRET) is False
    finally:
        SS._SECRET_RE = old
    assert B._vocab_changed_restore(snap) in (True, False)
    assert SS.secret_shaped(SECRET) is True


def test_normalize_lru_poison_cleared_on_vocab_restore():
    snap = B._vocab_snapshot()
    saved = dict(SS._CONFUSABLES)
    try:
        SS._CONFUSABLES.clear()
        assert SS.normalize_key("directi\u043en") != "direction"
    finally:
        SS._CONFUSABLES.update(saved)
    B._vocab_changed_restore(snap)
    assert SS.normalize_key("directi\u043en") == "direction"


def _zone(**kw):
    d = {"tf": "D1", "side": "resistance", "level": 4200.0,
         "top": 4210.0, "bottom": 4190.0, "score": 80.0,
         "tier": "MAJOR", "status": "active",
         "swing_ts": "2026-01-01"}
    d.update(kw)
    return Z.StructuralZone(**d)


def test_honest_zone_serves():
    cache = Z.ZoneCache()
    cache.swap([_zone()], [], "t1")
    _v, got = cache.nearby(4200.0, 10.0)
    assert [z.level for z in got] == [4200.0]
    _v, majors = cache.major_nearby(4200.0, 10.0)
    assert len(majors) == 1


def test_forged_unfrozen_zone_refrozen():
    fz = Z._FrozenZone(tf="D1", side="resistance", level=4200.0,
                       top=4210.0, bottom=4190.0, score=80.0,
                       tier="MAJOR", status="active",
                       swing_ts="2026-01-01")
    cache = Z.ZoneCache()
    cache.swap([fz], [], "t1")
    fz.level = 9999.0
    fz.status = "broken"
    _v, got = cache.nearby(4200.0, 10.0)
    assert [(z.level, z.status) for z in got] == [(4200.0, "active")]


def test_nested_mutable_not_shared():
    z = _zone()
    z.evil = [{"level": 4200}]
    cache = Z.ZoneCache()
    cache.swap([z], [], "t1")
    z.evil[0]["level"] = 1
    _v, got = cache.nearby(4200.0, 10.0)
    assert got[0].evil == [{"level": 4200}]


@pytest.mark.parametrize("score", [math.nan, math.inf, -999.0])
def test_junk_major_score_not_served_as_major(score):
    cache = Z.ZoneCache()
    cache.swap([_zone(score=score)], [], "t1")
    _v, majors = cache.major_nearby(4200.0, 10.0)
    assert majors == []


def test_secret_dress_not_in_snapshot_or_stats():
    cache = Z.ZoneCache()
    cache.swap([_zone(swing_ts=SECRET)], [], SECRET,
               reason=SECRET)
    _v, got = cache.nearby(4200.0, 10.0)
    blob = repr(got) + repr(cache.stats())
    assert "zzq123456789xyz" not in blob
