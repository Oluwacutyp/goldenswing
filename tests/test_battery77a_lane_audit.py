"""Battery77 slice A regressions: the secret seam refused
its own redaction placeholder (so purge saves never landed
and the real secret stayed on disk), qualifier/verb words
were eaten as secret values, caller seq was traversed, and
the two divergence scans disagreed on false spellings,
duplicate keys and corrupt seq constants."""
import json

import pytest

from goldenswing.charts.terminal_server import _clean_text
from goldenswing.feed.webterminal_adapter import _safe_detail
from goldenswing.live.divergence_api import list_active_divergences
from goldenswing.live.journal_lock import append_journal_record
from goldenswing.live.reconcile import _unresolved_divergences
from goldenswing.state_io import secret_bearing

SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6"])


def test_placeholder_is_not_secret_material():
    for text in ("passphrase=<redacted>", "pwd=[redacted]",
                 "password is: <redacted>",
                 "secret key was <redacted>",
                 "Authorization: <redacted>"):
        assert not secret_bearing(text), text
        assert not secret_bearing({"halt_reason": text}), text
    assert not secret_bearing({"password": "[redacted]"})


def test_placeholder_decoy_and_real_secret_still_refuse():
    assert secret_bearing(f"password=<redacted> {SECRET}")
    assert secret_bearing(f"password is: {SECRET}")
    assert secret_bearing(f"secret key was {SECRET}")
    assert secret_bearing({"password": SECRET})


def test_qualifier_and_verb_are_not_the_value():
    assert SECRET not in (_clean_text(
        f"secret key was {SECRET}", 512) or "")
    assert SECRET not in _safe_detail(
        Exception(f"the password is '{SECRET}' ok"))


def _both_scans(tmp_path, lines):
    path = tmp_path / "journal.jsonl"
    path.write_text("".join(line + "\n" for line in lines))
    return (_unresolved_divergences(str(path)),
            list_active_divergences(str(path)))


def test_false_spelling_opens_in_neither_scan(tmp_path):
    unresolved, listed = _both_scans(tmp_path, [json.dumps({
        "type": "reconciliation", "trade_id": "t1",
        "needs_review": "false", "seq": 1})])
    assert unresolved == {} and listed == []


def test_duplicate_keys_first_claim_decides_both_scans(tmp_path):
    unresolved, listed = _both_scans(tmp_path, [
        ('{"type":"reconciliation","trade_id":"t1",'
         '"needs_review":false,"needs_review":true,"seq":1}')])
    assert unresolved == {} and listed == []
    unresolved, listed = _both_scans(tmp_path, [
        ('{"type":"reconciliation","trade_id":"t1",'
         '"needs_review":true,"needs_review":false,"seq":1}')])
    assert unresolved and listed


def test_corrupt_seq_constant_decides_in_neither_scan(tmp_path):
    for seq in ("NaN", "1e999"):
        unresolved, listed = _both_scans(tmp_path, [
            ('{"type":"reconciliation","trade_id":"t1",'
             f'"needs_review":true,"seq":{seq}}}')])
        assert unresolved == {} and listed == [], seq


def test_caller_seq_dropped_and_oversize_int_typed(tmp_path):
    path = tmp_path / "j.jsonl"
    assert append_journal_record(
        str(path), {"seq": 10 ** 5000, "a": 1}) == 1
    assert json.loads(path.read_text()) == {"seq": 1, "a": 1}
    other = tmp_path / "k.jsonl"
    with pytest.raises(ValueError):
        append_journal_record(str(other), {"big": 10 ** 5000})
    assert not other.exists()
    with pytest.raises(TypeError):
        append_journal_record(str(other), {"big": 10 ** 25})
    assert not other.exists()
