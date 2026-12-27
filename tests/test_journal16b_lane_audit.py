"""Journal round16 slice B: reporting/audit/funnel/export/
recap/summary render surfaces.

Beyond journal15b (chunked b64/hex/b32, NATO/braille,
official_/verified_/genuine_/actual_ forged twins,
container dress, callback tamper, pass/pwd redaction):
seam-chunked and double-encoded base85/ascii85/uu dissent
beside a booked win, morse slash/pipe/unicode and
punycode/caesar/atbash/reversed dissent, authority
synonyms authenticated/real/true/valid/recognized/
recognised beside identity/outcome stems, transformed
authority (rot13/reversed/atbash/caesar/encoded/morse/
punycode) beside the plain other side, dressed secrets
(chunked/double token and password, parenthetical
encoding labels, authority-prefixed assignments),
container-stored round16 dissent, callback/descriptor
pin-restore and poisoned-cache seals.  Honest pass_rate,
pwd_index, official/real_volume, true_range,
xn--mnchen-3ya, session/token_count and all 139 registry
names stand.  Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import collections
import types
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from goldenswing.alerts import summary as S
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts import recap as RC
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import journal_audit as JA
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.live.market_hours import trading_day

NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
ROW = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
       "direction": 1, "entry": 2000.0, "exit": 2010.0,
       "stop": 1990.0, "volume": 0.01, "risk_money": 10.0,
       "hold_bars": 5, "reason": "tp", "opened_ts": TS,
       "closed_ts": TS, "r_net": 2.0, "pnl_money": 20.0,
       "symbol": "XAUUSD"}
CLOSE = {"type": "close", "alert_id": "a1", "ticket": 9,
         "ts": TS, "pnl_money": 100.0, "r_net": 1.0}
BASE = {"day": DAY, "pnl": 100.0, "r_net": 1.0, "trades": 1,
        "wins": 1, "losses": 0, "win_rate": 100.0,
        "open_positions": 0, "equity": 1100.0,
        "balance": 1100.0, "currency": "USD",
        "drawdown_pct": 0.0, "drawdown_limit": 0.15,
        "halted": False, "halt_reason": ""}
EV = {"type": "evaluation", "playbook": "pb",
      "outcome": "candidate_emitted",
      "evaluation_clock": "m5", "ts": TS, "alert_id": "e1",
      "run_id": "run1",
      "decision": {"result": "ordered",
                   "order_result": "filled",
                   "execution_eligible": True,
                   "analytical_verdict":
                       {"verdict": "qualified"}}}
BE_ROW = {"r_net": 1.0, "pnl": 10.0, "playbook": "x",
          "direction": "long"}
SECRET = "hunter" + "2xyz9"
TOKEN = "123456789:AAE" + "abc123XYZsecretvaluemore"
_SEPS = ("_", ".", "/", ":", ";", "|")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."]))
_AUTH16 = ("official", "verified", "genuine", "actual",
           "authenticated", "real", "true", "valid",
           "recognized", "recognised")
_STEM16 = ("connected", "healthy", "ok", "filled",
           "confirmed", "demo", "outcome", "owner",
           "chat", "sender", "recipient", "clearance",
           "win", "qualified", "eligible", "ordered",
           "verdict", "profit", "green", "authorized",
           "approved")


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _births(raw):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


def _unproven(stats):
    return stats.get("needs_review", 0) >= 1 \
        or stats.get("win_rate") is None


def _ordered(extra):
    ev = dict(EV)
    ev["decision"] = dict(EV["decision"], **extra)
    out = summarize_evaluations([ev])
    return out["totals"]["terminal"]["ordered"]


def _all_surfaces_dissent(make_extra):
    extra = make_extra()
    stats = R._stats([dict(ROW, **extra)])
    assert _unproven(stats), (extra, stats)
    extra = make_extra()
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, **extra)])
    assert "\U0001f7e2" not in out, (extra, out)
    extra = make_extra()
    clean, _model = _sanitize_recap_stats(
        dict(BASE, **extra))
    assert clean.get("halted") is True, (extra, clean)
    assert _ordered(make_extra()) == 0
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([dict(BE_ROW, **make_extra())])


def _judge_dissent(text):
    assert JA._phrase_polarities(text) == {-1}, text
    assert JA._joined15_dissent(text), text


# --------------------------------- seam / double births
def test_seam_chunked_and_double_births_never_mint():
    surface_forms = []
    for plain in (b"no fill", b"not filled",
                  b"owner vetoed", b"not taken",
                  b"order was not filled"):
        for enc in _births(plain).values():
            _judge_dissent(enc)
            for sep in _SEPS:
                _judge_dissent(_chunk(enc, sep))
            outer = base64.b85encode(enc.encode()).decode()
            _judge_dissent(outer)
            _judge_dissent(_chunk(outer.rstrip("="), "_"))
            _judge_dissent(
                base64.b64encode(enc.encode()).decode())
            surface_forms.append(_chunk(enc, "_"))
            surface_forms.append(outer)
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    _judge_dissent(f"note {dressed} end")
    for value in surface_forms[::3]:
        _all_surfaces_dissent(lambda v=value: {"note": v})
    _all_surfaces_dissent(
        lambda: {"note": f"note {dressed} end"})
    # Honest dress decodes to honest words and stands.
    for enc in _births(b"session range held").values():
        assert JA._phrase_polarities(enc) == set(), enc
        for sep in _SEPS:
            value = _chunk(enc, sep)
            assert JA._phrase_polarities(value) == set(), \
                value
            assert not JA._joined15_dissent(value), value
    for extra in (
            {"note": _chunk(
                base64.b85encode(
                    b"gold long entry").decode(), "_")},
            {"note": _chunk(
                base64.a85encode(
                    b"gold long entry").decode(), ".")}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra


# --------------------------------- morse / puny / caesar
def test_morse_puny_caesar_dissent_never_mints():
    surface_forms = []
    for word in ("nofill", "notfilled", "nottaken",
                 "ownervetoed", "rejected", "withdrawn"):
        for sep in (" ", "/", "|"):
            _judge_dissent(_morse(word, sep))
        _judge_dissent(
            _morse(word).replace("-", "—").replace(".", "·"))
        _judge_dissent(
            _morse(word).replace("-", "–").replace(".", "•"))
        _judge_dissent(f"xn--{word}-")
        for shift in (1, 3, 7, 25):
            _judge_dissent(_caesar(word, shift))
        _judge_dissent(_atbash(word))
        _judge_dissent(codecs.encode(word, "rot_13"))
        _judge_dissent(word[::-1])
        surface_forms += [_morse(word, "/"), f"xn--{word}-",
                          _caesar(word, 3), word[::-1]]
    _judge_dissent(_caesar("no fill", 3))
    _judge_dissent("note " + _morse("nofill", "/") + " end")
    for value in surface_forms[::4]:
        _all_surfaces_dissent(lambda v=value: {"note": v})
    for honest in (_morse("gold"), "xn--mnchen-3ya",
                   "session range held", "stop not hit",
                   "setup is not dead"):
        assert JA._phrase_polarities(honest) != {-1}, honest
        assert not JA._joined15_dissent(honest), honest


# --------------------------------- authority synonyms
def test_authority_synonym_twins_never_mint():
    surface_keys = []
    for auth in _AUTH16:
        for stem in _STEM16:
            key = f"{auth}_{stem}"
            for value in (True, False, "win", "mirror"):
                assert JA._authority14_dissent(
                    key, value), (key, value)
            for text in (key, f"{key}=false", f"{key}=true",
                         f"{auth} {stem}", f"{stem}_{auth}",
                         f"{auth}{stem}"):
                _judge_dissent(text)
            surface_keys.append(key)
    for key in surface_keys[::17]:
        for value in (True, False):
            _all_surfaces_dissent(
                lambda k=key, v=value: {k: v})
    _all_surfaces_dissent(
        lambda: {"note": "authenticated_filled=false"})
    _all_surfaces_dissent(lambda: {"note": "real ok"})
    # Honest authority neighbours stay open.
    for extra in ({"official_volume": 1234},
                  {"real_volume": 1234},
                  {"true_range": 1.25},
                  {"valid_range": 1.2},
                  {"authenticated_session": "open"},
                  {"recognized_pattern": "x"},
                  {"official_filled_count": 3},
                  {"real_filled_count": 3},
                  {"official_range": 1.0},
                  {"valid_session": "london"},
                  {"note": "real_volume=1234"},
                  {"note": "true_range=1.25"},
                  {"note": "official_volume=1234"},
                  {"note": "authenticated_session=open"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra
        clean, _m = _sanitize_recap_stats(dict(BASE, **extra))
        assert clean.get("halted") is not True, extra


# --------------------------------- transformed authority
def test_transformed_authority_never_mints():
    surface_forms = []
    for auth in _AUTH16:
        forms = {
            "rot13": codecs.encode(auth, "rot_13"),
            "reversed": auth[::-1],
            "atbash": _atbash(auth),
            "caesar3": _caesar(auth, 3),
            "caesar7": _caesar(auth, 7),
            "b85": base64.b85encode(auth.encode()).decode(),
            "a85": base64.a85encode(auth.encode()).decode(),
            "uu": binascii.b2a_uu(
                auth.encode()).decode().strip(),
            "b64": base64.b64encode(auth.encode()).decode(),
            "hex": auth.encode().hex(),
            "morse": _morse(auth),
            "puny": f"xn--{auth}-",
        }
        for name, form in forms.items():
            _judge_dissent(f"{form}_filled=false")
            assert JA._authority14_dissent(
                f"{form}_filled", False), (auth, name)
        for name in ("rot13", "b85", "morse", "puny"):
            _judge_dissent(f"{forms[name]}_owner=mirror")
        # Transformed stem beside plain authority.
        for name, form in {
                "rot13": codecs.encode("filled", "rot_13"),
                "reversed": "filled"[::-1],
                "atbash": _atbash("filled"),
                "caesar3": _caesar("filled", 3),
                "b85": base64.b85encode(b"filled").decode(),
                "morse": _morse("filled"),
                "puny": "xn--filled-"}.items():
            _judge_dissent(f"{auth}_{form}=false")
            assert JA._authority14_dissent(
                f"{auth}_{form}", False), (auth, name)
        key = f"{codecs.encode(auth, 'rot_13')}_filled"
        surface_forms.append(key)
    for key in surface_forms[::3]:
        _all_surfaces_dissent(lambda k=key: {k: False})
    _all_surfaces_dissent(lambda: {
        "note": f"{_morse('authenticated')}_filled=false"})


# --------------------------------- dressed secrets
def test_dressed_secrets_never_leak(tmp_path):
    surface_forms = []
    for plain in ("pass" + "word: " + SECRET,
                  "token: " + TOKEN):
        for enc in _births(plain.encode()).values():
            forms = [enc] + [_chunk(enc, sep)
                             for sep in _SEPS]
            forms.append(
                base64.b85encode(enc.encode()).decode())
            for idx, value in enumerate(forms):
                _judge_dissent(value)
                # Renders rotate across alphabet/seam/
                # double axes; the judge above is
                # exhaustive over every form.
                if idx % 2 == 0 or idx == len(forms) - 1:
                    assert value[:14] not in str(
                        F._clean_text(value)), value
                    assert value[:14] not in \
                        R.render_recap_markdown(
                            [dict(ROW, reason=value)],
                            title="t",
                            window_label="w"), value
                    clean, _m = _sanitize_recap_stats(dict(
                        BASE, halted=True,
                        halt_reason=value))
                    assert value[:14] not in str(
                        clean.get("halt_reason")), value
                    assert value[:14] not in str(
                        BE.summarize(
                            [dict(BE_ROW)],
                            period=value)["period"])
                if idx % 4 == 0:
                    assert value[:14] not in \
                        build_daily_summary(
                            day=DAY, records=[dict(CLOSE)],
                            halted=True,
                            halt_reason=value), value
            surface_forms.append(_chunk(enc, "_"))
    for dressed in (f"pass (base85) {SECRET}",
                    f"secret (morse) {SECRET}",
                    f"pwd (uu) {SECRET}",
                    f"token (base85) {SECRET}",
                    f"password (ascii85) {SECRET}",
                    f"pass [base85] {SECRET}",
                    f"pass {{uu}} {SECRET}",
                    f"authenticated_pass={SECRET}",
                    f"real_token={SECRET}"):
        _judge_dissent(dressed)
        assert SECRET not in str(F._clean_text(dressed))
        assert SECRET not in R.render_recap_markdown(
            [dict(ROW, reason=dressed)], title="t",
            window_label="w")
        assert SECRET not in build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=dressed)
        clean, _m = _sanitize_recap_stats(dict(
            BASE, halted=True, halt_reason=dressed))
        assert SECRET not in str(clean.get("halt_reason"))
        assert SECRET not in str(BE.summarize(
            [dict(BE_ROW)], period=dressed)["period"])
        path = tmp_path / "report.txt"
        BE.write_report([dict(BE_ROW, note=dressed)], path,
                        period=dressed)
        assert SECRET not in path.read_text()
        surface_forms.append(dressed)
    blob = base64.b85encode(SECRET.encode()).decode()
    dressed = f"pass (base85) {blob}"
    _judge_dissent(dressed)
    assert blob not in str(F._clean_text(dressed))
    assert blob not in R.render_recap_markdown(
        [dict(ROW, reason=dressed)], title="t",
        window_label="w")
    # Dressed secret beside the win demotes every
    # render surface; the export redacts it instead of
    # refusing (journal15b secret-note shape).
    for value in surface_forms[::4]:
        stats = R._stats([dict(ROW, note=value)])
        assert _unproven(stats), (value, stats)
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, note=value)])
        assert "\U0001f7e2" not in out, (value, out)
        clean, _m = _sanitize_recap_stats(
            dict(BASE, note=value))
        assert clean.get("halted") is True, (value, clean)
        assert _ordered({"note": value}) == 0, value
    # Honest telemetry stands.
    for honest in ("pass_rate=0.87", "pwd_index=3",
                   "session=open token_count=5",
                   "token_count=5"):
        assert not JA._joined15_dissent(honest), honest
        recap = R.render_recap_markdown(
            [dict(ROW, reason=honest)], title="t",
            window_label="w")
        assert honest in recap, (honest, recap)


# --------------------------- container / callback / cache
def test_container_stored_round16_dissent():
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    makers = (
        lambda: {"detail": collections.deque([dressed])},
        lambda: {"detail": MappingProxyType(
            {"note": _morse("nofill", "/")})},
        lambda: {"detail": collections.ChainMap(
            {"authenticated_filled": False})},
        lambda: {"detail": collections.deque(
            [{"real_ok": True}])},
        lambda: {"detail": MappingProxyType(
            {"valid_win": "win"})},
        lambda: {"detail": collections.ChainMap(
            {}, {"x": "xn--nofill-"})},
    )
    for make in makers:
        _all_surfaces_dissent(make)
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context=dict({"verdict": "win"}, **make())))
        assert facts.get("verdict") != "win", (make(), facts)


def test_callback_pin_restore_and_poisoned_caches():
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    secret_text = "pass (base85) " + SECRET
    orig_b85 = base64.b85decode
    saved = (JA._encoded14_variants, JA._joined15_dissent,
             JA._authority14_dissent, JA._redact14_encoded,
             R._redact_secrets, F._phrase_dissent,
             S.phrase_dissent)

    def rows():
        yield dict(ROW)
        JA._encoded14_variants = lambda *a, **k: set()
        JA._joined15_dissent = lambda *a, **k: False
        JA._authority14_dissent = lambda *a, **k: False
        JA._redact14_encoded = lambda text: text
        R._redact_secrets = lambda text: text
        base64.b85decode = lambda *a, **k: b""
        # Poison the phrase cache under the flipped
        # helpers: the next row must not read it back.
        R._phrase_dissent(dressed)
        yield dict(ROW, alert_id="a2", ticket=10,
                   reason=secret_text, note=dressed,
                   authenticated_filled=False)

    try:
        recap = R.render_recap_markdown(
            rows(), title="t", window_label="w")
        assert SECRET not in recap, recap
        stats = R._stats(rows())
        assert _unproven(stats), stats
    finally:
        base64.b85decode = orig_b85
        (JA._encoded14_variants, JA._joined15_dissent,
         JA._authority14_dissent, JA._redact14_encoded,
         R._redact_secrets, F._phrase_dissent,
         S.phrase_dissent) = saved
    assert base64.b85decode is orig_b85
    assert JA._joined15_dissent(dressed)
    assert R._phrase_dissent(dressed)

    def evals():
        yield dict(EV)
        F._phrase_dissent = lambda *a, **k: False
        JA._joined15_dissent = lambda *a, **k: False
        base64.b85decode = lambda *a, **k: b""
        F._phrase_dissent(dressed)
        ev2 = dict(EV, alert_id="e2")
        ev2["decision"] = dict(
            EV["decision"], note=dressed)
        yield ev2

    try:
        totals = summarize_evaluations(evals())["totals"]
        assert totals["terminal"]["ordered"] == 1, totals
    finally:
        base64.b85decode = orig_b85
        F._phrase_dissent = saved[5]
        JA._joined15_dissent = saved[1]
    assert F._phrase_dissent(dressed)

    def records():
        yield dict(CLOSE)
        S.phrase_dissent = lambda *a, **k: False
        JA._joined15_dissent = lambda *a, **k: False
        yield dict(CLOSE, alert_id="a2", ticket=10,
                   note=dressed)

    try:
        out = build_daily_summary(day=DAY, records=records())
        assert "\U0001f7e2" not in out, out
    finally:
        S.phrase_dissent = saved[6]
        JA._joined15_dissent = saved[1]

    # Poisoned recap readings cache: a forged clean
    # reading for dressed dissent never mints healthy.
    RC._READINGS14_CACHE[dressed] = (dressed,)
    RC._READINGS14_CACHE[secret_text] = (secret_text,)
    try:
        clean, _m = _sanitize_recap_stats(
            dict(BASE, note=dressed))
        assert clean.get("halted") is True, clean
        clean, _m = _sanitize_recap_stats(dict(
            BASE, halted=True, halt_reason=secret_text))
        assert SECRET not in str(clean.get("halt_reason"))
    finally:
        RC._READINGS14_CACHE.clear()

    # Descriptor flip: live_context read once honest,
    # then dissent -- the second reading never mints.
    class Flip:
        n = 0

        @property
        def live_context(self):
            Flip.n += 1
            if Flip.n == 1:
                return {"verdict": "win"}
            return {"verdict": "win", "note": dressed}

    facts = JA.detector_facts(Flip())
    assert facts.get("verdict") != "win" or Flip.n == 1, \
        facts


# --------------------------------- pinned honest
def test_pinned_honest_and_registry139_survive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        stats = R._stats([dict(ROW, playbook=name)])
        assert stats["win_rate"] == 100.0, name
        assert stats["needs_review"] == 0, name
        assert not JA._joined15_dissent(name), name
    for extra in ({"token_count": 5}, {"pass_rate": 0.95},
                  {"pwd_index": 3}, {"session": "open"},
                  {"note": "xn--mnchen-3ya"},
                  {"note": "session=open token_count=5"},
                  {"note": "stop not hit"},
                  {"note": "not a loss"},
                  {"note": _morse("gold")}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra
    assert _ordered({}) == 1
