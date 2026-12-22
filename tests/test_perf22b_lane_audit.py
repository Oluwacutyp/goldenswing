"""perf22b slice B pins: journal/ledger/census/stale-guard/
funnel/reporting hot paths.

Every fast path is an exact necessary condition, an identity
transform on a proven subset, a hoisted constant, or a memo
of a pure function; these tests pin the planted respelled/
encoded shapes each prefilter must still catch and the honest
shapes (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, margin_*, currency_*,
stop_loss, <redacted>) it must leave byte-identical.
No timing assertions (contention)."""
import json

import pytest

from goldenswing.engine import journal
from goldenswing.execution import census_reads, funnel, reporting
from goldenswing.execution import lifecycle_ledger as ledger
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

HONEST = {
    "session_name": "london", "session_open": 1,
    "pin_bar": 3, "token_count": 42, "fencing_token": 7,
    "sweep_index": 2, "planned_targets": [2615.0],
    "margin_used": 12.5, "currency_pair": "XAUUSD",
    "stop_loss": 2590.0, "note": "<redacted>",
}


def test_registry_139_unchanged():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139


# --- journal ------------------------------------------------

def test_journal_phrase_polarities_shapes():
    assert journal._phrase_polarities(
        "order was not filled") == {-1}
    assert journal._phrase_polarities(
        "trade lost money") == {-1}
    assert journal._phrase_polarities(
        "target hit") == {1}
    assert journal._phrase_polarities(
        "not a loss") == {1}
    assert journal._phrase_polarities("qualified") == set()
    assert journal._phrase_polarities("no_setup") == set()
    assert journal._phrase_polarities(None) == set()
    # repeat call (memo path) identical, caller may mutate
    got = journal._phrase_polarities("order was not filled")
    got.add(99)
    assert journal._phrase_polarities(
        "order was not filled") == {-1}


def test_journal_snapshot_honest_and_secret():
    snap = journal._snapshot_data(dict(HONEST))
    # fencing_token is a credential slot in the journal:
    # its value redacts, every other honest field survives
    # byte-identical.
    assert snap == dict(HONEST, fencing_token="[redacted]")
    snap2 = journal._snapshot_data(
        {"api_key": "hunter2", "token_count": 42})
    assert snap2 == {"api_key": "[redacted]",
                     "token_count": 42}
    # leaf dress still converts exactly
    import decimal
    assert journal._snapshot_data(
        {"r": decimal.Decimal("1.5")}) == {"r": 1.5}
    with pytest.raises(TypeError):
        journal._snapshot_data({"r": decimal.Decimal("NaN")})


def test_journal_parse_payload_parity():
    data = {k: v for k, v in HONEST.items()
            if k != "fencing_token"}
    data.update(symbol="XAUUSD", r_net=1.5)
    payload = {"data": data, "idempotency_key": "k1",
               "payload_hash": journal.payload_hash(data)}
    raw = json.dumps(payload, sort_keys=True,
                     separators=(",", ":")).encode()
    assert journal._parse_payload(raw) == payload
    assert journal._parse_payload(raw) == payload
    forged = dict(payload, payload_hash="0" * 64)
    with pytest.raises(journal.CorruptionError):
        journal._parse_payload(json.dumps(
            forged, sort_keys=True,
            separators=(",", ":")).encode())
    dissent = {"outcome": "win", "note": "trade lost money"}
    bad = {"data": dissent,
           "payload_hash": journal.payload_hash(dissent)}
    with pytest.raises(journal.CorruptionError):
        journal._parse_payload(json.dumps(
            bad, sort_keys=True,
            separators=(",", ":")).encode())


def test_journal_secret_value_hit_shapes():
    assert journal._secret_value_hit("Bearer abcdefgh1234")
    assert not journal._secret_value_hit("qualified setup")
    assert not journal._secret_value_hit("<redacted>")
    assert not journal._secret_value_hit("token_count=42")


# --- ledger -------------------------------------------------

def test_ledger_phrase_and_strip_affixes():
    assert ledger._phrase_polarities(
        "order was not filled") == {-1}
    assert ledger._phrase_polarities("target hit") == {1}
    assert ledger._phrase_polarities("no_setup") == set()
    got = ledger._phrase_polarities("target hit")
    got.add(99)
    assert ledger._phrase_polarities("target hit") == {1}
    assert ledger._strip_affixes("outcomeusd") == "outcome"
    assert ledger._strip_affixes("sessionname") == \
        "sessionname"
    assert ledger._strip_affixes("pinbar") == "pinbar"


def _eval(i, name, cand=False):
    rec = {"type": "evaluation", "playbook": name,
           "outcome": "candidate_emitted" if cand
           else "no_setup",
           "evaluation_clock": "M5",
           "ts": "2026-12-20T10:00:00Z",
           "run_id": f"r{i}", "intended_tf": "M5",
           "actual_input_tf": "M5",
           "evaluation_source": "live_scan"}
    if cand:
        rec["alert_id"] = f"a{i}"
        rec["decision"] = {
            "reason_code": "ok.ordered",
            "analytical_verdict": {"verdict": "qualified"},
            "execution_eligible": True,
            "order_result": "filled", "terminal": "ordered"}
    return rec


def test_ledger_and_funnel_fold_counts():
    names = list(PLAYBOOK_NAMES[:3])
    recs = [_eval(i, names[i % 3], cand=(i % 10 == 0))
            for i in range(300)]
    led = ledger.build_ledger([dict(r) for r in recs], names)
    assert led["totals"]["evaluated"] == 300
    assert led["totals"]["candidate"] == 30
    assert led["reconciles"] in (True, False)
    fun = funnel.summarize_evaluations(
        [dict(r) for r in recs], names)
    assert sum(s["evaluations"]
               for s in fun["by_playbook"].values()) == 300
    assert fun["totals"]["candidates"] == 30
    assert fun["not_called"] == []
    # dissent beside a booked win is corrupt, never clean
    bad = {"type": "close", "playbook": names[0],
           "outcome": "win", "r_net": 2.0,
           "note": "trade lost money", "ticket": 5}
    led2 = ledger.build_ledger([bad], names)
    assert led2["totals"]["closed"] == 0


def test_funnel_redact_and_dissent_keys():
    assert funnel._redact_secrets("qualified setup") == \
        "qualified setup"
    assert funnel._redact_secrets("token_count=42") == \
        "token_count=42"
    assert "hunter2" not in funnel._redact_secrets(
        "password=hunter2")
    assert "hunter2" not in funnel._redact_secrets(
        "api key hunter2secret")
    assert funnel._phrase_dissent("order was not filled")
    assert not funnel._phrase_dissent("qualified")
    assert not funnel._phrase_dissent("no_setup")
    assert funnel._dissent_key("verdict") == "label"
    assert funnel._dissent_key("session_name") is None
    assert funnel._fold_key("reason_code") == "reasoncode"
    assert funnel._strip_affixes("outcomeusd") == "outcome"


def test_funnel_restore_canonical_poison():
    saved = funnel._PHRASE_DISSENT
    try:
        funnel._PHRASE_DISSENT = ()
        funnel._restore_canonical()
        assert funnel._PHRASE_DISSENT == saved
    finally:
        funnel._PHRASE_DISSENT = saved
    # equal-but-rebound value is not poison (original rule)
    funnel._restore_canonical()


def test_funnel_foreign_population_still_demotes():
    rec = _eval(1, "pb_x", cand=True)
    rec["evaluation_source"] = "backtest"
    fun = funnel.summarize_evaluations([rec], ["pb_x"])
    slot = fun["by_playbook"]["pb_x"]
    assert slot["candidates"] == 1
    assert slot["terminal"]["ordered"] == 0
    assert slot["qualified"] == 0


# --- census -------------------------------------------------

def test_census_plain_dict_allowlist_exact():
    assert census_reads._plain_dict(
        {"status": "recorded"}, census_reads._TOP_KEYS,
        exact=True)
    assert not census_reads._plain_dict(
        {"status": "recorded", "votes": 1},
        census_reads._TOP_KEYS, exact=True)
    assert not census_reads._plain_dict(
        {"status": "recorded", "statu\u200bs": "x"},
        census_reads._TOP_KEYS, exact=True)
    # canon is injective on every known key set (the fast
    # path's proof obligation)
    for known in [census_reads._TOP_KEYS,
                  census_reads._ROW_KEYS,
                  *census_reads._SECTION_KEYS.values()]:
        canons = [census_reads._canon_key(k) for k in known]
        assert len(set(canons)) == len(known)
    # ASCII space is isprintable: prose detail stands
    assert census_reads._clean_str(
        "EQ 4137.0, price in discount", cap=500)
    assert census_reads._clean_str("bad\ttext") is None
    reads, contrib = census_reads.census_reads(None, 1)
    assert reads == [] and contrib["status"] == "absent"
    reads, contrib = census_reads.census_reads(
        {"status": "recorded", "frame": "M5",
         "bar_ts": "2026-12-20T10:00:00Z"}, 1)
    assert reads == []
    assert contrib["status"] == "not_recorded"


# --- reporting ----------------------------------------------

def test_reporting_phrase_dissent_and_unbooked():
    assert reporting._phrase_dissent("order was not filled")
    assert not reporting._phrase_dissent("win")
    assert not reporting._phrase_dissent("london")
    honest = {"symbol": "XAUUSD", "r_net": 1.0,
              "pnl_money": 10.0, "outcome": "win",
              "closed_at": "2026-12-20T10:00:00Z",
              "session_name": "london", "pin_bar": 1,
              "token_count": 42, "stop_loss": 2590.0}
    assert not reporting._unbooked_row(dict(honest))
    assert reporting._unbooked_row(
        dict(honest, note="account blown"))
    assert reporting._unbooked_row(
        dict(honest, currency="JPY"))
    assert reporting._unbooked_row(
        dict(honest, losses=6))


def test_reporting_stats_recap_parity():
    rows = [{"symbol": "XAUUSD", "playbook": "pb_a",
             "direction": 1, "entry": 2600.0, "exit": 2601.0,
             "r_net": 1.5, "pnl_money": 15.0,
             "closed_at": "2026-12-20T10:00:00Z",
             "ticket": i + 1, "alert_id": f"a{i}",
             "outcome": "win", "population": "live",
             "status": "closed"} for i in range(10)]
    stats = reporting._stats([dict(r) for r in rows])
    assert stats["trades"] == 10
    assert stats["total_r"] == pytest.approx(15.0)
    md = reporting.render_recap_markdown(
        [dict(r) for r in rows], title="Daily",
        window_label="2026-12-20")
    assert "Daily" in md and "pb_a" in md
    assert md == reporting.render_recap_markdown(
        [dict(r) for r in rows], title="Daily",
        window_label="2026-12-20")


def test_reporting_restore_canonical_poison():
    saved = reporting._WIN_VOCAB
    try:
        reporting._WIN_VOCAB = frozenset()
        reporting._restore_canonical()
        assert reporting._WIN_VOCAB == saved
    finally:
        reporting._WIN_VOCAB = saved


# --- stale guard --------------------------------------------

def test_stale_all_claims_shapes():
    import test_stale_numbers as stale
    assert (139, "139", False) in stale._all_claims(
        "139 playbooks registered", "playbooks")
    assert any(v == 31 for v, _r, _s in stale._all_claims(
        "31 playbooks registered", "playbooks"))
    assert any(v == 31 for v, _r, _s in stale._all_claims(
        "playbooks: 31 total", "playbooks"))
    assert any(v == 31 for v, _r, _s in stale._all_claims(
        "31-playbook roster", "playbooks"))
    assert stale._all_claims(
        "playbooks are great", "playbooks") == []
    # repeated scan identical (occurrence reuse parity)
    text = "139 playbooks and 139 strategies; playbooks: 139"
    assert stale._all_claims(text, "playbooks") == \
        stale._all_claims(text, "playbooks")


def test_reporting_stats_snapshotted_equivalence():
    rows = [{"symbol": "XAUUSD", "playbook": "pb_a",
             "direction": 1, "r_net": 1.5, "pnl_money": 15.0,
             "closed_at": "2026-12-20T10:00:00Z",
             "ticket": 1, "alert_id": "a1", "outcome": "win",
             "population": "live", "status": "closed"},
            {"symbol": "XAUUSD", "playbook": "pb_a",
             "direction": 1, "r_net": 1.5, "pnl_money": 15.0,
             "closed_at": "2026-12-20T10:00:00Z",
             "ticket": 1, "alert_id": "a1", "outcome": "win",
             "population": "live", "status": "closed"},
            {"symbol": "XAUUSD", "playbook": "pb_b",
             "r_net": -1.0, "pnl_money": -10.0,
             "outcome": "loss", "status": "open"},
            {"symbol": "XAUUSD", "playbook": "pb_b",
             "r_net": 2.0, "pnl_money": 20.0,
             "outcome": "win", "needs_review": True}]
    deduped = reporting._dedupe_trades(
        reporting._dict_rows([dict(r) for r in rows]))
    trades = [t for t in deduped
              if reporting._is_history_row(t)]
    assert reporting._stats_snapshotted(trades) == \
        reporting._stats(trades)
    assert reporting._stats_snapshotted([]) == {"trades": 0}
