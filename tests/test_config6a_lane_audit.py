"""Config round6 slice A: separator/affix/typo-respelled keys,
combining-mark/uppercase-homoglyph/separator kill entries, apply
ordering, bounded echoes, evil repr, junk store path, snapshot
flip/risk, FeatureConfig mutation+pickle bypass and huge floats,
ModeConfig denormal threshold / forged pickle / unbounded vocab.
Junk fails closed; honest config still works."""
from __future__ import annotations

import copy
import json
import pickle
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.features.config import FeatureConfig
from goldenswing.modes.config import SWING, ModeConfig

NAME = mc.ALL_PLAYBOOK_NAMES[0]


def test_separator_affix_typo_keys_fail_closed():
    for key in ("paused.", "paused-", "paused_", "_paused",
                "p.a.u.s.e.d", "max-layers", "allow-live",
                "allow.live", "paused1", "1paused", "paussed",
                "max_layer", "disable_playbooks",
                "disabled-playbooks", "manipulation-filter",
                "risk-pct", "monthly.target"):
        out = mc._clean({key: True})
        assert out["paused"] is True, key
        assert mc.config_problems({key: True}), key
    # Honest unknown keys stay inert, exact keys honoured.
    assert mc._clean({"fixed_lots": 0.5})["paused"] is False
    assert mc._clean({"unknown_session": 3})["paused"] is False
    assert mc._clean({"paused": False, "max_layers": 1}) == {
        **mc.defaults(), "max_layers": 1}


def test_respelled_kill_entries_still_kill():
    variants = [NAME + "\u0301", NAME.replace("_", "-"),
                NAME.replace("_", " "), NAME + ".",
                NAME.upper().replace("A", "\u0410"),
                NAME.replace("_", ""), "_" + NAME + "_"]
    for entry in variants:
        out = mc._clean({"disabled_playbooks": [entry]})
        assert out["disabled_playbooks"] == [NAME], entry
        assert mc.unknown_disabled_names(
            {"disabled_playbooks": [entry]}) == [], entry
    assert mc.unknown_disabled_names(
        {"disabled_playbooks": ["no_such_playbook"]}) == [
            "no_such_playbook"]


def test_canonical_token_uppercase_homoglyph_combining():
    assert mc.canonical_token("P\u0410USED") == "paused"
    assert mc.canonical_token("paused\u0301") == "paused"
    assert mc.canonical_token("  Paused ") == "paused"


def test_apply_to_pauses_first_and_on_failure(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"paused": True, "max_layers": 0}))

    class Cfg:
        paused = False

        @property
        def layer_max_layers(self):
            return 3

        @layer_max_layers.setter
        def layer_max_layers(self, value):
            raise RuntimeError("boom")

    cfg = Cfg()
    with pytest.raises(RuntimeError):
        mc.LiveConfigStore(path).apply_to(cfg)
    assert cfg.paused is True  # never left unpaused mid-apply
    honest = NS()
    mc.LiveConfigStore(path).apply_to(honest)
    assert honest.paused is True and honest.layer_max_layers == 0


def test_echoes_bounded_and_evil_repr_safe():
    assert len(mc.config_problems({"paused": "x" * 100_000})[0]) < 300
    assert len(mc.describe_change(
        {"field": "max_layers", "value": "s" * 100_000})) < 300
    assert len(mc.parse_set("k" * 100_000, "v")[1]) < 300
    assert len(mc.parse_set("playbook." + "n" * 100_000, "on")[1]) < 300

    class Evil:
        def __repr__(self):
            raise RuntimeError("repr boom")

        def __hash__(self):
            return 1

    assert mc._clean({Evil(): 1})["paused"] is True
    assert mc.config_problems({Evil(): 1})
    assert mc.unknown_disabled_names(
        {"disabled_playbooks": [Evil()]})
    change, err = mc.parse_set("allow.live", "yes")
    assert change is None and "live" in err
    change, err = mc.parse_set(
        "playbook." + NAME.replace("_", "-"), "off")
    assert err is None and change["name"] == NAME
    assert change["value"] is False


def test_store_junk_path_refused_named(tmp_path):
    for junk in (123, None, object(), "", "   ", "a\x00b",
                 "x" * 5000):
        with pytest.raises(ValueError):
            mc.LiveConfigStore(junk)
    honest = mc.LiveConfigStore(tmp_path / "c.json")
    assert honest.load()["paused"] is False  # absent = defaults


def test_snapshot_flip_and_risk_bounds():
    store = mc.LiveConfigStore("unused")

    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def paused(self):
            self.n += 1
            return self.n == 1

    assert store.snapshot_from(Flip())["paused"] is True
    for risk in (-5.0, 0.0, 1e308, float("nan")):
        assert store.snapshot_from(NS(risk_pct=risk))["risk_pct"] \
            is None, risk
    assert store.snapshot_from(NS(risk_pct=0.02))["risk_pct"] == 0.02


def test_monthly_target_denormal_unset():
    assert mc._clean({"monthly_target": 5e-324})[
        "monthly_target"] is None
    assert mc._clean({"monthly_target": 0.01})[
        "monthly_target"] == 0.01
    change, err = mc.parse_set("monthly_target", "0.001")
    assert change is None and err


def test_feature_mutation_sanitized():
    cfg = FeatureConfig()
    cfg.bb_period = -5
    cfg.displacement = -3
    cfg.bollinger = "false"
    cfg.bb_mult = float("nan")
    assert cfg.bb_period >= 1 and cfg.displacement >= 0
    assert cfg.bollinger is False
    assert cfg.bb_mult == FeatureConfig().bb_mult
    cfg.bb_period = 30
    assert cfg.bb_period == 30  # honest mutation stands
    with pytest.raises(AttributeError):
        cfg.bb_peroid = 30  # typo'd field never silently no-ops


def test_feature_pickle_copy_forgery_sanitized():
    forged = object.__new__(FeatureConfig)
    state = dict(FeatureConfig().__dict__)
    state.update(bb_period=-99, displacement=-3, bollinger="false",
                 junk_field=1)
    forged.__dict__.update(state)
    for revived in (pickle.loads(pickle.dumps(forged)),
                    copy.copy(forged), copy.deepcopy(forged)):
        assert revived.bb_period >= 1
        assert revived.displacement >= 0
        assert revived.bollinger is False
        assert not hasattr(revived, "junk_field")
    assert forged.validated().bb_period >= 1
    honest = pickle.loads(pickle.dumps(FeatureConfig(bb_period=30)))
    assert honest.bb_period == 30


def test_feature_huge_values_capped():
    cfg = FeatureConfig(bb_mult=1e308, pat_tol_atr=1e308,
                        div_min_drsi=1e308, bb_period=10 ** 7,
                        pat_max_age=10 ** 7,
                        aoc_recency_half_life=5e-324)
    assert cfg.bb_mult <= 100.0
    assert cfg.pat_tol_atr <= 1000.0
    assert cfg.div_min_drsi <= 100.0
    assert cfg.bb_period <= 100_000
    assert cfg.pat_max_age <= 1_000_000
    assert cfg.aoc_recency_half_life == \
        FeatureConfig().aoc_recency_half_life
    assert FeatureConfig(pat_max_age=-1).pat_max_age == -1


def test_mode_denormal_threshold_and_vocab_bounds():
    base = {"name": "x", "interval": "5m", "period": "60d"}
    for junk in ({"threshold": 5e-324}, {"threshold": 0.001},
                 {"interval": "999999h"}, {"period": "999999y"},
                 {"name": "a" * 1000},
                 {"allowed_kinds": frozenset({"k" * 1000})},
                 {"allowed_kinds": frozenset(
                     {f"kind_{i}" for i in range(1000)})}):
        with pytest.raises(ValueError):
            ModeConfig(**{**base, **junk})
    assert ModeConfig(**base, threshold=1.0).threshold == 1.0
    assert SWING.threshold == 60.0


def test_mode_forged_pickle_refused():
    forged = object.__new__(ModeConfig)
    for key, value in ModeConfig(
            name="x", interval="5m", period="60d").__dict__.items():
        object.__setattr__(forged, key, value)
    object.__setattr__(forged, "threshold", float("nan"))
    with pytest.raises(ValueError):
        pickle.loads(pickle.dumps(forged))
    with pytest.raises(ValueError):
        copy.copy(forged)
    honest = pickle.loads(pickle.dumps(SWING))
    assert honest == SWING


def test_composed_junk_file_pauses_honest_works(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text('{"paused.": false, "max-layers": 3,'
                    f' "disabled-playbooks": ["{NAME}"]}}')
    store = mc.LiveConfigStore(path)
    out = store.load()
    assert out["paused"] is True and store.problems
    cfg = NS()
    store.apply_to(cfg)
    assert cfg.paused is True
    path.write_text(json.dumps(
        {"paused": False, "max_layers": 2,
         "disabled_playbooks": [NAME]}))
    store2 = mc.LiveConfigStore(path)
    out2 = store2.load()
    assert out2["paused"] is False and out2["max_layers"] == 2
    assert out2["disabled_playbooks"] == [NAME]
    assert store2.problems == []
