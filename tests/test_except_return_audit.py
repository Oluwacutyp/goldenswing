"""Except-return/continue census (2026-12-12): silent returns surface.

Follow-up to the except-pass audit (tests/test_except_pass_audit.py).
mt5_runner.py carried 149 handlers ending in return / continue /
raise (0 break): 80 single-statement return/continue (75 + 5),
56 multi-statement return/continue, 13 raise-endings (7 bare
re-raises, 1 raise-from, 5 report-then-raise).

Classification of the 80 single-statement sites:
- 51 benign — parse guards reading absent as unknown, render/status
  lines returning "unavailable (exc)", fail-closed verdicts returned
  WITH their reason, evidence/annotation absence.  Left in place;
  every one now carries its named reason in a comment.
- 29 swallowed a real failure — a confirmed breakout that never
  fires, a filled position with no pool ledger, a partial leg
  booked $0, pre-print protection silently off, coverage-ledger
  gaps, a previous death buried.  Now routed through the existing
  ``_swallow_note`` (log + journal, throttled; alert where money or
  the death report is at stake), control flow unchanged.  The two
  module-level env-config parses surface via ``_log.warning`` (no
  runner/journal exists there).  One already-surfacing multi site
  (layer spec) now names its actual exception instead of a bare
  label.  The other 55 multi-statement sites already surfaced
  (journal note / log / returned reason) and are pinned as such.

No deliberate behaviour change: every fixed site returns/continues
exactly as before; it just says so now.
"""
import ast
import logging
from pathlib import Path
from types import SimpleNamespace

from goldenswing.execution.mt5_runner import (
    MT5Runner,
    _session_multipliers_from_env,
    _time_exit_bars_from_env,
)

RUNNER_SRC = (Path(__file__).resolve().parents[1]
              / "goldenswing" / "execution" / "mt5_runner.py")


class _Journal:
    def __init__(self):
        self.notes = []

    def log_note(self, text):
        self.notes.append(text)


def _runner():
    r = MT5Runner.__new__(MT5Runner)
    r.journal = _Journal()
    r.alerts = []
    r._send_alert = r.alerts.append
    r.cfg = SimpleNamespace(symbol="XAUUSD")
    return r


def _boom(*_a, **_k):
    raise RuntimeError("dead")


# --- money / order-path swallows now surface -------------------------

def test_signed_leg_pnl_zero_booking_alerts():
    # Round 5: unknown money books None (unknown), never $0 —
    # the alert stays, the lying zero is gone.
    r = _runner()
    r.executor = SimpleNamespace(symbol_spec=_boom)
    assert r._signed_leg_pnl(direction=1, price=2001.0,
                             entry=2000.0, volume=0.1) is None
    assert any("booked unknown" in n for n in r.journal.notes)
    assert len(r.alerts) == 1  # booked money: owner hears it


def test_pool_for_open_failure_surfaces():
    r = _runner()
    r._register_position_ctx = lambda *a, **k: {}
    r._pools = {}
    r.executor = SimpleNamespace(symbol_spec=_boom)
    r.feed = SimpleNamespace(account_state=_boom)
    assert r._pool_for_open(7, lots=0.1, entry=2000.0, stop=1990.0,
                            direction=1, alert_id="a") is None
    assert any("no pool ledger" in n for n in r.journal.notes)


def test_preprint_news_failure_surfaces():
    r = _runner()
    r.cfg = SimpleNamespace(news_pause_enabled=True)
    r.news = SimpleNamespace(next_event=_boom)
    r._tick_datetime = lambda: None
    assert r._preprint_for_position(7, object(), {}, 2000.0,
                                    1.0, {}) is False
    assert any("pre-print" in n for n in r.journal.notes)


def test_breakout_packaging_failure_surfaces():
    r = _runner()
    r._stack = object()
    assert r._breakout_fired({"range": {"junk": 1}}, {}, None) is None
    assert any("breakout" in n for n in r.journal.notes)


def test_ladder_tier_drop_surfaces():
    r = _runner()
    r._signal_ctx = {"a": {"ladder": {"legs": [
        {"role": "tp1", "r_multiple": "junk", "fraction": 0.5},
        {"role": "tp2", "r_multiple": 2.0, "fraction": 0.5}]}}}
    assert r._ladder_tiers_for("a") == ((2.0, 0.5),)
    assert any("TP leg dropped" in n for n in r.journal.notes)


def test_resting_limit_spec_failure_surfaces():
    # Exercised through the census pin + the shared helper; the
    # full resting path needs a live zone/score stack.  The
    # zone-targets sibling below covers the same shape end to end.
    r = _runner()
    sig = SimpleNamespace(entry_ref="junk", invalidation=1990.0,
                          direction=1)
    assert r._zone_tp_targets(sig, None) == []
    assert any("TP ladder" in n for n in r.journal.notes)


def test_opposing_dict_failure_surfaces():
    r = _runner()
    r._structural_zones = [SimpleNamespace(to_dict=_boom)]
    r._last_tick = {"mid": 2000.0}
    assert r._opposing_dict(1) is None
    assert any("opposing-zone" in n for n in r.journal.notes)


# --- ledger / death-report swallows ----------------------------------

def test_record_missed_clock_failure_surfaces():
    r = _runner()
    r._missed = object()
    r._evaluation_now = _boom
    assert r._record_missed(object(), object(),
                            reason_code="x") is None
    assert any("miss unrecorded" in n for n in r.journal.notes)


def test_death_marker_read_failure_alerts(tmp_path, monkeypatch):
    r = _runner()
    r.cfg = SimpleNamespace(journal_path=tmp_path / "journal.jsonl")
    marker = r._death_marker_path()
    marker.write_text("2026-12-12T00:00:00Z RuntimeError: died\n")

    def _read_text(self, **_k):
        raise OSError("locked")

    monkeypatch.setattr(Path, "read_text", _read_text)
    r._report_previous_death()
    assert any("previous death unreported" in n
               for n in r.journal.notes)
    assert len(r.alerts) == 1


def test_env_config_parse_failure_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("GS_SESSION_MULTIPLIERS", "{not json")
    monkeypatch.setenv("GS_TIME_EXIT_BARS", "{not json")
    with caplog.at_level(logging.WARNING):
        assert _session_multipliers_from_env()
        assert _time_exit_bars_from_env()
    text = caplog.text
    assert "GS_SESSION_MULTIPLIERS unparseable" in text
    assert "GS_TIME_EXIT_BARS unparseable" in text


# --- the census pin ----------------------------------------------------

def test_except_return_census():
    src = RUNNER_SRC.read_text()
    lines = src.splitlines()
    tree = ast.parse(src)
    handlers = [n for n in ast.walk(tree)
                if isinstance(n, ast.ExceptHandler)]
    ending = [n for n in handlers if isinstance(
        n.body[-1], (ast.Return, ast.Continue, ast.Break,
                      ast.Raise))]
    # 149 at census: 136 return/continue + 13 raise, 0 break.
    # 152 after round-5 baseline + MACD dashboard + pool-gate
    # wiring landed (benign handlers, all reasoned).
    # 151 after the validity lane: the bar-expiry handler left
    # with the expiry loop it guarded (net -1 ending handler;
    # new validity handlers surface via _swallow_note).
    # 152 on merged main 2026-12-12: registration/wiring/FX
    # ships added one net ending handler after the lane base.
    # 156 after the config lane: base already carried 155
    # (pin stale by three on d654427, census red on pristine)
    # plus _valid_ladder_split's reasoned return-False; the
    # other config parsers surface via _log, not except-return.
    # 157 after the entry lane (0f8aab3): trigger binding's
    # zone-parse guard ends in continue — a corrupt entry_zone
    # is skipped, never crashes the bind (reasoned).
    # Base 289dcba carried 158 (pin stale by one, census red on
    # pristine); adoption lane dedupes the two adopt handlers
    # into one seam: net -1, back to 157.
    # 160 on af94e72 (battery2, census red on pristine): lanes
    # since adoption added two surfacing multi-statement
    # handlers and one reasoned raise-ending propagation;
    # single-statement (58) and bare-raise (7) unchanged, every
    # single reasoned and every multi surfacing (asserted
    # below).
    # 162 on 39b0622 (battery6, census red on pristine): lanes
    # since battery2 (sunopen recap persistence, forecast fresh
    # pipeline, validity conviction memory) added two net
    # ending handlers; bare-raise/single/multi assertions below
    # verify every one is reasoned or surfacing.
    # 164 on 52d5872 (manual adoption + solvency lanes added two
    # net ending handlers, reasoned/surfacing asserted below).
    # 165 on 55a2933 (battery8, census red on pristine): lanes
    # since 52d5872 added one net ending handler, reasoned/
    # surfacing asserted below.
    # 167 on dac0b8c (battery13, census red on pristine):
    # lanes since battery8 added two net ending handlers,
    # reasoned/surfacing asserted below.
    # 168 on df0982f (battery14): +1 net ending handler from
    # lanes since battery13, reasoned/surfacing asserted below.
    # 170 on 802aa6c (battery30, census red on pristine): +2 net
    # ending handlers since battery14 = one reasoned single-
    # statement (64 -> 65) + one surfacing multi-statement
    # (90 -> 91); bare-raise (7) and break (0) unchanged, and
    # the reason/surface assertions below verify every one.
    # 172 on d9875de (battery31): +2 net ending handlers,
    # reason/surface assertions below verify every one.
    # 174 on 3452dd0 (battery32): +2 net ending handlers, both
    # single-statement reasoned (asserted below); multi (91)
    # and bare-raise (7) unchanged.
    # 180 on 297b5bd (battery34): +6 net ending handlers since
    # battery32 = four single-statement fail-closed config
    # guards (67 -> 71, reasoned below) + two raise-ending
    # propagations (report-then-die / NativeCallKilled class,
    # reasoned in place); multi (91) and bare-raise (7)
    # unchanged.
    # 186 on 322ac1d (battery37, census red on pristine): +6 net
    # ending handlers since battery34 = one single-statement
    # fail-closed guard (_open_slot_count returns 999 = full on
    # unreadable tickets, reasoned in place) + five net
    # surfacing multi-statement handlers (pool_sync_stop x3
    # gross via _swallow_note/log, layer position-gone via
    # _layer_skip, unbooked layer fill via _unbooked, trim
    # close-raised via log + FAILED return; heal_pool continue
    # removed in the dedupe); bare-raise (7), raise-ending (18)
    # and break (0) unchanged, reason/surface assertions below
    # verify every one.
    # 189 on 27d492f (battery40): +3 net ending handlers since
    # battery37 = four single-statement fail-closed config5c
    # guards (_paths_alias x2 not-proven-same, _warm_frame_
    # problem OHLC-not-numeric named refusal, _snapshot_map
    # unreadable-map None -> defaults stand; 72 -> 76 singles)
    # minus one multi-statement handler (_names removed in
    # the config5c rework; 96 -> 95 multi); bare-raise (7)
    # and break (0) unchanged, reason/surface assertions
    # below verify every one.
    # 190 on fd96e7c (battery41, census red on pristine): +1
    # net ending handler since battery40, a surfacing
    # multi-statement handler (95 -> 96 multi); single (76),
    # bare-raise (7), raise-ending (18) and break (0)
    # unchanged.  Handler-by-handler: every single carries
    # its reason comment and every multi surfaces (token
    # assertion below); the weak-token multis are fail-closed
    # surfaced values (friction-gate veto string, account
    # error field, UNKNOWN status rows, unstopped count).
    # 201 on 8284aee (battery42, census red on pristine): +11
    # net ending handlers since fd96e7c (degenerate round6:
    # windows/sizing/order/judgment + battery41 fixes) = eight
    # single-statement (76 -> 84) + three multi-statement
    # (96 -> 99); bare-raise (7), raise-ending (18) and break
    # (0) unchanged.  Handler-by-handler diff vs fd96e7c
    # (+14/-3 gross; three are renames/moves with identical
    # bodies: _record_layer_fill->_locked tickets-unreadable,
    # _confirm_pending_locked->_execute_staged staged-action
    # failure, _money->_spec_money unpriceable).  The eleven
    # genuinely new handlers, each verified in context:
    # singles — _field unreadable -> None into strict checks
    # refusing named (layer.gate_input/broker_state/layer_
    # book); _dec_float unreadable Decimal -> None refusing
    # named (layer.no_pool); _trim_top_layer_locked broker
    # positions unreadable -> _broker_refuse (journaled,
    # nothing closed); junk-row/event continues in _trim
    # (row not counted, len!=1 refuses), _try_layer (event
    # funds nothing, profit gate still applies) and
    # _record_layer_fill_locked (event not consumed, no roll
    # tightening from it, stop never loosened); _adopt_rows
    # StopIteration = normal stream exhaustion; _adoption_
    # atr copy_rates failure -> 0.0, caller journals + alerts
    # no-ATR and retries protection.  Multis — _adopt_broker_
    # position unreadable row journaled REFUSED; _adopt_rows
    # mid-iteration death journaled named; _place_order_gated
    # executor mid-send failure journaled send-unknown +
    # named OrderResult.  Every single reasoned and every
    # multi surfacing (asserted below).
    # 206 on 10f7339 (battery43, census red on pristine): +5
    # net ending handlers since 8284aee (risk6b round6 +
    # battery42 fixes), handler-by-handler diff +5/-0 gross,
    # each verified in context: _open_risk_state tickets()
    # unreadable -> (0.0, 999) unstopped-full single (reasoned
    # in place, guard refuses); _open_risk_state position()
    # unreadable -> unstopped += 1 continue multi (surfaced
    # unstopped count); _check_risk_guards NativeCallKilled
    # bare-raise propagation (hard-kill named by proxy, never
    # a solvency refusal — reasoned in place); _check_risk_
    # guards guard-check exception -> _record_blocked +
    # log_note + return False multi (journaled refusal);
    # account_vitals guards unreadable -> error field return
    # multi (halted=True stands, rendered unavailable).
    # Single 84 -> 85, multi 99 -> 102, bare-raise 7 -> 8,
    # raise-ending 18 -> 19, break 0 unchanged; reason/
    # surface assertions below verify every one.
    # 228 on 63fcd08 (battery46): +22 net ending handlers
    # since 10f7339 (order6c/7b/7c adoption + layer seams),
    # every handler enumerated and read in context: singles
    # 85 -> 97 (fail-closed absent/refusal values; the three
    # reasonless ones — _layer_num, _adopt_number Decimal/
    # Fraction overflow — gained reason comments this lane),
    # multi 102 -> 111 (all surfacing; four adoption multis
    # surface via _adopt_note, token added below), bare-
    # raise 8 and break 0 unchanged, raise-ending 19 -> 20
    # (report-then-raise propagation).  Reason/surface
    # assertions below verify every one.
    # 230 on e06eb77 (battery47, census red on pristine): +2
    # net ending handlers since 63fcd08 (round7 order/risk
    # lanes) = single 97 -> 98 + multi 111 -> 112; bare-raise
    # (8), raise-ending (20) and break (0) unchanged.  New
    # shapes read in context: _norm_acct_key undecodable-
    # bytes single (absent name, never respells a field) and
    # _place_order_gated NativeCallKilled single (named
    # refusal, no retry) — both reasonless, both gained
    # reason comments this lane; order7a pending-tracking
    # multi (post-accept tracking/journal failure surfaces
    # via _swallow_note, alert when untracked, returns taken
    # so no second pending is placed).  Reason/surface
    # assertions below verify every handler.
    # 231 on b60b86d (battery49, census red on pristine): +1
    # net ending handler since e06eb77 = single 98 -> 99;
    # multi (112), bare-raise (8), raise-ending (20) and
    # break (0) unchanged.  Reason/surface assertions below
    # verify every handler.
    # 245 on a4667d4 (battery50, census red on pristine):
    # +14 net ending handlers since b60b86d, handler-by-
    # handler diff (+20/-6 gross; five are renames/moves
    # with identical bodies: _check_risk_guards x2 pb.name
    # -> _pb_name(pb), _try_layer -> _try_layer_locked x3).
    # Net by class: single 99 -> 103 (new fail-closed
    # _guard_money unpriceable-spec None, _pb_name unread-
    # able-identity fallback, _protect_constraints no-
    # constraints (0,0), _refusal/_refusal_inner named
    # path.risk_check refusals; _sane_cap single removed),
    # multi 112 -> 119 (new surfacing: _place_live_order_
    # inner signal_ctx-targets gate_geometry refusal,
    # _pool_book_layer authorize/layer_ids/book_filled
    # swallow-note + drain x3, _refusal_inner broker-book
    # unreadable -> _broker_unknown full-cap refusal,
    # _release_pool_layer swallow-note, _trim_top_layer_
    # locked apply swallow-note), raise-ending 20 -> 22
    # (order8a BaseException book-taken-unknown-then-
    # reraise, market + pending), break 0 -> 1 (the
    # _live_positions_map StopIteration stream exhaustion
    # — normal end of the broker row iterator, asserted
    # exactly below), bare-raise (8) unchanged.  Reason/
    # surface assertions below verify every handler.
    # 246 on c22341c (battery51, census red on pristine):
    # +1 net ending handler since a4667d4 = single 103 -> 104
    # (config8a _fold_env_key undecodable-bytes key -> (),
    # not a name, never respell-matches authority; gained
    # its reason comment this lane); multi (119), bare-raise
    # (8), raise-ending (22) and break (1) unchanged.
    # Reason/surface assertions below verify every handler.
    # 247 on 9d16050 (battery55, census red on pristine):
    # +1 net ending handler since c22341c = single 104 -> 105;
    # multi (119), bare-raise (8), raise-ending (22) and
    # break (1) unchanged (105 + 119 + 22 + 1 = 247, bare
    # raise inside raise-ending).  Recounted exactly from
    # tree truth; the reason/surface assertions below verify
    # every handler (each single reasoned, each multi
    # surfacing) — no handler is exempted by the recount.
    # 251 on b94e29e (battery57, census red on pristine):
    # +4 net ending handlers since 9d16050, all
    # single-statement (105 -> 109; multi 119, bare-raise
    # 8, raise-ending 22, break 1 unchanged;
    # 109 + 119 + 22 + 1 = 251).  The new singles are the
    # risk9b stop-identity guards, each fail-closed or
    # absent-as-no-match: _fold_field_name undecodable
    # bytes -> "" (gained its reason comment this lane),
    # _respelled_stop_attr unreadable stored attrs -> False
    # (exact stop reads beside it still halt),
    # _kill_switch_at_dispatch unreadable -> True (present),
    # and the _halt_check unknown -> True (halted).
    # Recounted exactly from tree truth; the reason/surface
    # assertions below verify every handler.
    # 254 on d74f3b7 (battery59, census red on pristine): +3 net
    # ending handlers since b94e29e, all single-statement
    # (109 -> 112; multi 119, bare-raise 8, raise-ending 22,
    # break 1 unchanged; 112 + 119 + 22 + 1 = 254).  The three
    # are undecodable-bytes guards (_fold_env_key -> (),
    # _env_text_value -> None, playbook-name bytes -> continue),
    # each absent-as-no-match, reasoned in place this lane.
    # 257 on 02b0589 (battery60, census red on pristine): +3 net
    # ending handlers since d74f3b7 = single 112 -> 113 +
    # raise-ending 22 -> 24 (both new raise-endings are
    # bare-raise, 8 -> 10); multi (119) and break (1)
    # unchanged; 113 + 119 + 24 + 1 = 257.  The three are
    # the exec10b adoption-stream guards: _adopt_rows
    # StopIteration -> return rows (normal stream
    # exhaustion, the new single) and the owner-stop
    # propagations in _adopt_rows / _adopt_existing_pending
    # (KeyboardInterrupt/SystemExit/GeneratorExit re-raised,
    # never adopted as a named failure — the new bare
    # raises).  Each gained its reason comment this lane;
    # reason/surface assertions below verify every handler.
    # 261 on 8cec032 (battery61, census red on pristine):
    # +4 net ending handlers since 02b0589, handler-by-
    # handler diff (+5/-1 gross; the -1/+1 pair is the
    # _check_margin multi reworded — exception type only,
    # secret text no longer journaled — surfacing as
    # before).  Net by class: single 113 -> 116
    # (_pool_leg_is_base unreadable leg geometry -> False,
    # identity guard beside it decides; _adopt_text
    # undecodable bytes -> None, absent identity; _num
    # unparseable constraint -> None, unreadable never
    # (0, 0) — the last two gained reason comments this
    # lane), multi 119 -> 120 (_heal_pool tracked-risk
    # pricing failure -> _swallow_note + heal refused,
    # layer gated); raise-ending (24), bare-raise (10)
    # and break (1) unchanged; 116 + 120 + 24 + 1 = 261.
    # Reason/surface assertions below verify every handler.
    # 262 on 7511cbe (battery62, census red on pristine):
    # +1 net ending handler since 8cec032 = single
    # 116 -> 117; multi (120), raise-ending (24),
    # bare-raise (10) and break (1) unchanged;
    # 117 + 120 + 24 + 1 = 262.  The new single is the
    # risk10b margin-at-send guard in _refusal_inner:
    # order_margin raising -> named path.margin refusal,
    # never place on an unproven margin requirement; it
    # gained its reason comment this lane.  Reason/
    # surface assertions below verify every handler.
    # 263 on 1730429 (battery70, census red on pristine):
    # +1 net ending handler since 7511cbe = single
    # 117 -> 118; multi (120), raise-ending (24),
    # bare-raise (10) and break (1) unchanged;
    # 118 + 120 + 24 + 1 = 263.  Handler-by-handler diff
    # vs 7511cbe: the sole new ending handler is the
    # exec11b halt_check-install guard in
    # _place_order_gated_locked — the former except-pass
    # wiring guard (pass census 60 -> 59) now returns a
    # named path.halt refusal, never sending without
    # retry authority; reasoned in place.  The only
    # other ending-handler changes are rewordings
    # (_entry_friction_veto multi, _feed_degraded single:
    # exception text redacted to type name, surfacing /
    # fail-closed behaviour unchanged).  Reason/surface
    # assertions below verify every handler.
    # 264 on 9b4316b (battery76, census red on pristine):
    # +1 net ending handler since 1730429 = single
    # 118 -> 119; multi (120), raise-ending (24),
    # bare-raise (10) and break (1) unchanged;
    # 119 + 120 + 24 + 1 = 264.  Handler-by-handler diff
    # vs 1730429 (+3/-2 gross): the sole new ending
    # handler is the risk11b _end_book_tickets guard in
    # the send-gate re-judge — book positions/pending
    # raising returns None, refusing named
    # path.account_state at both call sites, never a
    # proven-empty book; reasoned in place.  The other
    # two changes are rewordings (_decision_solvency,
    # _refusal singles: exception text redacted via
    # _safe_refusal_text, fail-closed behaviour
    # unchanged).  Reason/surface assertions below
    # verify every handler.
    # 265 on c4af5d8 (battery78, census red on pristine):
    # +1 net ending handler since db7b603 = single
    # 119 -> 120; multi (120), raise-ending (24),
    # bare-raise (10) and break (1) unchanged;
    # 120 + 120 + 24 + 1 = 265.  Handler-by-handler diff
    # vs db7b603: the sole new ending handler is the
    # exec12b _stored_fields guard — an object with no
    # readable stored __dict__ returns None
    # (absent-as-no-claim; the exact identity/demo/feed
    # gates beside the dissent scans still decide);
    # reasoned in place.
    # 266 on bec1cfd (battery78 ship recount): +1 net
    # ending handler since c4af5d8 = multi 120 -> 121;
    # single (120), raise-ending (24), bare-raise (10)
    # and break (1) unchanged; 120 + 121 + 24 + 1 = 266.
    # Handler-by-handler diff vs c4af5d8: risk12b added
    # the _acct_phrase_dissent unreadable-iterable single
    # (exception -> True dissent, fail-closed, reasoned
    # in place) and census12's vocab restore turned the
    # _judgment_authority single into a multi (restore +
    # same fail-closed return).
    # 273 on 0168a51 (battery83 slice C, census red on
    # pristine): +7 net ending handlers since bec1cfd =
    # single 120 -> 126 + multi 121 -> 122; raise-ending
    # (24), bare-raise (10) and break (1) unchanged;
    # 126 + 122 + 24 + 1 = 273.  Handler-by-handler the
    # seven are the exec13b container/encoded/descriptor
    # dissent guards, each verified fail-closed or
    # absent-as-no-match before pinning: _key_segments
    # undecodable bytes -> [] (no segment match; gained
    # its reason comment this lane), _claim_scalars
    # unreadable generator -> [_JUNK_CLAIM] (junk dissent
    # claim), _container_rows unreadable wrapper -> None
    # (wrapper branch reads None+generator as dissent),
    # _decoded_note_fields base32/base64 + JSON continues
    # (not that dress; plain candidate still judged),
    # _encoded_secret base32/base64 continue (not
    # encoded; token stands for other redaction layers),
    # and the _with_descriptor_fields multi (unreadable
    # descriptor -> _JUNK_CLAIM dissent + continue).
    # Reason/surface assertions below verify every handler.
    # 280 on cc42e62 (battery86, census red on pristine):
    # +7 net ending handlers since 0168a51 = single
    # 126 -> 132 + multi 122 -> 123; raise-ending (24),
    # bare-raise (10) and break (1) unchanged;
    # 132 + 123 + 24 + 1 = 280.  Handler-by-handler the
    # seven are the order13b container/encoded/descriptor
    # dissent guards, each verified fail-closed or
    # absent-as-no-claim before pinning: _claim_scalars
    # undecodable bytes + unreadable iterable ->
    # [_JUNK_CLAIM] (junk dissent claim), _container_rows
    # unreadable wrapper -> None (wrapper branch reads
    # None+generator as dissent), _decoded_note_fields
    # undecodable bytes -> None (no readable fields; the
    # exact gates beside it still decide), the
    # _with_descriptor_fields multi (declared descriptor
    # AttributeError books _JUNK_CLAIM dissent), and
    # _candidate_dissent judged-field AttributeError
    # continue (absent claim; exact gates decide) +
    # unreadable -> the field name (dissent).  Reason/
    # surface assertions below verify every handler.
    # 281 on 9d03653 (battery89, census red on pristine):
    # +1 since c0697fb, handler-by-handler diff (+1/-0
    # gross, AST census vs c0697fb mt5_runner): the
    # risk13b _phrase_variants13 base32/base64 decode
    # continue (not that dress; the plain candidate is
    # still judged, drops only a failed optional
    # decoding).  Reason/surface assertions below
    # verify every handler.
    # 283 on exec14 ship: +2 net ending handlers since
    # 9d03653, handler-by-handler: exec14 _iterable_rows14
    # unreadable/flipping iterable -> None singles (wrapper
    # reads None as dissent, fail-closed) net of the two
    # inline guards they replaced, plus closure-cell
    # continue; reasoned in place, asserted below.
    # 289 on battery91 slice D: +6 net ending handlers
    # since 283 = single 134 -> 137 + multi 124 -> 127
    # (order14-accounted sub-pins below); raise-ending
    # (24), bare-raise (10) and break (1) unchanged;
    # 137 + 127 + 24 + 1 = 289.  Handler-by-handler diff
    # vs order14: new singles are tg14b _tg14b_shadow
    # unweakrefable -> None (visible store still judges;
    # owner stop propagates — BaseException narrowed to
    # Exception this lane), census14c got() unreadable ->
    # missing and loosened() unreadable disabled set ->
    # True (both fail-closed in the authority re-judge),
    # risk14c _runner_live_pin unhashable -> None (caller
    # falls back to the pin attribute, disarm still
    # binds) and wave82 _journal_placement failure ->
    # False (caller fail-closes pre-send / keeps the
    # placement blocking post-send), net of the removed
    # _names bytes continue and halt-install single.
    # New multis are the _names UTF-16-BOM bytes resolve
    # (kill-names resolved or skipped, never widening
    # the execute roster), the wave82 placement-hook
    # install refusal (journaled refused + named
    # path.journal) and the halt-install refusal gaining
    # its journaled refused record (single -> multi);
    # NativeCallKilled / send-unknown multis gained the
    # ledger + terminal journaling, surfacing as before.
    # Reason/surface assertions below verify every handler.
    assert len(ending) == 289
    breaks = [n for n in ending
              if isinstance(n.body[-1], ast.Break)]
    assert len(breaks) == 1
    assert ast.unparse(breaks[0].type) == "StopIteration"
    bare_raise = [n for n in ending if len(n.body) == 1
                  and isinstance(n.body[0], ast.Raise)
                  and n.body[0].exc is None]
    # 8 on 10f7339 (battery43): +1 _check_risk_guards
    # NativeCallKilled propagation enumerated above.
    # 10 on 02b0589 (battery60): +2 exec10b owner-stop
    # propagations enumerated in the census note above.
    assert len(bare_raise) == 10  # named propagations, all reasoned

    single = [n for n in ending if len(n.body) == 1 and isinstance(
        n.body[0], (ast.Return, ast.Continue))]
    # Exactly the 53 benign sites remain single-statement; the 29
    # fixed swallows all gained a surfacing statement.  Every
    # benign site carries its named reason.
    # 54 on merged main 2026-12-12 (registration/wiring/FX ships).
    # 56 after the config lane: base already carried 55 (pin
    # stale by one on d654427, census red on pristine) plus
    # _valid_ladder_split's reasoned return-False.
    # 57 after the entry lane (0f8aab3): the same zone-parse
    # continue counted above is single-statement, reasoned
    # in place.  Base 289dcba carried 58 (pin stale by one);
    # adoption lane adds no single handler.
    # 59 on 39b0622 (battery6): one net single-statement handler
    # added since battery2, reasoned in place (asserted below).
    # 61 on 52d5872: adoption+solvency added two reasoned singles.
    # 63 on dac0b8c (battery13): the two net ending handlers
    # above are single-statement, reasoned in place (asserted
    # below).
    # 64 on df0982f (battery14): the net ending handler above
    # is single-statement, reasoned in place (asserted below).
    # 65 on 802aa6c (battery30): one of the two net ending
    # handlers above is single-statement, reasoned in place.
    # 67 on 3452dd0 (battery32): both net ending handlers are
    # single-statement, reasoned in place (asserted below).
    # 71 on 297b5bd (battery34): four net single-statement
    # handlers added since battery32 (config4c fail-closed
    # parse/roster/kill-switch guards), reasoned in place
    # (asserted below).
    # 72 on 322ac1d (battery37): the net single-statement
    # handler above (_open_slot_count full-on-unreadable),
    # reasoned in place (asserted below).
    # 76 on 27d492f (battery40): the four config5c singles
    # above, each fail-closed and reasoned in place
    # (asserted below).
    # 84 on 8284aee (battery42): the eight net new singles
    # enumerated in the census note above, each fail-closed
    # or normal-exhaustion and reasoned in place (asserted
    # below; _dec_float gained its missing reason comment
    # in this lane).
    # 85 on 10f7339 (battery43): +1 _open_risk_state
    # tickets-unreadable single enumerated above, reasoned
    # in place (asserted below).
    # 97 on 63fcd08 (battery46): +12 net singles enumerated
    # above, each fail-closed/absent and reasoned in place
    # (asserted below).
    # 98 on e06eb77 (battery47): +1 net single, enumerated
    # above, reasoned in place (asserted below).
    # 99 on b60b86d (battery49): +1 net single, enumerated
    # in the census note above, reasoned in place (asserted
    # below).
    # 103 on a4667d4 (battery50): +4 net singles enumerated
    # in the census note above, reasoned in place (asserted
    # below).
    # 104 on c22341c (battery51): +1 _fold_env_key single
    # enumerated above, reasoned in place (asserted below).
    # 105 on 9d16050 (battery55): +1 net single since
    # c22341c, reasoned in place (asserted below).
    # 109 on b94e29e (battery57): +4 net singles, the
    # risk9b stop-identity guards enumerated in the census
    # note above, each reasoned in place (asserted below).
    # 112 on d74f3b7 (battery59): +3 undecodable-bytes
    # singles enumerated in the census note above.
    # 113 on 02b0589 (battery60): +1 _adopt_rows
    # StopIteration stream-exhaustion single enumerated
    # in the census note above, reasoned in place.
    # 116 on 8cec032 (battery61): +3 singles enumerated
    # in the census note above, each fail-closed/absent
    # and reasoned in place (asserted below).
    # 117 on 7511cbe (battery62): +1 net single, the
    # risk10b margin-at-send guard enumerated in the
    # census note above, fail-closed and reasoned in
    # place (asserted below).
    # 118 on 1730429 (battery70): +1 net single, the
    # exec11b halt_check-install named path.halt refusal
    # enumerated in the census note above, fail-closed
    # and reasoned in place (asserted below).
    # 119 on 9b4316b (battery76): +1 net single, the
    # risk11b _end_book_tickets unreadable-book None
    # enumerated in the census note above, fail-closed
    # and reasoned in place (asserted below).
    # 120 on c4af5d8 (battery78): +1 net single, the
    # exec12b _stored_fields absent-as-no-claim None
    # enumerated in the census note above, reasoned
    # in place (asserted below).
    # 126 on 0168a51 (battery83 slice C): +6 exec13b
    # singles enumerated in the census note above, each
    # fail-closed/absent and reasoned in place (asserted
    # below; _key_segments gained its reason this lane).
    # 132 on cc42e62 (battery86): +6 order13b singles
    # enumerated in the census note above, each
    # fail-closed/absent and reasoned in place
    # (asserted below; three gained reasons this lane).
    # 133 on 9d03653 (battery89): +1 risk13b
    # _phrase_variants13 decode continue enumerated in
    # the census note above, absent-as-no-dress and
    # reasoned in place (asserted below).
    # 135 on exec14 ship: +2 exec14 singles enumerated
    # in the census note above, fail-closed and reasoned
    # in place (asserted below).
    # 134 on order14: the NativeCallKilled handler gained
    # the exactly-once ledger add before its named return
    # (single -> multi below), reasoned in place.
    # 137 on battery91 slice D: +3 net singles enumerated
    # in the census note above, each fail-closed/absent
    # and reasoned in place (asserted below).
    assert len(single) == 137
    for node in single:
        window = lines[node.lineno - 1:node.body[0].lineno + 1]
        assert any("#" in line for line in window), (
            f"except-return/continue at line {node.lineno} "
            "carries no reason")

    multi = [n for n in ending if len(n.body) > 1 and isinstance(
        n.body[-1], (ast.Return, ast.Continue))]
    # 85 at census/main + heal_pool's surfacing continue
    # - 1 validity lane (expiry-loop handler removed).
    # 87 on d654427 (pin stale by two, census red on pristine);
    # config lane adds no multi handler.  86 after the adoption
    # lane: two adopt handlers deduped into one seam.  88 on
    # af94e72 (battery2): two surfacing multi handlers added by
    # lanes since adoption, both token-asserted below.
    # 89 on 39b0622 (battery6): one net surfacing multi handler
    # added since battery2, token-asserted below.
    # 90 on 55a2933 (battery8): one net surfacing multi handler
    # since 52d5872, token-asserted below.
    # 91 on 802aa6c (battery30): the other net ending handler
    # above is multi-statement, token-asserted below.
    # 96 on 322ac1d (battery37): five net surfacing multi
    # handlers since battery34 (see census note above),
    # token-asserted below.
    # 95 on 27d492f (battery40): _names multi handler removed
    # in the config5c rework (see census note above),
    # token-asserted below.
    # 96 on fd96e7c (battery41): +1 surfacing multi handler
    # since battery40 (see census note above), token-asserted
    # below.
    # 99 on 8284aee (battery42): +3 net surfacing multi
    # handlers since fd96e7c (see census note above; all
    # journal via log_note), token-asserted below.
    # 102 on 10f7339 (battery43): +3 surfacing multi handlers
    # enumerated above (unstopped count / journaled guard
    # refusal / error field), token-asserted below.
    # 111 on 63fcd08 (battery46): +9 net surfacing multis
    # enumerated above, token-asserted below.
    # 112 on e06eb77 (battery47): +1 net surfacing multi
    # (order7a pending-tracking, enumerated above),
    # token-asserted below.
    # 119 on a4667d4 (battery50): +7 net surfacing multis
    # enumerated in the census note above, token-asserted
    # below.
    # 120 on 8cec032 (battery61): +1 net surfacing multi
    # (_heal_pool pricing failure, enumerated above),
    # token-asserted below.
    # 121 on bec1cfd (battery78 ship recount): the
    # _judgment_authority handler gained the census12
    # vocab restore before its fail-closed return
    # (enumerated above), token-asserted below.
    # 122 on 0168a51 (battery83 slice C): +1 exec13b
    # _with_descriptor_fields multi enumerated above
    # (unreadable descriptor books _JUNK_CLAIM dissent),
    # token-asserted below.
    # 123 on cc42e62 (battery86): +1 order13b
    # _with_descriptor_fields multi enumerated above
    # (declared descriptor AttributeError books
    # _JUNK_CLAIM dissent), token-asserted below.
    # 124 on order14: NativeCallKilled handler single ->
    # multi (exactly-once ledger add, token below).
    # 127 on battery91 slice D: +3 net multis enumerated
    # in the census note above, token-asserted below.
    assert len(multi) == 127
    # Every multi-statement handler surfaces somehow: journal/log/
    # swallow-note, an UNKNOWN/error/veto value, or an emit/record.
    # "unstopped" (battery8): unreadable foreign exposure books
    # as unstopped in the guard return — a surfaced fail-closed
    # value, same class as veto/error.
    # "_unbooked" (battery37): the layer-fill helper journals
    # the failure AND tracks it in _unbooked_layer_fills for
    # reconcile — surfacing, same class as _layer_skip.
    # "_broker_unknown" (battery50): an unreadable broker
    # book at send books slots=999 (full) and the named
    # cap refusal surfaces it — same class as "unstopped".
    tokens = ("log_note", "_log.", "_swallow_note", "append(",
              "_emit", "_record_blocked", "_chain", "error",
              "veto", "detail", "_note_tick_error", "_send",
              "print(", "unstopped", "_layer_skip", "_unbooked",
              "_adopt_note",  # battery46: adoption journal note
              "_broker_unknown",
              # battery78 ship recount: _judgment_authority
              # returns its fail-closed reason string.
              "evaluation failed",
              # battery83 slice C: _with_descriptor_fields
              # books an unreadable descriptor as a junk
              # dissent claim — a surfaced fail-closed
              # value, same class as "unstopped"/veto.
              "_JUNK_CLAIM",
              # order14: NativeCallKilled books the send in
              # the exactly-once ledger before its named
              # native.killed return — surfaced, never retry.
              "_ledger14",
              # battery91: placement hook/halt install
              # refusals journal the refused placement
              # before their named return — surfaced.
              "_journal_placement",
              # battery91: _names undecodable bytes resolve
              # through kill-names or skip — the resolved
              # names are the surfaced record, and the
              # execute roster never widens.
              "_kill_names")
    for node in multi:
        body = ast.unparse(node)
        assert any(t in body for t in tokens), (
            f"multi-statement handler at line {node.lineno} "
            "returns/continues without surfacing")
