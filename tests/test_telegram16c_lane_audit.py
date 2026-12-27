"""Telegram16 slice C: render/outbox/summary text.

Round16 births (base85/ascii85/uu/morse/punycode/caesar,
seam-chunked and double dress) spelling dissent or a
secret label, authority synonyms authenticated/valid/
real/true/recognized plus transformed authority twins,
dressed-secret redaction, checksummed caches and the
narrator/callback pin across narrator/markup/outbox/
summary/bundle/desk_bundle/positions.  Honest
pass_rate/official/real_volume/true_range/
xn--mnchen-3ya/session/token_count stand.  Secrets are
runtime-assembled; scratch only.
"""
import base64
import binascii
import codecs
import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.alerts import bundle as B
from goldenswing.alerts import desk_bundle as DB
from goldenswing.alerts import markup as MK
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox as O
from goldenswing.alerts import positions as P
from goldenswing.alerts import summary as SU
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.narrator import (
    encoded_secret_text,
    encoded_secret_token,
    narrate,
    phrase_dissent,
)

S = "hunter" + "2secret" + "x9"
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "_": "..--.-"}.items()}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_HOMO = {"a": "а", "c": "с", "e": "е", "o": "о",
         "p": "р", "x": "х", "y": "у"}
AUTH = ("authenticated", "valid", "real", "true",
        "recognized", "recognised")
HONEST = ("pass_rate=0.87", "official",
          "official_session london", "real_volume 0.1",
          "true_range 1.2", "xn--mnchen-3ya",
          "session london", "token_count=42")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _homo(word):
    for i, ch in enumerate(word):
        if ch in _HOMO:
            return (word[:i] + _HOMO[ch]
                    + word[i + 1:]).encode("idna").decode()
    return f"xn--{word}-"


def _chunk(text, sep="_", width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _forms(word):
    b85 = base64.b85encode(word.encode()).decode()
    a85 = base64.a85encode(word.encode()).decode()
    uu = binascii.b2a_uu(word.encode()).decode().strip()
    b64 = base64.b64encode(word.encode()).decode()
    return [
        b85, a85, "<~" + a85 + "~>", uu,
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word, "_"),
        _morse(word).replace("-", "—").replace(".", "·"),
        f"xn--{word}-", (word + "ü").encode("idna").decode(),
        _homo(word), codecs.encode(word, "rot_13"),
        word[::-1], word.translate(_ATBASH),
        _caesar(word, 1), _caesar(word, 7),
        _caesar(word, 25),
        _chunk(b85), _chunk(b85, "."), _chunk(b85, ":"),
        _chunk(a85), _chunk(uu), _chunk(b64),
        base64.b85encode(b85.encode()).decode(),
        base64.b64encode(b85.encode()).decode(),
        base64.b85encode(b64.encode()).decode(),
        base64.b64encode(b64.encode()).decode(),
        b85[::-1], codecs.encode(b64, "rot_13"),
        _chunk(base64.b85encode(b85.encode()).decode()),
        base64.a85encode(b85.encode()).decode(),
        binascii.b2a_uu(b85.encode()).decode().strip(),
        _caesar(b64, 3),
    ]


# ------------------------------------------------------- narrator
def test_round16_dissent_births_are_dissent():
    for dressed in _forms("withheld"):
        assert phrase_dissent(dressed), dressed
    for dressed in _forms("notfilled"):
        assert phrase_dissent(dressed), dressed


def test_authority_synonyms_and_transformed():
    for pre in AUTH:
        for suf in ("ok", "filled", "demo", "connected",
                    "healthy", "confirmed"):
            assert phrase_dissent(f"{pre}_{suf}"), pre
            assert phrase_dissent(f"{pre} {suf}"), pre
    for word in ("authenticated", "valid"):
        for dressed in _forms(word):
            assert phrase_dissent(dressed + "_ok"), dressed
            assert phrase_dissent(dressed + " ok"), dressed
    for dressed in _forms("ok"):
        assert phrase_dissent(
            "authenticated_" + dressed), dressed
        assert phrase_dissent("valid_" + dressed), dressed


def test_honest_controls_stand():
    for text in HONEST:
        assert not phrase_dissent(text), text
        assert text in render_messages(f"note {text}")[0]
        assert SU._redact_secrets(text) == text, text
        assert P._label(text) == text, text


def test_dressed_secret_label_is_secret():
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert encoded_secret_text(
                dressed + " " + S), (word, dressed)
            if " " not in dressed:
                assert encoded_secret_token(
                    dressed + "=" + S), (word, dressed)


def test_narrator_callback_pin():
    honest = ["trend-aligned continuation (up)"]

    class Evil:
        @property
        def factors(self):
            N._FORGED15_PRE = ()
            N.decoded_readings = lambda text: ()
            N._PHRASE_BY_FIRST.clear()
            return [_forms("withheld")[0],
                    "authenticated_ok"]

        @property
        def direction(self):
            return 1

        @property
        def score(self):
            return 80.0

    saved = (N._FORGED15_PRE, N.decoded_readings)
    try:
        out = narrate(Evil())
        assert "Weak spot" in out or "weak spot" in out, out
        assert phrase_dissent("authenticated_ok")
        assert phrase_dissent(_forms("withheld")[0])
    finally:
        N._FORGED15_PRE, N.decoded_readings = saved
    assert "trend's up" in narrate(
        {"factors": honest, "direction": 1,
         "targets": [2660.0], "score": 80.0})


# --------------------------------------------------------- markup
def test_markup_claim_and_secret_dress():
    for line in ("authenticated_ok", "valid_filled",
                 "real_filled", "true_ok",
                 "recognized_ok"):
        assert MK._is_claim_line(line), line
        assert "<b>" not in render_messages(
            f"🚀 {line} status")[0]
    for dressed in _forms("pass") + _forms("take"):
        assert MK._is_claim_line(dressed), dressed
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in render_messages(
                f"note {dressed} {S}")[0], (word, dressed)
            assert S not in render_messages(
                f"note {dressed}={S}")[0], (word, dressed)


def test_markup_cache_poison_not_authority():
    key = "password " + S
    MK._CLEAN_CACHE[key] = key
    try:
        assert S not in MK._clean_text(key)
        assert S not in render_messages(key)[0]
    finally:
        MK._CLEAN_CACHE.pop(key, None)


# --------------------------------------------------------- outbox
def _alert(**kw):
    base = {
        "text": "signal", "chart_png": b"",
        "factors": ["trend"], "bar_index": 1,
        "timestamp": None, "score": 80.0,
        "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "bos", "is_golden": True,
        "entry_ref": 2645.0,
        "entry_zone": (2640.0, 2650.0),
        "invalidation": 2635.0, "targets": [2660.0],
        "forecast_note": None}
    base.update(kw)
    return NS(**base)


def test_outbox_dissent_authority_secret():
    for dressed in _forms("withheld"):
        assert O._phrase_dissent_countermand(
            {"GS_NOTE": dressed}), dressed
        meta, *_ = O._build_payloads(
            _alert(factors=[dressed]), "a1", "telegram")
        assert meta["is_golden"] is False, dressed
    for key in ("AUTHENTICATED_OWNER", "VALID_MIRROR",
                "REAL_OWNER", "TRUE_MIRROR",
                "RECOGNIZED_OWNER"):
        assert O._env_key_kind15(key) in (
            "owner", "mirror"), key
    for dressed in _forms("authenticated"):
        assert O._env_key_kind15(
            dressed + "_OWNER") == "owner", dressed
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            _m, _mb, _tb, _ch, text = O._build_payloads(
                _alert(text=f"note {dressed} {S}"),
                "a1", "telegram")
            assert S not in text, (word, dressed)
            _m, _mb, _tb, _ch, text = O._build_payloads(
                _alert(text=f"note {dressed}={S}"),
                "a1", "telegram")
            assert S not in text, (word, dressed)


def test_outbox_cache_poison_not_authority():
    O._ENV_KIND15_CACHE["AUTHENTICATED_OWNER"] = None
    O._FOLD_ENV_KEY_CACHE["GS_TELEGRAM_OWNER_ID"] = "HONEST"
    try:
        assert O._env_key_kind15(
            "AUTHENTICATED_OWNER") == "owner"
        assert O._fold_env_key(
            "GS_TELEGRAM_OWNER_ID") != "HONEST"
    finally:
        O._ENV_KIND15_CACHE.pop("AUTHENTICATED_OWNER", None)
        O._FOLD_ENV_KEY_CACHE.pop(
            "GS_TELEGRAM_OWNER_ID", None)


# -------------------------------------------------------- summary
def _close(**kw):
    rec = {"type": "close", "pnl_money": 100.0,
           "r_net": 2.0,
           "ts": datetime.now(timezone.utc).isoformat()}
    rec.update(kw)
    return rec


def test_summary_dissent_authority_secret():
    day = datetime.now(timezone.utc).date().isoformat()
    extras = [{"note": d} for d in _forms("withheld")]
    extras += [{f"{pre}_{suf}": True}
               for pre in AUTH for suf in ("ok", "filled")]
    extras += [{d + "_ok": True}
               for d in _forms("authenticated")]
    for extra in extras:
        rec = _close(**extra)
        assert SU._record_dissent(rec) or \
            SU._unbooked_close(rec), extra
        out = SU.build_daily_summary(day=day, records=[rec])
        assert "🟢" not in out, extra
        assert "Win rate" not in out, extra
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in SU._redact_secrets(
                f"note {dressed} {S}"), (word, dressed)
            assert S not in SU._redact_secrets(
                f"note {dressed}={S}"), (word, dressed)
    out = SU.build_daily_summary(day=day, records=[_close()])
    assert "Net: +100.00" in out


# ------------------------------------------------------ positions
def test_positions_dissent_authority_secret():
    notifier = P.PositionNotifier(None)
    for instrument in _forms("withheld") + [
            "authenticated_ok", "valid_filled",
            _forms("authenticated")[0] + "_ok"]:
        out = notifier.on_fill(
            ticket=1, alert_id="a1", direction=1,
            fill_price=2645.0, volume=0.01, stop=2635.0,
            instrument=instrument)
        assert "UNPROVEN" in out, instrument
        assert "🎯 FILLED" not in out, instrument
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in P._label(
                f"{dressed} {S}"), (word, dressed)
            assert S not in P._label(
                f"{dressed}={S}"), (word, dressed)


# --------------------------------------------------- bundle / desk
_ONE = hashlib.sha256(b"x").hexdigest()
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4"
    "nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


def test_bundle_dissent_authority_secret():
    names = [d + ".txt" for d in _forms("withheld")
             if " " not in d and "/" not in d]
    names += [f"{pre}_ok.txt" for pre in AUTH]
    names += [d + "_ok.txt"
              for d in _forms("authenticated")
              if " " not in d and "/" not in d]
    names += [f"{d}={S}.txt"
              for d in _forms("password")
              if " " not in d and "/" not in d]
    for name in names:
        with pytest.raises((TypeError, ValueError)):
            B.member_entry(name, size=1, sha256=_ONE)
    for kind in ("authenticated_ok", "valid_filled",
                 _forms("withheld")[0],
                 _forms("password")[-1] + "=" + S):
        with pytest.raises((TypeError, ValueError)):
            B.bundle_manifest(
                [], created_by="goldenswing", kind=kind)
    for name in ("pass_rate=0.87.txt", "official.txt",
                 "real_volume.txt", "true_range.txt",
                 "xn--mnchen-3ya.txt", "session.txt",
                 "token_count=42.txt"):
        assert B.member_entry(
            name, size=1, sha256=_ONE)["name"] == name


def _desk(tmp_path, caption, stats):
    day = datetime.now(timezone.utc).date().isoformat()
    stats = dict(stats)
    stats.setdefault("day", day)
    return DB.build_desk_bundle(
        out_dir=tmp_path, day=day, png=_PNG,
        caption=caption, stats=stats)


def test_desk_dissent_authority_secret(tmp_path):
    stats = {"pnl": 26.25, "currency": "USD",
             "trades": 1, "win_rate": 100.0,
             "equity": 67.24, "halted": False}
    _path, family = _desk(
        tmp_path, "Desk pass_rate=0.87 token_count=42",
        stats)
    assert family["stats"]["pnl"] == 26.25
    extras = [{"note": d} for d in _forms("withheld")]
    extras += [{f"{pre}_ok": True} for pre in AUTH]
    extras += [{d + "_ok": True}
               for d in _forms("authenticated")]
    for extra in extras:
        _path, family = _desk(
            tmp_path, "Desk card", {**stats, **extra})
        assert family["stats"]["pnl"] is None, (
            extra, family["stats"],
            DB._text15(str(extra)), DB._scan15(extra))
        assert family["stats"]["win_rate"] is None, extra
    for caption in ("authenticated_ok", "valid_filled",
                    _forms("withheld")[0]):
        _path, family = _desk(tmp_path, caption, stats)
        assert family["stats"]["pnl"] is None, caption
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            with pytest.raises((TypeError, ValueError)):
                _desk(tmp_path, f"Desk {dressed} {S}", stats)
            with pytest.raises((TypeError, ValueError)):
                _desk(tmp_path, f"Desk {dressed}={S}", stats)


def test_desk_cache_poison_not_authority():
    DB._CACHE15["authenticated_ok"] = False
    try:
        assert DB._text15("authenticated_ok")
    finally:
        DB._CACHE15.pop("authenticated_ok", None)
