"""perf19c parity pins: faster paths, identical verdicts/bytes.

- kelly _canon_variants: bounded lru_cache, exact-str keys
  only, fresh copy out; subclasses and over-cap strings
  bypass and compute exactly as before.
- telegram secret gate: cached Caesar/Atbash shifted
  skeletons, decoded texts deduped and pruned below the
  minimum alnum evidence any secret form needs (boundary
  planted forms, incl. fold-expansion ß->ss, still fire).
  Mirror scope untouched.
- RiskGuards._save: skipped only when serialized state is
  byte-identical to the last successful save, the file
  fingerprint still matches, and no save error is
  outstanding; deletion/alias/failure all still write/refuse.
- seq journal: sanitize once (the seq=0 stamped dict),
  dumps twice; line bytes identical incl. deep-nesting
  truncation depth and a dropped caller "seq" value.
"""
import base64
import codecs
import decimal
import json
import os
import urllib.parse

import pytest

from goldenswing.alerts import telegram as TG
from goldenswing.execution import risk as RK
from goldenswing.finite import sanitize_finite
from goldenswing.live import journal_lock as JL
from goldenswing.live import sizing as SZ

TOKEN = "123456789:AAEabcdefghijklmnopqrstuvwxyz0123456789-_AB"


# ------------------------------------------------------------ kelly

class _EvilStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def test_canon_variants_cache_parity_corpus():
    corpus = [
        "r_net", "win", "result", "pnl_money", "alert_id",
        "r%5fnet", "cl9uZXQ=", "725f6e6574", "e_arg", "w1n",
        "w\u0456n", "R_NET", "r-net", "r.net", "loss", "l0ss",
        "winner", "take_profit", "playbook", "symbol", "",
        "x", "x" * 128, "x" * 129, "r_net" + "x" * 200,
        "\\u0072_net", "&#114;_net", "ｒ_ｎｅｔ",
    ]
    for key in corpus:
        assert SZ._canon_variants(key) == \
            SZ._canon_variants_uncached(key), key
    for junk in (None, 1, 1.5, b"win", ("win",), True):
        assert SZ._canon_variants(junk) == set()


def test_canon_variants_cache_exact_str_only_copy_out():
    SZ._canon_variants_exact.cache_clear()
    # Subclass bypass: computed from stored value, not retained.
    assert SZ._canon_variants(_EvilStr("w1n")) == \
        SZ._canon_variants_uncached("w1n")
    assert SZ._canon_variants_exact.cache_info().currsize == 0
    # Over-cap exact str bypasses retention too.
    SZ._canon_variants("y" * 129)
    assert SZ._canon_variants_exact.cache_info().currsize == 0
    first = SZ._canon_variants("r_net")
    assert type(first) is set
    assert SZ._canon_variants_exact.cache_info().currsize == 1
    first.add("poison")
    first.discard("rnet")
    # Mutating the returned copy never reaches the cache.
    assert SZ._canon_variants("r_net") == \
        SZ._canon_variants_uncached("r_net")
    assert SZ._canon_variants_exact.cache_parameters()[
        "maxsize"] == 8192


def test_kelly_fraction_verdicts_unchanged():
    rows = [{"r_net": 1.5 if i % 3 else -1.0,
             "win": i % 3 != 0,
             "result": "win" if i % 3 else "loss",
             "pnl_money": 15.0 if i % 3 else -10.0,
             "alert_id": i, "playbook": "hot_scalp"}
            for i in range(60)]
    ev = SZ.kelly_fraction([dict(r) for r in rows], cap=0.02)
    assert ev["n"] == 60 and ev["skipped"] == 0
    assert ev["fraction"] == 0.02
    # Respelled/encoded verdict twins still skip the row.
    for twin in ("r%5fnet", "cl9uZXQ=", "w1n", "R_NET"):
        bad = [dict(r) for r in rows]
        bad[0][twin] = 99.0
        ev = SZ.kelly_fraction(bad, cap=0.02)
        assert ev["skipped"] == 1, twin
    # Encoded result contradicting r_net still skips.
    bad = [dict(r) for r in rows]
    bad[1]["result"] = "l0ss"          # r_net positive
    assert SZ.kelly_fraction(bad, cap=0.02)["skipped"] == 1


# --------------------------------------------------------- telegram

def _b64(text):
    if isinstance(text, str):
        text = text.encode()
    return base64.b64encode(text).decode()


def test_secret_gate_shifted_skeletons_identical():
    skeleton, _ = TG._secret_skeletons(TOKEN)
    atbash, shifted, bound, blob_limit = TG._secret_gate(TOKEN)
    assert atbash == skeleton.translate(TG._ATBASH)
    assert len(shifted) == 25
    for shift, (letters_only, full) in enumerate(shifted, 1):
        assert letters_only == "".join(
            TG._shift_text(ch, shift) if ch.isalpha() else ch
            for ch in skeleton)
        assert full == TG._shift_text(skeleton, shift)
    # Skeleton 50 -> bound ceil(50/2); blob limit 4*(25-2)//3.
    assert (bound, blob_limit) == (25, 30)


def test_secret_planted_forms_double_encoded():
    raw = TOKEN.encode()
    skeleton, _ = TG._secret_skeletons(TOKEN)
    forms = {
        "plain": TOKEN,
        "reversed": TOKEN[::-1],
        "rot13": codecs.encode(TOKEN, "rot_13"),
        "hex": raw.hex(),
        "b64": _b64(raw),
        "b64url": base64.urlsafe_b64encode(raw).decode(),
        "b32": base64.b32encode(raw).decode(),
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "percent": urllib.parse.quote(TOKEN, safe=""),
        "entity_dec": "".join(f"&#{ord(c)};" for c in TOKEN),
        "entity_hex": "".join(f"&#x{ord(c):x};" for c in TOKEN),
        "skeleton": skeleton,
        "threaded": ".".join(skeleton),
        "caesar_full": TG._shift_text(skeleton, 3),
        "caesar_letters": "".join(
            TG._shift_text(c, 3) if c.isalpha() else c
            for c in skeleton),
        "atbash": skeleton.translate(TG._ATBASH),
        "unicode_escape": "".join(
            f"\\u{ord(c):04x}" for c in TOKEN),
    }
    for name, form in forms.items():
        # One decode layer: the form itself is the decoded text.
        assert TG._contains_secret(
            f"alert {_b64(form)} end", TOKEN), name
        # Two decode layers.
        assert TG._contains_secret(
            f"alert {_b64(_b64(form))} end", TOKEN), name


def test_secret_prune_boundary_fold_expansion():
    # ß folds to "ss": 25 alnum chars carry a 50-char skeleton,
    # exactly the prune bound — must not prune.
    secret = "s" * 50
    assert TG._secret_gate(secret)[2] == 25
    planted = _b64(("ß" * 25).encode("latin-1"))
    assert TG._contains_secret(f"x {planted} y", secret)
    # ¾ folds to "34" the same way.
    planted = _b64(("¾" * 25).encode("latin-1"))
    assert TG._contains_secret(f"x {planted} y", "34" * 25)
    # One char short of the skeleton is genuinely clean.
    planted = _b64(("ß" * 24).encode("latin-1"))
    assert not TG._contains_secret(f"x {planted} y", secret)


def test_secret_short_and_punctuation_secrets():
    for secret in ("ab12", "!!!!"):
        assert TG._contains_secret(
            f"x {_b64(_b64(secret))} y", secret), secret
        assert not TG._contains_secret(
            f"x {_b64(_b64('clean text here'))} y", secret)


def test_secret_clean_corpus_and_dedupe_prune():
    caption = (
        "XAUUSD BUY 2345.67 SL 2340.10 TP 2356.20 RR 1.90 "
        "conviction 72 playbook hot_scalp session london "
        "structure BOS retest EMA200 H1 M15 order block "
        "demand zone liquidity sweep displacement fair "
        "value gap ") * 8
    assert not TG._contains_secret(caption, TOKEN)
    assert not TG._contains_secret(
        _b64(_b64("ordinary chart caption, nothing hidden")),
        TOKEN)
    # Dedupe+prune: shallow scans collapse vs decoded count.
    decoded = TG._decoded_blob_texts(caption)
    assert len(set(decoded)) < len(decoded)
    calls = [0]
    real_shallow = TG._contains_secret_shallow

    def counting(text, token):
        calls[0] += 1
        return real_shallow(text, token)

    TG._contains_secret_shallow = counting
    try:
        assert not TG._contains_secret(caption, TOKEN)
    finally:
        TG._contains_secret_shallow = real_shallow
    assert calls[0] < len(decoded)


def test_combined_secret_split_still_fires():
    half = len(TOKEN) // 2
    assert TG._combined_secret(
        [TOKEN[:half]], [TOKEN[half:].encode()], TOKEN)
    assert not TG._combined_secret(
        ["clean caption"], [b"\x89PNG clean bytes"], TOKEN)


# ------------------------------------------------------------- risk

def _guard(tmp_path):
    guard = RK.RiskGuards(tmp_path / "risk.json")
    guard.note_balance(10000.0)
    guard.note_equity(10000.0, balance=10000.0)
    return guard


def _file_id(path):
    info = os.stat(path)
    return info.st_ino, info.st_mtime_ns, path.read_bytes()


def test_risk_save_skips_unchanged(tmp_path):
    guard = _guard(tmp_path)
    before = _file_id(tmp_path / "risk.json")
    failures = guard._save_failures
    guard.note_equity(10000.0, balance=10000.0)
    decision = guard.check_new_trade(
        balance=10000.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=10000.0)
    assert decision.allowed
    assert _file_id(tmp_path / "risk.json") == before
    assert guard._save_failures == failures
    assert guard.save_error is None


def test_risk_save_writes_on_change_and_deletion(tmp_path):
    guard = _guard(tmp_path)
    before = _file_id(tmp_path / "risk.json")
    guard.note_equity(9900.0, balance=10000.0)
    after = _file_id(tmp_path / "risk.json")
    assert after != before
    assert json.loads(after[2])["last_equity"] == 9900.0
    # External deletion: fingerprint moves, same values rewrite.
    os.unlink(tmp_path / "risk.json")
    guard.note_equity(9900.0, balance=10000.0)
    assert (tmp_path / "risk.json").read_bytes() == after[2]


def test_risk_save_never_skips_after_failure(tmp_path,
                                              monkeypatch):
    guard = _guard(tmp_path)
    real_write = RK.atomic_write_json
    writes = [0]

    def failing(path, obj, **kw):
        writes[0] += 1
        raise OSError("disk gone")

    monkeypatch.setattr(RK, "atomic_write_json", failing)
    guard.note_equity(9000.0, balance=10000.0)
    assert guard.save_error is not None
    assert writes[0] >= 1
    # State restored to the last-saved bytes, but the
    # outstanding save error must force a retry, not a skip.
    guard._state["last_equity"] = 10000.0
    guard._state["peak_drawdown_pct"] = 0.0

    def counting(path, obj, **kw):
        writes[0] += 1
        return real_write(path, obj, **kw)

    monkeypatch.setattr(RK, "atomic_write_json", counting)
    before = writes[0]
    assert guard._save() is True
    assert writes[0] == before + 1
    assert guard.save_error is None


def test_risk_save_alias_still_refuses(tmp_path):
    guard = _guard(tmp_path)
    os.link(tmp_path / "risk.json", tmp_path / "alias.json")
    guard.note_equity(10000.0, balance=10000.0)
    assert guard.halted
    assert guard.save_error is not None


def test_risk_save_serialized_byte_identity(tmp_path):
    guard = _guard(tmp_path)
    # -0.0 serializes differently from 0.0: must write.
    guard._state["peak_drawdown_pct"] = -0.0
    assert guard._save() is True
    assert b"-0.0" in (tmp_path / "risk.json").read_bytes()
    # Exotic state is never skip-eligible; the real save
    # sanitizes it exactly as before.
    guard._state["exotic"] = object()
    assert guard._save() is True
    assert json.loads(
        (tmp_path / "risk.json").read_bytes())["exotic"] is None


def test_risk_external_state_adopted_then_skips(tmp_path):
    guard = _guard(tmp_path)
    other = RK.RiskGuards(tmp_path / "risk.json")
    other.record_outcome(-100.0, 9900.0, equity=9900.0)
    # Outermost call reloads the external state.
    assert guard.state["trades_today"] == 1
    guard.note_equity(9900.0, balance=9900.0)
    before = _file_id(tmp_path / "risk.json")
    guard.note_equity(9900.0, balance=9900.0)
    assert _file_id(tmp_path / "risk.json") == before


# ---------------------------------------------------------- journal

def _append(path, record):
    return JL.append_journal_record(str(path), record)


def test_journal_line_bytes_identical(tmp_path):
    path = tmp_path / "j.jsonl"
    assert _append(path, {"a": 1, "b": "x"}) == 1
    assert _append(path, {"seq": 99, "a": 1}) == 2
    assert _append(path, {"v": float("inf"),
                          "w": float("nan"), "z": -0.0}) == 3
    lines = path.read_text().splitlines(keepends=True)
    assert lines[0] == '{"a": 1, "b": "x", "seq": 1}\n'
    assert lines[1] == '{"seq": 2, "a": 1}\n'
    assert lines[2] == '{"v": null, "w": null, "z": 0.0, ' \
                       '"seq": 3}\n'


def test_journal_sanitize_once_parity_corpus(tmp_path):
    deep = current = {}
    for _ in range(40):
        current["a"] = {}
        current = current["a"]
    current["a"] = "bottom"
    corpus = [
        {"deep": deep},
        {"s": "\ud800x\ud83d\ude00"},
        {"n": [1, 2.5, None, True, "x"]},
        {"big": 123456789012345678},
        {"seq": 10 ** 5000, "a": 1},   # caller seq dropped
    ]
    path = tmp_path / "j.jsonl"
    for index, record in enumerate(corpus, 1):
        expected = json.dumps(
            sanitize_finite({**record, "seq": index}),
            allow_nan=False) + "\n"
        assert _append(path, dict(record)) == index
        assert path.read_text().splitlines(
            keepends=True)[-1] == expected


def test_journal_thawed_values_and_seq_progression(tmp_path):
    path = tmp_path / "j.jsonl"
    record = {"tags": {"b", "a"}, "amount": decimal.Decimal("1.5")}
    assert _append(path, record) == 1
    assert record["seq"] == 1
    parsed = json.loads(path.read_text())
    assert parsed == {"tags": ["a", "b"], "amount": 1.5,
                      "seq": 1}
    assert _append(path, {"a": 2}) == 2
    assert _append(path, {"a": 3}) == 3


def test_journal_oversize_and_huge_int_create_no_file(tmp_path):
    path = tmp_path / "j.jsonl"
    with pytest.raises(ValueError):
        _append(path, {"big": 10 ** 5000})
    assert not path.exists()
    with pytest.raises(ValueError):
        _append(path, {"a": "x" * JL._MAX_RECORD_CHARS})
    assert not path.exists()
