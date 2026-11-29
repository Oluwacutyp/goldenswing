"""Rebuild follow-up (survey-fix 6, shipped 30541b6): the Hot Scalp
45-minute TTL is dead — a setup goes STALE (journaled once, reason
setup.stale) instead of expiring, weak-reaction skips are journaled
(trigger_skipped), and cap drops are journaled (setup_dropped).

The runner's mirror never saw any of the three: ``_book_mirror_hs_event``
has no branch for setup_stale / setup_dropped / trigger_skipped, and
``_HS_CHAIN_STAGES`` has no entry for them (it uses .get(), so nothing
crashes — the events just vanish from the scenario book and the chain).
The expired/extended mirror branches simply stop firing now; they stay
in place (pinned by test_chain_links_the_whole_lifecycle) — dead, not
harmful.

Mirror shape (survey finding 1.6, event payloads transcribed from
30541b6):

- setup_stale -> a STALE STAGE in the book, never a close: the setup
  is still live (a level lives until price invalidates it), so the
  scenario keeps its armed state and gains a history note.
- trigger_skipped -> a stage note on the live scenario, same shape
  as the existing setup_touched / setup_extended notes.
- setup_dropped -> DELIBERATELY NOT mirrored in the book: a dropped
  setup never armed, so no scenario exists for it, and the book never
  invents one (sync_scenario is a no-op on an unknown scenario).  The
  drop is carried by the sleeve's own journal record and by the chain
  stage below — that is the pin at the bottom of this file.
- chain: stale / dropped / trigger_skipped stages, each carrying the
  event's own facts (age, level + distance, reaction strength).
"""

from test_scenario_book import _journal_records, _runner

TICK = {"time": "2026-11-29T00:00:00+00:00"}
SID = "hs-stale-1"


def _armed_event():
    return {
        "event": "setup_armed",
        "setup": {
            "setup_id": SID, "direction": 1, "level": 4000.0,
            "stop": 3990.0, "zone_low": 3998.0, "zone_high": 4002.0,
            "strategy": "breakout_retest", "parent_setup_id": "hp-1",
            "formation_ts": "2026-11-29T00:00:00+00:00",
            "expires_at": "2026-11-29T00:45:00+00:00",
        },
    }


def _stale_event():
    # Exact 30541b6 payload shape.
    return {
        "event": "setup_stale", "setup_id": SID,
        "reason_code": "setup.stale",
        "stale_at": "2026-11-29T00:45:00+00:00",
        "age_minutes": 47.5,
    }


def _skipped_event():
    return {
        "event": "trigger_skipped", "setup_id": SID,
        "reason_code": "trigger.weak_reaction",
        "reaction_strength": 0.31, "required": 0.55,
        "trigger_mode": "cross_reclaim",
    }


def _dropped_event():
    return {
        "event": "setup_dropped", "setup_id": "hs-dropped-1",
        "reason_code": "setup.active_cap", "level": 4010.0,
        "distance_to_last_close": 12.5,
        "formation_ts": "2026-11-29T00:00:00+00:00",
    }


def _book(runner):
    book = runner._scenario_book_get()
    assert book is not None
    return book


def _history_stages(scenario):
    return [h.get("stage") for h in scenario.get("history") or []]


# ------------------------------------------------------------ the book

def test_stale_is_a_stage_not_a_close(tmp_path):
    """A stale setup stays live in the book: same armed state, no
    close, and a setup_stale history note naming the age."""
    runner = _runner(tmp_path)
    runner._book_mirror_hs_event(_armed_event(), TICK)
    book = _book(runner)
    scenario = book.scenarios[SID]
    assert scenario["state"] == "armed"
    assert SID not in book.closed
    runner._book_mirror_hs_event(_stale_event(), TICK)
    scenario = book.scenarios[SID]
    assert scenario["state"] == "armed"
    assert SID not in book.closed
    assert "setup_stale" in _history_stages(scenario)
    note = next(h for h in scenario["history"]
                if h.get("stage") == "setup_stale")
    assert "47.5" in note["detail"]
    assert "still live" in note["detail"]


def test_trigger_skipped_is_a_stage_note_on_the_live_scenario(tmp_path):
    """A weak-reaction skip leaves a history note on the live
    scenario — the setup waits, nothing closes, nothing moves."""
    runner = _runner(tmp_path)
    runner._book_mirror_hs_event(_armed_event(), TICK)
    runner._book_mirror_hs_event(_skipped_event(), TICK)
    scenario = _book(runner).scenarios[SID]
    assert scenario["state"] == "armed"
    assert SID not in _book(runner).closed
    assert "trigger_skipped" in _history_stages(scenario)
    note = next(h for h in scenario["history"]
                if h.get("stage") == "trigger_skipped")
    assert "0.31" in note["detail"]
    assert "cross_reclaim" in note["detail"]


def test_dropped_setup_invents_no_scenario(tmp_path):
    """PIN: a cap-dropped setup never armed, so the book holds no
    scenario for it — the mirror must not invent one.  The drop is
    carried by the sleeve journal record and the chain stage."""
    runner = _runner(tmp_path)
    runner._book_mirror_hs_event(_dropped_event(), TICK)
    book = _book(runner)
    assert "hs-dropped-1" not in book.scenarios
    assert "hs-dropped-1" not in book.closed


# ------------------------------------------------------------ the chain

def test_chain_carries_all_three_new_stages(tmp_path):
    """The canonical chain thread gains stale / trigger_skipped /
    dropped stages, each carrying the event's own facts."""
    runner = _runner(tmp_path)
    for event in (_armed_event(), _stale_event(), _skipped_event(),
                  _dropped_event()):
        runner._hs_chain_from_event(event, TICK)
    chain = [r for r in _journal_records(tmp_path)
             if r.get("type") == "candidate_chain"]
    assert [r["stage"] for r in chain] == [
        "armed", "stale", "trigger_skipped", "dropped"]
    assert all(r["chain_id"] in (SID, "hs-dropped-1") for r in chain)
    stale = chain[1]
    assert stale["age_minutes"] == 47.5
    assert stale["reason_code"] == "setup.stale"
    skipped = chain[2]
    assert skipped["reaction_strength"] == 0.31
    assert skipped["required"] == 0.55
    assert skipped["trigger_mode"] == "cross_reclaim"
    dropped = chain[3]
    assert dropped["level"] == 4010.0
    assert dropped["distance_to_last_close"] == 12.5
    assert dropped["reason_code"] == "setup.active_cap"


def test_chain_still_links_parent_across_the_new_stages(tmp_path):
    """The armed record's parent mapping still resolves for the
    later stages, which carry no parent of their own."""
    runner = _runner(tmp_path)
    for event in (_armed_event(), _stale_event(), _skipped_event()):
        runner._hs_chain_from_event(event, TICK)
    chain = [r for r in _journal_records(tmp_path)
             if r.get("type") == "candidate_chain"]
    assert [r["stage"] for r in chain] == [
        "armed", "stale", "trigger_skipped"]
    assert all(r["parent_id"] == "hp-1" for r in chain)
    assert all(r["authority"]["sleeve_stream"] == "live"
               for r in chain)
