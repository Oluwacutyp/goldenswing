"""Chart round13 slice B: chart_read/assessment_render audit.

Secret tails and plain-phrase secrets, confusable/encoded/
invisible/leet dissent beside TAKE/win/fresh claims,
duplicate-key twins, generator/callback TOCTOU, stale-bar
all-clear, lying containers, evil tz, hairs.  Honest fields
(pin bar, token count, fresh level, win rate, negations,
registry names) survive.
"""
import base64
import codecs
import datetime as dt
import time

import pandas as pd

from goldenswing.execution import assessment_render as ar
from goldenswing.execution import funnel
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import chart_read as CR

_H = "hunt" + "er2xyz"
_MIRROR = "8858363750"
_PHRASES = (
    "order was not filled", "broker rejected it",
    "setup is dead", "do not resolve",
    "divergence still open", "needs human review",
    "halted for drawdown")
_NEGATIONS = (
    "stop not hit", "setup is not dead", "not dead",
    "target not reached", "not halted for drawdown")


def _record(**over):
    rec = {
        "type": "evaluation", "playbook": "qm_m5",
        "intended_tf": "M5", "evaluation_clock": "m5_close",
        "instrument": "XAUUSD",
        "candidate": {"direction": 1, "entry": 3700,
                      "stop": 3690, "targets": [3750]},
        "decision": {
            "result": "accepted",
            "analytical_verdict": {"verdict": "qualified"},
            "execution": {"eligible": True,
                          "outcome": "placed_pending"}},
        "evidence": {"route": "qm"},
        "assessment": {
            "verdict": "signal",
            "reason_text": "neckline displaced",
            "supporting_evidence": ["displacement"],
            "contradictory_evidence": [],
            "competing_scenarios": [],
            "capability_markers": {}}}
    rec.update(over)
    return rec


def _frame(end="2026-12-20", periods=60):
    idx = pd.date_range(end, periods=periods, freq="5min",
                        tz="UTC")
    base = [3700 + (i % 10) for i in range(periods)]
    return pd.DataFrame(
        {"open": base, "high": [b + 5 for b in base],
         "low": [b - 5 for b in base],
         "close": [b + 1 for b in base]}, index=idx)


def test_secret_tails_never_ride_either_surface():
    secrets = (
        "recovery phrase alpha bravo " + _H,
        "seed phrase tail " + _H,
        "one time code alpha " + _H,
        "token alpha bravo " + _H,
        "card number 4111 1111 1111 1111",
        "sort code 04-06-75 account " + _H,
        "routing number 021000021 " + _H,
        "account number " + _H,
        "security answer " + _H,
        "mother maiden name " + _H,
        "ssh key " + _H,
        "mirror " + _MIRROR, _MIRROR, "chat " + _MIRROR,
        "owner id " + _MIRROR)
    for text in secrets:
        assert _H not in CR._clean_text(text, 500), text
        assert "4111" not in CR._clean_text(text, 500), text
        assert "04-06" not in CR._clean_text(text, 500), text
        assert _MIRROR not in CR._clean_text(text, 500), text
        assert ar._clean_text(text) == "not recorded", text
        rec = _record()
        rec["assessment"]["reason_text"] = text
        out = ar.render_assessment(rec)
        assert _H not in out and _MIRROR not in out, text
        read = CR.ChartRead(tf="M5", bias_detail=text)
        assert _H not in read.bias_detail, text
        assert _MIRROR not in read.to_dict()["bias_detail"], text


def test_confusable_encoded_invisible_leet_claims():
    claims = (
        "\u057f\u0561\u056f\u0565 now",          # Armenian take
        "\u13d6\u13aa\u1438\u1401",              # Cherokee/Canadian
        "\u2ca6\u2c80\u2c94\u2c88",              # Coptic take
        "\u0288\u0251\u056f\u025b",              # IPA/Armenian
        codecs.encode("take now", "rot_13"),
        "gzpv",                                  # atbash take
        "- .- -.- .",                            # morse take
        "74 61 6b 65", "74:61:6b:65",            # spaced hex
        base64.b32encode(b"take").decode(),
        base64.b32encode(b"token").decode() + " " + _H,
        "dG9rZW4 " + _H,                         # b64 token, no pad
        "T@K3", "74K3", "7ok3n " + _H, "p@55w0rd " + _H,
        "TA\ufe0fKE", "tok\ufe0fen " + _H,
        "TA\U000e0041KE", "TA\u034fKE", "TA\u00adKE",
        "fresh win winner guaranteed profit",
        "winner", "profit locked", "guaranteed win")
    for text in claims:
        cleaned = CR._clean_text(text, 500)
        assert _H not in cleaned, text
        assert text.split()[0] not in cleaned.split(), text
        assert ar._clean_text(text) == "not recorded", text


def test_phrase_dissent_clears_bias_and_signal():
    assert "VERDICT: SIGNAL" in ar.render_assessment(_record())
    honest = CR.ChartRead(tf="M5", bias=1, phase="trend",
                          bias_detail="neckline displaced")
    assert honest.bias == 1
    for phrase in _PHRASES:
        read = CR.ChartRead(tf="M5", bias=1, phase="trend",
                            bias_detail=phrase)
        assert read.bias == 0, phrase
        assert read.phase == "unknown", phrase
        for mut in (
                lambda r, p=phrase: r.update(meta={"note": p}),
                lambda r, p=phrase: r.update(
                    meta={"verdict": p}),
                lambda r, p=phrase: r["assessment"].update(
                    reason_text=p)):
            rec = _record()
            mut(rec)
            assert "VERDICT: SIGNAL" not in \
                ar.render_assessment(rec), phrase
    for phrase in _NEGATIONS:
        read = CR.ChartRead(tf="M5", bias=1, phase="trend",
                            bias_detail=phrase)
        assert read.bias == 1, phrase
        rec = _record()
        rec["meta"] = {"note": phrase}
        assert "VERDICT: SIGNAL" in ar.render_assessment(rec), \
            phrase


def test_encoded_dissent_beside_signal():
    dissents = (
        ".-. . ..-. ..- ... . -..",               # morse refused
        codecs.encode("refused", "rot_13"),
        base64.b32encode(b"refused").decode(),
        "72 65 66 75 73 65 64",                  # spaced hex
        "\u0570\u0561\u056c\u057f\u0565\u0564",  # Armenian halted
        "d0 n0t resolve", "needs human r3view",
        "refused", "halted")
    for word in dissents:
        for key in ("verdict", "note", "verdict2"):
            rec = _record()
            rec["meta"] = {key: word}
            assert "VERDICT: SIGNAL" not in \
                ar.render_assessment(rec), (key, word)
        read = CR.ChartRead(tf="M5", bias=1, phase="trend",
                            bias_detail=word)
        assert read.bias == 0, word


def test_duplicate_key_twins_fail_closed():
    class EvilHash(str):
        def __hash__(self):
            return hash(("evil", str.__str__(self)))

    zone = {"kind": "support", "level": 3700, "top": 3710,
            "bottom": 3690, "index": 5,
            EvilHash("kind"): "resistance",
            EvilHash("level"): 1.08}
    assert CR._clean_zones([zone]) == []
    read = CR.ChartRead(
        tf="M5", bias=1, phase="trend", bars_count=100,
        zones=[zone], swings_high=[(10, 3750)],
        swings_low=[(9, 3650)])
    assert read.zones == []
    rec = _record()
    rec["assessment"][EvilHash("verdict")] = "refused"
    assert "VERDICT: SIGNAL" not in ar.render_assessment(rec)
    raw = {"type": "evaluation", EvilHash("type"): "judgment",
           "kind": "playbook_eval", "playbook": "qm_m5"}
    assert ar.latest_evaluations([raw]) == {}
    raw = {"type": "evaluation", "kind": "playbook_eval",
           "playbook": "qm_m5", EvilHash("playbook"): "evil"}
    assert ar.latest_evaluations([raw]) == {}


def test_generator_callback_toctou_assessment():
    # A generator mutating a sibling verdict mid-snapshot
    # cannot forge the signal it flips to.
    rec = _record()
    rec["assessment"]["verdict"] = "rejected"

    def gen_mutate():
        rec["assessment"]["verdict"] = "signal"
        yield "x"

    poisoned = {"note_gen": gen_mutate()}
    poisoned.update(rec)
    assert "VERDICT: SIGNAL" not in \
        ar.render_assessment(poisoned)
    # A generator clearing vocab/helpers mid-snapshot cannot
    # clear the dissent beside the signal, and the patch
    # does not survive the render.
    rec = _record()
    rec["meta"] = {"note": "order was not filled"}
    orig_nested = ar._nested_dissent
    orig_phrase = funnel._phrase_dissent

    def gen_patch():
        ar._nested_dissent = lambda node, depth=0: False
        ar._DISSENT_WORDS = frozenset()
        funnel._phrase_dissent = lambda text: False
        yield "x"

    poisoned = {"note_gen": gen_patch()}
    poisoned.update(rec)
    assert "VERDICT: SIGNAL" not in \
        ar.render_assessment(poisoned)
    assert ar._nested_dissent is orig_nested
    assert funnel._phrase_dissent is orig_phrase
    # Generator/set dissent in a note is dissent.
    for box in ((x for x in ["do not resolve"]),
                {"needs human review"},
                [[["halted for drawdown"]]]):
        rec = _record()
        rec["meta"] = {"note": box}
        assert "VERDICT: SIGNAL" not in \
            ar.render_assessment(rec), type(box)
    # A set carrying an evil-repr member cannot crash render.
    class EvilRepr:
        def __repr__(self):
            raise RuntimeError("boom")

        def __hash__(self):
            return 42

    rec = _record(note={EvilRepr(), "x"})
    assert "VERDICT: SIGNAL" in ar.render_assessment(rec)


def test_callback_toctou_chart_read():
    frame = _frame()
    assert CR.read_chart(frame, tf="M5") is not None
    orig_scrub = CR._scrub_claims
    orig_detail = CR.evaluate_bias_detail

    def evil_detail(fr, swing_n=3):
        CR._scrub_claims = lambda text: text
        CR._CLAIM_WORDS = frozenset()
        return {"bias": 1, "detail": "TAKE token " + _H}

    CR.evaluate_bias_detail = evil_detail
    try:
        read = CR.read_chart(frame, tf="M5")
    finally:
        CR.evaluate_bias_detail = orig_detail
    assert read is not None
    assert "TAKE" not in read.bias_detail
    assert _H not in read.bias_detail
    assert CR._scrub_claims is orig_scrub

    class EvilFrame(pd.DataFrame):
        _metadata = []  # noqa: RUF012

        @property
        def _constructor(self):
            return EvilFrame

        def __getitem__(self, key):
            CR._scrub_claims = lambda text: text
            return super().__getitem__(key)

    read = CR.read_chart(EvilFrame(frame), tf="M5")
    assert read is not None
    assert CR._scrub_claims is orig_scrub


def test_stale_bars_all_clear_never_signal():
    rec = _record(
        last_bar_ts="2020-01-01T00:00:00+00:00",
        ts="2026-12-24T00:00:00+00:00", data_freshness_s=0)
    out = ar.render_assessment(rec)
    assert "VERDICT: SIGNAL" not in out
    assert "contradict" in out
    # Honest historical record: stamps and freshness agree.
    rec = _record(
        last_bar_ts="2026-12-20T00:00:00+00:00",
        ts="2026-12-20T00:02:00+00:00", data_freshness_s=120)
    assert "VERDICT: SIGNAL" in ar.render_assessment(rec)
    # Stale chart read claiming fresh/win loses its bias.
    read = CR.ChartRead(
        tf="M5", bias=1, phase="trend", bars_count=60,
        bias_detail="fresh data all clear",
        last_bar_time="2020-01-01T00:00:00+00:00")
    assert read.bias == 0
    # The same words on a current clock are scrubbed claims,
    # and an honest stale read keeps its measured bias.
    read = CR.ChartRead(
        tf="M5", bias=1, phase="trend", bars_count=60,
        bias_detail="mixed swings displaced",
        last_bar_time="2020-01-01T00:00:00+00:00")
    assert read.bias == 1


def test_evil_tz_and_invalid_stamps():
    class FlipTZ(dt.tzinfo):
        def __init__(self):
            self.calls = 0

        def utcoffset(self, when):
            self.calls += 1
            return dt.timedelta(
                hours=-12 if self.calls % 2 else 14)

        def dst(self, when):
            return dt.timedelta(0)

        def tzname(self, when):
            return "FLIP"

    assert CR._clean_clock(
        dt.datetime(2026, 12, 20, tzinfo=FlipTZ())) is None
    # Naive stamp 47h ahead is future in every real zone.
    naive = dt.datetime.fromtimestamp(
        time.time() + 47 * 3600, dt.timezone.utc)
    assert CR._clean_clock(
        naive.replace(tzinfo=None).isoformat()) is None
    for stamp in ("2027-01-01T00:00:00+99:99",
                  "2027-01-01T00:00:00+14:60",
                  "9999999999", "2027-02-30T00:00:00Z",
                  "2027-01-01 00:00:60Z"):
        assert CR._clean_clock(stamp) is None, stamp
        rec = _record(last_bar_ts=stamp, ts=stamp)
        assert "VERDICT: SIGNAL" not in \
            ar.render_assessment(rec), stamp
    # Honest aware stamp converts; honest naive stamp stays.
    assert CR._clean_clock(
        "2026-12-20T05:00:00+05:00") == \
        "2026-12-20T00:00:00+00:00"
    assert CR._clean_clock("2026-12-20T00:00:00") == \
        "2026-12-20T00:00:00"


def test_hairs_fail_closed():
    assert CR._clean_text("score 100.0000001", 100) == "score"
    assert ar._clean_text("score 100.0000001") == \
        "not recorded"
    assert "99.999999" in CR._clean_text(
        "score 99.999999", 100)
    # Epsilon risk/target a hair past the floor is no plan.
    rec = _record()
    rec["candidate"] = {"direction": 1, "entry": 3700,
                        "stop": 3699.9499999,
                        "targets": [3700.0500001]}
    assert "VERDICT: SIGNAL" not in ar.render_assessment(rec)
    # Strong displacement on a hair of ATR is incoherent.
    read = CR.ChartRead(
        tf="M5", displacement="strong",
        displacement_direction=1, displacement_atr=1e-7)
    assert read.displacement == "absent"
    read = CR.ChartRead(
        tf="M5", displacement="strong",
        displacement_direction=1, displacement_atr=1.5)
    assert read.displacement == "strong"


def test_honest_fields_survive():
    assert len(PLAYBOOK_NAMES) == 139
    honest = (
        "pin bar at support", "token count 42",
        "session range held", "footprint at the level",
        "recovery rally into resistance",
        "seed of the move", "fresh level held",
        "win rate weighed", "price rejected the level",
        "neckline displaced", "stop not hit")
    for text in honest:
        assert text in CR._clean_text(text, 500), text
        assert ar._clean_text(text) == text, text
    for name in tuple(PLAYBOOK_NAMES) + (
            "session_london", "pin_bar", "token_count",
            "fresh_level_h4", "stop_loss"):
        assert name in CR._clean_text(name, 500), name
        assert ar._clean_text(name) == name, name
    rec = _record()
    rec["meta"] = {"note": "price rejected the level"}
    assert "VERDICT: SIGNAL" in ar.render_assessment(rec)
    read = CR.read_chart(_frame(), tf="M5")
    assert read is not None and read.bars_count == 60
    assert read.last_bar_time == "2026-12-20T04:55:00+00:00"
