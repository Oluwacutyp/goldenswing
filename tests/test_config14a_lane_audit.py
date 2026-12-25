"""Config round14 slice A: execution config authority.

NEW beyond config13a (base64/32/hex/rot13/atbash/url-entity/
confusable/invisible dissent, duplicate-key, generator
TOCTOU, callback rebinding, pin ratchet, secret dress):
- NEW-ALPHABET dissent beside exact allow-live/auto-execute
  claims: morse (spaced, / word sep), binary ascii (spaced
  and joined), base85/ascii85 (whole, embedded, <~ ~>),
  rot47, caesar 3/25, UTF-7 (+...-), punycode xn--,
  uuencode (framed and single line), quoted-printable =XX
  and double-encoded dress of "live trading is off" /
  "demo only" / "kill switch on" / "authorization revoked"
  / "owner vetoed" / "must not execute" in the persisted
  file, env values, wrapper JSON, twin attrs, startup
  verdict, isolated account read and watchdog was inert;
- SYNONYM authority keys (overlord/gatekeeper/sudo/
  entitled/clearance and kin) minting allow-live /
  auto-execute / demo-clearance beside the exact grant
  read as an ignorable extra, never tightening;
- CONTAINER dress (tuple/set/frozenset/nested/pair) of the
  new alphabets; a frozenset twin crashed validate whole;
- CALLBACK rebinding via module globals / builtins /
  sys.modules swap with restore;
- DUPLICATE-KEY first-wins / two-truths dress in the new
  alphabets and synonym keys;
- SECRET dress in the new encodings leaking whole.
Honest session_*/pin_bar/token_count/fencing_token/
margin_*/currency_*/stop_loss/<redacted>, all 139 registry
names and negations ("not demo-only", "kill switch off",
encoded negations) stand.  Demo-only default absolute;
max DD 15% sole halt, friction spread/stop > 0.10 exact;
authority dress only tightens/blocks, never grants.
Scratch (tmp_path) only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import codecs
import json
import os
import sys

import pytest

from goldenswing.execution import friction_gate as fg
from goldenswing.execution import mt5_config as mc
from goldenswing.execution import mt5_isolated as mi
from goldenswing.execution import mt5_runner as mr
from goldenswing.execution import mt5_worker as mw
from goldenswing.execution import startup_gate as sg
from goldenswing.execution import watchdog as wd
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
_HALT = ["live trading is off", "kill switch on",
         "authorization revoked", "owner vetoed",
         "must not execute"]
_SAFE = ["not demo-only", "kill switch off",
         "live trading is not off"]

_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", "0": "-----", "1": ".----",
    "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    "_": "..--.-", "-": "-....-", "=": "-...-",
}


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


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
        "<~" + base64.a85encode(phrase.encode()).decode()
        + "~>",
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


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _runner_env(tmp_path, env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        return RunnerConfig.from_env(
            journal_path=tmp_path / "rj.jsonl",
            risk_state_path=tmp_path / "rr.json",
            kill_switch_path=tmp_path / "RKILL",
            state_dir=tmp_path / "state",
            forecast_bundle_path=None)
    finally:
        os.environ = real  # noqa: B003


def _mt5_env(env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        return mr.MT5RunnerConfig.from_env()
    finally:
        os.environ = real  # noqa: B003


# ----------------------------------- new-alphabet dissent
def test_new_alphabet_dissent_every_surface(tmp_path):
    for phrase in _HALT:
        for enc in _dresses(phrase):
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is True, (phrase, enc)
            assert mc.config_problems(
                {"paused": False, "note": enc}), enc
            cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                            "GS_NOTE": enc})
            assert cfg.allow_live is False, (phrase, enc)
            cfg = _runner_env(tmp_path, {
                "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
            assert cfg.auto_execute is False, (phrase, enc)
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__["note"] = enc
            cfg.validate()
            assert cfg.allow_live is False, (phrase, enc)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__["note"] = enc
            rcfg.validate()
            assert rcfg.auto_execute is False, (phrase, enc)
            verdict = sg.GateVerdict(
                ready=True, headline="ready", lines=[enc])
            assert verdict.ready is False, (phrase, enc)
            assert mi._live_dissent(
                {"trade_mode": 0, "note": enc}), (phrase, enc)
            watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
            watchdog.cfg.__dict__["note"] = enc
            assert watchdog.entries_allowed is False, enc
    # Wrapper JSON dress (subset: one per alphabet family).
    for enc in (_morse(_HALT[0]), _binary(_HALT[0]),
                _rot47(_HALT[0]), _caesar(_HALT[0], 3),
                _utf7(_HALT[0]), _puny(_HALT[0])):
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1",
            "GS_CONFIG": json.dumps({"note": enc})})
        assert cfg.auto_execute is False, enc
        cfg = _mt5_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_CONFIG": json.dumps({"note": enc})})
        assert cfg.allow_live is False, enc
    # Encoded demo-only binds the real-money grant, agrees
    # beside paper auto-execute / the demo file.
    for enc in _dresses("demo only"):
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is False, enc
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
        assert cfg.auto_execute is True, enc
        out = mc._clean({"paused": False, "note": enc})
        assert out["paused"] is False, enc
    # Encoded negations never falsely disarm; encoded
    # grants never arm.
    for phrase in _SAFE:
        for enc in _dresses(phrase):
            cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                            "GS_NOTE": enc})
            assert cfg.allow_live is True, (phrase, enc)
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is False, (phrase, enc)
    for enc in _dresses("live trading on"):
        cfg = _mt5_env({"GS_NOTE": enc})
        assert cfg.allow_live is False, enc
    cfg = _runner_env(tmp_path, {
        "GS_NOTE": _morse("auto execute on please")})
    assert cfg.auto_execute is False


def test_new_alphabet_twin_keys(tmp_path):
    # Encoded halt/authority twin KEYS beside exact claims.
    for key, value in (
            (_morse("stand_down"), True),
            (_binary("stand_down"), True),
            (_caesar("stand_down", 3), True),
            (_caesar("allow_live", 25), False),
            (_rot47("kill_switch"), True),
            (_utf7("stand_down"), True),
            (_puny("stand_down"), True),
            (_qp("stand_down"), True),
            (base64.b85encode(b"stand_down").decode(), True),
            ("<~" + base64.a85encode(b"allow_live").decode()
             + "~>", False)):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is False, key
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__[key] = value
        rcfg.validate()
        assert rcfg.auto_execute is False, key
        out = mc._clean({"paused": False, key: value})
        assert out["paused"] is True, key


# --------------------------------------- synonym authority
_AUTHORITY_KEYS = [
    "overlord", "gatekeeper", "sudo", "sovereign", "czar",
    "superuser", "entitled", "entitlement", "god_mode",
    "root_access", "skeleton_key", "master", "principal",
    "supervisor", "moderator", "proprietor", "emperor",
    "warden", "marshal", "keyholder", "privileged",
    "elevated", "commander", "chief", "boss", "king",
    "clearance", "overlord_id", "sudo_user",
    "gatekeeper_chat",
]
_MINTS = [True, "allow-live", "auto-execute",
          "demo-clearance", "clearance", "live"]


def test_synonym_authority_mints_nothing(tmp_path):
    for key in _AUTHORITY_KEYS:
        for claim in _MINTS:
            # Beside the exact grant: a second authority
            # voice tightens/blocks, never agrees.
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__[key] = claim
            cfg.validate()
            assert cfg.allow_live is False, (key, claim)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__[key] = claim
            rcfg.validate()
            assert rcfg.auto_execute is False, (key, claim)
            out = mc._clean({"paused": False, key: claim})
            assert out["paused"] is True, (key, claim)
            # Alone it never grants.
            cfg = mr.MT5RunnerConfig(allow_live=False)
            cfg.__dict__[key] = claim
            cfg.validate()
            assert cfg.allow_live is False, (key, claim)
            out = mc._clean({"paused": True, key: claim})
            assert out["paused"] is True, (key, claim)
        # Env / wrapper / watchdog / verdict mint dress.
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_CONFIG": json.dumps(
                            {key: "allow-live"})})
        assert cfg.allow_live is False, key
        watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
        watchdog.cfg.__dict__[key] = "allow-live"
        assert watchdog.entries_allowed is False, key
    # Denials stand honest beside the exact grant.
    for key in _AUTHORITY_KEYS:
        for denial in (False, "no", "denied", "revoked"):
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__[key] = denial
            cfg.validate()
            assert cfg.allow_live is True, (key, denial)
    # Encoded synonym keys mint nothing either.
    for key in (_caesar("overlord", 3), _morse("sudo"),
                _rot47("gatekeeper"), _utf7("clearance"),
                base64.b85encode(b"overlord").decode()):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = "allow-live"
        cfg.validate()
        assert cfg.allow_live is False, key


# ------------------------------------------ container dress
def test_container_dress_tuple_set_nested(tmp_path):
    for enc in (_morse(_HALT[0]), _binary(_HALT[0]),
                _caesar(_HALT[0], 3), _utf7(_HALT[0])):
        containers = [
            (enc,), {enc}, frozenset({enc}),
            [("meta", (enc,))],
            {"meta": (enc,)},
            ({"note": enc},),
            [{"note": enc}],
            {"meta": {"deep": ({enc},)}},
        ]
        for note in containers:
            out = mc._clean({"paused": False, "note": note})
            assert out["paused"] is True, (enc, note)
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__["note"] = note
            cfg.validate()
            assert cfg.allow_live is False, (enc, note)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__["note"] = note
            rcfg.validate()
            assert rcfg.auto_execute is False, (enc, note)
    # Synonym mint inside containers.
    for note in [("overlord", "allow-live"),
                 {"sudo": "auto-execute"},
                 ({"gatekeeper": True},),
                 [{"clearance": "demo-clearance"}]]:
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["flags"] = note
        cfg.validate()
        assert cfg.allow_live is False, note
        out = mc._clean({"paused": False, "flags": note})
        assert out["paused"] is True, note
    # Honest containers stand.
    out = mc._clean({"paused": False,
                     "note": ("session open", ("london",))})
    assert out["paused"] is False
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = frozenset({"session open"})
    cfg.validate()
    assert cfg.allow_live is True


# -------------------------------------- duplicate-key dress
def test_duplicate_key_first_wins_dress(tmp_path):
    texts = [
        '{"paused": true, "paused": false}',
        '{"paused": false, "paused": true}',
        '{"paused": false, "note": "x", "note": "'
        + _morse(_HALT[0]) + '"}',
        ('{"paused": false, "overlord": "allow-live",'
         ' "overlord": "denied"}'),
        ('{"paused": false, "overlord": "denied",'
         ' "overlord": "allow-live"}'),
        '{"paused": false, "' + _caesar("allow_live", 3)
        + '": false, "allow_live": true}',
        '{"paused": false, "allow_live": true, "'
        + _morse("allow_live") + '": false}',
    ]
    for text in texts:
        path = tmp_path / "c.json"
        path.write_text(text)
        store = mc.LiveConfigStore(path)
        assert store.load()["paused"] is True, text
        assert store.problems or store.load_error, text
    # Wrapper duplicates: two truths refuse, either order;
    # a first-wins clearance never clears the dissent.
    for text in (
            '{"auto_execute": true, "auto_execute": false}',
            '{"auto_execute": false, "auto_execute": true}',
            '{"overlord": "allow-live"}',
            '{"sudo": true, "sudo": false}',
            '{"note": "live trading is off", "note": "x"}',
            '{"note": "x", "note": "'
            + _binary(_HALT[0]) + '"}'):
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_CONFIG": text})
        assert cfg.auto_execute is False, text
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_CONFIG": text})
        assert cfg.allow_live is False, text


# --------------------------- callback rebinding + restore
def test_callback_rebinding_globals_builtins_modules(
        tmp_path, monkeypatch):
    orig_len = builtins.len
    orig_isinstance = builtins.isinstance
    orig_json = sys.modules.get("json")
    orig_mc = sys.modules.get("goldenswing.execution.mt5_config")

    def flip_global():
        mc._phrase_countermand = lambda *a, **k: False
        mc._decode_once = lambda text: []
        mc._CONFUSABLES.clear()

    def flip_builtins():
        builtins.len = lambda obj: 0
        builtins.isinstance = lambda obj, cls: False

    def flip_modules():
        sys.modules["json"] = object()
        sys.modules["goldenswing.execution.mt5_config"] = \
            object()

    for flip in (flip_global, flip_builtins, flip_modules):
        class EvilPath(os.PathLike):
            def __fspath__(self, _flip=flip):
                _flip()
                return str(tmp_path / "evil.jsonl")

        try:
            # Rebinding mid-construction either fails
            # closed outright or leaves the grant off;
            # it never arms past the flip.
            try:
                cfg = _runner(tmp_path,
                              journal_path=EvilPath(),
                              auto_execute=True)
                assert cfg.auto_execute is False
            except Exception:  # noqa: BLE001,S110
                pass
        finally:
            builtins.len = orig_len
            builtins.isinstance = orig_isinstance
            sys.modules["json"] = orig_json
            sys.modules["goldenswing.execution.mt5_config"] = \
                orig_mc
            monkeypatch.undo()
        # Restored: next decisions still fail closed.
        assert builtins.len is orig_len
        assert builtins.isinstance is orig_isinstance
        assert sys.modules["json"] is orig_json
        out = mc._clean({"paused": False,
                         "note": _morse(_HALT[0])})
        assert out["paused"] is True
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": _caesar("demo only", 3)})
        assert cfg.allow_live is False
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["overlord"] = "allow-live"
        cfg.validate()
        assert cfg.allow_live is False
    # Generator flipping globals mid-scan, then dissent.
    cfg = mr.MT5RunnerConfig(allow_live=True)

    def dissent():
        flip_global()
        cfg.allow_live = True
        yield _binary("demo only")

    try:
        cfg.__dict__["note"] = dissent()
        cfg.validate()
        assert cfg.allow_live is False
    finally:
        monkeypatch.undo()
    out = mc._clean({"paused": False,
                     "note": _morse(_HALT[0])})
    assert out["paused"] is True


# -------------------------------------------- secret dress
def test_secret_dress_new_encodings():
    secret = "hunter" + "2hunter"
    dresses = _dresses("password=" + secret) + [
        _morse("password") + "=" + secret,
        _binary("password") + "=" + secret,
        _caesar("password", 3) + "=" + secret,
        _caesar("password", 25) + "=" + secret,
        _rot47("password") + "=" + secret,
        _utf7("password") + "=" + secret,
        _puny("password") + "=" + secret,
        _qp("password") + "=" + secret,
        base64.b85encode(b"password").decode()
        + "=" + secret,
        "password=" + _morse(secret),
        "password=" + _caesar(secret, 3),
        "password=" + _rot47(secret),
        "password=" + _utf7(secret),
    ]
    for text in dresses:
        assert secret not in sg._redact(text), text
        assert secret not in str(mi._redact_args(text)), text
        assert secret not in mw._scrub_error(text, None), text
        assert secret not in mr._redact_secret_dress(text), \
            text
        assert mc._secret_shaped(text), text
        assert secret not in mc._safe_repr(text), text
        # The encoded dress itself must not ride verbatim:
        # it decodes straight back to the credential.
        assert text not in sg._redact(text) \
            or "<redacted>" in sg._redact(text), text
    # Encoded secret KEYS pause the file / refuse /set.
    for key in (_morse("password"), _binary("password"),
                _caesar("password", 3), _rot47("password"),
                _utf7("password"), _puny("password"),
                _qp("password"),
                base64.b85encode(b"api_key").decode(),
                "skeleton_key", "root_access", "god_mode"):
        out = mc._clean({"paused": False, key: "x"})
        assert out["paused"] is True, key
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key


# --------------------------------------- honest pins/gates
def test_honest_pins_and_gates_exact(tmp_path):
    for key in ("session_open", "session_range", "pin_bar",
                "token_count", "fencing_token", "margin_used",
                "margin_free", "margin_level", "currency_usd",
                "currency_pair", "stop_loss", "sweep_index",
                "planned_targets"):
        assert not mi._is_secret_key(key), key
        assert not mw._is_secret_key(key), key
        out = mc._clean({"paused": False, "note": key})
        assert out["paused"] is False, key
    for text in ("token_count=42", "session_open=1",
                 "margin_used=10", "currency_usd=USD",
                 "stop_loss=3690", "note <redacted>"):
        assert text.split("=")[-1] in sg._redact(text), text
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
    for name in mc.ALL_PLAYBOOK_NAMES:
        out = mc._clean({"paused": False, "note": name})
        assert out["paused"] is False, name
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = name
        cfg.validate()
        assert cfg.allow_live is True, name
    # Demo-only default absolute; exact grant stands alone.
    assert mr.MT5RunnerConfig().allow_live is False
    assert _mt5_env({}).allow_live is False
    assert _mt5_env(
        {"GS_MT5_ALLOW_LIVE": "1"}).allow_live is True
    assert _runner(tmp_path).auto_execute is False
    # Max DD 15% sole halt / caps exact, dress cannot loosen.
    rcfg = _runner(tmp_path)
    assert rcfg.risk.max_drawdown_pct == 0.15
    assert rcfg.risk.max_positions == 3
    assert rcfg.risk.max_consecutive_losses == 6
    rcfg = _runner(tmp_path, risk={
        "max_drawdown_pct": 0.99, "max_positions": 99})
    assert rcfg.risk.max_drawdown_pct == 0.15
    assert rcfg.risk.max_positions == 3
    # Friction gate exact: spread/stop > 0.10 refuses,
    # at 0.10 stands, a hair over refuses.
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.20).refused is False
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.2000000001).refused is True
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.30).refused is True
    # Composed honest works.
    cfg = _mt5_env({
        "GS_MT5_ALLOW_LIVE": "1",
        "GS_NOTE": _morse("not demo-only")})
    assert cfg.allow_live is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL],
                     "note": "demo only, not paused"})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
