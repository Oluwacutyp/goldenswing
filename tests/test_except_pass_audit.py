"""Except-pass audit (2026-12-12): swallowed failures surface.

mt5_runner.py carried 97 except-pass sites.  Each was classified:
(a) genuinely benign (observation/render/evidence-annotation, absent
reads as missing/unknown) — left, with a named reason; (b) swallows
a real failure — now routed through ``_swallow_note`` (log + journal,
throttled per site, alert where money/supervisor state is at stake);
(c) masks a bug that should fail fast on an interactive path — none
found (the interactive pass sites are cosmetic ack/markup guards).

These tests pin the highest-risk (b) fixes and the census itself:
the remaining except-pass count is exactly the (a) set plus the
helper's own two last-resort guards, and every remaining site
carries its reason in a comment.
"""
import ast
from pathlib import Path
from types import SimpleNamespace

from goldenswing.execution.mt5_runner import MT5Runner

RUNNER_SRC = (Path(__file__).resolve().parents[1]
              / "goldenswing" / "execution" / "mt5_runner.py")


class _Journal:
    def __init__(self, fail=False):
        self.notes = []
        self.fail = fail

    def log_note(self, text):
        if self.fail:
            raise OSError("journal disk gone")
        self.notes.append(text)


def _runner(journal=None):
    r = MT5Runner.__new__(MT5Runner)
    r.journal = journal if journal is not None else _Journal()
    r.alerts = []
    r._send_alert = r.alerts.append
    return r


# --- the surfacing helper -------------------------------------------

def test_swallow_note_first_and_hundredth_only():
    r = _runner()
    for _ in range(99):
        r._swallow_note("k", "thing", ValueError("boom"))
    assert len(r.journal.notes) == 1
    assert "thing FAILED (ValueError: boom)" in r.journal.notes[0]
    r._swallow_note("k", "thing", ValueError("boom"))
    assert len(r.journal.notes) == 2
    assert "occurrence 100" in r.journal.notes[1]


def test_swallow_note_keys_throttle_independently():
    r = _runner()
    r._swallow_note("a", "first thing", ValueError("x"))
    r._swallow_note("b", "second thing", ValueError("y"))
    assert len(r.journal.notes) == 2


def test_swallow_note_dead_journal_never_raises():
    r = _runner(journal=_Journal(fail=True))
    r._swallow_note("k", "thing", ValueError("boom"), alert=True)
    # Journal died; the alert still carried the failure.
    assert len(r.alerts) == 1
    assert "thing FAILED" in r.alerts[0]


def test_swallow_note_alert_only_when_asked():
    r = _runner()
    r._swallow_note("k", "quiet thing", ValueError("x"))
    assert r.alerts == []
    r._swallow_note("k2", "loud thing", ValueError("x"), alert=True)
    assert len(r.alerts) == 1


# --- fail-safe behaviour changes ------------------------------------

def test_open_risk_exists_fails_safe_when_tracker_broken():
    r = _runner()
    r.tick_manager = SimpleNamespace(
        tickets=lambda: (_ for _ in ()).throw(RuntimeError("dead")))
    r._pending_orders = {}
    # A broken tracker must not read as "flat" for the
    # corrupt-regime pause decision.
    assert r._open_risk_exists() is True
    assert any("open-risk" in n for n in r.journal.notes)


def test_open_risk_exists_normal_paths():
    r = _runner()
    r.tick_manager = SimpleNamespace(tickets=list)
    r._pending_orders = {}
    assert r._open_risk_exists() is False
    r._pending_orders = {1: object()}
    assert r._open_risk_exists() is True
    r.tick_manager = SimpleNamespace(tickets=lambda: [7])
    r._pending_orders = {}
    assert r._open_risk_exists() is True


def test_audit_state_quarantine_failure_is_honest(tmp_path,
                                                  monkeypatch):
    r = _runner()
    r.cfg = SimpleNamespace(journal_path=tmp_path / "journal.jsonl")
    state = tmp_path / "judgment_audit_state.json"
    state.write_text("{not json")

    def _rename(self, target):
        raise OSError("locked")

    monkeypatch.setattr(Path, "rename", _rename)
    r._audit_state()
    assert len(r.journal.notes) == 1
    note = r.journal.notes[0]
    assert "quarantine rename FAILED" in note
    assert "quarantined, starting fresh" not in note


def test_f2_cycle_failure_does_not_clear_running_thread_flag():
    r = _runner(journal=_Journal(fail=True))
    r.cfg = SimpleNamespace(forecast_trained_enabled=True)
    r._f2_train_result = (True, "trained")
    r._f2_training = True  # a thread owns the flag
    # journal.append is absent on the stub journal -> AttributeError
    # inside the cycle, before the already-training early return.
    r._forecast_f2_cycle({}, None, {})
    assert r._f2_training is True


# --- money-path adjacent swallows now surface ------------------------

def test_pool_sync_stop_failure_surfaces():
    r = _runner()
    r._pools = {5: SimpleNamespace(
        move_stop=lambda k, s: (_ for _ in ()).throw(
            RuntimeError("pool dead")))}
    r._pool_sync_stop(5, "layer", 2000.0)
    assert any("pool layer stop sync" in n for n in r.journal.notes)


def test_guarded_modify_sl_guard_bypass_surfaces():
    r = _runner()
    r.tick_manager = SimpleNamespace(
        position=lambda t: (_ for _ in ()).throw(RuntimeError("x")),
        effective_stop=lambda t: None)
    sent = []
    r.executor = SimpleNamespace(
        modify_sl=lambda t, level: sent.append((t, level)) or "ok")
    assert r._guarded_modify_sl(9, 1990.0) == "ok"
    assert sent == [(9, 1990.0)]  # behaviour kept: modify proceeds
    assert any("UNGUARDED" in n for n in r.journal.notes)


def test_hs_exposure_money_zero_read_surfaces():
    r = _runner()
    r._pools = {}
    entry = {"ticket": 3, "pos": SimpleNamespace(
        entry_price=2000.0, active_stop=1990.0, volume=0.1)}
    spec = SimpleNamespace(money_for_move=lambda *a: (_ for _ in ()).throw(
        RuntimeError("spec dead")))
    assert r._hot_scalp_exposure_money(entry, spec) == 0.0
    assert any("reads $0" in n for n in r.journal.notes)


def test_sl_margin_parse_failure_surfaces_and_falls_back():
    r = _runner()
    r.cfg = SimpleNamespace(symbol="XAUUSD")
    r.executor = SimpleNamespace(
        sl_constraints=lambda s: {"point": "junk",
                                  "stops_level_points": 10,
                                  "freeze_level_points": 0})
    # Falls back to one spread, and says so.
    assert r._sl_margin(2000.0, 2000.24) == 2000.24 - 2000.0
    assert any("stops/freeze" in n for n in r.journal.notes)


# --- the census pin ---------------------------------------------------

def test_except_pass_census_is_the_benign_set_only():
    src = RUNNER_SRC.read_text()
    lines = src.splitlines()
    tree = ast.parse(src)
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) \
                and len(node.body) == 1 \
                and isinstance(node.body[0], ast.Pass):
            sites.append(node)
    # 34 (a)-class sites + the helper's 2 last-resort guards
    # + 1 anchor-wiring guard + 2 reader-journal guards (counter
    # + _swallow_note already surfaced the failure; the journal
    # note is best-effort on top) + 1 round-5 baseline guard
    # + 1 validity-lane zone-bookkeeping guard (cosmetic
    # touch counting; a failure reads as no touch, evidence
    # only) + 1 evidence-annotation guard (battery 2026-12-13:
    # census 42, every site reason-carrying, verified below).
    # 42 on 5df394d (battery12): +1 adoption frozen-row guard
    # (rehearse2: retry loop re-reads broker; reason-carrying).
    # 41 on 39b0622 (battery6, census red on pristine): lanes
    # since (sunopen/forecast/validity runner work) removed or
    # converted one except-pass guard; every remaining site
    # reason-carrying, verified below.
    # 43 on df0982f (battery14): +1 reason-carrying guard from
    # lanes since battery12, verified reasoned below.
    # 44 on d9875de (battery31): +1 reason-carrying guard,
    # verified reasoned below.
    # 45 on 21ef458 (battery33): +1 reason-carrying guard from
    # lanes since battery31; all 45 sites re-read — observation/
    # render/best-effort only, every site reasoned below.
    # 46 on 297b5bd (battery34): +1 reason-carrying guard from
    # lanes since battery33; all 46 sites re-read — observation/
    # render/evidence/best-effort only (incl. heartbeat tmp
    # unlink, original exception re-raised), every site
    # reasoned below.
    # 47 on 27d492f (battery40): +1 config5c _paths_alias
    # resolve() guard — unreadable resolve falls through to
    # the samefile probe, never assumes paths distinct;
    # reason-carrying (asserted below), all sites re-read.
    # 48 on 8284aee (battery42): +1 order6a journal-down guard
    # nested in _place_order_gated's send-unknown handler —
    # the executor failure is already surfaced in the named
    # OrderResult (order.send_unknown) returned to the caller;
    # the pass drops only the duplicate journal note when the
    # journal itself is down.  Handler-by-handler vs fd96e7c:
    # this is the sole new except-pass site, reason-carrying
    # (asserted below).
    # 51 on b60b86d (battery49): +1 numeric-ts ISO conversion
    # guard in the thesis-event journal writer — an unparseable
    # epoch falls through and the journal restamps it; evidence
    # annotation only, reason-carrying (asserted below).
    # 50 on 63fcd08 (battery46): +2 _adopt_note/_adopt_alert
    # last-resort guards (order7b) — _swallow_note already
    # surfaced the journal/alert failure (log stands); the
    # pass drops only a failure OF the surfacing itself so
    # protection still runs.  All 50 re-read: observation/
    # render/evidence/best-effort only, reasoned below.
    # 54 on a4667d4 (battery50): +3 since b60b86d (51),
    # handler-by-handler diff vs b60b86d (+3/-0 gross):
    # _place_live_order_inner frozen-signal snapshot guard
    # (booking snapshot is best-effort; the judged request
    # itself is untouched) and the two order8a re-raise-wins
    # guards nested in the BaseException send handlers
    # (market + pending: _book_unknown_send already booked
    # taken-unknown; the pass drops only a failure OF that
    # booking so the original BaseException propagates).
    # Every site reason-carrying, asserted below.
    # 55 on b94e29e (battery57, census red on pristine):
    # +1 since a4667d4, recounted from tree truth — the
    # risk9b halt_check wiring guard in
    # _place_order_gated_locked (an executor that refuses
    # the hook assignment still faces the gate refusal
    # passes that just ran; the pass drops only the
    # retry-boundary hook install).  All 55 sites
    # reason-carrying, asserted below.
    # 60 on 02b0589 (battery60, census red on pristine):
    # +5 net since b94e29e, recounted from tree truth.
    # The new shapes are the exec10 dispatch guards, each
    # dropping only a duplicate surfacing: the duplicate-
    # dispatch journal note (stats + _last_layer_refusal
    # already name the refusal), the market + pending
    # dispatch-shape journal notes (the gate_geometry
    # counter stands), and the two frozen desk-verdict
    # write-backs (the local REJECT word / redacted
    # reason+risk text stand).  All 60 sites re-read —
    # observation/render/evidence/journal-down/frozen/
    # re-raise only, every site reason-carrying, asserted
    # below (the exec10 guards gained explicit reasons
    # this lane).
    # 59 on 1730429 (battery70, census red on pristine):
    # -1 since 7511cbe (60), handler-by-handler diff
    # (+0/-1 gross pass): exec11b converted the risk9b
    # halt_check wiring guard in _place_order_gated_locked
    # from except-pass (send anyway, retries ungated) to a
    # named path.halt OrderResult refusal — uninstallable
    # retry authority now refuses the send outright, so
    # the pass site is gone, not renamed.  All 59 sites
    # reason-carrying, asserted below.
    # 60 on db7b603 (battery77, census red on pristine):
    # +1 since 1730429, handler-by-handler diff (+1/-0
    # gross): the battery76 _heal_protected_row frozen-row
    # guard — copying a broker-confirmed SL/TP onto the
    # caller's row fails on a frozen row and the pass
    # leaves that row naked (sl=None), so the naked-book
    # send gate still refuses entries beside it and the
    # next broker re-read decides; fail-closed, never an
    # invented level.  Reason-carrying, asserted below.
    # 62 on 0168a51 (battery83 slice C, census red on
    # pristine): +2 since db7b603, handler-by-handler the
    # exec13b encoded-dress guards — _decoded_note_fields
    # rot13 decode (not rot13 dress: the plain candidate
    # is still judged) and _redact_secret_dress
    # _encoded_secret rot13 decode (not rot13: the token
    # stands for the other redaction layers).  Each drops
    # only a failed optional decoding, never a judged
    # fact; reason-carrying, asserted below.
    # 63 on cc42e62 (battery86, census red on pristine):
    # +1 since 0168a51, handler-by-handler diff (+1/-0
    # gross): the order13b _decoded_note_fields rot13
    # decode guard (not rot13 dress: the plain candidate
    # is still judged; drops only a failed optional
    # decoding, never a judged fact).  Reason-carrying,
    # asserted below.
    # 67 on 9d03653 (battery89, census red on pristine):
    # +4 since c0697fb, handler-by-handler diff (+4/-0
    # gross, AST census vs c0697fb mt5_runner): risk13b
    # _phrase_variants13 rot13 + hex decode guards (not
    # that dress: the plain candidate is still judged;
    # drops only a failed optional decoding, never a
    # judged fact) and _max_positions cap-pin frozen
    # holder + frozen cfg write-back guards (the pin
    # itself is the local _pin returned either way;
    # write-back is best-effort, never the verdict).
    # Reason-carrying, asserted below.
    # 68 on 9138848 (battery89 ship, census red on merged
    # tree): +1 since 9d03653, handler-by-handler diff
    # (+1/-0 gross): census13 _census12_vocab_restore
    # pin-restore guard — restoring a function's
    # defaults/code after a callback is best-effort pin
    # repair; a frozen function refusing the write-back
    # drops only that repair, never a judged fact.
    # Reason-carrying, asserted below.
    # 70 on exec14 ship (census red on merged tree): +2
    # since 9138848, handler-by-handler diff (+2/-0 gross):
    # exec14 census14 pin-restore guards (closure cell +
    # mutable dict/set write-back) — best-effort pin repair
    # after a callback; a frozen cell/container refusing
    # drops only that repair, never a judged fact.
    # Reason-carrying, asserted below.
    # 75 on battery91 slice D (census red on merged tree):
    # +5 net since 70, handler-by-handler diff vs order14
    # (+6/-1 gross): census14c _final_authority_verify14
    # frozen-write guards x3 (pin holder, object.__setattr__
    # and dict write-back — the loop re-judges loosened()
    # and raises named if authority stays loosened, never
    # arms it), wave82 frozen _snap.is_layer write (the
    # local is_layer already rides the send key; no gate
    # reads the snapshot back) and _placement_terminal
    # surfacing-failure guard (failure OF _swallow_note;
    # the placement stays blocking either way).  The sixth
    # new site, wave82 _placement_registry seeding, was a
    # real swallow — converted this lane to _swallow_note
    # with seeding retried, so it leaves the pass census.
    # Every remaining site reason-carrying, asserted below.
    assert len(sites) == 75
    for node in sites:
        window = lines[node.lineno - 1:node.body[0].lineno + 1]
        assert any("#" in line for line in window), (
            f"except-pass at line {node.lineno} carries no reason")
