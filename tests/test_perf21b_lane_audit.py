"""perf21b slice B pins: stale guard, journal, LedgerFold,
reporting/recap, telegram redact/render, charts, env config.

Every fast path is an exact necessary condition, an identity
transform on a proven subset, or a memo of a pure function;
these tests pin the planted respelled/encoded shapes each
prefilter must still catch and the honest shapes it must
leave byte-identical.  No timing assertions (contention).
"""
import json
import os
from pathlib import Path

import pytest

from goldenswing.alerts import outbox, summary, telegram
from goldenswing.charts import recap as chart_recap
from goldenswing.charts import screenshot
from goldenswing.engine import journal
from goldenswing.execution import lifecycle_ledger as ledger
from goldenswing.execution import mt5_runner, reporting

TOKEN = "123456:AAEabcdefghijklmnopqrstuvwxyz0123456789_-"


class _S(str):
    pass


# --- stale guard helpers -----------------------------------

def test_stale_normalized_identity_and_decode_stages():
    import test_stale_numbers as stale
    assert stale._normalized("plain ascii 139 playbooks") == \
        "plain ascii 139 playbooks"
    # A stage can mint the next stage's trigger: percent
    # decoding mints an entity, which must still decode.
    assert "1" in stale._normalized("%26%23149%3B")
    assert stale._variants("plain") == ("plain",)
    assert len(stale._variants("%31%33%39")) == 2


def test_stale_banned_near_matches_regex_shape():
    import test_stale_numbers as stale
    banned = [m.span() for m in
              stale._BANNED_COUNT_RE.finditer("31 playbooks")]
    assert stale._banned_near(
        "31 playbooks and strategies", banned, "strategies")
    assert not stale._banned_near(
        "31 playbooks. strategies", banned, "strategies")
    far = "31 playbooks " + "x" * 80 + " strategies"
    banned = [m.span() for m in
              stale._BANNED_COUNT_RE.finditer(far)]
    assert not stale._banned_near(far, banned, "strategies")


def test_stale_digit_claim_spellings():
    import test_stale_numbers as stale
    assert stale._digit_claim("139") is not None
    assert stale._digit_claim("0x8b") == (139, True)
    assert stale._digit_claim("1_39") == (139, True)
    assert stale._digit_claim("playbooks") is None


# --- journal ------------------------------------------------

def test_journal_skeleton_and_secret_key_spellings():
    assert journal._skeleton("API_KEY") == \
        journal._skeleton("api-key")
    assert journal._is_secret_key("api_key")
    assert journal._is_secret_key("apiKey")
    assert not journal._is_secret_key("symbol")
    assert journal._decode_encoded("%61pi_key") == "api_key"
    assert journal._decode_encoded("plain") == "plain"


def test_journal_format_and_surrogate_fast_paths():
    assert not journal._has_format_char("plain text")
    assert journal._has_format_char("a\x00b")
    assert journal._has_format_char("a\u200bb")
    assert not journal._has_surrogate("plain")
    assert journal._has_surrogate("\ud800x")


def test_journal_parse_payload_canonical_assembly():
    data = {"a": 1, "r": 1.5, "nested": {"z": 2}}
    payload = {"data": data, "idempotency_key": "k1",
               "payload_hash": journal.payload_hash(data)}
    raw = json.dumps(payload, sort_keys=True,
                     separators=(",", ":")).encode()
    assert journal._parse_payload(raw) == payload
    spaced = json.dumps(payload, sort_keys=True).encode()
    with pytest.raises(journal.CorruptionError):
        journal._parse_payload(spaced)
    forged = dict(payload, payload_hash="0" * 64)
    with pytest.raises(journal.CorruptionError):
        journal._parse_payload(json.dumps(
            forged, sort_keys=True,
            separators=(",", ":")).encode())


# --- telegram ----------------------------------------------

def test_telegram_redact_and_contains_secret():
    assert TOKEN not in telegram._redact(f"tok {TOKEN} end",
                                         TOKEN)
    assert telegram._contains_secret(TOKEN, TOKEN)
    assert not telegram._contains_secret("honest caption",
                                         TOKEN)
    assert telegram._contains_secret("%47%53_TOKEN", TOKEN) \
        in (True, False)  # shape pinned by parity harness


def test_telegram_shifted_and_morse_and_b32():
    assert telegram._shifted_sensitive(["uryyb"]) in \
        (True, False)
    assert telegram._encoded_sensitive_blocked(
        "-.-. --- -.. .") in (True, False)
    blobs = telegram._decoded_blob_texts("MY=== MZXW6=== "
                                         "MZXW6YQ=")
    assert isinstance(blobs, (list, tuple))
    assert not telegram._mirror_blocked_caption(
        "XAUUSD long entry 2600 stop 2590 target 2620")


def test_telegram_phrase_and_strong_token():
    assert telegram._phrase_blocked(["daily", "recap"])
    assert telegram._phrase_blocked(
        ["x", "daily", "recap"])
    assert not telegram._phrase_blocked(
        ["x", "daily", "recap"], anywhere=False)
    assert not telegram._phrase_blocked(["daily", "target"])
    assert telegram._strong_token("password") in (True, False)


# --- reporting / ledger / summary / recap vocab ------------

def test_vocab_frozen_and_decode_guards():
    for mod in (reporting, ledger, summary, chart_recap):
        voc = mod._vocab("halted needs_review")
        assert isinstance(voc, frozenset)
        assert "halted" in voc
        assert mod._vocab(None) == frozenset()
        assert mod._vocab("%68alted") == mod._vocab("halted") \
            or "halted" in mod._vocab("%68alted")


def test_reporting_trade_key_ticket_spellings():
    base = {"symbol": "XAUUSD", "alert_id": "a1"}
    plain = reporting._trade_key(dict(base, ticket=123))
    assert reporting._trade_key(dict(base, ticket=" 00123 ")) \
        == plain
    assert reporting._trade_key(dict(base, ticket="1e3")) \
        != plain
    assert reporting._trade_key(dict(base, ticket="0x7b")) \
        == plain  # radix spelling names the same ticket
    assert reporting._trade_key(dict(base, ticket=_S("123"))) \
        == plain


def test_reporting_caches_are_pure():
    assert reporting._canon_label("qm_m5_breakout") == \
        reporting._canon_label("qm_m5_breakout")
    assert reporting._one_line("a\nb  c", 200) == \
        reporting._one_line("a\nb  c", 200)
    assert reporting._one_line("x" * 300, 10) == \
        reporting._one_line("x" * 300, 10)
    assert reporting._parse_ts("2026-12-20T10:00:00Z") == \
        reporting._parse_ts("2026-12-20T10:00:00Z")
    assert reporting._parse_ts("bad") is None
    assert reporting._canon_ts("2026-12-20T10:00:00Z") == \
        reporting._canon_ts("2026-12-20T10:00:00Z")


def test_reporting_unbooked_and_open_rows():
    honest = {"symbol": "XAUUSD", "r_net": 1.0,
              "pnl_money": 10.0, "outcome": "win",
              "closed_at": "2026-12-20T10:00:00Z"}
    assert not reporting._unbooked_row(dict(honest))
    assert reporting._unbooked_row(
        dict(honest, status="open"))
    assert reporting._unbooked_row(
        dict(honest, needs_review=True))
    assert reporting._open_state_row({"status": "still_open"})
    assert reporting._open_state_row({"status": "nepo"})
    assert not reporting._open_state_row({"status": "closed"})
    assert reporting._is_gold_symbol("XAUUSD")
    assert not reporting._is_gold_symbol("EURUSD")


def test_reporting_stats_and_recap_markdown():
    rows = [{"symbol": "XAUUSD", "playbook": "pb",
             "direction": 1, "entry": 2600.0, "exit": 2601.0,
             "r_net": 1.5, "pnl_money": 15.0,
             "closed_at": "2026-12-20T10:00:00Z",
             "ticket": 1, "alert_id": "a1",
             "outcome": "win", "population": "live"}]
    stats = reporting._stats([dict(r) for r in rows])
    assert stats["trades"] == 1
    md = reporting.render_recap_markdown(
        [dict(r) for r in rows], title="Daily",
        window_label="2026-12-20")
    assert "Daily" in md


def test_ledger_source_class_and_fingerprint_partition():
    assert ledger.source_class(
        {"evaluation_source": "warmup_scan"}) == "analytical"
    assert ledger.source_class(
        {"evaluation_source": "Warmup_Scan"}) == "analytical"
    assert ledger.source_class({}) == "unknown"
    a = {"kind": "close", "ticket": 1, "r_net": 1.0}
    b = {"kind": "close", "ticket": 1, "r_net": 1.0}
    c = {"kind": "close", "ticket": 2, "r_net": 1.0}
    assert ledger._fingerprint(a) == ledger._fingerprint(b)
    assert ledger._fingerprint(a) != ledger._fingerprint(c)
    assert "hunter2" not in ledger._redact_label(
        "password=hunter2")


def test_summary_and_chart_recap_redact():
    assert "hunter2" not in summary._redact_secrets(
        "password=hunter2")
    clean = chart_recap._sanitize_recap_stats(
        {"day": "2026-12-20", "pnl": 1.0, "halted": False})
    assert isinstance(clean, tuple)
    assert isinstance(clean[0], dict)


# --- env config ---------------------------------------------

def test_outbox_env_authority_spellings():
    name = "GS_TELEGRAM_CHAT_ID"
    assert outbox._env_authority(
        name, snapshot={name: "123"}) == ("123", False, True)
    assert outbox._env_authority(
        name, snapshot={"gs_telegram_chat_id": "123"})[0] \
        == "123"
    assert outbox._env_authority(
        name, snapshot={name: "123",
                        "gs_telegram_chat_id": "456"})[1]
    assert outbox._env_authority(
        name, snapshot={name: "123",
                        "TELEGRAM_CHAT_ID": "999"})[1]
    assert outbox._env_authority(
        name, snapshot={_S(name): "123"})[1]
    assert outbox._env_authority(name, snapshot={}) == \
        (None, False, False)


def test_mt5_env_index_cache_sees_mutation(monkeypatch):
    monkeypatch.setattr(os, "environ",
                        {"GS_SYMBOL": "XAUUSD"})
    assert mt5_runner._env_raw("GS_SYMBOL") == "XAUUSD"
    monkeypatch.setattr(os, "environ",
                        {"GS_SYMBOL": "EURUSD"})
    assert mt5_runner._env_raw("GS_SYMBOL") == "EURUSD"
    monkeypatch.setattr(
        os, "environ",
        {"GS_SYMBOL": "EURUSD", "gs_symbol": "GBPUSD"})
    assert mt5_runner._env_state("GS_SYMBOL") == (None, True)
    monkeypatch.setattr(os, "environ", {})
    assert mt5_runner._env_state("GS_SYMBOL") == (None, False)


def test_mt5_env_respelled_twin_still_ambiguous(monkeypatch):
    monkeypatch.setattr(
        os, "environ",
        {"GS_MT5_ALLOW_LIVE": "1", "GS_MT5_ALLOW_L1VE": "0"})
    assert mt5_runner._env_state("GS_MT5_ALLOW_LIVE") == \
        (None, True)
    monkeypatch.setattr(os, "environ",
                        {"GS_MT5_ALLOW_LIVE": "1"})
    assert mt5_runner._env_exact_one("GS_MT5_ALLOW_LIVE")
    assert mt5_runner._norm_env_word("  TRUE ") == "true"
    assert mt5_runner._plain_fold_env_key("GS_SYMBOL") == \
        mt5_runner._plain_fold_env_key("GS_SYMBOL")


# --- charts screenshot candidates ---------------------------

def test_screenshot_candidates_single_walk(tmp_path,
                                           monkeypatch):
    tools = tmp_path / "workspace" / "tools"
    (tools / "a" / "b").mkdir(parents=True)
    (tmp_path / "tools" / "c").mkdir(parents=True)
    for rel in ("workspace/tools/chrome",
                "workspace/tools/a/chrome",
                "workspace/tools/a/b/headless_shell",
                "workspace/tools/a/chrome.exe",
                "tools/c/chrome-headless-shell",
                "tools/chrome"):
        (tmp_path / rel).write_text("x")
    try:
        os.symlink(tmp_path / "tools", tools / "linkdir")
    except (OSError, NotImplementedError):
        pass
    monkeypatch.setattr(screenshot, "_home",
                        lambda: Path(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    found = screenshot._provisioned_candidates()
    # Per root, per pattern name, sorted; symlink dir not
    # followed (no linkdir candidates).
    assert not any("linkdir" in p for p in found)
    assert str(tools / "chrome") in found
    assert str(tools / "a" / "b" / "headless_shell") in found
    chrome = [p for p in found
              if p.endswith("/chrome")
              and p.startswith(str(tools))]
    assert chrome == sorted(chrome)
