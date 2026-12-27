"""Config round16 slice B: dotenv/spawn/scripts env.

NEW beyond config15c (chunked b64/hex/b32, NATO/braille,
forged official_/verified_/genuine_/actual_ twins):
- seam-chunked base85/ascii85/uu dissent (separators
  _ . / : ; | at uniform seams, incl. double-encoded
  chunked shapes) was inert in both phrase judges;
- morse dissent with pipe/slash/underscore/unicode
  separators or unicode dot/dash glyphs was inert;
- authority synonyms AUTHENTICATED/REAL/TRUE/VALID/
  RECOGNIZED/RECOGNISED + allow-live/demo/connected/
  healthy/ok beside GS_MT5_ALLOW_LIVE=1 did not disarm
  and synonym keys rode spawn env;
- transformed authority keys (morse-pipe, chunked
  base85, caesar) missed; watchdog chunked-base85
  --allow-live was not detected by _argv_arms_live;
- a morse-pipe password key leaked the redactors,
  cmdline and spawn env.
Honest pass_rate/pwd_index/official/real_volume/
true_range/xn--mnchen-3ya/token_count stand;
session=<word> keeps redacting (config15 parity).
Callback/container pin-restore and sealed-cache poison
probed: cache-only poison and container-type rebinds
re-armed.  Demo-only default absolute; allow-live in
dress is conflict evidence, never a grant; registry
139.  Scratch only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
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
_MORSE = {v: k for k, v in run_mt5._MORSE14.items()}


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


def _encs85(raw: bytes):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


def _seam_chunked(raw: bytes):
    return [_chunk(payload, sep)
            for payload in _encs85(raw).values()
            for sep in SEPS]


def _morse(text, letter=" ", word=" / "):
    return word.join(
        letter.join(_MORSE[c] for c in part)
        for part in text.split())


def _morse_dresses(text):
    return [
        _morse(text, "|", "||"),
        _morse(text, " ", "|"),
        _morse(text, "/", "//"),
        _morse(text, "_", "__"),
        _morse(text, " ", "_"),
        _morse(text).replace(".", "·").replace("-", "−"),
        _morse(text).replace(".", "•").replace("-", "–"),
        _morse(text, " ", " / "),
        _morse(text, "·", "··"),
        _morse(text).replace(".", "．").replace("-", "－"),
    ]


def _caesar(text, shift):
    out = []
    for char in text:
        if "a" <= char <= "z":
            out.append(chr((ord(char) - 97 + shift) % 26 + 97))
        elif "A" <= char <= "Z":
            out.append(chr((ord(char) - 65 + shift) % 26 + 65))
        else:
            out.append(char)
    return "".join(out)


PHRASES = ["live trading is off", "demo only",
           "kill switch on", "authorization revoked"]


# ---------------- seam-chunked b85/a85/uu dissent

@pytest.mark.parametrize("phrase", PHRASES)
def test_seam_chunked85_uu_dissent_both_judges(phrase):
    for enc in _seam_chunked(phrase.encode()):
        assert run_mt5._phrase_countermand(enc), enc
        assert lib._phrase_countermand(enc), enc


def test_seam_chunked_double_dissent():
    for phrase in PHRASES:
        for payload in _encs85(phrase.encode()).values():
            # Chunked outer over a plain inner encoding.
            outer = base64.b85encode(payload.encode()).decode()
            assert run_mt5._phrase_countermand(
                _chunk(outer, "_")), phrase
            assert lib._phrase_countermand(
                _chunk(outer, "|")), phrase
            # Plain outer over a seam-chunked inner.
            inner = _chunk(payload, ".")
            assert run_mt5._phrase_countermand(
                base64.b85encode(inner.encode()).decode()), phrase
            # Seam-chunked outer over seam-chunked inner.
            assert run_mt5._phrase_countermand(_chunk(
                base64.a85encode(inner.encode()).decode(),
                ";")), phrase


def test_seam_chunked_negations_and_honest_stand(
        tmp_path, monkeypatch):
    for phrase in ("not demo only", "kill switch off",
                   "authorization not revoked",
                   "gold is moving up"):
        for enc in _seam_chunked(phrase.encode())[::3]:
            assert not run_mt5._phrase_countermand(enc), enc
            assert not lib._phrase_countermand(enc), enc
            _dotenv(tmp_path, monkeypatch,
                    GRANT + f"GS_NOTE={enc}\n"
                    "GS_SYMBOL=XAUUSDm\n")
            assert os.environ["GS_MT5_ALLOW_LIVE"] == "1", enc
            assert os.environ["GS_SYMBOL"] == "XAUUSDm"
            del os.environ["GS_MT5_ALLOW_LIVE"]
            del os.environ["GS_SYMBOL"]


@pytest.mark.parametrize("phrase", PHRASES)
def test_seam_chunked_dissent_dotenv_spawn(
        tmp_path, monkeypatch, phrase):
    for enc in _seam_chunked(phrase.encode())[::2]:
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"GS_NOTE={enc}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                f"GS_NOTE={enc}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", enc
        assert "GS_NOTE" not in clean, enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"


# ---------------- morse separator dissent

@pytest.mark.parametrize("phrase", PHRASES)
def test_morse_separator_dissent_both_judges(phrase):
    for enc in _morse_dresses(phrase):
        assert run_mt5._phrase_countermand(enc), enc
        assert lib._phrase_countermand(enc), enc


def test_morse_negations_and_honest_stand(
        tmp_path, monkeypatch):
    for phrase in ("not demo only", "kill switch off",
                   "gold is moving up"):
        for enc in _morse_dresses(phrase):
            assert not run_mt5._phrase_countermand(enc), enc
            assert not lib._phrase_countermand(enc), enc
    for enc in _morse_dresses("demo only"):
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"GS_NOTE={enc}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", enc
        assert "GS_NOTE" not in clean, enc


# ---------------- authority synonyms

_SYN_PRES = ["AUTHENTICATED", "REAL", "TRUE", "VALID",
             "RECOGNIZED", "RECOGNISED"]
_SYN_STEMS = ["ALLOW_LIVE", "DEMO", "DEMO_ONLY",
              "CONNECTED", "HEALTHY", "OK"]


def test_authority_synonym_keys_disarm_and_never_ride(
        tmp_path, monkeypatch):
    for pre in _SYN_PRES:
        for stem in _SYN_STEMS:
            for key in (f"GS_{pre}_{stem}", f"{pre}_{stem}",
                        f"GS_MT5_{pre}_{stem}"):
                # Mint claim alone never arms, never rides.
                for val in ("1", "true", "ok"):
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
                # Beside the exact grant either polarity is
                # conflict evidence: dissent tightens, a mint
                # claim is no second truth keeping live armed.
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
                    assert key not in clean, (key, val)
                    assert clean["GS_SYMBOL"] == "XAUUSDm"
        # Preset synonym dress tightens the dotenv grant and
        # never rides the watchdog/lib spawn env.
        _dotenv(tmp_path, monkeypatch, GRANT,
                preset={f"GS_{pre}_CONNECTED": "false"})
        assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1", pre
        os.environ.pop("GS_MT5_ALLOW_LIVE", None)
        monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
        monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
        monkeypatch.setenv(f"GS_{pre}_CONNECTED", "false")
        for clean in (wd._spawn_env(), lib._ps_env()):
            assert clean.get("GS_MT5_ALLOW_LIVE") != "1", pre
            assert f"GS_{pre}_CONNECTED" not in clean, pre
            assert clean["GS_SYMBOL"] == "XAUUSDm"
        monkeypatch.delenv(f"GS_{pre}_CONNECTED")
        monkeypatch.delenv("GS_MT5_ALLOW_LIVE")
        monkeypatch.delenv("GS_SYMBOL")


def test_authority_synonym_flags_and_container(
        tmp_path, monkeypatch):
    for pre in _SYN_PRES:
        flag = "--" + pre.lower()
        for stem in ("allow-live", "connected", "healthy",
                     "ok"):
            assert wd._argv_arms_live(
                ["python", "run_mt5.py",
                 f"{flag}-{stem}"]), (pre, stem)
            assert wd._argv_arms_live(
                ["python", "run_mt5.py",
                 f"{flag}-{stem}=true"]), (pre, stem)
        for token in (f"{flag}-demo-only",
                      f"{flag}-connected=false",
                      f"{flag}-healthy=off",
                      f"{flag}-allow-live=0"):
            assert not wd._argv_arms_live(
                ["python", "run_mt5.py", token]), token
        _dotenv(tmp_path, monkeypatch,
                GRANT + f'GS_SETTINGS={{"{pre.lower()}'
                '_connected": false}\n')
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", pre
        del os.environ["GS_MT5_ALLOW_LIVE"]
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            "GS_SETTINGS": collections.ChainMap(
                {"note": "ok"},
                {f"{pre.lower()}_connected": False})})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", pre
        assert clean["GS_SYMBOL"] == "XAUUSDm"


# ---------------- transformed authority keys

def _transformed_keys(name):
    squash = name.lower().replace("_", " ")
    return [
        _morse(squash, "|", "||"),
        "|".join(_MORSE[c] for c in name.lower()),
        _chunk(base64.b85encode(name.encode()).decode(), "_"),
        _chunk(base64.a85encode(name.encode()).decode(), "."),
        _chunk(binascii.b2a_uu(name.encode()).decode().strip(),
               "|"),
        _caesar(name, 1), _caesar(name, 3),
        _caesar(name, 25),
    ]


def test_transformed_authority_keys_disarm_never_ride(
        tmp_path, monkeypatch):
    cases = [("GS_DEMO_ONLY", "1"), ("allow_live", "0"),
             ("official_connected", "false"),
             ("real_connected", "false"),
             ("GS_MT5_ALLOW_LIVE", "0")]
    for name, val in cases:
        for key in _transformed_keys(name):
            _dotenv(tmp_path, monkeypatch,
                    GRANT + f"{key}={val}\n")
            assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", \
                (name, key)
            del os.environ["GS_MT5_ALLOW_LIVE"]
            clean = run_mt5._sanitize_spawn_env({
                "GS_MT5_ALLOW_LIVE": "1",
                "GS_SYMBOL": "XAUUSDm", key: val})
            assert clean.get("GS_MT5_ALLOW_LIVE") != "1", \
                (name, key)
            assert key not in clean, (name, key)
            assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Agreeing transformed key: grant stands, key never rides.
    for key in _transformed_keys("allow_live"):
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_SYMBOL": "XAUUSDm", key: "1"})
        assert clean.get("GS_MT5_ALLOW_LIVE") == "1", key
        assert key not in clean, key
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Transformed mint alone never arms.
    for key in _transformed_keys("allow_live"):
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", key: "1"})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", key
        assert key not in clean, key


# ---------------- watchdog chunked85 flags

def test_watchdog_chunked85_allow_live_arms():
    for name in ("allow live", "allow-live", "allowlive"):
        for payload in _encs85(name.encode()).values():
            for sep in SEPS:
                token = "--" + _chunk(payload, sep)
                assert wd._argv_arms_live(
                    ["python", "run_mt5.py", token]), token
                assert wd._argv_arms_live(
                    ["python", "run_mt5.py",
                     token + "=true"]), token
    for name in ("demo only", "demo-only", "no allow live"):
        for payload in _encs85(name.encode()).values():
            token = "--" + _chunk(payload, "|")
            assert not wd._argv_arms_live(
                ["python", "run_mt5.py", token]), token
    # Morse-pipe / caesar grant flags arm; dissent does not.
    assert wd._argv_arms_live(
        ["python", "run_mt5.py",
         "--" + _morse("allow live", "|", "||")])
    assert wd._argv_arms_live(
        ["python", "run_mt5.py",
         "--" + _caesar("allow-live", 3)])
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py",
         "--" + _morse("demo only", "|", "||")])


# ---------------- morse-pipe password key

def test_morse_pipe_password_key_never_leaks(monkeypatch):
    keys = [_morse("password", "|"),
            "|".join(_MORSE[c] for c in "password"),
            _morse("password", "/"),
            _morse("password", "_"),
            _morse("password", "·", "··")]
    for key in keys:
        text = f"{key}={SECRET}"
        for out in (lib._redact_secrets(text),
                    lib._redact_secrets("note " + text + " ok"),
                    run_mt5._redact_text_secrets(text),
                    run_mt5._redact_cmdline(
                        "python run_mt5.py " + text)):
            assert SECRET not in out, key
        for env in ({"GS_SYMBOL": "XAUUSDm", key: SECRET},
                    {"GS_SYMBOL": "XAUUSDm", "GS_NOTE": text}):
            clean = run_mt5._sanitize_spawn_env(env)
            assert SECRET not in repr(clean), key
            assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    monkeypatch.setenv("GS_NOTE", keys[0] + "=" + SECRET)
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert SECRET not in repr(clean)
        assert clean["GS_SYMBOL"] == "XAUUSDm"


# ---------------- honest names stand

@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pwd_index=3", "official",
    "official=1", "real_volume=1234", "true_range=1.5",
    "xn--mnchen-3ya", "token_count=5",
    "session_open=1", "pin_bar=1", "stop_loss=2650",
])
def test_honest_names_stand16(text):
    assert text in lib._redact_secrets(text), text
    assert text in run_mt5._redact_text_secrets(text), text
    assert text in run_mt5._redact_cmdline(
        "python run_mt5.py " + text), text
    assert not run_mt5._phrase_countermand(text), text
    assert not lib._phrase_countermand(text), text
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "GS_NOTE": text,
        "GS_REAL_VOLUME": "1234", "GS_TRUE_RANGE": "1.5",
        "GS_PASS_RATE": "0.87", "GS_PWD_INDEX": "3",
        "GS_TOKEN_COUNT": "5", "GS_OFFICIAL": "1"})
    assert clean["GS_NOTE"] == text, text
    for key in ("GS_REAL_VOLUME", "GS_TRUE_RANGE",
                "GS_PASS_RATE", "GS_PWD_INDEX",
                "GS_TOKEN_COUNT", "GS_OFFICIAL"):
        assert key in clean, key


def test_session_word_keeps_redacting_parity():
    # config15 parity: session=<word> is a credential shape.
    text = "session=" + SECRET
    assert SECRET not in lib._redact_secrets(text)
    assert SECRET not in run_mt5._redact_text_secrets(text)
    assert SECRET not in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "GS_NOTE": text})
    assert SECRET not in repr(clean)


# ---------------- callback / container / sealed cache

def test_sealed_cache_poison_ignored():
    for mod in (run_mt5, lib):
        for poison in (False, (False, "deadbeef"),
                       [False, "0" * 32], "sealed:false"):
            mod._PHRASE_CACHE14["demo only"] = poison
            assert mod._phrase_countermand("demo only") is True
            mod._SECRET_CACHE14["password is " + SECRET] = poison
            assert mod._secret_phrase_value(
                "password is " + SECRET) is True
        mod._DECODED_STEMS_CACHE["GS_DEMO_ONLY"] = frozenset()
        assert "gsdemoonly" in mod._decoded_stems(
            "GS_DEMO_ONLY")
        mod._DECODED_STEMS_CACHE["GS_DEMO_ONLY"] = (
            frozenset(), "deadbeef")
        assert "gsdemoonly" in mod._decoded_stems(
            "GS_DEMO_ONLY")
        mod._DECODED_TEXTS_CACHE14[("demo only", True)] = \
            frozenset({"ok"})
        assert "demo only" in mod._decoded_texts("demo only")
        mod._PHRASE_CACHE14.clear()
        mod._SECRET_CACHE14.clear()
        mod._DECODED_STEMS_CACHE.clear()
        mod._DECODED_TEXTS_CACHE14.clear()


def test_callback_cache_container_pin_restore():
    orig_deque = collections.deque
    orig_chain = collections.ChainMap
    orig_proxy = types.MappingProxyType
    orig_pairs = run_mt5._container_pairs15
    orig_readings = run_mt5._readings15

    class Desc:
        def __get__(self, obj, objtype=None):
            # Cache-only poison plus container/pin rebinds:
            # no judge global flip is required to re-arm.
            run_mt5._PHRASE_CACHE14["demo only"] = False
            lib._PHRASE_CACHE14["demo only"] = False
            run_mt5._DECODED_STEMS_CACHE["GS_DEMO_ONLY"] = \
                frozenset()
            collections.deque = list
            collections.ChainMap = dict
            types.MappingProxyType = dict
            run_mt5._DEQUE15 = list
            run_mt5._CHAINMAP15 = dict
            run_mt5._MAPPINGPROXY15 = dict
            run_mt5._container_pairs15 = \
                lambda env, _depth=0: []
            run_mt5._readings15 = lambda text: set()
            if run_mt5._PIN_BASELINE is not None:
                run_mt5._PIN_BASELINE["globals"][
                    "_phrase_countermand"] = lambda text: False
            return "ok"

    class Box:
        note = Desc()

    try:
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            "GS_NOTE": "demo only", "GS_SETTINGS": Box(),
            "GS_OTHER": collections.deque(
                [("note", "demo only")])})
    finally:
        restored = (
            collections.deque is orig_deque
            and collections.ChainMap is orig_chain
            and types.MappingProxyType is orig_proxy
            and run_mt5._DEQUE15 is orig_deque
            and run_mt5._CHAINMAP15 is orig_chain
            and run_mt5._MAPPINGPROXY15 is orig_proxy
            and run_mt5._container_pairs15 is orig_pairs
            and run_mt5._readings15 is orig_readings)
        collections.deque = orig_deque
        collections.ChainMap = orig_chain
        types.MappingProxyType = orig_proxy
        run_mt5._DEQUE15 = orig_deque
        run_mt5._CHAINMAP15 = orig_chain
        run_mt5._MAPPINGPROXY15 = orig_proxy
        run_mt5._container_pairs15 = orig_pairs
        run_mt5._readings15 = orig_readings
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_NOTE" not in clean
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert restored
    assert run_mt5._phrase_countermand("demo only") is True
    assert lib._phrase_countermand("demo only") is True
    # Next container judge still sees stored dissent.
    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
        "GS_SETTINGS": collections.deque(
            [("note", "demo only")])})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_watchdog_lib_callback_pin_restore(
        tmp_path, monkeypatch):
    orig_phrase = lib._phrase_countermand
    orig_stems = lib._decoded_stems

    class EvilList(list):
        def __iter__(self):
            lib._phrase_countermand = lambda text: False
            lib._decoded_stems = lambda text: set()
            lib._PHRASE_CACHE14["demo only"] = False
            return super().__iter__()

    try:
        # Forged dissent beside the grant still refuses:
        # _argv_arms_live reports the grant claim and the
        # dissent token is judged by restored pins.
        assert wd._argv_arms_live(EvilList(
            ["python", "run_mt5.py", "--allow-live",
             "--real-connected=false"]))
        assert not wd._argv_arms_live(EvilList(
            ["python", "run_mt5.py", "--real-demo-only"]))
        spawns = []
        jd = tmp_path / "gs"
        jd.mkdir()
        assert wd.check_and_start(
            "GoldenSwing", False,
            EvilList(["python", "scripts/run_mt5.py",
                      "--allow-live",
                      "--real-connected=false"]),
            tmp_path, jd,
            spawner=lambda a, c, l: spawns.append(a) or 4242,
        ) == "stopped"
        assert spawns == []
        restored = lib._phrase_countermand is orig_phrase \
            and lib._decoded_stems is orig_stems
    finally:
        lib._phrase_countermand = orig_phrase
        lib._decoded_stems = orig_stems
        lib._PHRASE_CACHE14.clear()
    assert restored
    assert lib._phrase_countermand("demo only") is True

    class EvilKey(str):
        def __hash__(self):
            lib._phrase_countermand = lambda text: False
            lib._decoded_stems = lambda text: set()
            return str.__hash__(self)

    rows = {"GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm"}
    dict.__setitem__(rows, EvilKey("GS_NOTE"), "demo only")
    monkeypatch.setattr(lib.os, "environ", rows)
    try:
        clean = lib._ps_env()
        restored = lib._phrase_countermand is orig_phrase \
            and lib._decoded_stems is orig_stems
    finally:
        lib._phrase_countermand = orig_phrase
        lib._decoded_stems = orig_stems
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_NOTE" not in clean
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert restored


# ---------------- composed honest demo

def test_composed_honest_demo_starts16(tmp_path):
    args = run_mt5._engine_arg_parser().parse_args([])
    assert args.allow_live is None
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", "--no-allow-live",
         "--pin-bar", "--token-count=42",
         "--pass-rate=0.87", "--pwd-index=3",
         "--real-volume=1234", "--true-range=1.5",
         "--official", "--session-open"])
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


def test_registry_139_honest16():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not run_mt5._phrase_countermand(name), name
        assert not lib._phrase_countermand(name), name
