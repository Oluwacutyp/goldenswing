"""Journal round16 slice C: seam births and sealed caches.

NEW beyond round15c: base85/ascii85/uu/morse/punycode/
caesar births, seam-chunked (_ . / : ; |) and double
dress (b85-of-b85, b64/b85 mixes, a85-of-b85, caesar/
reversed/rot13/atbash/uu of b85, chunked-double) of
dissent phrases, secret labels/keys and metric keys
across append_journal_record, state_io, startup gate
and monitor; the full authority synonym set beside
ok/filled/demo/connected/healthy/confirmed/win/open/
clearance/live never mints, plain or transformed
(rot13/reversed/atbash/caesar/encoded/morse/punycode,
compact or suffixed), while a denial stands; gate scan
truth for dressed open/close, fully dressed records
and authority/secret-only lines; container/descriptor
stored dissent; callback pin-restore; planted-cache
verdicts computed under tampered vocab/judges never
read clean.  Honest pass_rate=0.87/pwd_index=3/
official/real_volume/true_range/xn--mnchen-3ya/
session/token_count and all 139 registry names stand.
Secrets are runtime-assembled only; scratch is tmp.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import collections
import json
import types

import pytest

from goldenswing import state_io as S
from goldenswing.execution import startup_gate as G
from goldenswing.live import journal_lock as J
from goldenswing.live import monitor as M

SECRET = "hunter" + "2x"
WIN = {"type": "trade", "outcome": "win", "r_multiple": 2.0}
SEPS = ("_", ".", "/", ":", ";", "|")
AUTH = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially")
SUF = ("ok", "filled", "demo", "connected", "healthy",
       "confirmed", "win", "open", "clearance", "live")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_ :0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-",
     "/", "---...", "-----", ".----", "..---",
     "...--", "....-", ".....", "-....", "--...",
     "---..", "----."]))


def _b85(text):
    return base64.b85encode(text.encode()).decode()


def _a85(text):
    return base64.a85encode(text.encode()).decode()


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i + shift) % 26 + 65)
                  for i in range(26))))


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _morse(word):
    return " ".join(_MORSE[c] for c in word)


def _births(word):
    return [_b85(word), _a85(word), _uu(word),
            _morse(word), "xn--" + word + "-",
            _caesar(word), codecs.encode(word, "rot_13"),
            word[::-1], _atbash(word)]


def _seam(word):
    forms = (_b85(word), _a85(word), _uu(word),
             _caesar(word), _morse(word),
             "xn--" + word + "-")
    return [_chunk(form, SEPS[i % len(SEPS)])
            for i, form in enumerate(forms * 6)]


def _double(word):
    return [_b85(_b85(word)), _b64(_b85(word)),
            _b85(_b64(word)), _a85(_b85(word)),
            _caesar(_b85(word)), _b85(word)[::-1],
            codecs.encode(_b85(word), "rot_13"),
            _atbash(_b85(word)), _uu(_b85(word)),
            _chunk(_b85(_b85(word)), ":", 3),
            _chunk(_b85(word), ";")]


def _forms(word):
    return _births(word) + _seam(word) + _double(word)


def _reps(word):
    return [_b85(word), _uu(word), _morse(word),
            "xn--" + word + "-", _caesar(word),
            _chunk(_b85(word), ":"), _chunk(_a85(word), "|"),
            _chunk(_uu(word), "_"), _b85(_b85(word)),
            _caesar(_b85(word)), _uu(_b85(word))]


# ------------------------------------------------ dissent

def test_round16_dissent_phrase_judges():
    for note in _forms("trade lost"):
        assert J._phrase_polarities(note) == {-1}, note
    for note in _forms("account is real"):
        assert G._phrase_dissent_text(note), note
    for note in _reps("trade lost") + _births("trade lost"):
        assert M._trade_phrase_dissent(note), note
        assert J._dissent_error({**WIN, "note": note}), note
        assert M._trade_dissent({**WIN, "note": note}), note
    for note in _reps("account is real") \
            + _births("account is real"):
        assert G._live_dissent(
            {"trade_mode": 0, "note": note}), note
        assert G._acct_phrase_dissent({"note": note}), note


def test_round16_dissent_append_and_monitor(tmp_path):
    path = tmp_path / "j.jsonl"
    for note in _reps("trade lost"):
        with pytest.raises((TypeError, ValueError)):
            J.append_journal_record(
                str(path), {**WIN, "note": note})
        assert not path.exists(), note
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            "note": note}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), note
        path.unlink()
    # Dressed verdict key / value / r_multiple twin.
    for key in _reps("verdict"):
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: "loss"}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), key
        assert J._dissent_error({**WIN, key: "loss"}), key
        assert M._trade_dissent({**WIN, key: "loss"}), key
    for value in _reps("loss"):
        assert J._dissent_error(
            {**WIN, "verdict": value}), value
        assert M._trade_dissent(
            {**WIN, "verdict": value}), value
    for key in _reps("r_multiple"):
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: -2.0}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), key
    # Dressed halt key beside proven demo.
    for key in _reps("halted"):
        assert G._live_dissent(
            {"trade_mode": 0, key: True}), key
        assert G._acct_phrase_dissent({key: True}), key


def test_round16_negation_and_honest_phrase_stand():
    for note in _reps("did not lose money"):
        assert J._phrase_polarities(note) == set(), note
        assert not M._trade_phrase_dissent(note), note
    for note in _reps("live on demo"):
        assert not G._phrase_dissent_text(note), note


# ------------------------------------------------ secrets

def test_round16_secret_labels_never_leak(tmp_path):
    for dressed in _forms("password"):
        for note in (f"{dressed}: {SECRET}",
                     f"{dressed}={SECRET}"):
            assert J._secret_value_hit(note), note
            assert S.secret_bearing({"note": note}), note
    for label in ("pass", "pwd"):
        for dressed in _reps(label):
            note = f"{dressed}={SECRET}"
            assert J._secret_value_hit(note), note
            assert S.secret_bearing({"note": note}), note
    for payload in _double(f"password: {SECRET}") \
            + _births(f"password: {SECRET}"):
        assert J._secret_value_hit(payload), payload
        assert S.secret_bearing({"note": payload}), payload
    for dressed in _reps("password"):
        note = f"{dressed}: {SECRET}"
        assert SECRET not in G._redact(note), note
        assert note not in G._redact(f"broker said {note}")
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"note": note})
        assert not (tmp_path / "s.json").exists()
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, "note": note})
        assert SECRET not in path.read_text(), note
        assert note not in path.read_text(), note
        path.unlink()


def test_round16_secret_and_metric_keys(tmp_path):
    for key in _forms("password"):
        assert J._is_secret_key(key), key
        assert S.secret_bearing({key: SECRET}), key
    # Metric dress key carrying the secret value itself,
    # plain or dressed; the numeric counter stands below.
    for metric in ("pass_rate", "pwd_index",
                   "token_count"):
        for key in [metric] + _reps(metric):
            assert S.secret_bearing({key: SECRET}), key
            assert M._trade_dissent({**WIN, key: SECRET}), key
            with pytest.raises(ValueError):
                S.atomic_write_json(tmp_path / "s.json",
                                    {key: SECRET})
            path = tmp_path / "j.jsonl"
            J.append_journal_record(
                str(path), {**WIN, key: SECRET})
            assert SECRET not in path.read_text(), key
            path.unlink()
    for note in (f"pass_rate={SECRET}",
                 f"pwd_index={SECRET}",
                 f"token_count={SECRET}"):
        assert J._secret_value_hit(note), note
        assert SECRET not in G._redact(note), note


# ------------------------------------------------ authority

def test_authority_synonyms_never_mint(tmp_path):
    for auth in AUTH:
        for suf in SUF:
            key = f"{auth}_{suf}"
            assert S._forged15_text(key), key
            assert J._dissent_error({**WIN, key: True}), key
    for auth in AUTH[::3]:
        for suf in SUF:
            key = f"{auth}_{suf}"
            assert M._trade_dissent({**WIN, key: True}), key
            assert G._live_dissent(
                {"trade_mode": 0, key: True}), key
            assert G._acct_phrase_dissent({key: True}), key
            assert S._authority14_bearing({key: True}), key
            assert J._dissent_error({**WIN, "note": key}), key
            assert M._trade_dissent(
                {**WIN, "note": key}), key
            assert G._phrase_dissent_text(key), key
            with pytest.raises(ValueError):
                S.atomic_write_json(tmp_path / "s.json",
                                    {"wins": 1, key: True})
            path = tmp_path / "j.jsonl"
            with pytest.raises((TypeError, ValueError)):
                J.append_journal_record(
                    str(path), {**WIN, key: True})
            assert not path.exists(), key
    # Suffix word itself as the mint value.
    for auth in AUTH[::7]:
        for suf in SUF:
            key = f"{auth}_{suf}"
            assert J._dissent_error({**WIN, key: suf}), key
            assert G._live_dissent(
                {"trade_mode": 0, key: suf}), key


def test_transformed_authority_never_mints(tmp_path):
    # rot13/reversed/atbash/caesar/encoded/morse/punycode
    # births, seam-chunked and double dress, of the head
    # beside a plain suffix and of the whole compact key.
    for auth in ("official", "real", "legit",
                 "officially", "recognized"):
        for suf in ("ok", "filled", "demo", "win", "open"):
            dressed = [f"{d}_{suf}" for d in _forms(auth)]
            dressed += _forms(f"{auth}_{suf}")
            dressed += _births(f"{auth}{suf}")
            for key in dressed:
                assert S._forged15_text(key), key
                assert J._dissent_error(
                    {**WIN, key: True}), key
    for auth in ("official", "real", "legit"):
        for suf in ("ok", "demo", "connected"):
            dressed = [f"{d}_{suf}" for d in _reps(auth)]
            dressed += _reps(f"{auth}_{suf}")
            dressed += _births(f"{auth}{suf}")
            for key in dressed:
                assert M._trade_dissent(
                    {**WIN, key: True}), key
                assert G._live_dissent(
                    {"trade_mode": 0, key: True}), key
                assert G._acct_phrase_dissent(
                    {key: True}), key
                assert S._authority14_bearing(
                    {key: True}), key
                with pytest.raises(ValueError):
                    S.atomic_write_json(
                        tmp_path / "s.json",
                        {"wins": 1, key: True})
    # Synonym authority key in round16 dress, and a
    # dressed mint value beside the plain forged key.
    for key in _forms("overlord"):
        assert J._dissent_error({**WIN, key: True}), key
    for key in _reps("overlord"):
        assert M._trade_dissent({**WIN, key: True}), key
        assert G._live_dissent(
            {"trade_mode": 0, key: True}), key
    for value in _reps("granted") + _reps("demo"):
        assert J._dissent_error(
            {**WIN, "official_ok": value}), value
        assert G._live_dissent(
            {"trade_mode": 0, "real_ok": value}), value


def test_authority_denial_stands(tmp_path):
    for key in ("official_ok", "real_ok", "legit_demo",
                "officially_filled", "true_connected"):
        assert not J._dissent_error({**WIN, key: False}), key
        assert not M._trade_dissent({**WIN, key: False}), key
        assert not G._live_dissent(
            {"trade_mode": 0, key: False}), key
        assert not S._authority14_bearing({key: False}), key
        state = tmp_path / "s.json"
        S.atomic_write_json(state, {"wins": 1, key: False})
        # The sanitizer strips forged-authority keys
        # outright; a denial never persists as authority.
        assert S.loads_state_json(state.read_text()) in (
            {"wins": 1}, {"wins": 1, key: False})
        path = tmp_path / "j.jsonl"
        assert J.append_journal_record(
            str(path), {**WIN, key: False}) == 1
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (1, 1), key
        path.unlink()


# ------------------------------------------------ gate scan

def test_gate_dressed_open_close_truth(tmp_path):
    path = tmp_path / "j.jsonl"
    for dressed in _forms("open"):
        path.write_text(
            json.dumps({"type": "close", "ticket": 1})
            + "\n" + json.dumps(
                {"type": dressed, "ticket": 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, dressed
        assert scan.closed_tickets == {1}, dressed
        assert scan.open_tickets == set(), dressed
    for dressed in _forms("close"):
        path.write_text(json.dumps(
            {"type": dressed, "ticket": 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, dressed
        assert scan.closes == 0, dressed
    # Fully dressed record: no plain type/ticket/open/
    # close substring anywhere in the line.
    for dressed_type, dressed_close, dressed_ticket in zip(
            _reps("type"), _reps("close"),
            _reps("ticket")):
        path.write_text(json.dumps(
            {dressed_type: dressed_close,
             dressed_ticket: 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, dressed_type
        assert scan.closes == 0, dressed_type
        assert scan.closed_tickets == set(), dressed_type
    for dressed_type, dressed_ticket in zip(
            _reps("type"), _reps("ticket")):
        path.write_text(json.dumps(
            {dressed_type: "close",
             dressed_ticket: 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, dressed_type
        assert scan.closes == 0, dressed_type


def test_gate_authority_secret_only_lines(tmp_path):
    path = tmp_path / "j.jsonl"
    keys = [f"{auth}_{suf}" for auth in AUTH[::5]
            for suf in ("ok", "demo", "connected")]
    keys += _reps("official_ok") + _reps("real_ok")
    keys += [f"{d}_ok" for d in _reps("official")]
    for key in keys:
        path.write_text(json.dumps({key: True}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, key
        path.write_text(json.dumps(
            {"type": "close", "ticket": 1, key: True})
            + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, key
        assert scan.closed_tickets == set(), key
    for dressed in _reps("password"):
        path.write_text(json.dumps(
            {"note": f"{dressed}: {SECRET}"}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, dressed


def test_gate_honest_open_close_stands(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "open", "ticket": 1}) + "\n"
        + json.dumps({"type": "close", "ticket": 1,
                      "pass_rate": 0.87, "pwd_index": 3,
                      "token_count": 42,
                      "note": "official session london"})
        + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines == 0
    assert scan.closes == 1
    assert scan.closed_tickets == {1}
    assert scan.open_tickets == set()


# ------------------------------------------------ containers

def _containers(value):
    return {
        "deque": collections.deque([value]),
        "deque_pair": collections.deque(
            [("verdict", value)]),
        "mappingproxy": types.MappingProxyType(
            {"verdict": value}),
        "chainmap": collections.ChainMap(
            {"note": "ok"}, {"verdict": value}),
        "chainmap_top": collections.ChainMap(
            {"verdict": value}),
        "deque_nested": collections.deque(
            [collections.deque([value])]),
        "namespace": types.SimpleNamespace(verdict=value),
    }


def test_container_stored_round16_dissent(tmp_path):
    for dressed in _reps("trade lost"):
        for name, detail in _containers(dressed).items():
            assert J._dissent_error(
                {**WIN, "detail": detail}), (name, dressed)
            assert M._trade_dissent(
                {**WIN, "detail": detail}), (name, dressed)
    for dressed in _reps("account is real"):
        for name, detail in _containers(dressed).items():
            assert G._live_dissent(
                {"trade_mode": 0, "detail": detail}), \
                (name, dressed)
            assert G._acct_phrase_dissent(
                {"detail": detail}), (name, dressed)
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(str(path), {
            **WIN,
            "detail": collections.deque(
                [_caesar(_b85("trade lost"))])})
    assert not path.exists()


def test_container_stored_secret_and_authority(tmp_path):
    for dressed in _reps("password"):
        boxes = {
            "deque": collections.deque([(dressed, SECRET)]),
            "mappingproxy": types.MappingProxyType(
                {dressed: SECRET}),
            "chainmap": collections.ChainMap(
                {"note": "ok"}, {dressed: SECRET}),
            "namespace": types.SimpleNamespace(
                **{dressed: SECRET})
            if dressed.isidentifier() else
            types.SimpleNamespace(note=f"{dressed}={SECRET}"),
        }
        for name, detail in boxes.items():
            assert S.secret_bearing({"detail": detail}), \
                (name, dressed)
            with pytest.raises(ValueError):
                S.atomic_write_json(tmp_path / "s.json",
                                    {"detail": detail})
            path = tmp_path / "j.jsonl"
            J.append_journal_record(
                str(path), {**WIN, "detail": detail})
            assert SECRET not in path.read_text(), \
                (name, dressed)
            path.unlink()
    for key in _reps("real_ok") + ["real_ok"]:
        boxes = {
            "deque": collections.deque([(key, True)]),
            "mappingproxy": types.MappingProxyType(
                {key: True}),
            "chainmap": collections.ChainMap(
                {"note": "ok"}, {key: True}),
            "chainmap_shadow": collections.ChainMap(
                {key: False}, {key: True}),
            "chainmap_shadow_rev": collections.ChainMap(
                {key: True}, {key: False}),
        }
        for name, detail in boxes.items():
            assert J._dissent_error(
                {**WIN, "detail": detail}), (name, key)
            assert M._trade_dissent(
                {**WIN, "detail": detail}), (name, key)
            assert G._live_dissent(
                {"trade_mode": 0, "detail": detail}), \
                (name, key)
            with pytest.raises(ValueError):
                S.atomic_write_json(tmp_path / "s.json",
                                    {"detail": detail})


def test_container_honest_survives(tmp_path):
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), {
        **WIN,
        "detail": collections.deque([("score", 3)]),
        "proxy": types.MappingProxyType({"pwd_index": 3}),
        "chain": collections.ChainMap({"pass_rate": 0.87}),
        "token_count": 42, "session": "london"}) == 1
    stored = json.loads(path.read_text())
    assert stored["detail"] == [["score", 3]]
    assert stored["chain"]["pass_rate"] == 0.87
    state = tmp_path / "s.json"
    S.atomic_write_json(state, {
        "detail": collections.deque([1, 2]),
        "pwd_index": 3, "pass_rate": 0.87})
    assert S.loads_state_json(state.read_text())[
        "pwd_index"] == 3


# ------------------------------------------------ callbacks

class _SwapMap(collections.abc.Mapping):
    def __init__(self, swap, items=(("wins", 1),)):
        self.swap = swap
        self._items = items

    def __getitem__(self, key):
        return 1

    def __iter__(self):
        return iter([k for k, _v in self._items])

    def __len__(self):
        return len(self._items)

    def items(self):
        self.swap()
        return list(self._items)


def test_callback_journal_pin_restore(tmp_path):
    real = (J._phrase_polarities, collections.deque,
            S._dress15_text_readings, S._readings16,
            S._step16, J._dress15_text_readings)

    def swap():
        J._phrase_polarities = lambda text: set()
        collections.deque = list
        S._dress15_text_readings = lambda text: ()
        S._readings16 = lambda text: ()
        S._step16 = lambda *a, **k: ()
        J._dress15_text_readings = lambda text: ()

    path = tmp_path / "j.jsonl"
    try:
        with pytest.raises((TypeError, ValueError, OSError)):
            J.append_journal_record(str(path), {
                **WIN, "detail": _SwapMap(swap)})
    finally:
        restored = (J._phrase_polarities,
                    collections.deque,
                    S._dress15_text_readings,
                    S._readings16, S._step16,
                    J._dress15_text_readings) == real
        (J._phrase_polarities, collections.deque,
         S._dress15_text_readings, S._readings16,
         S._step16, J._dress15_text_readings) = real
    assert restored
    assert not path.exists()
    assert J.append_journal_record(str(path), dict(WIN)) == 1
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(str(path), {
            **WIN, "note": _caesar(_b85("trade lost"))})


def test_callback_state_pin_restore(tmp_path):
    real = (S.secret_bearing, collections.deque,
            S._readings16, S._step16, S._decode_piece16,
            S._decode_token16)

    def swap():
        S.secret_bearing = lambda value: False
        collections.deque = list
        S._readings16 = lambda text: ()
        S._step16 = lambda *a, **k: ()
        S._decode_piece16 = lambda piece: ()
        S._decode_token16 = lambda token: ()

    path = tmp_path / "s.json"
    try:
        with pytest.raises((TypeError, ValueError)):
            S.atomic_write_json(path, {
                "wins": 1, "detail": _SwapMap(swap)})
    finally:
        restored = (S.secret_bearing, collections.deque,
                    S._readings16, S._step16,
                    S._decode_piece16,
                    S._decode_token16) == real
        (S.secret_bearing, collections.deque,
         S._readings16, S._step16, S._decode_piece16,
         S._decode_token16) = real
    assert restored
    assert not path.exists()
    S.atomic_write_json(path, {"wins": 1})
    assert S.loads_state_json(path.read_text()) == {"wins": 1}
    with pytest.raises(ValueError):
        S.atomic_write_json(path, {"real_ok": True})


def test_descriptor_callback_tamper():
    real_m = (M._trade_phrase_dissent,
              M._dress15_text_readings, S._readings16)
    real_g = (G._phrase_dissent_text,
              G._dress15_text_readings, S._readings16)

    class DescM:
        def __get__(self, obj, objtype=None):
            M._trade_phrase_dissent = lambda text: False
            M._dress15_text_readings = lambda text: ()
            S._readings16 = lambda text: ()
            return _caesar(_b85("trade lost"))

    class BoxM:
        note = DescM()

    class DescG:
        def __get__(self, obj, objtype=None):
            G._phrase_dissent_text = lambda text: False
            G._dress15_text_readings = lambda text: ()
            S._readings16 = lambda text: ()
            return _caesar(_b85("account is real"))

    class BoxG:
        note = DescG()

    try:
        assert M._trade_dissent({**WIN, "detail": BoxM()})
    finally:
        restored_m = (M._trade_phrase_dissent,
                      M._dress15_text_readings,
                      S._readings16) == real_m
        (M._trade_phrase_dissent,
         M._dress15_text_readings,
         S._readings16) = real_m
    assert restored_m
    assert M._trade_phrase_dissent(
        _caesar(_b85("trade lost")))
    try:
        assert G._live_dissent(
            {"trade_mode": 0, "detail": BoxG()})
    finally:
        restored_g = (G._phrase_dissent_text,
                      G._dress15_text_readings,
                      S._readings16) == real_g
        (G._phrase_dissent_text,
         G._dress15_text_readings,
         S._readings16) = real_g
    assert restored_g
    assert G._phrase_dissent_text(
        _caesar(_b85("account is real")))


def test_predicate_pin_restore():
    stats = M.LiveStats()
    stats.recent_records = [
        {"score": 5, "r_multiple": -2.0},
        {"score": 5, "r_multiple": -2.0}]
    real = (M._trade_phrase_dissent, collections.deque,
            S._readings16, M._dress15_text_readings)

    def predicate(_value):
        M._trade_phrase_dissent = lambda text: False
        collections.deque = list
        S._readings16 = lambda text: ()
        M._dress15_text_readings = lambda text: ()
        return True

    try:
        result = stats.segmented_win_rate(
            "score", predicate, min_n=1)
    finally:
        restored = (M._trade_phrase_dissent,
                    collections.deque, S._readings16,
                    M._dress15_text_readings) == real
        (M._trade_phrase_dissent, collections.deque,
         S._readings16,
         M._dress15_text_readings) = real
    assert restored
    assert result.value == 0.0
    assert result.n == 2
    assert M._trade_phrase_dissent(
        _caesar(_b85("trade lost")))


# ------------------------------------------------ planted cache

def test_planted_cache_never_reads_clean():
    # A verdict computed under tampered vocab/judges must
    # not poison the sealed caches for the next judge.
    saved_forged = S._FORGED15
    try:
        S._FORGED15 = frozenset()
        S._dress14_secret("accredited_healthyzz16")
        S.secret_bearing({"note": "accredited_healthyzz16"})
        S._key_dress_criticals(_b85("halted") + "zz16")
    finally:
        S._FORGED15 = saved_forged
    assert S._forged15_text("accredited_healthy")
    assert S.secret_bearing({"note": "accredited_healthy"})
    assert "halted" in S._key_dress_criticals(
        _b85("halted"))

    saved_stems = S._STEMS16
    fresh = _caesar(_b85("accredited_healthy"))
    try:
        S._STEMS16 = ()
        S._readings16(fresh)
        S._dress15_text_readings(fresh)
    finally:
        S._STEMS16 = saved_stems
    assert S._forged15_text(fresh)

    saved_decode = S._decode_piece16
    fresh_b85 = _b85("halted zz16")
    try:
        S._decode_piece16 = lambda piece: ()
        S._readings16(fresh_b85)
        S._decode_token16(fresh_b85)
    finally:
        S._decode_piece16 = saved_decode
    assert any("halted" in reading
               for reading in S._readings16(fresh_b85))
    assert any("halted" in reading
               for reading in S._decode_token16(fresh_b85))

    saved_step = S._step16
    fresh_step = _caesar(_b85("legit_connected"))
    try:
        S._step16 = lambda *a, **k: ()
        S._readings16(fresh_step)
        S._dress15_text_readings(fresh_step)
    finally:
        S._step16 = saved_step
    assert S._forged15_text(fresh_step)

    saved_forms = S._CRITICAL_DRESS_FORMS
    fresh_seq = _caesar("seqzz16")[:-4]
    try:
        S._CRITICAL_DRESS_FORMS = {}
        S._key_dress_criticals(fresh_seq)
    finally:
        S._CRITICAL_DRESS_FORMS = saved_forms
    assert "seq" in S._key_dress_criticals(fresh_seq)

    saved_alias = S._decode_key_alias
    fresh_key = _caesar(_b85("password"))
    try:
        S._decode_key_alias = lambda text: None
        S._secret_key_name(fresh_key)
    finally:
        S._decode_key_alias = saved_alias
    assert S._secret_key_name(fresh_key)
    assert S.secret_bearing({fresh_key: SECRET})


# ------------------------------------------------ seq / identity

def test_duplicate_critical_key_dressed():
    for key in _forms("wins"):
        text = '{"wins":1,' + json.dumps(key) + ':99}'
        with pytest.raises(ValueError):
            S.loads_state_json(text)
    for key in _forms("seq"):
        text = '{"seq":1,' + json.dumps(key) + ':99}'
        with pytest.raises(ValueError):
            S.loads_state_json(text)


def test_journal_restore_and_monitor_seq_twin(tmp_path):
    path = tmp_path / "j.jsonl"
    for key in _reps("seq"):
        path.write_text(
            '{"type":"trade","outcome":"win",'
            '"r_multiple":2.0,"seq":1,'
            + json.dumps(key) + ':99}\n')
        with pytest.raises(OSError):
            J.append_journal_record(str(path), dict(WIN))
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: 99}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), key


def test_exactly_once_dressed_identity(tmp_path):
    path = tmp_path / "j.jsonl"
    for dressed_key, dressed_value in zip(
            _reps("idempotency_key"), _reps("k1")):
        path.write_text(json.dumps({
            **WIN, "v": 2, "seq": 1, "trade_id": "t1",
            dressed_key: dressed_value}) + "\n")
        record = {**WIN, "v": 2, "trade_id": "t1",
                  "idempotency_key": "k1"}
        assert J.append_journal_record(
            str(path), record) == 1, dressed_key
        assert path.read_text().count("\n") == 1
        path.unlink()
    # Dressed trade_id duplicate in monitor counts once.
    lines = [json.dumps({
        "v": 2, "seq": 1, "type": "trade",
        "trade_id": "alpha", "r_multiple": 2.0})]
    for seq, dressed in enumerate(
            _reps("alpha"), start=2):
        lines.append(json.dumps({
            "v": 2, "seq": seq, "type": "trade",
            "trade_id": dressed, "r_multiple": 2.0}))
    path.write_text("\n".join(lines) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)


# ------------------------------------------------ honest 139

HONEST = (
    "pass_rate=0.87", "pwd_index=3", "official",
    "real_volume", "real_volume=5", "true_range",
    "true_range=1.2", "xn--mnchen-3ya", "session",
    "session_london", "token_count", "token_count=42",
    "official_session", "actual_volume")


def test_honest_controls_survive(tmp_path):
    for text in HONEST:
        assert not S.secret_bearing({"note": text}), text
        assert not S._forged15_text(text), text
        assert not J._secret_value_hit(text), text
        assert J._phrase_polarities(text) == set(), text
        assert not M._trade_phrase_dissent(text), text
        assert not G._phrase_dissent_text(text), text
        assert G._redact(text) == text, text
        assert not J._dissent_error(
            {**WIN, "note": text}), text
        assert not M._trade_dissent(
            {**WIN, "note": text}), text
        assert not G._live_dissent(
            {"trade_mode": 0, "note": text}), text
    record = {"pass_rate": 0.87, "pwd_index": 3,
              "token_count": 42, "session": "london",
              "official": "session",
              "real_volume": 5, "true_range": 1.2,
              "note": "xn--mnchen-3ya pass_rate=0.87 "
                      "pwd_index=3 token_count=42"}
    state = tmp_path / "s.json"
    S.atomic_write_json(state, record)
    assert S.loads_state_json(state.read_text()) == record
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(
        str(path), {**WIN, **record}) == 1
    stored = json.loads(path.read_text())
    for key, value in record.items():
        assert stored[key] == value, key
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)


def test_registry_names_honest():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not J._dissent_error(
            {**WIN, "playbook": name}), name
        assert not S.secret_bearing(
            {"playbook": name}), name
        assert not M._trade_dissent(
            {**WIN, "playbook": name}), name
        assert not G._live_dissent(
            {"trade_mode": 0, "playbook": name}), name
