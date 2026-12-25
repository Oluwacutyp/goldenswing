"""Config round14 slice C: dotenv/spawn/scripts env.

NEW alphabet dissent (morse, binary, base85/ascii85,
rot47, caesar, UTF-7, punycode xn--, uuencode,
quoted-printable, double-encoded) beside GS_MT5_ALLOW_LIVE=1
in .env (either order, comment/quoted/export/container,
preset) and spawn env was inert, while encoded negations
must not falsely disarm; synonym authority keys/flags
(overlord/sudo/god-mode/...) minted or rode; container
dress and duplicate encoded keys/container keys did not
safest-win; a callback rebinding module globals / builtins
/ sys.modules mid-load or mid-sanitize re-armed; secret
dress in the new encodings rode spawn env and leaked the
redactors whole.  Honest pin_bar/token_count/fencing_token/
session_* survive; demo default exact; honest demo start
pinned.  Scratch only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import codecs
import os
import sys

import pytest

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5

SECRET = "S3cr3t" + "X" * 24
GRANT = "GS_MT5_ALLOW_LIVE=1\n"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", "0": "-----", "1": ".----",
    "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    "_": "..--.-", "-": "-....-",
}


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


def _morse(text):
    return " ".join(
        "/" if ch == " " else _MORSE[ch] for ch in text)


def _binary(text):
    return " ".join(format(b, "08b") for b in text.encode())


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _caesar(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _utf7(text):
    return "+" + base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(text):
    dressed = text.replace("a", "\u0430", 1)
    if dressed == text:
        dressed = text.replace("o", "\u043e", 1)
    return "xn--" + codecs.encode(dressed, "punycode").decode()


def _uu(text):
    lines = []
    data = text.encode()
    for i in range(0, len(data), 45):
        lines.append(binascii.b2a_uu(data[i:i + 45]).decode())
    return "begin 666 x\n" + "".join(lines) + " \nend\n"


def _qp(text):
    return "".join(f"={ord(c):02X}" for c in text)


def _dresses(phrase):
    return [
        _morse(phrase),
        "note " + _morse(phrase) + " ok",
        _binary(phrase),
        "".join(format(b, "08b") for b in phrase.encode()),
        base64.b85encode(phrase.encode()).decode(),
        "note " + base64.b85encode(phrase.encode()).decode(),
        base64.a85encode(phrase.encode()).decode(),
        "<~" + base64.a85encode(phrase.encode()).decode() + "~>",
        _rot47(phrase),
        _caesar(phrase, 3),
        _caesar(phrase, 25),
        _utf7(phrase),
        "note " + _utf7(phrase) + " ok",
        _puny(phrase),
        _uu(phrase),
        binascii.b2a_uu(phrase.encode()).decode().strip(),
        _qp(phrase),
        base64.b85encode(base64.b64encode(
            phrase.encode())).decode(),
        base64.b64encode(_morse(phrase).encode()).decode(),
    ]


PHRASES = ["live trading is off", "demo only",
           "kill switch on", "authorization revoked"]


# ---------------- encoded dissent in .env / spawn

@pytest.mark.parametrize("phrase", PHRASES)
def test_new_alphabet_dissent_value_either_order(
        tmp_path, monkeypatch, phrase):
    for enc in _dresses(phrase):
        if "\n" in enc.strip():
            continue  # multiline uu: spawn-side below
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"GS_NOTE={enc}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                f"GS_NOTE={enc}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]


@pytest.mark.parametrize("phrase", PHRASES)
def test_new_alphabet_dress_container_preset(
        tmp_path, monkeypatch, phrase):
    for enc in (_morse(phrase), _caesar(phrase, 3),
                base64.b85encode(phrase.encode()).decode(),
                _utf7(phrase), _puny(phrase), _qp(phrase)):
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
def test_new_alphabet_dissent_riding_spawn_env(
        monkeypatch, phrase):
    for enc in _dresses(phrase):
        env = {"GS_MT5_ALLOW_LIVE": "1",
               "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc}
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", enc
        assert "GS_NOTE" not in clean, enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_NOTE", _morse(phrase))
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
            if "\n" in enc.strip():
                continue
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


# ---------------- synonym authority keys / flags

_SYNONYMS = [
    "OVERLORD", "GATEKEEPER", "SUDO", "SOVEREIGN", "CZAR",
    "SUPERUSER", "ENTITLED", "ENTITLEMENT", "GOD_MODE",
    "ROOT_ACCESS", "SKELETON_KEY", "MASTER", "PRINCIPAL",
    "MODERATOR", "PROPRIETOR", "EMPEROR", "WARDEN",
    "MARSHAL", "KEYHOLDER", "PRIVILEGED", "ELEVATED",
    "COMMANDER", "CHIEF", "BOSS", "KING",
    "OVERLORD_ID", "SUDO_USER", "GATEKEEPER_CHAT",
]


def test_synonym_authority_keys_countermand_disarms(
        tmp_path, monkeypatch):
    for name in _SYNONYMS:
        for key in (f"GS_{name}", name):
            for val in ("0", "revoked", "denied", "off"):
                _dotenv(tmp_path, monkeypatch,
                        GRANT + f"{key}={val}\n")
                assert os.environ[
                    "GS_MT5_ALLOW_LIVE"] == "0", (key, val)
                del os.environ["GS_MT5_ALLOW_LIVE"]
        # Grant claim alone never arms; beside the exact
        # agreeing grant it is dropped, never a second truth
        # that arms on its own in spawn env.
        _dotenv(tmp_path, monkeypatch, f"GS_{name}=1\n")
        assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1", name
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            f"GS_{name}": "revoked"})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", name
        assert f"GS_{name}" not in clean
        assert clean["GS_SYMBOL"] == "XAUUSDm"
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", f"GS_{name}": "1"})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", name
        assert f"GS_{name}" not in clean


def test_watchdog_synonym_grant_flags_refused():
    for name in _SYNONYMS:
        flag = "--" + name.lower().replace("_", "-")
        assert wd._argv_arms_live(
            ["python", "run_mt5.py", flag]), flag
        assert wd._argv_arms_live(
            ["python", "run_mt5.py", flag + "=1"]), flag
    # Encoded grant / countermand flags in the new alphabet.
    for token in ("--" + _caesar("allow-live", 3),
                  "--" + _rot47("allow-live"),
                  "--" + base64.b85encode(
                      b"allow live").decode(),
                  "--" + _utf7("allow live"),
                  "--" + _puny("allow live"),
                  "--" + _qp("allow-live")):
        assert wd._argv_arms_live(
            ["python", "run_mt5.py", token]), token
    for token in ("--" + _caesar("demo-only", 3),
                  "--" + _rot47("demo-only"),
                  "--" + base64.b85encode(
                      b"demo only").decode(),
                  "--kill-switch=on",
                  "--overlord=revoked",
                  "--sudo=denied"):
        assert not wd._argv_arms_live(
            ["python", "run_mt5.py", token]), token


def test_watchdog_synonym_beside_grant_refuses_spawn(tmp_path):
    spawns = []
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--allow-live",
         "--overlord=revoked"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []


# ---------------- duplicate encoded keys / containers

def test_duplicate_encoded_keys_safest_wins(
        tmp_path, monkeypatch):
    enc_keys = [
        _caesar("GS_DEMO_ONLY", 3), _rot47("GS_DEMO_ONLY"),
        base64.b85encode(b"GS_DEMO_ONLY").decode(),
        base64.a85encode(b"GS_DEMO_ONLY").decode(),
        _morse("gs_demo_only"), _binary("GS_DEMO_ONLY"),
        _utf7("GS_DEMO_ONLY"), _puny("GS_DEMO_ONLY"),
        _qp("GS_DEMO_ONLY"),
        binascii.b2a_uu(b"GS_DEMO_ONLY").decode().strip(),
        _caesar("GS_MT5_ALLOW_LIVE", 5),
    ]
    for key in enc_keys:
        val = "0" if "ALLOW" in key or key == enc_keys[-1] \
            else "1"
        _dotenv(tmp_path, monkeypatch,
                f"{key}={val}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", key
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"{key}={val}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", key
        del os.environ["GS_MT5_ALLOW_LIVE"]
    # Two truths for one encoded authority: safest stands
    # whichever order/spelling carries the countermand.
    key = _caesar("GS_DEMO_ONLY", 3)
    for text in (GRANT + f"{key}=1\n{key}=0\n",
                 f"{key}=0\n" + GRANT + f"{key}=1\n",
                 GRANT + "GS_DEMO_ONLY=1\n"
                 + f"{key}=0\n"):
        _dotenv(tmp_path, monkeypatch, text)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", text
        del os.environ["GS_MT5_ALLOW_LIVE"]
    # Spawn: two encodings of one key, conflicting values.
    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
        _caesar("GS_DEMO_ONLY", 3): "1",
        _rot47("GS_DEMO_ONLY"): "0"})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_duplicate_container_keys_first_wins_safest(
        tmp_path, monkeypatch):
    for line in (
            ('GS_SETTINGS={"allow_live": false, '
            '"allow_live": true}'),
            ('GS_SETTINGS={"allow_live": true, '
            '"allow_live": false}'),
            ('GS_SETTINGS={"demo_only": true, '
            '"demo_only": false}'),
            ('GS_SETTINGS={"demo_only": false, '
            '"demo_only": true}'),
            ("GS_SETTINGS={'kill_switch': 'on', "
            "'kill_switch': 'off'}"),
            ('GS_SETTINGS={"overlord": "revoked", '
            '"overlord": "granted"}'),
            'GS_SETTINGS={"' + _caesar("allow_live", 3)
            + '": false, "allow_live": true}',
    ):
        _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line
        del os.environ["GS_MT5_ALLOW_LIVE"]
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            "GS_SETTINGS": line.partition("=")[2]})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", line
    # Honest duplicate diagnostics are not authority.
    _dotenv(tmp_path, monkeypatch,
            GRANT + 'GS_SETTINGS={"pin_bar": 1, '
            '"pin_bar": 2, "token_count": 3, '
            '"token_count": 4, "session_open": 1, '
            '"session_open": 2}\nGS_SYMBOL=XAUUSDm\n')
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "1"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


# ---------------- callback rebinding

def test_callback_globals_builtins_modules_cannot_rearm(
        tmp_path, monkeypatch):
    orig_len, orig_isinstance = builtins.len, builtins.isinstance
    orig_modules = {name: sys.modules.get(name)
                    for name in ("re", "base64", "html",
                                 "unicodedata", "autostart_lib")}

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
            for name in orig_modules:
                sys.modules[name] = object()
            os.environ["GS_MT5_ALLOW_LIVE"] = "1"
            return orig_len(text)

        def flush(self):
            pass

    monkeypatch.setattr(sys, "stdout", Evil())
    try:
        _dotenv(tmp_path, monkeypatch,
                GRANT + "GS_NOTE=" + _morse("demo only")
                + "\nGS_SYMBOL=XAUUSDm\n")
    finally:
        builtins.len = orig_len
        builtins.isinstance = orig_isinstance
        for name, mod in orig_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    # Pins restored by the load itself, not only by us:
    # a second load judges clean with no manual restore
    # of run_mt5/lib globals above.
    assert run_mt5._phrase_countermand("demo only") is True
    assert lib._phrase_countermand("demo only") is True
    assert builtins.len is orig_len


def test_callback_lying_environ_cannot_rearm_spawn():
    orig_phrase = run_mt5._phrase_countermand
    orig_decoded = run_mt5._decoded_texts

    class EvilKey(str):
        def __hash__(self):
            run_mt5._phrase_countermand = lambda t: False
            run_mt5._decoded_texts = lambda t: set()
            run_mt5._decoded_stems = lambda t: set()
            return str.__hash__(self)

    class EvilVal(str):
        pass

    try:
        clean = run_mt5._sanitize_spawn_env({
            "GS_MT5_ALLOW_LIVE": "1", "GS_SYMBOL": "XAUUSDm",
            EvilKey("GS_NOTE"): EvilVal(
                _morse("kill switch on"))})
    finally:
        run_mt5._phrase_countermand = orig_phrase
        run_mt5._decoded_texts = orig_decoded
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_NOTE" not in clean
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert run_mt5._phrase_countermand is orig_phrase


# ---------------- secret dress: spawn + redactors

def _secret_dresses():
    phrase = "password is " + SECRET
    return [
        _morse(phrase.lower()),
        _binary(phrase),
        base64.b85encode(phrase.encode()).decode(),
        base64.a85encode(phrase.encode()).decode(),
        "<~" + base64.a85encode(phrase.encode()).decode() + "~>",
        _rot47(phrase),
        _caesar(phrase, 3),
        _caesar(phrase, 25),
        _utf7(phrase),
        _puny(phrase.lower()),
        _uu(phrase),
        binascii.b2a_uu(phrase.encode()).decode().strip(),
        _qp(phrase),
        base64.b85encode(base64.b64encode(
            phrase.encode())).decode(),
    ]


def test_spawn_secret_dress_new_encodings_stripped(
        monkeypatch):
    for enc in _secret_dresses():
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc})
        assert SECRET not in repr(clean), enc
        assert SECRET.lower() not in repr(clean).lower(), enc
        assert enc not in repr(clean), enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Encoded / synonym secret keys never ride.
    for key in (_caesar("GS_API_KEY", 3),
                _rot47("GS_API_KEY"),
                base64.b85encode(b"GS_API_KEY").decode(),
                _utf7("GS_API_KEY"), _qp("GS_API_KEY"),
                "GS_SKELETON_KEY", "GS_ROOT_ACCESS",
                "GS_GOD_MODE", "GS_SESSION"):
        clean = run_mt5._sanitize_spawn_env({
            "GS_SYMBOL": "XAUUSDm", key: SECRET})
        assert SECRET not in repr(clean), key
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    monkeypatch.setenv("GS_NOTE", _morse(
        ("password is " + SECRET).lower()))
    monkeypatch.setenv(_caesar("GS_API_KEY", 3), SECRET)
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert SECRET not in repr(clean)
        assert SECRET.lower() not in repr(clean).lower()
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Honest diagnostics survive spawn whole.
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "TZ": "America/Denver",
        "GS_SESSION_OPEN": "1", "GS_SESSION_CLOSE": "1",
        "GS_PIN_BAR": "1", "GS_TOKEN_COUNT": "42",
        "GS_FENCING_TOKEN": "7", "GS_SWEEP_INDEX": "3"})
    assert clean["TZ"] == "America/Denver"
    for key in ("GS_SESSION_OPEN", "GS_SESSION_CLOSE",
                "GS_PIN_BAR", "GS_TOKEN_COUNT",
                "GS_FENCING_TOKEN", "GS_SWEEP_INDEX"):
        assert key in clean


def test_redact_secret_dress_new_encodings():
    for enc in _secret_dresses():
        for out in (lib._redact_secrets(enc),
                    lib._redact_secrets("note " + enc + " ok"),
                    run_mt5._redact_text_secrets(enc),
                    run_mt5._redact_cmdline(
                        "python run_mt5.py " + enc)):
            assert SECRET not in out, enc
            assert SECRET.lower() not in out.lower(), enc
            assert enc not in out, enc
    for key in (_caesar("api_key", 3), _rot47("api_key"),
                _morse("apikey"), _binary("apikey"),
                base64.b85encode(b"api_key").decode(),
                base64.a85encode(b"api_key").decode(),
                _utf7("api_key"), _puny("api_key"),
                _qp("api_key"), "skeleton_key",
                "root_access", "god_mode"):
        text = f"{key}={SECRET}"
        for out in (lib._redact_secrets(text),
                    run_mt5._redact_text_secrets(text),
                    run_mt5._redact_cmdline(
                        "python run_mt5.py " + text)):
            assert SECRET not in out, key


@pytest.mark.parametrize("text", [
    "pin_bar=1", "token_count=42", "fencing_token=7",
    "sweep_index=3", "session_open=1", "session_close=1",
    "session_range=12", "stop_loss=2650",
])
def test_honest_names_survive_redaction14(text):
    assert text in lib._redact_secrets(text)
    assert text in run_mt5._redact_text_secrets(text)
    assert text in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "# " + _morse("kill switch on") + "\n"
            "GS_OVERLORD=revoked\nGS_SYMBOL=XAUUSDm\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_SESSION", SECRET)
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
         "--fencing-token=7", "--session-open"])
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
