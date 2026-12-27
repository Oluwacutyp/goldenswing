"""Perf round16 slice C: sealed hot-path caches.

Plain planted entries in the hierarchy prep cache and the
zones ts/age caches served verdicts/values verbatim; a
copied entry under another key must not serve either.
Judge readings copy out (mutation cannot poison), honest
cache behaviour and registry/invariants stand.
"""
import pandas as pd

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import zones as Z
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.base import _key_dissent15, _readings15


def test_planted_prep_cache_entries_do_not_serve():
    saved = dict(H._PREP_CACHE)
    try:
        H._PREP_CACHE.clear()
        H._PREP_CACHE[("frame_sound", ("M15", "x"))] = True
        assert H._cached(
            ("frame_sound", ("M15", "x")), lambda: False) is False
        H._PREP_CACHE[("ind", ("M15", "x"), "keltner")] = [
            ("planted",)]
        assert H._cached(
            ("ind", ("M15", "x"), "keltner"), list) == []
        # A real entry copied under another key does not serve.
        H._cached(("ind", ("M15", "y"), "keltner"),
                  lambda: [("real",)])
        H._PREP_CACHE[("ind", ("M15", "z"), "keltner")] = \
            H._PREP_CACHE[("ind", ("M15", "y"), "keltner")]
        assert H._cached(
            ("ind", ("M15", "z"), "keltner"), list) == []
        # Honest hit still serves and LRU bound holds.
        assert H._cached(
            ("ind", ("M15", "y"), "keltner"),
            list) == [("real",)]
    finally:
        H._PREP_CACHE.clear()
        H._PREP_CACHE.update(saved)


def test_planted_zone_caches_do_not_serve():
    ts_saved = dict(Z._TS_ISO_CACHE)
    age_saved = dict(Z._AGE_PARSE_CACHE)
    try:
        Z._TS_ISO_CACHE.clear()
        Z._TS_ISO_CACHE["2026-01-01"] = "PLANTED"
        assert Z._ts_iso("2026-01-01") != "PLANTED"
        assert Z._ts_iso("2026-01-01").startswith("2026-01-01")
        Z._AGE_PARSE_CACHE.clear()
        Z._AGE_PARSE_CACHE["2026-01-01"] = pd.Timestamp(
            "2030-01-01")
        assert Z._age_d1("2026-01-01", "2026-01-03") == 2.0
        # Copied sealed entry under another key does not serve.
        Z._ts_iso("2026-02-02")
        Z._TS_ISO_CACHE["2026-03-03"] = \
            Z._TS_ISO_CACHE["2026-02-02"]
        assert Z._ts_iso("2026-03-03").startswith("2026-03-03")
    finally:
        Z._TS_ISO_CACHE.clear()
        Z._TS_ISO_CACHE.update(ts_saved)
        Z._AGE_PARSE_CACHE.clear()
        Z._AGE_PARSE_CACHE.update(age_saved)


def test_judge_readings_copy_out_and_repeat():
    first = _readings15("direction")
    first.add("poisoned")
    assert "poisoned" not in _readings15("direction")
    assert _key_dissent15("official_direction") is True
    assert _key_dissent15("official_direction") is True
    assert _key_dissent15("pass_rate") is False


def test_registry_and_invariants_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
