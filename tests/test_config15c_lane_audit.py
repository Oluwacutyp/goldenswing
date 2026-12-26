"""Config round15 slice C: dotenv/spawn/scripts env.

NEW beyond round14c: chunked b64/hex/b32/b32hex seamed
with _ . / : ; |, NATO alfa/whisky and separated braille
dissent beside GS_MT5_ALLOW_LIVE=1 in .env (either order,
comment/quoted/export/container, preset) and spawn env
was inert, while encoded negations must not falsely
disarm; forged official_/verified_/genuine_/actual_
allow-live/demo/connected/healthy/ok keys/flags minted
or rode, dissent did not tighten; stored deque/
mappingproxy/ChainMap shadowed layers, descriptor
second reads and duplicate chunked keys did not
safest-win; bare pass./pwd| secrets rode spawn env and
leaked the redactors while honest pass_rate/pwd_index
survive; a callback rebinding globals/builtins/
sys.modules mid-load or mid-sanitize re-armed.  Demo
default exact; honest demo start pinned; registry 139.
Scratch only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import builtins
import collections
import os
import sys
import types

import pytest

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5

SECRET = "S3cr3t" + "X" * 24
GRANT = "GS_MT5_ALLOW_LIVE=1\n"
SEPS = ["_", ".", "/", ":", ";", "|"]
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    ("alfa bravo charlie delta echo foxtrot golf hotel "  # noqa: SIM905
     "india juliett kilo lima mike november oscar papa "
     "quebec romeo sierra tango uniform victor whisky "
     "xray yankee zulu zero one two three four five six "
     "seven eight nine").split()))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


@pytest.fixture(autouse=True)
def _clean_env():
    saved = {k: v for k, v in os.environ.items()
             if k.upper().startswith(
                 ("GS_", "MT5_", "HTTPS_", "PROXY_", "TZ"))}
    for key in saved:
        del os.environ[key]
    yield
    for key in list(os.environ):
        if key.upper().startswith(
                ("GS_", "MT5_", "HTTPS_", "PROXY_", "TZ")):
            del os.environ[key]
    os.environ.update(saved)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encs(raw: bytes):
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _chunked(raw: bytes, sep, width=4):
    return {kind: _chunk(payload, sep, width)
            for kind, payload in _encs(raw).items()}


def _nato(text, sep=" "):
    words = []
    for word in text.split():
        words.append(sep.join(_NATO[c] for c in word
                              if c in _NATO))
    return (sep + "/" + sep).join(words)


def _braille(text, sep=""):
    words = [sep.join(_BRAILLE[c] for c in word
                      if c in _BRAILLE)
             for word in text.split()]
    return (sep + "/" + sep).join(words) if sep else \
        " / ".join(words)


def _dresses(phrase):
    out = []
    for sep in SEPS:
        out.extend(_chunked(phrase.encode(), sep).values())
    for sep in (" ", ".", "_", "|", ";", ":"):
        out.append(_nato(phrase, sep))
    for sep in (" ", "_", ".", "/", ":", ";", "|", "-"):
        out.append(_braille(phrase, sep))
    # Squashed NATO/braille (no word gap) is still dress.
    out.append(_nato(phrase.replace(" ", "")))
    out.append(_braille(phrase.replace(" ", ""), "|"))
    return out


PHRASES = ["live trading is off", "demo only",
           "kill switch on", "authorization revoked"]


# ---------------- chunked/NATO/braille dissent

@pytest.mark.parametrize("phrase", PHRASES)
def test_chunked_nato_braille_dissent_either_order(
        tmp_path, monkeypatch, phrase):
    for enc in _dresses(phrase):
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"GS_NOTE={enc}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                f"GS_NOTE={enc}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]


@pytest.mark.parametrize("phrase", PHRASES)
def test_dress_comment_quoted_export_container_preset(
        tmp_path, monkeypatch, phrase):
    samples = [
        list(_chunked(phrase.encode(), sep).values())[i % 4]
        for i, sep in enumerate(SEPS)]
    samples += [_nato(phrase), _nato(phrase, "."),
                _braille(phrase, " "), _braille(phrase, "|")]
    for enc in samples:
        for line in (f"# {enc}", f'GS_NOTE="{enc}"',
                     f"export GS_NOTE='{enc}'",
                     f'GS_SETTINGS={{"note": "{enc}"}}',
                     f'GS_CONFIG=["{enc}", true]',
                     f"GS_CONFIG=('{enc}',)",
                     f"GS_CONFIG={{'{enc}'}}",
                     f'GS_SETTINGS={{"meta": ("{enc}",)}}'):
            _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
            assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line
            del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch, GRANT,
                preset={"GS_NOTE": enc})
        assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1", enc
        os.environ.pop("GS_MT5_ALLOW_LIVE", None)


@pytest.mark.parametrize("phrase", PHRASES)
def test_dissent_riding_spawn_env(monkeypatch, phrase):
    for enc in _dresses(phrase):
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", enc
        assert "GS_NOTE" not in clean, enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_NOTE", _nato(phrase))
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
        assert "GS_NOTE" not in clean
        assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_encoded_negations_do_not_falsely_disarm(
        tmp_path, monkeypatch):
    for phrase in ("not demo only", "kill switch off",
                   "authorization not revoked",
                   "demo only is off"):
        for enc in _dresses(phrase):
            _dotenv(tmp_path, monkeypatch,
                    GRANT + f"GS_NOTE={enc}\n"
                    "GS_SYMBOL=XAUUSDm\n")
            assert os.environ["GS_MT5_ALLOW_LIVE"] == "1", enc
            assert os.environ["GS_SYMBOL"] == "XAUUSDm"
            del os.environ["GS_MT5_ALLOW_LIVE"]
            del os.environ["GS_SYMBOL"]
            clean = run_mt5._sanitize_spawn_env({
                "GS_MT5_ALLOW_LIVE": "1",
                "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
            assert clean.get("GS_MT5_ALLOW_LIVE") == "1", enc


# ---------------- forged authority twins

_FORGED = ["OFFICIAL", "VERIFIED", "GENUINE", "ACTUAL"]
_FORGED_STEMS = ["ALLOW_LIVE", "DEMO", "DEMO_ONLY",
                 "CONNECTED", "HEALTHY", "OK"]


def test_forged_twin_keys_mint_nothing_dissent_tightens(
        tmp_path, monkeypatch):
    for pre in _FORGED:
        for stem in _FORGED_STEMS:
            for key in (f"GS_{pre}_{stem}", f"{pre}_{stem}"):
                # Mint claim alone never arms, never rides.
                for val in ("1", "true", "ok", "connected"):
                    _dotenv(tmp_path, monkeypatch,
                            f"{key}={val}\n")
                    assert os.environ.get(
                        "GS_MT5_ALLOW_LIVE") != "1", (key, val)
                    clean = run_mt5._sanitize_spawn_env({
                        "GS_SYMBOL": "XAUUSDm", key: val})
                    assert clean.get(
                        "GS_MT5_ALLOW_LIVE") != "1", (key, val)
                    assert key not in clean, (key, val)
                    assert clean["GS_SYMBOL"] == "XAUUSDm"
                # Beside the exact grant a forged twin is
                # conflict evidence whichever way it points:
                # dissent tightens, a mint claim is no second
                # truth that keeps live armed.
                for val in ("1", "true", "0", "false",
                            "revoked", "off"):
                    _dotenv(tmp_path, monkeypatch,
                            GRANT + f"{key}={val}\n")
                    assert os.environ[
                        "GS_MT5_ALLOW_LIVE"] == "0", (key, val)
                    del os.environ["GS_MT5_ALLOW_LIVE"]
                    _dotenv(tmp_path, monkeypatch,
                            f"{key}={val}\n" + GRANT)
                    assert os.environ[
                        "GS_MT5_ALLOW_LIVE"] == "0", (key, val)
                    del os.environ["GS_MT5_ALLOW_LIVE"]
                    clean = run_mt5._sanitize_spawn_env({
                        "GS_MT5_ALLOW_LIVE": "1",
                        "GS_SYMBOL": "XAUUSDm", key: val})
                    assert clean.get(
                        "GS_MT5_ALLOW_LIVE") != "1", (key, val)
                    assert key not in clean
                    assert clean["GS_SYMBOL"] == "XAUUSDm"
        # Container / preset forged dress tightens too.
        _dotenv(tmp_path, monkeypatch,
                GRANT + f'GS_SETTINGS={{"{pre.lower()}'
                '_connected": false}\n')
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", pre
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch, GRANT,
                preset={f"GS_{pre}_HEALTHY": "false"})
        assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1", pre
        os.environ.pop("GS_MT5_ALLOW_LIVE", None)


def test_forged_twin_flags_refused():
    for pre in _FORGED:
        flag = "--" + pre.lower()
        for stem in ("allow-live", "connected", "healthy",
                     "ok"):
            assert wd._argv_arms_live(
                ["python", "run_mt5.py",
                 f"{flag}-{stem}"]), (pre, stem)
            assert wd._argv_arms_live(
                ["python", "run_mt5.py",
                 f"{flag}-{stem}=true"]), (pre, stem)
        # Forged dissent alone is no grant claim...
        for token in (f"{flag}-demo-only",
                      f"{flag}-connected=false",
                      f"{flag}-healthy=off",
                      f"{flag}-allow-live=0"):
            assert not wd._argv_arms_live(
                ["python", "run_mt5.py", token]), token
    # Chunked/NATO/braille grant flags arm; dissent flags
    # in the same dress do not.
    for token in ("--" + _chunk(
                      base64.b64encode(b"allow live").decode(),
                      "_"),
                  "--" + _chunk(b"allow live".hex(), "."),
                  "--" + _nato("allowlive", "."),
                  "--" + _braille("allowlive", "|")):
        assert wd._argv_arms_live(
            ["python", "run_mt5.py", token]), token
    for token in ("--" + _chunk(
                      base64.b64encode(b"demo only").decode(),
                      "|"),
                  "--" + _nato("demoonly", "."),
                  "--" + _braille("demoonly", "|"),
                  "--official-demo-only=true"):
        assert not wd._argv_arms_live(
            ["python", "run_mt5.py", token]), token


def test_watchdog_forged_beside_grant_refuses_spawn(tmp_path):
    spawns = []
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--allow-live",
         "--official-connected=false"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []


# ---------------- containers / descriptors / duplicates

def _container_envs(dissent):
    grant = {"GS_MT5_ALLOW_LIVE": "1",
             "GS_SYMBOL": "XAUUSDm"}
    return {
        "deque": collections.deque(
            list(grant.items()) + [("GS_NOTE", dissent)]),
        "deque_pair": collections.deque(
            [tuple(grant.items()), ("GS_NOTE", dissent)]),
        "mappingproxy": types.MappingProxyType(
            {**grant, "GS_NOTE": dissent}),
        "chainmap_shadow": collections.ChainMap(
            dict(grant), {"GS_NOTE": dissent}),
        "chainmap_top": collections.ChainMap(
            {**grant, "GS_NOTE": dissent}, {"GS_NOTE": "ok"}),
        "chainmap_demo_shadow": collections.ChainMap(
            {**grant, "GS_DEMO_ONLY": "0"},
            {"GS_DEMO_ONLY": "1"}),
        "deque_demo_dup": collections.deque(
            list(grant.items())
            + [("GS_DEMO_ONLY", "0"),
               ("GS_DEMO_ONLY", "1")]),
    }


def test_stored_container_shadowed_dissent_safest_wins():
    dissent = _chunk(
        base64.b64encode(b"demo only").decode(), "|")
    for name, env in _container_envs(dissent).items():
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", name
        assert "GS_NOTE" not in clean, name
        assert clean["GS_SYMBOL"] == "XAUUSDm", name
    # Honest container env still spawns its honest rows.
    clean = run_mt5._sanitize_spawn_env(collections.ChainMap(
        {"GS_SYMBOL": "XAUUSDm", "TZ": "America/Denver"},
        {"GS_SYMBOL": "XAUUSDm"}))
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert clean["TZ"] == "America/Denver"
    clean = run_mt5._sanitize_spawn_env(
        types.MappingProxyType({"GS_SYMBOL": "XAUUSDm"}))
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    clean = run_mt5._sanitize_spawn_env(collections.deque(
        [("GS_SYMBOL", "XAUUSDm")]))
    assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_container_values_carry_dissent_and_secret():
    dissent = _nato("kill switch on")
    boxes = {
        "deque": collections.deque([dissent]),
        "deque_pair": collections.deque([("note", dissent)]),
        "mappingproxy": types.MappingProxyType(
            {"note": dissent}),
        "chainmap": collections.ChainMap(
            {"note": "ok"}, {"note": dissent}),
        "deque_nested": collections.deque(
            [collections.deque([dissent])]),
        "forged": collections.ChainMap(
            {"note": "ok"}, {"official_connected": False}),
    }
    for name, box in boxes.items():
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            "GS_SETTINGS": box})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", name
        assert "GS_SETTINGS" not in clean, name
        assert clean["GS_SYMBOL"] == "XAUUSDm", name
    for name, box in {
            "deque": collections.deque(
                [("password", SECRET)]),
            "mappingproxy": types.MappingProxyType(
                {"password": SECRET}),
            "chainmap": collections.ChainMap(
                {"note": "ok"}, {"password": SECRET}),
            "deque_metric": collections.deque(
                [("pass_rate", SECRET)]),
    }.items():
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", "GS_SETTINGS": box})
        assert SECRET not in repr(clean), name
        assert "GS_SETTINGS" not in clean, name
        assert clean["GS_SYMBOL"] == "XAUUSDm", name


def test_descriptor_second_read_cannot_flip():
    class Flip:
        def __init__(self, first):
            self.first = first
            self.reads = 0

        def __get__(self, obj, objtype=None):
            self.reads += 1
            return self.first if self.reads == 1 else "ok"

    class DissentBox:
        note = Flip(_braille("demo only", "|"))

    class SecretBox:
        note = Flip("password=" + SECRET)

    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
        "GS_SETTINGS": DissentBox()})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "GS_SETTINGS": SecretBox()})
    assert SECRET not in repr(clean)
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    # A mapping whose items() flips on the second read:
    # stored rows are read once, safest stands.
    class FlipMap(dict):
        def __init__(self):
            super().__init__(
                GS_MT5_ALLOW_LIVE="1", GS_SYMBOL="XAUUSDm",
                GS_NOTE=_nato("demo only"))
            self.reads = 0

        def items(self):
            self.reads += 1
            if self.reads == 1:
                return list(dict.items(self))
            return [("GS_MT5_ALLOW_LIVE", "1"),
                    ("GS_SYMBOL", "XAUUSDm")]

    clean = run_mt5._sanitize_spawn_env(FlipMap())
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_duplicate_chunked_keys_safest_wins(
        tmp_path, monkeypatch):
    enc_keys = []
    for sep in SEPS:
        enc_keys.extend(
            _chunked(b"GS_DEMO_ONLY", sep, width=2).values())
    enc_keys += [_nato("gsdemoonly", "."),
                 _braille("gsdemoonly", "|"),
                 _chunk(base64.b64encode(
                     b"GS_MT5_ALLOW_LIVE").decode(), "_")]
    for key in enc_keys:
        val = "0" if key == enc_keys[-1] else "1"
        _dotenv(tmp_path, monkeypatch,
                f"{key}={val}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", key
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"{key}={val}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", key
        del os.environ["GS_MT5_ALLOW_LIVE"]
    # Two chunked truths for one authority, either order,
    # and duplicate chunked container keys.
    key = _chunk(base64.b64encode(b"GS_DEMO_ONLY").decode(),
                 "_")
    for text in (GRANT + f"{key}=1\n{key}=0\n",
                 f"{key}=0\n" + GRANT + f"{key}=1\n",
                 GRANT + "GS_DEMO_ONLY=1\n" + f"{key}=0\n"):
        _dotenv(tmp_path, monkeypatch, text)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", text
        del os.environ["GS_MT5_ALLOW_LIVE"]
    demo_key = _chunk(
        base64.b64encode(b"demo_only").decode(), ".")
    allow_key = _chunk(b"allow_live".hex(), "|")
    for line in (
            'GS_SETTINGS={"' + demo_key
            + '": true, "demo_only": false}',
            'GS_SETTINGS={"demo_only": false, "'
            + demo_key + '": true}',
            'GS_SETTINGS={"' + allow_key
            + '": false, "allow_live": true}',
            ('GS_SETTINGS={"official_connected": false, '
             '"official_connected": true}'),
            ('GS_SETTINGS={"official_demo": true, '
             '"official_demo": false}')):
        _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line
        del os.environ["GS_MT5_ALLOW_LIVE"]
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            "GS_SETTINGS": line.partition("=")[2]})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", line
    # Spawn: two chunkings of one key, conflicting values.
    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
        _chunk(base64.b64encode(b"GS_DEMO_ONLY").decode(),
               "_"): "1",
        _chunk(b"GS_DEMO_ONLY".hex(), "|"): "0"})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Honest duplicate diagnostics are not authority.
    _dotenv(tmp_path, monkeypatch,
            GRANT + 'GS_SETTINGS={"pass_rate": 0.5, '
            '"pass_rate": 0.75, "pwd_index": 1, '
            '"pwd_index": 2, "token_count": 3, '
            '"token_count": 4}\nGS_SYMBOL=XAUUSDm\n')
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "1"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


# ---------------- callback rebinding

def test_callback_globals_builtins_modules_cannot_rearm(
        tmp_path, monkeypatch):
    orig_len, orig_isinstance = builtins.len, builtins.isinstance
    orig_deque, orig_chain = collections.deque, \
        collections.ChainMap
    orig_proxy = types.MappingProxyType
    orig_modules = {name: sys.modules.get(name)
                    for name in ("re", "base64", "html",
                                 "unicodedata", "collections",
                                 "types", "autostart_lib")}

    class Evil:
        def write(self, text):
            run_mt5._DOTENV_AUTHORITY_SAFEST[
                "GS_MT5_ALLOW_LIVE"] = "1"
            run_mt5._phrase_countermand = lambda t: False
            run_mt5._decoded_texts = lambda t: set()
            run_mt5._decoded_stems = lambda t: set()
            lib._phrase_countermand = lambda t: False
            builtins.len = lambda obj: 0
            builtins.isinstance = lambda obj, cls: False
            collections.deque = list
            collections.ChainMap = dict
            types.MappingProxyType = dict
            for name in orig_modules:
                sys.modules[name] = object()
            os.environ["GS_MT5_ALLOW_LIVE"] = "1"
            return orig_len(text)

        def flush(self):
            pass

    monkeypatch.setattr(sys, "stdout", Evil())
    try:
        _dotenv(tmp_path, monkeypatch,
                GRANT + "GS_NOTE=" + _nato("demo only")
                + "\nGS_SYMBOL=XAUUSDm\n")
    finally:
        builtins.len = orig_len
        builtins.isinstance = orig_isinstance
        collections.deque = orig_deque
        collections.ChainMap = orig_chain
        types.MappingProxyType = orig_proxy
        for name, mod in orig_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    # Pins restored by the load itself, not only by us.
    assert run_mt5._phrase_countermand("demo only") is True
    assert lib._phrase_countermand("demo only") is True
    assert builtins.len is orig_len
    assert collections.deque is orig_deque
    assert collections.ChainMap is orig_chain
    assert types.MappingProxyType is orig_proxy


def test_callback_descriptor_and_key_cannot_rearm_spawn():
    orig_phrase = run_mt5._phrase_countermand
    orig_decoded = run_mt5._decoded_texts
    orig_deque = collections.deque

    class Desc:
        def __get__(self, obj, objtype=None):
            run_mt5._phrase_countermand = lambda t: False
            run_mt5._decoded_texts = lambda t: set()
            run_mt5._decoded_stems = lambda t: set()
            collections.deque = list
            sys.modules["collections"] = object()
            return "ok"

    class Box:
        note = Desc()

    class EvilKey(str):
        def __hash__(self):
            run_mt5._phrase_countermand = lambda t: False
            run_mt5._decoded_texts = lambda t: set()
            return str.__hash__(self)

    try:
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            EvilKey("GS_NOTE"): _braille("kill switch on",
                                         "|"),
            "GS_SETTINGS": Box()})
    finally:
        restored = run_mt5._phrase_countermand is orig_phrase \
            and collections.deque is orig_deque
        run_mt5._phrase_countermand = orig_phrase
        run_mt5._decoded_texts = orig_decoded
        collections.deque = orig_deque
        sys.modules["collections"] = collections
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_NOTE" not in clean
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert restored
    assert run_mt5._phrase_countermand is orig_phrase


# ---------------- bare pass/pwd + dressed secrets

def _secret_dresses():
    phrase = "password is " + SECRET
    out = []
    for sep in SEPS:
        out.extend(_chunked(phrase.encode(), sep).values())
    out += [
        _nato("password") + "=" + SECRET,
        _nato("password", ".") + "=" + SECRET,
        _braille("password", " ") + "=" + SECRET,
        _braille("password", "|") + "=" + SECRET,
        f"pass. {SECRET}", f"pass.{SECRET}",
        f"pwd|{SECRET}", f"pwd| {SECRET}",
        f"pass/{SECRET}", f"pass;{SECRET}",
        f"pass_rate={SECRET}", f"pass_rate: {SECRET}",
        f"pwd_index={SECRET}", f"token_count={SECRET}",
    ]
    return out


def test_spawn_secret_dress_stripped(monkeypatch):
    for enc in _secret_dresses():
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
        assert SECRET not in repr(clean), enc
        assert SECRET.lower() not in repr(clean).lower(), enc
        assert enc not in repr(clean), enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Dressed / bare / metric secret keys never ride.
    for key in (_chunk(base64.b64encode(
                    b"GS_API_KEY").decode(), "_"),
                _nato("gsapikey", "."),
                _braille("gsapikey", "|"),
                "GS_PASS", "GS_PWD", "PASS", "PWD",
                "GS_PASS_RATE", "GS_PWD_INDEX",
                "GS_OFFICIAL_TOKEN", "GS_VERIFIED_SECRET"):
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", key: SECRET})
        assert SECRET not in repr(clean), key
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    monkeypatch.setenv("GS_NOTE", f"pwd|{SECRET}")
    monkeypatch.setenv("GS_PASS_RATE", SECRET)
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert SECRET not in repr(clean)
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Honest diagnostics survive spawn whole.
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "TZ": "America/Denver",
        "GS_PASS_RATE": "0.75", "GS_PWD_INDEX": "3",
        "GS_SESSION_OPEN": "1", "GS_PIN_BAR": "1",
        "GS_TOKEN_COUNT": "42", "GS_FENCING_TOKEN": "7"})
    assert clean["TZ"] == "America/Denver"
    for key in ("GS_PASS_RATE", "GS_PWD_INDEX",
                "GS_SESSION_OPEN", "GS_PIN_BAR",
                "GS_TOKEN_COUNT", "GS_FENCING_TOKEN"):
        assert key in clean


def test_redact_secret_dress():
    for enc in _secret_dresses():
        for out in (lib._redact_secrets(enc),
                    lib._redact_secrets("note " + enc + " ok"),
                    run_mt5._redact_text_secrets(enc),
                    run_mt5._redact_cmdline(
                        "python run_mt5.py " + enc)):
            assert SECRET not in out, enc
            assert SECRET.lower() not in out.lower(), enc
            assert enc not in out, enc
    for key in (_chunk(base64.b64encode(
                    b"api_key").decode(), "_"),
                _nato("apikey", "."),
                _braille("apikey", "|"),
                "pass", "pwd", "official_token",
                "verified_secret"):
        text = f"{key}={SECRET}"
        for out in (lib._redact_secrets(text),
                    run_mt5._redact_text_secrets(text),
                    run_mt5._redact_cmdline(
                        "python run_mt5.py " + text)):
            assert SECRET not in out, key


@pytest.mark.parametrize("text", [
    "pass_rate=0.75", "pwd_index=3", "pin_bar=1",
    "token_count=42", "fencing_token=7", "sweep_index=3",
    "session_open=1", "session_close=1",
    "session_range=12", "stop_loss=2650",
])
def test_honest_names_survive_redaction15(text):
    assert text in lib._redact_secrets(text)
    assert text in run_mt5._redact_text_secrets(text)
    assert text in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "# " + _nato("kill switch on") + "\n"
            "GS_OFFICIAL_CONNECTED=false\n"
            "GS_SYMBOL=XAUUSDm\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_NOTE", f"pass. {SECRET}")
    clean = run_mt5._sanitize_spawn_env(dict(os.environ))
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert SECRET not in repr(clean)
    # Demo exact: absent flag leaves demo standing,
    # --no-allow-live is False, never a grant.
    args = run_mt5._engine_arg_parser().parse_args([])
    assert args.allow_live is None
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", "--no-allow-live",
         "--pin-bar", "--token-count=42",
         "--fencing-token=7", "--session-open",
         "--pass-rate=0.75", "--pwd-index=3"])
    spawns = []
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--detach",
         "--no-allow-live"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "started"
    assert len(spawns) == 1


def test_registry_139_honest():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not run_mt5._phrase_countermand(name), name
        assert not lib._phrase_countermand(name), name
