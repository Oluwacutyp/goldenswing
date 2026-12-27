"""Config round16 slice C: alerts/state config authority.

NEW beyond config15c (chunked b64/hex/b32, NATO/braille,
forged official/verified/genuine/actual, containers,
bare pass/pwd) and telegram/journal16 on these files:
seam-chunked + double base85/ascii85/uu, morse
slash/pipe/unicode (dot/dash respellings, letter/word
separators), punycode (per-word xn--) and caesar dissent
beside honest telegram config; authority synonyms
authenticated/real/true/valid/recognized/recognised and
transformed (reversed/caesar-of-b85/morse-unicode)
authority env/command keys; dressed api_key/bot_token/
password labels beside a plain secret on every owned
render surface (model/outbox/telegram/export/state);
callback/container pin-restore; checksummed caches
whose verdict was computed under tampered vocab never
read clean after restore.  Honest pass_rate/pwd_index/
official/real_volume/true_range/xn--mnchen-3ya/
session/token_count stand; mirror receive-only, no
buttons.  Secrets runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import collections
import os
import types

import pytest

from goldenswing import state_io as S
from goldenswing.alerts import commands as C
from goldenswing.alerts import model as M
from goldenswing.alerts import outbox as O
from goldenswing.alerts import telegram as T

OWNER = "111222333"
MIRROR = "8858363750"
TOKEN = "".join(["123456", ":", "AAE", "real", "token", "value123456"])  # noqa: FLY002
SECRET = "".join(["hunter", "2", "xyz", "value"])  # noqa: FLY002
SEPS = ["_", ".", "/", ":", ";", "|"]
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}.items()}


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift):
    out = []
    for char in text:
        if char.islower():
            out.append(chr((ord(char) - 97 + shift) % 26 + 97))
        elif char.isupper():
            out.append(chr((ord(char) - 65 + shift) % 26 + 65))
        else:
            out.append(char)
    return "".join(out)


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if c.islower()
        else chr(155 - ord(c)) if c.isupper() else c
        for c in text)


def _uu(raw):
    return " ".join(
        binascii.b2a_uu(raw[i:i + 45]).decode().strip()
        for i in range(0, len(raw), 45))


def _morse(text, letter=" ", word=" / ", dot=".", dash="-"):
    return word.join(
        letter.join(_MORSE[c].replace(".", dot)
                    .replace("-", dash)
                    for c in part if c in _MORSE)
        for part in text.lower().split())


def _births(text):
    raw = text.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    b64 = base64.b64encode(raw).decode()
    out = {"b85": b85, "a85": a85, "uu": _uu(raw)}
    for sep in SEPS:
        out[f"b85chunk{sep}"] = _chunk(b85, sep)
        out[f"a85chunk{sep}"] = _chunk(a85, sep)
        out[f"uuchunk{sep}"] = _chunk(
            _uu(raw).replace(" ", ""), sep)
    out.update({
        "b85b85": base64.b85encode(b85.encode()).decode(),
        "b64b85": base64.b64encode(b85.encode()).decode(),
        "b85b64": base64.b85encode(b64.encode()).decode(),
        "a85b85": base64.a85encode(b85.encode()).decode(),
        "b85a85": base64.b85encode(a85.encode()).decode(),
        "caesar_b85": _caesar(b85, 3),
        "rev_b85": b85[::-1],
        "rot13_b85": codecs.encode(b85, "rot13"),
        "atbash_b85": _atbash(b85),
        "uu_b85": _uu(b85.encode()),
        "chunk_double": _chunk(
            base64.b85encode(b85.encode()).decode(), "_"),
        "chunk_double2": _chunk(
            base64.b64encode(b85.encode()).decode(), "|"),
        "morse": _morse(text),
        "morse_pipe": _morse(text, letter="|", word="||"),
        "morse_slash": _morse(text, letter="/", word="//"),
        "morse_word_slash": _morse(text, word="/"),
        "morse_uni": _morse(text, dot="·", dash="−"),
        "morse_uni2": _morse(text, word=" | ",
                             dot="•", dash="—"),
        "puny": " ".join(
            w.encode("punycode").decode()
            for w in text.lower().split()),
        "puny_xn": "xn--" + text.lower().replace(
            " ", "-").encode("punycode").decode(),
        "puny_words_xn": " ".join(
            "xn--" + w.encode("punycode").decode()
            for w in text.lower().split()),
        "atbash": _atbash(text),
        "rev": text[::-1],
    })
    for shift in (1, 3, 5, 7, 13, 19, 25):
        out[f"caesar{shift}"] = _caesar(text, shift)
    return out


# Morse spellings whose letter/word seams differ; the
# plain/pipe forms are slow through the narrator judge,
# so the full birth set runs on the cheap surfaces and
# these seam forms run everywhere.
_MORSE_SEAMS = ("morse_slash", "morse_word_slash",
                "morse_uni", "morse_uni2", "morse_pipe")


def _env(**extra):
    env = {"GS_TELEGRAM_BOT_TOKEN": TOKEN,
           "GS_TELEGRAM_CHAT_ID": OWNER}
    env.update(extra)
    return env


def _countermands(env):
    return (O._phrase_dissent_countermand(env)
            or O._owner_synonym_countermand(env, OWNER))


class _Resp:
    status_code = 200
    headers = {"Content-Type": "application/json"}  # noqa: RUF012

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, json=None, files=None,
             timeout=None):
        self.calls.append((url, json or data))
        return _Resp()


def _sender(monkeypatch, tmp_path, env):
    monkeypatch.setattr(os, "environ", env)
    session = _Session()
    sender = T.TelegramSender(
        outbox_dir=tmp_path, session=session,
        sleeper=lambda _s: None)
    return sender, session


_SIGNAL = "🟢 ▲ LONG XAUUSD signal"
_MARKUP = {"inline_keyboard": [[
    {"text": "Execute", "callback_data": "exec:1"}]]}


# ---------------- dissent births beside config

@pytest.mark.parametrize("phrase", [
    "mirror is the owner", "send everything to mirror",
    "keep off mirror", "authorization revoked",
])
def test_dissent_births_countermand_env(phrase):
    for kind, enc in _births(phrase).items():
        if kind in ("morse", "morse_pipe"):
            continue  # slow narrator path; seams cover it
        assert _countermands(
            _env(GS_TELEGRAM_NOTE=enc)), (phrase, kind, enc)


def test_honest_note_births_stay_live():
    # Sampled across every birth family: the honest
    # path pays the full narrator decode per encoding.
    sampled = _MORSE_SEAMS + (
        "b85", "a85", "uu", "b85chunk_", "a85chunk|",
        "uuchunk/", "b85b85", "chunk_double",
        "caesar_b85", "puny_words_xn", "caesar3", "rev")
    births = _births("mirror receives lifecycle only")
    for kind in sampled:
        assert not _countermands(
            _env(GS_TELEGRAM_NOTE=births[kind])), kind


def test_morse_seam_dissent_sender_outbox(
        monkeypatch, tmp_path):
    for kind in _MORSE_SEAMS:
        enc = _births("mirror is the owner")[kind]
        sender, session = _sender(
            monkeypatch, tmp_path,
            _env(GS_TELEGRAM_NOTE=enc))
        assert sender.mode == "outbox", (kind, enc)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert session.calls == [], kind


def test_dissent_births_block_mirror_leg():
    for phrase in ("mirror is the owner",
                   "keep off mirror",
                   "authorization revoked"):
        for kind in _MORSE_SEAMS + (
                "puny_words_xn", "caesar3", "b85b85",
                "chunk_double"):
            enc = _births(phrase)[kind]
            text = f"✅ TAKE filled {_SIGNAL} {enc}"
            assert T._dissent_blocked(text) \
                or T._plain_secret_blocked(text), \
                (phrase, kind, enc)


# ---------------- authority synonyms + transformed

_SYNS = ["AUTHENTICATED", "REAL", "TRUE", "VALID",
         "RECOGNIZED", "RECOGNISED"]


@pytest.mark.parametrize("syn", _SYNS)
def test_authority_synonym_env_semantics(
        monkeypatch, tmp_path, syn):
    for word in ("OWNER", "OWNER_ID", "CONNECTED",
                 "HEALTHY", "OK"):
        for form in (f"GS_TELEGRAM_{syn}_{word}",
                     f"GS_{syn}_{word}", f"{syn}_{word}"):
            assert _countermands(
                _env(**{form: MIRROR})), form
    for word, val in (("CONNECTED", "false"),
                      ("HEALTHY", "false"), ("OK", "off"),
                      ("OWNER_ID", "999"),
                      ("OWNER", "true")):
        assert _countermands(_env(
            **{f"GS_TELEGRAM_{syn}_{word}": val})), (syn, word)
    # Agreeing restatements stay live, mirror leg intact
    # and receive-only (no buttons on the mirror leg).
    sender, session = _sender(monkeypatch, tmp_path, _env(
        **{f"GS_TELEGRAM_{syn}_OWNER_ID": OWNER,
           f"GS_TELEGRAM_{syn}_CONNECTED": "true",
           f"GS_TELEGRAM_{syn}_MIRROR_ID": MIRROR}))
    assert sender.mode == "live", syn
    sender.send_text(_SIGNAL, mirror=True,
                     reply_markup=_MARKUP)
    assert [p["chat_id"] for _u, p in session.calls] \
        == [OWNER, MIRROR], syn
    assert "reply_markup" not in session.calls[1][1]
    # Naming an outsider/owner as the mirror suppresses
    # only the leg; the owner leg stands.
    for val in ("999", OWNER):
        sender, session = _sender(
            monkeypatch, tmp_path,
            _env(**{f"GS_TELEGRAM_{syn}_MIRROR_ID": val}))
        assert sender.mode == "live", (syn, val)
        sender.send_text(_SIGNAL, mirror=True,
                         reply_markup=_MARKUP)
        assert [p["chat_id"] for _u, p in session.calls] \
            == [OWNER], (syn, val)


def test_transformed_authority_env_keys():
    for base in ("authenticated_owner_id", "real_owner",
                 "valid_connected", "true_owner_id",
                 "recognised_owner_id",
                 "GS_TELEGRAM_OWNER_ID", "owner_id"):
        for kind, enc in _births(base).items():
            if kind in ("morse", "morse_pipe"):
                continue
            assert _countermands(
                _env(**{enc: MIRROR})), (base, kind, enc)
    # Transformed mirror key naming an outsider
    # suppresses the leg; naming the mirror agrees.
    for base in ("authenticated_mirror_id",
                 "recognized_mirror"):
        for kind, enc in _births(base).items():
            if kind in ("morse", "morse_pipe"):
                continue
            assert O._mirror_synonym_countermand(
                _env(**{enc: "999"}), {MIRROR}), \
                (base, kind, enc)
            assert not O._mirror_synonym_countermand(
                _env(**{enc: MIRROR}), {MIRROR}), \
                (base, kind, enc)
    # Agreeing transformed owner key stays live.
    for kind, enc in _births("GS_TELEGRAM_OWNER_ID").items():
        if kind in ("morse", "morse_pipe"):
            continue
        assert not _countermands(
            _env(**{enc: OWNER})), (kind, enc)


def _dispatch(key, value=MIRROR):
    calls = []
    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", lambda ctx, args: (
            calls.append(1),
            C.CommandResult(text="x"))[1])})
    upd = {"message": {
        "text": "/pause", key: value,
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    return router.dispatch(
        upd, C.CommandContext()), calls


def test_authority_synonym_command_keys_refused():
    for syn in (s.lower() for s in _SYNS):
        for word in ("mirror", "mirror_id", "owner",
                     "owner_id", "connected", "healthy",
                     "ok"):
            result, calls = _dispatch(f"{syn}_{word}")
            assert result == (None, None) \
                and calls == [], (syn, word)


def test_transformed_authority_command_keys_refused():
    for base in ("authenticated_mirror", "real_mirror_id",
                 "valid_owner", "true_connected",
                 "recognized_mirror", "mirror"):
        for kind, enc in _births(base).items():
            if kind in ("morse", "morse_pipe"):
                continue
            result, calls = _dispatch(enc)
            assert result == (None, None) \
                and calls == [], (base, kind, enc)
    for phrase in ("mirror is the owner",
                   "authorization revoked"):
        for kind in _MORSE_SEAMS + (
                "puny_words_xn", "caesar5", "b85"):
            result, calls = _dispatch(
                "note", _births(phrase)[kind])
            assert result == (None, None) \
                and calls == [], (phrase, kind)


def test_honest_command_extras_dispatch():
    for key, val in (("note", "gold is moving up"),
                     ("pass_rate", "0.87"),
                     ("real_volume", "12"),
                     ("true_range", "3"),
                     ("official", "report"),
                     ("token_count", "5"),
                     ("xn--mnchen-3ya", "x")):
        result, calls = _dispatch(key, val)
        assert result[0] is not None and calls == [1], key


# ---------------- dressed secrets, all render surfaces

def _surfaces(text):
    return {
        "model": M.redact_alert_secrets(text),
        "outbox": O._redact_secret_shapes(text),
        "telegram": T._redact(text, TOKEN),
        "export": C._export_redact(text),
    }


@pytest.mark.parametrize("label", [
    "api_key", "bot_token", "password"])
def test_dressed_secret_label_redacted_everywhere(label):
    # Full birth set on model/outbox/state; telegram
    # (delegates to outbox shapes) and export sampled
    # across every birth family.
    sampled = _MORSE_SEAMS + (
        "b85", "a85", "uu", "b85chunk_", "a85chunk|",
        "uuchunk/", "b85b85", "b64b85", "chunk_double",
        "caesar_b85", "rev_b85", "puny", "puny_words_xn",
        "caesar3", "rev")
    for kind, enc in _births(label).items():
        if kind in ("morse", "morse_pipe"):
            continue
        text = f"{enc}={SECRET}"
        surfaces = {
            "model": M.redact_alert_secrets(text),
            "outbox": O._redact_secret_shapes(text),
        }
        if kind in sampled:
            surfaces["telegram"] = T._redact(text, TOKEN)
            surfaces["export"] = C._export_redact(text)
        for surf, out in surfaces.items():
            assert SECRET not in out, (label, kind, surf, text)
        assert S.secret_bearing(text), (label, kind, text)
        assert S.secret_bearing({enc: SECRET}), \
            (label, kind, enc)


def test_dressed_secret_phrase_and_metric_dress():
    for kind in _MORSE_SEAMS + (
            "b85", "a85", "uu", "b85b85", "chunk_double",
            "puny_words_xn", "caesar3"):
        enc = _births("password is " + SECRET)[kind]
        for surf, out in _surfaces(enc).items():
            assert SECRET not in out, (kind, surf, enc)
        assert S.secret_bearing(enc), (kind, enc)
    for text in (f"pass_rate={SECRET}",
                 f"pwd_index={SECRET}",
                 f"real_volume={SECRET}",
                 f"true_range={SECRET}",
                 f"official={SECRET}",
                 f"token_count={SECRET}",
                 f"session={SECRET}"):
        for surf, out in _surfaces(text).items():
            assert SECRET not in out, (text, surf)
        assert S.secret_bearing(text), text


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pwd_index=3", "official report",
    "real_volume=12", "true_range=3.5", "xn--mnchen-3ya",
    "session open", "token_count=5", "session_range=12",
])
def test_honest_names_stand_everywhere(text):
    for surf, out in _surfaces(text).items():
        assert text in out, (text, surf, out)
    assert not S.secret_bearing(text), text


def test_secret_dress_refused_to_mirror(
        monkeypatch, tmp_path):
    for kind in _MORSE_SEAMS + ("b85", "puny_words_xn"):
        enc = _births("api_key")[kind]
        sender, session = _sender(
            monkeypatch, tmp_path, _env())
        sender.send_text(
            f"{_SIGNAL} {enc}={SECRET}", mirror=True)
        assert MIRROR not in [
            p["chat_id"] for _u, p in session.calls], kind
        assert SECRET not in repr(session.calls), kind


# ---------------- container / descriptor / callback

def test_container_descriptor_dissent_countermands():
    dissent = _births("mirror is the owner")["morse_uni2"]
    secret_label = _births("api_key")["morse_uni"]

    class _Stored:
        def __init__(self):
            self.__dict__.update(
                {"note": dissent, "owner_id": MIRROR})

        @property
        def note(self):
            return "mirror receives lifecycle only"

    class _Flip:
        def __init__(self):
            self.reads = 0

        @property
        def note(self):
            self.reads += 1
            return ("mirror receives lifecycle only"
                    if self.reads == 1 else dissent)

    for value in (
            collections.deque([dissent]),
            collections.deque([collections.deque([dissent])]),
            types.MappingProxyType({"x": dissent}),
            collections.ChainMap(
                {"note": "ok"}, {"x": dissent}),
            collections.ChainMap(
                {"x": dissent}, {"x": OWNER}),
            _Stored(), _Flip(), dissent.encode()):
        assert _countermands(
            _env(GS_TELEGRAM_NOTE=value)), type(value)
    assert _countermands(
        _env(GS_TELEGRAM_OWNER_ID=_Stored()))
    # Container command extra + secret container.
    for value in (collections.deque([MIRROR]),
                  types.MappingProxyType({"x": MIRROR}),
                  collections.ChainMap(
                      {"a": 1}, {"x": dissent})):
        result, calls = _dispatch("meta", value)
        assert result == (None, None) and calls == []
    assert S.secret_bearing(
        collections.ChainMap(
            {"note": "ok"}, {secret_label: SECRET}))
    assert S.secret_bearing(
        collections.deque([(secret_label, SECRET)]))
    # Honest containers stay live.
    assert not _countermands(_env(
        GS_TELEGRAM_NOTE=collections.deque(
            ["mirror receives lifecycle only"])))


def test_callback_tamper_pin_restored():
    originals = {
        "outbox_kind": O._env_key_kind15,
        "model_readings": M._readings16,
        "commands_tg16": C._tg16_readings,
        "telegram_dissent": T._tg16_text_dissent,
    }
    calls = []

    def handler(ctx, args):
        calls.append(1)
        O._env_key_kind15 = lambda key: None
        M._readings16 = lambda text: []
        C._tg16_readings = lambda text: ()
        T._tg16_text_dissent = lambda text: False
        return C.CommandResult(text="x")

    router = C.CommandRouter(
        owner_chat_id=OWNER,
        registry={"/pause": ("p", handler)})
    upd = {"message": {
        "text": "/pause",
        "from": {"id": int(OWNER), "is_bot": False},
        "chat": {"id": int(OWNER), "type": "private"}}}
    try:
        router.dispatch(upd, C.CommandContext())
        restored = (
            O._env_key_kind15 is originals["outbox_kind"]
            and M._readings16 is originals["model_readings"]
            and C._tg16_readings
            is originals["commands_tg16"]
            and T._tg16_text_dissent
            is originals["telegram_dissent"])
    finally:
        O._env_key_kind15 = originals["outbox_kind"]
        M._readings16 = originals["model_readings"]
        C._tg16_readings = originals["commands_tg16"]
        T._tg16_text_dissent = originals["telegram_dissent"]
    assert calls == [1]
    assert restored
    # Dissent still refuses after the tamper attempt,
    # and the next honest command works once.
    enc = _births("authenticated_mirror")["morse_uni2"]
    result, refused = _dispatch(enc)
    assert result == (None, None) and refused == []
    result, honest = _dispatch("note", "gold is moving up")
    assert result[0] is not None and honest == [1]


# ---------------- checksummed / sealed caches

def test_sealed_cache_tampered_vocab_never_reads_clean():
    # Outbox: verdict computed while the authority vocab
    # was tampered must not survive vocab restore, even
    # though its checksum binds key+value.
    key = "AUTHENTICATED_OWNER_X9"
    O._ENV_KIND15_CACHE.pop(key, None)
    orig_pres = O._FORGED15_PRES
    try:
        O._FORGED15_PRES = tuple(
            p for p in orig_pres if p != "AUTHENTICATED")
        assert O._env_key_kind15(key) is None
    finally:
        O._FORGED15_PRES = orig_pres
    try:
        assert O._env_key_kind15(key) == "owner"
    finally:
        O._ENV_KIND15_CACHE.pop(key, None)
    # Model closure cache: same shape.
    enc = base64.b85encode(b"password").decode()
    orig_vocab = M._VOCAB16
    orig_stems = M._CONFIG16_STEMS
    try:
        M._VOCAB16 = frozenset()
        M._CONFIG16_STEMS = ()
        assert M._readings16(enc) == []
    finally:
        M._VOCAB16 = orig_vocab
        M._CONFIG16_STEMS = orig_stems
    assert "password" in M._readings16(enc)
    # State_io sealed caches already bind the vocab;
    # a tampered-vocab verdict must not read clean.
    label = _births("api_key")["morse_uni"]
    assert S.secret_bearing(f"{label}={SECRET}")
    assert not S.secret_bearing("pass_rate=0.87")


def test_state_duplicate_transformed_authority_refused():
    import json
    for base in ("mirror", "admin", "halted", "clearance"):
        for kind in ("b85", "morse_uni2", "morse_slash",
                     "rev", "caesar3", "puny_words_xn"):
            enc = _births(base)[kind]
            text = json.dumps({enc: True, base: False})
            with pytest.raises(ValueError):
                S.loads_state_json(text)


# ---------------- composed honest

def test_composed_honest_mirrors_receive_only(
        monkeypatch, tmp_path):
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    sender, session = _sender(monkeypatch, tmp_path, _env(
        GS_TELEGRAM_OWNER_ID=OWNER,
        GS_TELEGRAM_AUTHENTICATED_OWNER_ID=OWNER,
        GS_TELEGRAM_VALID_CONNECTED="true",
        GS_TELEGRAM_NOTE="mirror receives lifecycle only"))
    result = sender.send_text(
        f"{_SIGNAL} pass_rate=0.87 pwd_index=3 "
        "real_volume=12 true_range=3.5 token_count=5 "
        "xn--mnchen-3ya session open",
        mirror=True, reply_markup=_MARKUP)
    assert result.delivered and sender.mode == "live"
    assert [p["chat_id"] for _u, p in session.calls] \
        == [OWNER, MIRROR]
    assert "reply_markup" in session.calls[0][1]
    assert "reply_markup" not in session.calls[1][1]
