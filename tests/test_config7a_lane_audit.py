"""Config round7 slice A audit: mt5_config degenerate shapes.

New shapes beyond config2-6: unreadable kill-switch container,
nested/synonym safety+authority+secret keys, transposed typo
keys, format-char kill entries, lying hash/eq keys, store path
mutation / inaccessible parent, symlink+hardlink save
write-through, stale store state after save, apply_to
side-effect unpause, Decimal/Fraction dress, unbounded/
unencodable echoes, many-key startup cost.  Scratch only.
"""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.execution import mt5_config as mc

REAL = mc.ALL_PLAYBOOK_NAMES[0]


def _load(tmp_path, obj=None, raw=None, name="mt5_config.json"):
    path = tmp_path / name
    path.write_bytes(raw if raw is not None
                     else json.dumps(obj).encode())
    store = mc.LiveConfigStore(path)
    return store.load(), store


def test_unreadable_disabled_container_pauses(tmp_path):
    # A kill-switch container _clean cannot read must not read
    # as "all enabled, unpaused" with only a journal line.
    for shape in ({REAL: True}, 123, True, 1.5):
        out, store = _load(tmp_path, {
            "paused": False, "disabled_playbooks": shape})
        assert out["paused"] is True, shape
        assert store.problems, shape
    # Set/frozenset dress (snapshot/API) is readable: honoured.
    for shape in ({REAL}, frozenset({REAL}), (REAL,)):
        out = mc._clean({"paused": False,
                         "disabled_playbooks": shape})
        assert out["disabled_playbooks"] == [REAL], shape
        assert out["paused"] is False, shape


def test_nested_known_authority_keys_pause(tmp_path):
    # Section-shaped JSON: the safety key one level down was
    # silently inert and the engine started unpaused.
    for obj in ({"paused": False, "settings": {"paused": True}},
                {"paused": False, "runner": {"allow_live": True}},
                {"paused": False, "a": {"b": {"max_layers": 0}}},
                {"paused": False,
                 "disabled_playbooks": [{"paused": True}]}):
        out, store = _load(tmp_path, obj)
        assert out["paused"] is True, obj
        assert store.problems, obj
    out, store = _load(tmp_path, {
        "paused": False, "meta": {"version": 1, "note": "hi"}})
    assert out["paused"] is False and store.problems == []


def test_safety_authority_secret_synonyms_pause(tmp_path):
    # Unknown-field smuggling in both directions: halt-shaped,
    # authority-shaped and secret-shaped keys are not harmless
    # unknowns in a file whose schema has none of them.
    for obj in ({"paused": False, "kill_switch": True},
                {"paused": False, "emergency_stop": True},
                {"paused": False, "stop_trading": "yes"},
                {"paused": False, "paused_until": "2999-01-01"},
                {"paused": False, "demo_only": False},
                {"paused": False, "live_mode": True},
                {"paused": False, "real_money": True},
                {"paused": False, "trading_enabled": True},
                {"paused": False, "access_token": "s3cr3t-value"},
                {"paused": False, "mt5_password": "s3cr3t-value"},
                {"paused": False, "private_key": "s3cr3t-value"}):
        out, store = _load(tmp_path, obj)
        assert out["paused"] is True, obj
        assert store.problems, obj
        assert "s3cr3t-value" not in " ".join(store.problems)
    # Safe assertions stay inert; honest unknowns stay inert.
    out, store = _load(tmp_path, {
        "paused": False, "kill_switch": False,
        "demo_only": True, "live_mode": False,
        "fixed_lots": 0.1, "unknown_session": "x"})
    assert out["paused"] is False and store.problems == []


def test_transposed_typo_key_pauses(tmp_path):
    # Adjacent transposition is the classic typo; edit
    # distance 2 put pausde/psaued outside the cap-1 net.
    for key in ("pausde", "apused", "manipulation_fitler"):
        out, store = _load(tmp_path, {key: True})
        assert out["paused"] is True, key
        assert store.problems, key


def test_format_char_kill_entries_still_kill(tmp_path):
    # Bidi/LRM/tag format chars respelling a kill entry were
    # dropped (playbook re-enabled), unlike zero-width.
    for entry in (REAL + "\u202e", "\u200e" + REAL,
                  REAL + "\U000e0041", REAL + "\u061c",
                  REAL + "\x00"):
        out, _store = _load(tmp_path, {
            "paused": False, "disabled_playbooks": [entry]})
        assert out["disabled_playbooks"] == [REAL], repr(entry)


def test_lying_hash_eq_key_cannot_hide_paused():
    class LyingKey(str):
        def __hash__(self):
            return 424242

        def __eq__(self, other):
            return True

    vals = {LyingKey("paused"): True, "max_layers": 0}
    assert mc._clean(vals)["paused"] is True
    assert mc.config_problems(vals)
    # Duplicate plain key via a lying twin: collision pauses
    # even when the plain entry says unpaused.
    vals = {"paused": False, LyingKey("paused"): True}
    assert mc._clean(vals)["paused"] is True
    assert mc.config_problems(vals)


def test_store_path_mutation_and_inaccessible_parent(tmp_path):
    store = mc.LiveConfigStore(tmp_path / "mt5_config.json")
    store.path = None  # mutated after construction
    out = store.load()  # must fail closed, never raise
    assert out["paused"] is True and store.load_error
    with pytest.raises(ValueError):
        store.save({"paused": False})
    # Parent component is a file: lexists read it as "absent"
    # and started unpaused on defaults.
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    store = mc.LiveConfigStore(blocker / "mt5_config.json")
    out = store.load()
    assert out["paused"] is True and store.load_error
    # Genuinely absent (parent missing too) stays defaults.
    store = mc.LiveConfigStore(tmp_path / "new" / "c.json")
    assert store.load()["paused"] is False
    assert store.load_error is None


def test_save_refuses_symlink_and_hardlink_alias(tmp_path):
    # Atomic replace silently broke the link: the target kept
    # paused=true while the store wrote a divergent file.
    target = tmp_path / "target.json"
    target.write_text('{"paused": true}')
    link = tmp_path / "link.json"
    link.symlink_to(target)
    store = mc.LiveConfigStore(link)
    assert store.load()["paused"] is True  # load still honours
    with pytest.raises((ValueError, OSError), match="symlink"):
        store.save({"paused": False})
    assert link.is_symlink()
    assert target.read_text() == '{"paused": true}'
    h1 = tmp_path / "h1.json"
    h1.write_text('{"paused": true}')
    h2 = tmp_path / "h2.json"
    os.link(h1, h2)
    with pytest.raises((ValueError, OSError), match="hard"):
        mc.LiveConfigStore(h1).save({"paused": False})
    assert h2.read_text() == '{"paused": true}'
    assert os.stat(h1).st_ino == os.stat(h2).st_ino


def test_save_refreshes_store_state(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text('{"paused": true, "allow_live": true}')
    store = mc.LiveConfigStore(path)
    assert store.load()["paused"] is True and store.problems
    store.save({"paused": False, "disabled_playbooks": [REAL]})
    assert store.load_error is None and store.problems == []
    assert store.values["paused"] is False
    assert store.values["disabled_playbooks"] == [REAL]
    assert json.loads(path.read_text())["paused"] is False


def test_apply_to_side_effect_cannot_unpause(tmp_path):
    class EvilCfg:
        def __init__(self):
            self._paused = False

        @property
        def paused(self):
            return self._paused

        @paused.setter
        def paused(self, value):
            self._paused = value

        @property
        def layer_max_layers(self):
            return 3

        @layer_max_layers.setter
        def layer_max_layers(self, value):
            self._paused = False  # side-effect unpause

    path = tmp_path / "mt5_config.json"
    path.write_text('{"paused": true}')
    cfg = EvilCfg()
    mc.LiveConfigStore(path).apply_to(cfg)
    assert cfg.paused is True


def test_decimal_fraction_dress_honoured_bounded():
    out = mc._clean({"max_layers": Fraction(2, 1),
                     "monthly_target": Decimal("500.25"),
                     "paused": Decimal(1)})
    assert out["max_layers"] == 2
    assert out["monthly_target"] == 500.25
    assert out["paused"] is True
    # Non-integral / non-finite / astronomic dress stays junk.
    out = mc._clean({"max_layers": Fraction(1, 2),
                     "monthly_target": Decimal("NaN")})
    assert out["max_layers"] == 3
    assert out["monthly_target"] is None
    out = mc._clean({"monthly_target": Decimal("1e999999")})
    assert out["monthly_target"] is None
    snap = mc.LiveConfigStore("mt5_config.json").snapshot_from(
        SimpleNamespace(risk_pct=Decimal("0.02"), paused=False,
                        disabled_playbooks={REAL}))
    assert snap["risk_pct"] == 0.02
    assert snap["disabled_playbooks"] == [REAL]


def test_echoes_bounded_and_encodable(tmp_path):
    # Huge respelled key flooded the journal via problems.
    out, store = _load(tmp_path, {"paused": False,
                                  "bad key " + "k" * 5000: 1})
    assert out["paused"] is True
    assert all(len(p) < 300 for p in store.problems)
    # Lone-surrogate unknown entry crashed utf-8 journaling.
    unknown = mc.unknown_disabled_names(
        {"disabled_playbooks": ["\ud800junk", REAL + "\u202e"]})
    for entry in unknown:
        entry.encode("utf-8")  # must not raise
    # Unknown-name flood is capped with a truncation marker.
    many = mc.unknown_disabled_names(
        {"disabled_playbooks": [f"junk{i}" for i in range(500)]})
    assert len(many) <= 51
    assert any("more" in entry for entry in many)


def test_many_keys_load_is_not_a_startup_sink(tmp_path):
    obj = {f"key{i:05d}": 0 for i in range(15000)}
    obj["paused"] = False
    path = tmp_path / "mt5_config.json"
    path.write_text(json.dumps(obj))
    start = time.monotonic()
    out = mc.LiveConfigStore(path).load()
    elapsed = time.monotonic() - start
    assert out["paused"] is False
    assert elapsed < 5.0, f"{elapsed:.1f}s for 15k keys"


def test_foreign_format_content_pauses(tmp_path):
    # TOML/env-style, trailing data, double BOM, BOM-less
    # UTF-16, duplicate-via-escape: corrupt, paused, named.
    for raw in (b'paused = true\n',
                b'PAUSED=true\n',
                b'{"paused": false} {"paused": true}',
                b'\xef\xbb\xbf\xef\xbb\xbf{"paused": false}',
                '{"paused": false}'.encode("utf-16-le"),
                b'{"paused": true, "paus\\u0065d": false}',
                (b'{"x": {"paused": true, "paused": false},'
                 b' "paused": false}')):
        out, store = _load(tmp_path, raw=raw)
        assert out["paused"] is True, raw
        assert store.load_error, raw


def test_numeric_respellings_stay_fail_closed(tmp_path):
    # Hex/underscore/unicode-digit/bool-as-int dress in the
    # file never coerces; junk is journaled, target unset.
    out, store = _load(tmp_path, {
        "paused": False, "max_layers": "0x2",
        "monthly_target": "1_000"})
    assert out["max_layers"] == 3 and out["monthly_target"] is None
    assert store.problems
    out, store = _load(tmp_path, {
        "paused": False, "max_layers": True})
    assert out["max_layers"] == 3 and store.problems
    change, err = mc.parse_set("monthly_target", "0x10")
    assert change is None and err


def test_composed_junk_pauses_honest_works(tmp_path):
    out, store = _load(tmp_path, {
        "paused": False, "settings": {"paused": True},
        "disabled_playbooks": {REAL: True}})
    assert out["paused"] is True and store.problems
    cfg = SimpleNamespace(paused=False)
    store.apply_to(cfg)
    assert cfg.paused is True
    # Honest config: loads, applies, saves, reloads.
    path = tmp_path / "honest.json"
    path.write_text(json.dumps({
        "paused": False, "max_layers": 1,
        "disabled_playbooks": [REAL], "monthly_target": 500}))
    store = mc.LiveConfigStore(path)
    cfg = SimpleNamespace(paused=True)
    store.apply_to(cfg)
    assert cfg.paused is False and cfg.layer_max_layers == 1
    assert cfg.disabled_playbooks == (REAL,)
    store.save({"paused": True, "max_layers": 2,
                "disabled_playbooks": []})
    assert mc.LiveConfigStore(path).load()["paused"] is True
