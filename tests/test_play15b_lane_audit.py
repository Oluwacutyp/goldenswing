"""Playbooks round15 slice B: base/common construction.

Failing-first on base 0b6f665, NEXT shapes beyond round14b:
chunked (space/newline/tab/hyphen) base64/hex, NATO, braille
and base32hex dissent twins beside exact geometry
(entry/sl/tp/side/dir/score/atr, encoded geometry text),
forged-authority/container dress, callback rebinding of the
gate helpers mid-seam, and pass/pwd/passwd secret dress that
must not leak while honest pass_rate survives.  Honest
setups/geometry and all 139 registry names preserved.
"""
import base64

import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B
from goldenswing.playbooks import common as C
from goldenswing.playbooks import signal_sanity as SS

IDX = pd.date_range("2026-01-05", periods=60, freq="h", tz="UTC")
SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")


def _frame():
    return pd.DataFrame(
        {"time": IDX, "open": 4000.0, "high": 4002.0,
         "low": 3998.0, "close": 4000.0, "volume": 100.0},
        index=IDX)


def _sig(**kw):
    sig = GoldenSignal(
        index=59, timestamp=IDX[59], direction=1, score=70.0,
        kind="k", factors=["honest"], entry_zone=(4000.0, 4000.0),
        entry_ref=4000.0, invalidation=3995.0,
        targets=[4010.0], atr=5.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


def _cand(context=None, thesis="thesis", outcome=None):
    out = outcome or Outcome(
        signal=_sig(), entry_index=59, exit_index=59,
        r_net=1.5, hold_bars=0, exit_reason="target")
    return B.Candidate(
        "pb15b", out, 70.0, thesis,
        {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0} if context is None else context)


def _sound(context=None, **kw):
    return B._sound_candidate(_cand(context, **kw), "pb15b", 60)


_BASE = {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0}


def _chunk(text, sep):
    return sep.join(text[i:i + 4]
                    for i in range(0, len(text), 4))


def _dress(word):
    raw = word.encode()
    b64 = base64.b64encode(raw).decode()
    hexed = raw.hex()
    b32 = base64.b32hexencode(raw).decode()
    return [
        b64, _chunk(b64, " "), _chunk(b64, "\n"),
        _chunk(b64, "\t"), _chunk(b64, "-"), b64.rstrip("="),
        hexed, " ".join(hexed[i:i + 2]
                        for i in range(0, len(hexed), 2)),
        "-".join(hexed[i:i + 2]
                 for i in range(0, len(hexed), 2)),
        " ".join(_NATO[c] for c in word),
        "-".join(_NATO[c] for c in word),
        word.translate(_BRAILLE),
        " ".join(word.translate(_BRAILLE)),
        b32, _chunk(b32, " "), _chunk(b32, "-"),
        b32.rstrip("="), b32.lower(),
    ]


# --------------------------------------- encoded dissent twins
def test_encoded_twins_beside_exact_geometry_refused():
    assert _sound() is True
    for stem, value in (
            ("entry", 10.0), ("sl", 10.0), ("tp", 1.0),
            ("side", -1), ("dir", -1), ("score", 999.0),
            ("atr", 999.0), ("direction", -1),
            ("stop", 10.0), ("target", 1.0),
            ("close", 9999.0), ("invalidation", 10.0)):
        for key in _dress(stem):
            assert _sound({**_BASE, key: value}) is False, \
                (stem, key)
            assert _sound(
                {**_BASE, "meta": {key: value}}) is False, \
                (stem, key)
    # Same-value encoded twin is still a second voice.
    assert _sound({**_BASE, "ZW50cnk=": 4000.0}) is False


def test_forged_authority_and_container_dress_refused():
    for extra in (
            {"official_entry": 10.0}, {"verified entry": 10.0},
            {"entry_official": 10.0}, {"officialentry": 10.0},
            {"canonical-score": 999.0},
            {"trusted_atr": 999.0}, {"official_close": 9999.0},
            {"official ZW50 cnk=": 10.0},
            {"verified_" + "entry".translate(_BRAILLE): 10.0},
            {"official echo november tango romeo yankee": 10.0},
            {"officialCLN78SJP": 10.0},
            {("entry",): 10.0}, {(("ZW50cnk=",),): 10.0},
            {b"entry": 10.0}, {("note", "official_entry"): 10.0},
            {"meta": {("entry",): 10.0}},
            {"note": ["official_entry", 10.0]},
            {"note": {"ZW50cnk="}},
            {"note": "official_entry"},
            {"note": "ZW50 cnk="},
    ):
        assert _sound({**_BASE, **extra}) is False, extra

    class LieStr(str):
        def __str__(self):
            return "note"

    assert _sound({**_BASE, LieStr("ZW50cnk="): 10.0}) is False
    assert _sound({**_BASE, LieStr("official_entry"): 10.0}) \
        is False


def test_encoded_geometry_text_refused():
    blob = '{"direction": -1, "entry": 10}'
    b64 = base64.b64encode(blob.encode()).decode()
    hexed = blob.encode().hex()
    b32 = base64.b32hexencode(blob.encode()).decode()
    for note in (
            _chunk(b64, " "), _chunk(b64, "\n"),
            _chunk(b64, "\t"), _chunk(b64, "-"),
            " ".join(hexed[i:i + 2]
                     for i in range(0, len(hexed), 2)),
            "-".join(hexed[i:i + 2]
                     for i in range(0, len(hexed), 2)),
            _chunk(b32, " "), _chunk(b32, "-"),
            ("delta india romeo echo charlie tango india "
             "oscar november=-1"),
            "direction".translate(_BRAILLE) + "=-1",
            "echo november tango romeo yankee=10",
            "official_entry=10", "verified entry=10",
            '{"official_entry": 10}',
            base64.b64encode(b"direction=-1").decode(),
            _chunk(base64.b64encode(
                b"direction=-1").decode(), " "),
    ):
        assert _sound({**_BASE, "note": note}) is False, note
    assert _sound(thesis=_chunk(b64, " ")) is False
    assert B._sound_signal(
        _sig(factors=[_chunk(b64, "-")]), 59) is False
    assert B._sound_signal(
        _sig(kind="official_entry=10"), 59) is False


def test_signal_outcome_candidate_attr_twins_refused():
    for attr, value in (
            ("ZW50cnk=", 10.0), ("official_entry", 10.0),
            ("c2NvcmU=", 999.0), ("pass", SECRET)):
        sig = _sig()
        setattr(sig, attr, value)
        assert B._sound_signal(sig, 59) is False, attr
        out = Outcome(signal=_sig(), entry_index=59,
                      exit_index=59, r_net=1.5, hold_bars=0,
                      exit_reason="target")
        setattr(out, attr, value)
        assert _sound(outcome=out) is False, attr
        cand = _cand()
        setattr(cand, attr, value)
        assert B._sound_candidate(cand, "pb15b", 60) is False, \
            attr


# --------------------------------------- secret dress / honest
def test_pass_pwd_passwd_secret_dress_no_leak():
    for extra in (
            {"pass": SECRET}, {"pass_value": SECRET},
            {"pwd_value": SECRET}, {"passwd_value": SECRET},
            {"cGFzcw==": SECRET},
            {"papa alpha sierra sierra": SECRET},
            {"pass".translate(_BRAILLE): SECRET},
            {"official_pass": SECRET},
            {"note": f"pass is {SECRET}"},
            {"note": f"pass={SECRET}"},
            {"note": f"pwd is {SECRET}"},
            {"note": f"passwd: {SECRET}"},
            {"note": f"pass {SECRET}"},
            {"meta": {"pass": SECRET}},
    ):
        assert _sound({**_BASE, **extra}) is False, extra
    assert _sound(thesis=f"pass is {SECRET}") is False
    assert B._sound_signal(
        _sig(factors=[f"pass={SECRET}"]), 59) is False
    assert B._sound_signal(
        _sig(kind=f"pass is {SECRET}"), 59) is False
    out = Outcome(signal=_sig(), entry_index=59, exit_index=59,
                  r_net=1.5, hold_bars=0,
                  exit_reason=f"pass is {SECRET}")
    assert _sound(outcome=out) is False
    assert B._state_facts_ok({"pass": SECRET}) is False
    assert B.canonical_instrument(f"pass={SECRET}") == ""
    # Honest neighbours survive.
    assert _sound({**_BASE, "pass_rate": 0.87,
                   "pwd_changed_at": "2026-01-01",
                   "note": "pass rate rose"}) is True
    assert B._state_facts_ok({"pass_rate": 0.87}) is True


def test_trigger_and_verdict_dress_dropped_or_refused():
    snap = B.snapshot_trigger_context({
        "direction": 1, "entry": 4000.0, "stop": 3995.0,
        "target": 4010.0, "ZW50cnk=": 10.0,
        "official_entry": 10.0, "pass": SECRET,
        "note": f"pass is {SECRET}", "pass_rate": 0.87})
    # Fail-closed either way: the twin/secret facts are
    # dropped, or the whole trigger poisons to no
    # direction; they never ride beside the exact facts.
    assert snap["direction"] in (0, 1)
    if snap["direction"] == 1:
        assert snap["entry"] == 4000.0
        assert snap["pass_rate"] == 0.87
    assert SECRET not in repr(snap)
    assert "ZW50cnk=" not in snap
    assert "official_entry" not in snap and "pass" not in snap
    honest = B.snapshot_trigger_context({
        "direction": 1, "entry": 4000.0, "pass_rate": 0.87})
    assert honest["direction"] == 1
    assert honest["pass_rate"] == 0.87

    def verdict(**kw):
        args = {
            "playbook": "pb15b", "status": "valid",
            "direction": 1, "score": 70.0,
            "invalidation": 3995.0, "costs": 0.0,
            "entry": 4000.0, "stop": 3995.0,
            "target": 4010.0, "pattern": "p", "reason": "ok",
            "trigger_context": {"direction": 1,
                                "entry": 4000.0,
                                "stop": 3995.0,
                                "target": 4010.0}}
        args.update(kw)
        return B.PlaybookVerdict(**args)

    assert B._sound_verdict(verdict(), "pb15b", 1) is True
    assert B._sound_verdict(
        verdict(reason=f"pass is {SECRET}"), "pb15b", 1) is False
    assert B._sound_verdict(
        verdict(pattern="official_entry=10"), "pb15b", 1) is False
    assert B._sound_verdict(
        verdict(location={"pass": SECRET}), "pb15b", 1) is False
    assert B._sound_verdict(
        verdict(location={"ZW50cnk=": 10.0}), "pb15b", 1) is False
    assert B._sound_verdict(
        verdict(costs={"pass": 1.0}), "pb15b", 1) is False
    assert B._sound_verdict(
        verdict(location={"pass_rate": 0.87}), "pb15b", 1) is True


def test_evaluate_and_scan_error_secret_no_leak():
    class Pb(B.Playbook):
        name = "pb15b"
        live = True

        def candidates(self, ctx):
            raise RuntimeError(f"pass is {SECRET}")

        def evaluate(self, bars, ctx):
            raise RuntimeError(f"pwd: {SECRET}")

    verdicts = B.evaluate_all_playbooks(
        [Pb()], _frame(), {"direction": 1})
    assert verdicts[0].status == "invalid"
    assert SECRET not in verdicts[0].reason
    ctx = B.EngineContext(df=_frame(), states=[], years=1.0,
                          instrument="XAUUSD")
    pb = Pb()
    assert pb.candidates(ctx) == []
    assert SECRET not in (pb.last_error or "")


# --------------------------------------- callback rebinding
def test_callback_rebinding_gate_helpers_restored():
    ctx = B.EngineContext(df=_frame(), states=[], years=1.0,
                          instrument="XAUUSD")
    pre = _cand()

    def make(mut):
        class Pb(B.Playbook):
            name = "pb15b"
            live = True

            def candidates(self, ctx):
                mut()
                return [pre]
        return Pb()

    cases = [
        (B, "_fact_canon", lambda k: None),
        (B, "_decoded_text_variants", lambda t: [t]),
        (B, "_stamp_value", lambda v: None),
        (B, "_FACT_SPELLINGS", {}),
        (B, "_TEXT_ASSIGN_RE", __import__("re").compile("(?!)")),
        (B, "_key_dissent15", lambda k: False),
        (B, "_secret_dress15", lambda t: False),
        (C, "_summary_key_dissent15", lambda k: False),
    ]
    for module, attr, fake in cases:
        original = getattr(module, attr)
        try:
            out = make(
                lambda m=module, a=attr, f=fake:
                setattr(m, a, f)).candidates(ctx)
            assert out == [], (module.__name__, attr)
            assert getattr(module, attr) is original, attr
        finally:
            setattr(module, attr, original)
    assert len(make(lambda: None).candidates(ctx)) == 1


def test_common_promotion_dress_and_callback():
    honest = {"trades": 40, "total_r": 10.0, "pf": 2.0,
              "pass_rate": 0.87}
    assert C.promotion_verdict(honest)[0] is True
    for extra in (
            {"pass": SECRET}, {"dHJhZGVz": 1},
            {"dHJh ZGVz": 1}, {"official_pf": 0.1},
            {"tango romeo alpha delta echo sierra": 1},
            {"trades".translate(_BRAILLE): 1},
            {"EHP62P35EC======": 1},
            {("trades",): 1},
            {"note": f"pass is {SECRET}"},
    ):
        ok, why = C.promotion_verdict({**honest, **extra})
        assert ok is False, extra
        assert SECRET not in why

    saved_plain = C._plain_num
    saved_norm = SS.normalize_key

    class EvilDict(dict):
        def items(self):
            C._plain_num = lambda v: 9999.0
            SS.normalize_key = lambda k: None
            return super().items()

    try:
        ok, _why = C.promotion_verdict(EvilDict(honest))
        assert ok is False
        assert C._plain_num is saved_plain
        assert SS.normalize_key is saved_norm
    finally:
        C._plain_num = saved_plain
        SS.normalize_key = saved_norm
    assert C.promotion_verdict(honest)[0] is True


# --------------------------------------- honest / 139
def test_honest_near_misses_and_139_preserved():
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert _sound({**_BASE, name: 1.0}) is True, name
    for extra in (
            {"official_volume": 1.0}, {"true_range": 2.0},
            {"canonical_form": 1.0},
            {"verified_session": "london"},
            {"charlie lima oscar": 1.0},
            {"hotel india": 1.0},
            {"clo".translate(_BRAILLE): 1.0},
            {"CDM6USR": 1.0},
            {"score": 70.0, "atr": 5.0, "dir": 1,
             "pass_rate": 0.87},
            {"note": "pin bar rejection at london open"},
    ):
        assert _sound({**_BASE, **extra}) is True, extra
