"""perf23c slice C parity pins: judgment/geometry/risk/order
hot paths + journal/recap/census latency, byte-identical.

- Executor ASCII dress/fold fast paths == the original
  folds; exact-boundary order validation unchanged.
- Gate secret/dissent trigger guards never wave a match
  past the full regexes (differential corpus); machinery
  tamper still fails closed and restores.
- Census dress/normalize, journal secret-value/freeze,
  recap sanitize/plain-phrase secrets, census sound-frame
  and judgment verdict digests pinned pre-change.
- Registry stays 139; honest names survive.
"""
import copy
import hashlib
import json
import math
import random
import string
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from goldenswing.charts import recap
from goldenswing.engine import journal as J
from goldenswing.execution import census_reads as CR
from goldenswing.execution import executor as EX
from goldenswing.execution import friction_gate as FG
from goldenswing.execution import geometry_floor as GG
from goldenswing.execution import judgment as JU
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import census_evidence as CE


def _digest(obj):
    return hashlib.sha256(json.dumps(
        obj, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]


# ------------------------------------------------------------ executor
def test_executor_ascii_dress_and_fold_pins():
    # Failing-first perf pin: ASCII dress-normalize is the
    # identity object, not a per-char rebuild.
    text = "direction volume stop_loss XAUUSDm 4300.00"
    assert EX._dress_normalize(text) is text
    pins = {
        "direction": "direction", "directi0n": "direction",
        "Direction": "direction", "stop_loss": "stoploss",
        "stop-loss": "stoploss", "v0lume": "volume",
        "ticket": "ticket", "t1cket": "ticket",
        "direct%69on": "direction", "tick&#101;t": "ticket",
        "tick\\u0065t": "ticket", "ｄirection": "direction",
        "directiοn": "direction", "": "", "___": "",
        "a b_c-d": "abcd", "123": "i2e", "@home": "home",
    }
    for raw, expected in pins.items():
        assert EX._fold_field_name(raw) == expected, raw
    rng = random.Random(23)
    alphabet = string.printable
    for _ in range(500):
        s = "".join(rng.choice(alphabet)
                    for _ in range(rng.randrange(0, 24)))
        if any(c in s for c in "%&\\"):
            continue
        folded = EX._fold_field_name(s)
        assert folded == "".join(
            {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t"}.get(c, c.lower())
            for c in s if c.isalnum()), s


def _request(**over):
    base = {
        "symbol": "XAUUSDm", "direction": 1, "volume": 0.01,
        "stop_loss": 4290.0, "entry_ref": 4300.0,
        "take_profit": 4320.0, "targets": [4320.0, 4340.0],
        "atr": 5.0, "risk_money": 100.0, "alert_id": "a1",
        "bar_index": 5, "magic": 12345, "comment": "qm_m15"}
    base.update(over)
    return EX.OrderRequest(**base)


def test_order_exact_boundary_and_snapshot_pins():
    assert EX.validate_order_request(_request()) is None
    assert EX.validate_order_request(
        _request(volume=0.001)) is None
    below = EX.validate_order_request(_request(
        volume=math.nextafter(0.001, 0.0)))
    assert below is not None and not below.ok
    assert "exact reading" in below.message
    hair = EX.validate_order_request(_request(
        volume=Decimal("0.00099999999999999999")))
    assert hair is not None and "exact reading" in hair.message
    frac = EX.validate_order_request(_request(
        volume=Fraction(1, 1001)))
    assert frac is not None and "exact reading" in frac.message
    inf = EX.validate_order_request(
        _request(volume=float("inf")))
    assert inf is not None and not inf.ok
    assert "exact reading" not in inf.message
    snap = EX.snapshot_order_request(_request())
    # perf24: charts14 changed the honest snapshot;
    # digest repinned to the current snapshot content.
    assert _digest(snap) == "46a8bc58494cbf8f"
    twin = _request()
    twin.directi0n = -1
    refused = EX.snapshot_order_request(twin)
    assert refused is not None and not refused.ok


# ------------------------------------------------------------ gates
_SECRET_CORPUS = [
    "geometry ok: invalidation 10.00 = 2.00x ATR",
    "friction ok: spread 0.24 / stop 10.00 = 0.024",
    "password=hunter2", "pass word is hunter2",
    "pass_word: x", "passwd: x", "api_key=abc123",
    "access token abc", "refresh-token: x",
    "auth code 123456", "client_id: abc",
    "client secret x", "secret key x",
    "aws secret access key x", "session_id=abc",
    "set-cookie: a=b", "cookie: a=b",
    "one time code 123456", "one-time password 123456",
    "otp 123456", "pin 1234", "pin_bar 5",
    "passcode 1234", "cvv 123",
    "iban DE89370400440532013000", "recovery code x",
    "backup code x", "verification code 123",
    "security code 123", "social security number 123",
    "ssn 123-45-6789", "123-45-6789",
    "passport: X1234567", "bank account 12345678",
    "account number 123", "routing number 021000021",
    "sort code 04-06-75",
    "credit card 4111 1111 1111 1111",
    "4111111111111111", "card number 4111",
    "tax id 12-3456789", "driver's licence X123",
    "national insurance AB123456C",
    "swift code DEUTDEFF", "credentials: x",
    "mnemonic phrase words", "seed phrase words",
    "wallet seed x", "private key x",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
    "sk-1234567890abcdef", "ghp_1234567890abcdef",
    "github_pat_1234567890", "AKIAIOSFODNN7EXAMPLE",
    "authorization: bearer abcdef",
    "bearer abcdefghij", "basic dXNlcjpwYXNz",
    "token_count 42", "session_bucket overlap",
    "fencing_token 7", "sweep_index 3",
    "planned_targets 2", "stop_loss 4290",
    "a" * 40, "Ab1" * 10, "deadbeef" * 4,
    "4111-1111-1111-1111", "cnffjbeq=uhagre2",
]
_DISSENT_CORPUS = [
    "verdict: refused", "decision rejected",
    "outcome: no trade", "gate: skip", "refused",
    "no order", "expired", "cancelled", "stale", "void",
    "thesis dead", "target too close", "stop too tight",
    "spread too wide", "not enough reward",
    "insufficient room", "geometry is invalid",
    "reward too small", "risk too large", "stand aside",
    "stay out", "not worth it", "no room to target",
    "target inside noise", "don't trade",
    "skip this trade", "geometry ok",
    "geometry  invalid", "geometry\tinvalid",
    "reward  too small", "target  too  close",
    "reward 2.00x ATR", "invalidation 10.00",
    "session overlap", "t a r g e t t o o c l o s e",
]


def test_gate_trigger_guards_never_miss_full_regex():
    rng = random.Random(23)
    corpus = _SECRET_CORPUS + _DISSENT_CORPUS + [
        "".join(rng.choice(
            string.ascii_letters + string.digits
            + " _-=:./")
            for _ in range(rng.randrange(0, 60)))
        for _ in range(800)]
    for mod in (GG, FG):
        for text in corpus:
            for variant in mod._text_variants(text):
                if mod._SECRET_RE.search(variant):
                    assert mod._SECRET_TRIGGER_RE.search(
                        variant.lower()), (text, variant)
                plain = variant.translate(
                    {45: " ", 95: " ", 39: None, 8217: None})
                if mod._DISSENT_RE.search(plain):
                    assert mod._DISSENT_TRIGGER_RE.search(
                        plain.lower()), (text, plain)
        assert mod._scrub_text("password=hunter2") \
            == "[redacted]"
        assert mod._has_secret("ssn 123-45-6789")
        assert not mod._has_secret("token_count 42")
        assert mod._dissent_text("verdict: refused")
        assert not mod._dissent_text(
            "geometry ok: target 20.00 = 4.00x ATR")


def test_gate_assess_pins_and_machinery_tamper():
    geo = GG.assess_geometry(
        entry=4300.0, invalidation=4290.0,
        targets=[4320.0, 4340.0], direction=1, atr=5.0)
    assert _digest(geo) == "fdff63e2f514bef4"
    fric = FG.assess_entry_friction(
        entry=4300.0, stop=4290.0, spread_price=0.24)
    assert _digest(fric) == "cfb49bf46c4cccf7"

    original = GG._price

    def evil_targets():
        GG._price = lambda v: 1.0
        yield 4320.0

    refused = GG.assess_geometry(
        entry=4300.0, invalidation=4290.0,
        targets=evil_targets(), direction=1, atr=5.0)
    assert refused.refused is True
    assert GG._price is original


# ------------------------------------------------------------ census
def test_census_dress_and_clean_pins():
    assert CR._atbash("password") == "kzhhdliw"
    assert CR._normalized_text("cnffjbeq") == "password"
    assert CR._normalized_text("kzhhdliw") == "password"
    assert CR._normalized_text(
        "EQ 3718.5 in premium") == "EQ 3718.5 in premium"
    assert CR._clean_str("EQ 3718.5 in premium") \
        == "EQ 3718.5 in premium"
    assert CR._clean_str("password=hunter2") is None
    assert CR._clean_str("order was not filled") is None
    assert CR._clean_str(
        "o_r_d_e_r_w_a_s_n_o_t_f_i_l_l_e_d") is None
    assert CR._dress_claim("all playbooks are shadow")
    assert not CR._dress_claim("double bottom active")
    reads, block = CR.census_reads(None, 1)
    assert reads == [] and block["status"] == "absent"


def _frame(n=80, base=3700.0, step=1.0):
    closes = base + np.arange(n) * step
    return pd.DataFrame(
        {"open": closes - 0.2, "high": closes + 1.0,
         "low": closes - 1.0, "close": closes,
         "volume": 100},
        index=pd.date_range(
            "2026-12-01", periods=n, freq="5min", tz="UTC"))


def test_census_snapshot_and_sound_frame_pins():
    snap = CE.census_snapshot(
        frame=_frame(80, base=3900.0, step=0.05), tf="M15")
    assert snap["status"] == "recorded"
    assert _digest(snap) == "a7aab325ebf9310e"
    reads, block = CR.census_reads(copy.deepcopy(snap), 1)
    assert reads == [] and block["status"] == "recorded"
    assert _digest((reads, block)) == "1f6a7b63fc0528d5"
    int_frame = _frame().astype(
        {"open": "int64", "high": "int64",
         "low": "int64", "close": "int64"})
    assert CE._sound_frame(int_frame) is not None
    str_frame = _frame()
    str_frame["close"] = [
        str(v) for v in str_frame["close"]]
    assert CE._sound_frame(str_frame) is None
    bool_frame = _frame()
    bool_frame["close"] = [True] * len(bool_frame)
    assert CE._sound_frame(bool_frame) is None
    dup = pd.concat([_frame(10), _frame(10).iloc[-1:]])
    assert CE._sound_frame(dup) is not None


# ------------------------------------------------------------ journal
def test_journal_secret_value_and_hash_pins(monkeypatch):
    assert J._secret_value_hit("Bearer abcdefghij")
    assert J._secret_value_hit("sk-1234567890abcdef")
    # Label-only text is judged on the key side; the bare
    # value scanner does not flag it (pre-change pin).
    assert not J._secret_value_hit("password=hunter2")
    assert not J._secret_value_hit("token_count 42")
    assert not J._secret_value_hit("qualified setup")
    assert not J._secret_value_hit("<redacted>")
    # Failing-first perf pin: a repeated exact value is
    # judged once (memoized), not re-dressed per record.
    calls = []
    original = J._dress_variants

    def counting(text, _depth=0):
        calls.append(text)
        return original(text, _depth)

    monkeypatch.setattr(J, "_dress_variants", counting)
    unique = "perf23c unique honest note 987654"
    assert not J._secret_value_hit(unique)
    first = len(calls)
    assert first > 0
    assert not J._secret_value_hit(unique)
    assert len(calls) == first
    payload = {"playbook": "qm_m15", "entry": 3900.0,
               "factors": ["bos", "fvg"],
               "session_bucket": "overlap"}
    assert J.payload_hash(payload) == J.payload_hash(
        dict(reversed(list(payload.items()))))
    assert J._snapshot_data(
        {"a": [1, 2.5, "x", None, True]}) == {
            "a": [1, 2.5, "x", None, True]}
    assert J._snapshot_data({"token": "abc"}) == {
        "token": "[redacted]"}


# ------------------------------------------------------------ recap
def test_recap_sanitize_and_plain_secret_pins():
    stats = {
        "date_label": "2026-12-24", "balance": 10000.0,
        "equity": 10120.0, "pnl": 120.0, "pnl_pct": 1.2,
        "trades": 5, "wins": 3, "losses": 2,
        "win_rate": 60.0, "open_positions": 1,
        "halted": False, "drawdown_pct": 2.0,
        "month_label": "December", "month_pnl": 500.0,
        "month_pct": 5.0, "monthly_target": 1000.0,
        "session_bucket": "overlap", "token_count": 42,
        "stop_loss": 3890.0}
    clean, model = recap._sanitize_recap_stats(
        copy.deepcopy(stats))
    assert _digest((clean, model)) == "ca31ce786a34d0a1"
    assert clean["halted"] is True  # digest-pinned above
    assert recap._plain_phrase_secrets(
        "call +12345678901 now") \
        == "call <redacted> now"
    assert recap._plain_phrase_secrets(
        "mail a@example.com") == "mail <redacted>"
    assert "hunter2" not in recap._plain_phrase_secrets(
        "passcode hunter2")
    assert recap._plain_phrase_secrets(
        "honest halt reason") == "honest halt reason"
    halted, _model = recap._sanitize_recap_stats(
        {"halted": False, "losses_count": 5, "losses": 2})
    assert halted["halted"] is True


# ------------------------------------------------------------ judgment
def test_judgment_digest_and_vocab_guard_restore():
    def frame(n):
        closes = 3900.0 + np.arange(n) * 0.05
        return pd.DataFrame(
            {"open": closes - 0.2, "high": closes + 1.0,
             "low": closes - 1.0, "close": closes,
             "volume": 100},
            index=pd.date_range(
                "2026-12-01", periods=n, freq="5min",
                tz="UTC"))

    frames = {"M5": frame(300), "M15": frame(300),
              "H1": frame(300), "H4": frame(200),
              "D1": frame(100)}
    cand = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
            "targets": [3920.0, 3940.0], "score": 72.0,
            "asymmetry_score": 72.0,
            "sleeve_base_score": 60.0,
            "score_components": None,
            "factors": ["bos", "fvg"], "index": 5,
            "playbook": "qm_m15",
            "session_bucket": "overlap"}
    ev = {"supporting": ["bos", "fvg", "displacement"],
          "contradictory": [],
          "evidence_groups": {"structure": ["bos"]},
          "independent_evidence_groups": ["structure"],
          "observed": {"entry": 3900.0, "stop": 3890.0,
                       "stop_dist": 10.0, "bias_d1": 1,
                       "bias_h4": 1,
                       "session_bucket": "overlap"},
          "inferred": {"score_total": 72.0,
                       "score_flipped": False,
                       "regime": "clean_trend",
                       "posture": "TREND_PULLBACK",
                       "journey_state": "with_journey",
                       "room_r": 2.0}}
    ctx = {"regime": "up/clean_trend/normal/accumulation/"
                     "overlap",
           "posture": "TREND_PULLBACK", "day_type": "trend",
           "adr_pct": 40.0, "adr_state": "open",
           "session": "overlap", "smt": None}
    dec = {"result": "accepted", "reason_code": None,
           "order_result": "filled",
           "floor_result": {"floor": 55.0, "total": 72.0,
                            "path": "INTRADAY_CONTINUATION"}}
    out = JU.evaluate_judgment(
        candidate=copy.deepcopy(cand),
        decision=copy.deepcopy(dec),
        evidence=copy.deepcopy(ev),
        context=copy.deepcopy(ctx), frames=frames,
        entry_tf="M5")
    assert _digest(out) == "8ea9a1a8aa0cc59d"

    before = dict(JU._KNOWN_READ_BY_CANON)
    with JU._vocab_guard():
        JU._KNOWN_READ_BY_CANON.clear()
        JU._PERF23C_TAMPER = 1
    assert JU._KNOWN_READ_BY_CANON == before
    assert not hasattr(JU, "_PERF23C_TAMPER")


def test_registry_stays_139():
    assert len(PLAYBOOK_REGISTRY) == 139
